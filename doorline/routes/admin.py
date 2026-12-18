from doorline.database import found, query
from doorline.routes.auth import admin

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from doorline.services.assistant import default_system_instruction, preview
from doorline.services.knowledge_documents import MAX_ARTICLE_CHARS, MAX_DOCUMENT_BYTES, extract_document

router = APIRouter()


@router.get("/admin/enquiries")
def enquiries(user=Depends(admin)):
    return query("select e.*, 'Support enquiry' as title from enquiries e where e.listing is null order by e.id desc")


@router.post("/admin/enquiries/{entry}/resolve")
def resolve(entry: int, user=Depends(admin)):
    return found(query("update enquiries set resolved=true where id=%s and listing is null returning id", (entry,), True))


class Article(BaseModel):
    kind: str = Field(pattern="^(prompt|base|faq)$")
    title: str = Field(min_length=1, max_length=120)
    body: str = Field(min_length=1, max_length=MAX_ARTICLE_CHARS)
    publish: bool = False


def content_versions():
    return query("""select c.id,c.title,c.body,c.actor,c.created,
                           case when c.kind='prompt' and c.title='Built-in instructions' then 'base' else c.kind end as kind,
                           (a.version is not null) as active from content c
                    left join active_content a on a.version=c.id order by c.id desc""")


@router.get("/admin/content")
def content(user=Depends(admin)):
    return content_versions()


@router.get("/admin/content/workspace")
def content_workspace(user=Depends(admin)):
    return {"built_in_prompt": default_system_instruction(), "versions": content_versions()}


@router.post("/admin/content")
def draft(data: Article, user=Depends(admin)):
    kind = "faq" if data.kind == "faq" else "prompt"
    title = {"prompt": "Assistant", "base": "Built-in instructions"}.get(data.kind, data.title.strip())
    body = data.body.strip()
    if kind == "prompt" and len(body) > 12000:
        raise HTTPException(422, "Prompt instructions must be 12,000 characters or less.")
    if not title or not body:
        raise HTTPException(422, "Enter a title and content.")
    return query("""with saved as (
                        insert into content(kind,title,body,actor) values(%s,%s,%s,%s) returning id,kind,title
                    ), activated as (
                        insert into active_content(kind,title,version)
                        select kind,title,id from saved where %s
                        on conflict(kind,title) do update set version=excluded.version returning version
                    )
                    select saved.id, (activated.version is not null) as active
                    from saved left join activated on activated.version=saved.id""",
                 (kind, title, body, user["phone"], data.publish), True)


@router.post("/admin/content/import")
async def import_content(request: Request, filename: str = Query(min_length=1, max_length=260), user=Depends(admin)):
    content = bytearray()
    async for chunk in request.stream():
        if len(content) + len(chunk) > MAX_DOCUMENT_BYTES:
            raise HTTPException(413, "Upload a document of 5 MB or less.")
        content.extend(chunk)
    try:
        return await run_in_threadpool(extract_document, filename, bytes(content))
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.post("/admin/content/{version}/publish")
def publish(version: int, user=Depends(admin)):
    return found(query("""insert into active_content(kind,title,version) select kind,title,id from content where id=%s
                          on conflict(kind,title) do update set version=excluded.version returning version""",
                       (version,), True))


@router.get("/admin/usage")
def usage(days: int = 30, user=Depends(admin)):
    days = min(max(days, 1), 365)
    date_filter = " where created >= now() - (%s * interval '1 day')"
    return {
        "totals": query("""select provider,service,model,count(*) as calls,sum(input_tokens) as input_tokens,
                         sum(cached_tokens) as cached_tokens,sum(output_tokens) as output_tokens,
                         sum(units) as units,sum(estimate_inr) as estimate_inr,
                         count(*) filter(where estimate_inr is null) as unpriced from usage"""
                        + date_filter + " group by provider,service,model order by provider,service,model", (days,)),
        "calls": query("""select turn,provider,service,model,input_tokens,cached_tokens,output_tokens,units,
                        estimate_inr,rate_version,created from usage""" + date_filter + " order by id desc limit 100", (days,)),
    }


class Preview(BaseModel):
    question: str = Field(min_length=1, max_length=3000)


@router.post("/admin/content/{version}/preview")
def preview_content(version: int, data: Preview, user=Depends(admin)):
    article = found(query("select kind,title,body from content where id=%s", (version,), True))
    return {"text": preview(query, article, data.question)}


@router.post("/admin/enquiries/{entry}/suggestion")
def suggest_response(entry: int, user=Depends(admin)):
    enquiry = found(query(
        "select question from enquiries where id=%s and listing is null",
        (entry,), True,
    ))
    question = (
        "Suggest a next step for our support team. "
        "Keep it brief, and do not send a message or claim that anyone was contacted. "
        f"Customer enquiry: {enquiry['question']}"
    )
    return {"text": preview(query, {"kind": "prompt", "body": "You are drafting an internal suggestion for a human reviewer."}, question)}


@router.get("/admin/listings")
def listing_overview(user=Depends(admin)):
    return query('''select l.id,l.owner,l.published,l.details,
                    (select count(*) from views v where v.listing=l.id) as viewers
                    from listings l order by l.id desc limit 200''')
