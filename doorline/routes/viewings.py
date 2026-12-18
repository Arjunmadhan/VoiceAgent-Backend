from datetime import datetime

from doorline.database import database_connection, found, query
from doorline.routes.auth import customer, owner

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

router = APIRouter()


class Request(BaseModel):
    slot: int
    consent: bool


@router.post("/bookings")
def book(data: Request, user=Depends(customer)):
    if not data.consent:
        raise HTTPException(422, "Confirm that the owner can see your mobile number.")
    with database_connection() as db:
        found(db.execute("""select s.id from slots s join listings l on l.id=s.listing
                            where s.id=%s and l.published and s.starts_at>now() for update of s""",
                         (data.slot,)).fetchone())
        existing = db.execute("select id,status from bookings where slot=%s and customer=%s",
                              (data.slot, user["phone"])).fetchone()
        if existing:
            return existing
        if db.execute("select id from bookings where slot=%s and status='confirmed'", (data.slot,)).fetchone():
            raise HTTPException(409, "That time has already been booked.")
        return db.execute("insert into bookings(slot,customer) values(%s,%s) returning id,status",
                          (data.slot, user["phone"])).fetchone()


BOOKING_LIST = """select b.id,b.customer,b.status,s.starts_at,l.details->>'title' as title,
                    proposal.starts_at as proposed_at
                    from bookings b join slots s on b.slot=s.id join listings l on l.id=s.listing
                    left join slots proposal on proposal.id=b.proposed_slot"""


@router.get("/bookings")
def customer_bookings(user=Depends(customer)):
    return query(BOOKING_LIST + " where b.customer=%s order by s.starts_at", (user["phone"],))


@router.get("/owner/bookings")
def owner_bookings(user=Depends(owner)):
    return query(BOOKING_LIST + " where l.owner=%s order by s.starts_at", (user["phone"],))


class Decision(BaseModel):
    status: str = Field(pattern="^(confirmed|declined|cancelled)$")


@router.post("/owner/bookings/{booking}")
def decide(booking: int, data: Decision, user=Depends(owner)):
    with database_connection() as db:
        row = found(db.execute("""select b.slot,s.starts_at > now() as future from bookings b join slots s on
                                  b.slot=s.id join listings l on l.id=s.listing where b.id=%s and l.owner=%s
                                  for update of s""", (booking, user["phone"])).fetchone())
        if data.status == "confirmed" and not row["future"]:
            raise HTTPException(409, "This time has already passed.")
        result = db.execute("""update bookings set status=%s where id=%s and
                               (status='pending' or (status='confirmed' and %s='cancelled') or status=%s)
                               returning id,status""",
                            (data.status, booking, data.status, data.status)).fetchone()
        if not result:
            raise HTTPException(409, "This request has already been decided.")
        if data.status == "confirmed":
            db.execute("update bookings set status='declined' where slot=%s and id<>%s and status='pending'",
                       (row["slot"], booking))
        return result


class Proposal(BaseModel):
    starts_at: datetime


@router.post("/owner/bookings/{booking}/proposal")
def propose(booking: int, data: Proposal, user=Depends(owner)):
    if data.starts_at.tzinfo is None:
        raise HTTPException(422, "A time zone is required.")
    with database_connection() as db:
        row = found(db.execute(
            """select b.slot,s.listing from bookings b join slots s on s.id=b.slot join listings l on l.id=s.listing
               where b.id=%s and l.owner=%s and b.status='pending' and %s>now() and s.starts_at<>%s
               for update of b""",
            (booking, user["phone"], data.starts_at, data.starts_at),
        ).fetchone())
        slot = db.execute(
            """insert into slots(listing,starts_at) values(%s,%s)
               on conflict(listing,starts_at) do update set starts_at=excluded.starts_at returning id""",
            (row["listing"], data.starts_at),
        ).fetchone()
        occupied = db.execute(
            "select id from bookings where slot=%s and status='confirmed'", (slot["id"],)
        ).fetchone()
        if occupied:
            raise HTTPException(409, "The proposed time is already booked.")
        return db.execute(
            "update bookings set proposed_slot=%s where id=%s returning id,status",
            (slot["id"], booking),
        ).fetchone()


@router.post("/bookings/{booking}/accept-proposal")
def accept_proposal(booking: int, user=Depends(customer)):
    with database_connection() as db:
        row = found(db.execute(
            """select b.proposed_slot from bookings b join slots s on s.id=b.proposed_slot
               where b.id=%s and b.customer=%s and b.status='pending' and s.starts_at>now()
               for update of b,s""",
            (booking, user["phone"]),
        ).fetchone())
        slot = row["proposed_slot"]
        occupied = db.execute(
            "select id from bookings where slot=%s and (status='confirmed' or customer=%s)",
            (slot, user["phone"]),
        ).fetchone()
        if occupied:
            raise HTTPException(409, "The proposed time is no longer available.")
        db.execute("update bookings set status='declined' where slot=%s and status='pending'", (slot,))
        return db.execute(
            """update bookings set slot=%s,proposed_slot=null,status='confirmed'
               where id=%s returning id,status""",
            (slot, booking),
        ).fetchone()
