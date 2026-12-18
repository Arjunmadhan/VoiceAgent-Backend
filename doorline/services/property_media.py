import json
import re
from dataclasses import dataclass
from uuid import UUID, uuid4

from fastapi import HTTPException, Request
from pydantic import ValidationError
from psycopg.types.json import Jsonb
from starlette.datastructures import UploadFile

MAX_BYTES = 20_000_000
MAX_REQUEST_BYTES = MAX_BYTES + 65_536
ALLOWED_TYPES = {
    "image/jpeg", "image/png", "image/webp", "video/mp4", "video/webm",
}


@dataclass(frozen=True)
class MediaUpload:
    filename: str
    content_type: str
    content: bytes


def content_type_for(content):
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if content.startswith(b"RIFF") and content[8:12] == b"WEBP":
        return "image/webp"
    if content[4:8] == b"ftyp" and len(content) >= 16:
        return "video/mp4"
    if content.startswith(b"\x1a\x45\xdf\xa3") and b"webm" in content[:64]:
        return "video/webm"
    return None


def validate_media(items):
    if sum(item["content_type"].startswith("image/") for item in items) > 13:
        raise HTTPException(422, "Add up to 13 images per property.")
    if sum(item["content_type"].startswith("video/") for item in items) > 2:
        raise HTTPException(422, "Add up to 2 videos per property.")
    if sum(item["size"] for item in items) > MAX_BYTES:
        raise HTTPException(413, "Photos and videos must total 20 MB or less.")


async def parse_listing_request(request, model):
    size = request.headers.get("content-length", "")
    if size.isdecimal() and int(size) > MAX_REQUEST_BYTES:
        raise HTTPException(413, "Photos and videos must total 20 MB or less.")

    consumed = 0

    async def receive():
        nonlocal consumed
        message = await request.receive()
        consumed += len(message.get("body", b""))
        if consumed > MAX_REQUEST_BYTES:
            raise HTTPException(413, "Photos and videos must total 20 MB or less.")
        return message

    bounded_request = Request(request.scope, receive)
    try:
        if not request.headers.get("content-type", "").startswith("multipart/form-data"):
            return model.model_validate(await bounded_request.json()), None, []
        async with bounded_request.form(max_files=15, max_fields=2, max_part_size=32_768) as form:
            data = model.model_validate_json(str(form.get("listing", "")))
            raw_retained = json.loads(str(form.get("retained_media", "[]")))
            if not isinstance(raw_retained, list) or len(raw_retained) > 15:
                raise ValueError("Invalid retained media.")
            retained = {str(UUID(value)) for value in raw_retained if isinstance(value, str)}
            if len(retained) != len(raw_retained):
                raise ValueError("Invalid retained media.")
            uploads = []
            uploaded_bytes = 0
            for file in form.getlist("media"):
                if not isinstance(file, UploadFile) or file.content_type not in ALLOWED_TYPES:
                    raise HTTPException(422, "Upload JPG, PNG, WebP, MP4 or WebM files.")
                content = await file.read(MAX_BYTES - uploaded_bytes + 1)
                uploaded_bytes += len(content)
                if uploaded_bytes > MAX_BYTES:
                    raise HTTPException(413, "Photos and videos must total 20 MB or less.")
                if content_type_for(content) != file.content_type:
                    raise HTTPException(422, "A file doesn’t match its selected media format.")
                filename = (file.filename or "Media").replace("\\", "/").rsplit("/", 1)[-1][:180]
                uploads.append(MediaUpload(filename, file.content_type, content))
            validate_media([upload_summary(item) for item in uploads])
            return data, retained, uploads
    except ValidationError as error:
        raise HTTPException(422, "Check the property details and try again.") from error
    except (ValueError, TypeError) as error:
        raise HTTPException(422, "Invalid property or media data.") from error


def upload_summary(upload):
    return {"filename": upload.filename, "content_type": upload.content_type, "size": len(upload.content)}


def add_media(db, listing_id, uploads):
    summaries = []
    for upload in uploads:
        media_id = uuid4()
        db.execute("""insert into property_media(id,listing_id,content_type,filename,content)
                      values(%s,%s,%s,%s,%s)""",
                   (media_id, listing_id, upload.content_type, upload.filename, upload.content))
        summaries.append({"id": str(media_id), **upload_summary(upload)})
    return summaries


def update_listing_media(db, listing_id, details, previous, retained, uploads):
    existing = previous.get("media", [])
    if retained is None:
        retained = {item["id"] for item in existing}
    if not retained.issubset({item["id"] for item in existing}):
        raise HTTPException(422, "One of the selected files is no longer on this property. Reopen the editor.")
    kept = [item for item in existing if item["id"] in retained]
    validate_media(kept + [upload_summary(item) for item in uploads])
    removed = [UUID(item["id"]) for item in existing if item["id"] not in retained]
    if removed:
        db.execute("delete from property_media where listing_id=%s and id=any(%s)", (listing_id, removed))
    details["media"] = kept + add_media(db, listing_id, uploads)
    return Jsonb(details)


def byte_range(header, size):
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", header or "")
    if not match or not any(match.groups()):
        return None
    first, last = match.groups()
    if not first:
        start, end = max(0, size - int(last)), size - 1
    else:
        start, end = int(first), min(size - 1, int(last)) if last else size - 1
    return (start, end) if 0 <= start <= end < size else None
