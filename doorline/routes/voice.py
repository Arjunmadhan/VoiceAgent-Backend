import base64
import binascii
import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from doorline.database import query
from doorline.routes.auth import customer
from doorline.routes.listings import available_slots
from doorline.services.assistant import ProviderFailure, build_reply, provider_error, save_chat
from doorline.services.chat_providers import configured_chat_providers
from doorline.services.voice import Recording, Transcript, speak, transcribe

router = APIRouter(prefix="/voice", tags=["voice"])
REVIEW_SECRET = secrets.token_bytes(32)
REVIEW_SECONDS = 600


def review_token(provider, recording, transcript, phone, turn):
    data = {
        "provider": provider, "audio_digest": hashlib.sha256(recording.contents).hexdigest(),
        "phone": phone, "text": transcript.text, "language": transcript.language_code,
        "turn": str(turn), "expires": int(time.time()) + REVIEW_SECONDS,
    }
    payload = base64.urlsafe_b64encode(json.dumps(data, separators=(",", ":")).encode()).decode()
    signature = hmac.new(REVIEW_SECRET, payload.encode(), hashlib.sha256).hexdigest()
    return payload + "." + signature


def read_review(token, recording, phone):
    if not token:
        return None
    try:
        payload, signature = token.split(".", 1)
        expected = hmac.new(REVIEW_SECRET, payload.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, signature):
            return None
        data = json.loads(base64.urlsafe_b64decode(payload))
        if data["phone"] == phone and data["expires"] >= time.time() and (
                data["audio_digest"] == hashlib.sha256(recording.contents).hexdigest()):
            return data
    except (binascii.Error, ValueError, KeyError, TypeError):
        return None
    return None


def providers_for(review=None):
    providers = configured_chat_providers()
    if not providers:
        raise HTTPException(503, "Configure a Gemini or Sarvam API key to use voice.")
    if review:
        for index, provider in enumerate(providers):
            if provider.name == review["provider"]:
                return providers[index:]
    return providers


def voice_error(errors):
    if len(errors) > 1 and os.getenv("APP_ENV", "").strip().lower() == "development":
        detail = " ".join(f"{provider}: {error.detail}" for provider, error in errors)
        return HTTPException(503, detail)
    return errors[-1][1]


@router.post("/transcribe")
def review_recording(audio: Annotated[UploadFile, File()], user=Depends(customer)):
    recording = Recording.from_upload(audio)
    turn = uuid4()
    errors = []
    for provider in providers_for():
        try:
            result = transcribe(provider, recording, turn)
        except ProviderFailure as failure:
            errors.append((provider.name, provider_error(failure.error, "Transcription", provider.name)))
            continue
        return {"text": result.text, "review": review_token(provider.name, recording, result, user["phone"], turn)}
    raise voice_error(errors)


@router.post("/reply")
def voice_reply(
    audio: Annotated[UploadFile, File()],
    message: Annotated[str | None, Form(max_length=3000)] = None,
    review_token_value: Annotated[str, Form(alias="review", max_length=26000)] = "",
    selected: Annotated[int | None, Form(gt=0)] = None,
    user=Depends(customer),
):
    edited_text = message.strip() if message is not None else None
    if message is not None and not edited_text:
        raise HTTPException(422, "Enter a message before sending.")
    recording = Recording.from_upload(audio)
    review = read_review(review_token_value, recording, user["phone"])
    turn = UUID(review["turn"]) if review else uuid4()
    errors = []
    for provider in providers_for(review):
        stage = "Transcription"
        try:
            if review and review["provider"] == provider.name:
                result = Transcript(review["text"], review["language"])
            else:
                result = transcribe(provider, recording, turn)
            final_message = edited_text if edited_text and (not review or edited_text != review["text"]) else result.text
            stage = "Voice reply"
            reply = build_reply(query, available_slots, user["phone"], turn, final_message, selected, provider)
            stage = "Speech playback"
            speech = speak(provider, reply["text"], reply["speech_language"] or result.language_code, turn)
        except ProviderFailure as failure:
            errors.append((provider.name, provider_error(failure.error, stage, provider.name)))
            continue
        public_reply = save_chat(query, user["phone"], turn, final_message, reply)
        return {**public_reply, "message": final_message, "audio": speech}
    raise voice_error(errors)
