from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from doorline.database import found, query
from doorline.routes.auth import customer, owner

router = APIRouter()


class Enquiry(BaseModel):
    listing: int = Field(gt=0)
    question: str = Field(min_length=3, max_length=1000)
    consent: bool


@router.post("/enquiries")
def enquire(data: Enquiry, user=Depends(customer)):
    if not data.consent:
        raise HTTPException(422, "Confirm that the property owner can contact you.")
    question = data.question.strip()
    if len(question) < 3:
        raise HTTPException(422, "Enter a question for the property owner.")
    return found(query(
        """insert into enquiries(listing,customer,question) select id,%s,%s from listings
           where id=%s and published on conflict(listing,customer,question)
           do update set resolved=false returning id""",
        (user["phone"], question, data.listing), True,
    ))


@router.get("/owner/enquiries")
def owner_enquiries(user=Depends(owner)):
    return query(
        """select e.id,e.listing,e.customer,e.question,e.resolved,l.details->>'title' as title
           from enquiries e join listings l on l.id=e.listing
           where l.owner=%s order by e.resolved,e.id desc""",
        (user["phone"],),
    )


@router.post("/owner/enquiries/{entry}/resolve")
def resolve_owner_enquiry(entry: int, user=Depends(owner)):
    return found(query(
        """update enquiries e set resolved=true from listings l
           where e.id=%s and e.listing=l.id and l.owner=%s returning e.id,e.resolved""",
        (entry, user["phone"]), True,
    ))
