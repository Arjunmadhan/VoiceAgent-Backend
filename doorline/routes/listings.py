from datetime import date, datetime, time, timedelta, timezone
from typing import Annotated, Literal
from uuid import UUID

from psycopg.types.json import Jsonb

from doorline.database import database_connection, found, query
from doorline.routes.auth import customer, owner
from doorline.services.listing_search import index_listing
from doorline.services.property_media import byte_range, parse_listing_request, update_listing_media
from doorline.services.viewing_schedule import INDIA_TIME, viewing_times

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, model_validator
from starlette.concurrency import run_in_threadpool

router = APIRouter()


class Listing(BaseModel):
    title: str = Field(min_length=3, max_length=120)
    city: str = Field(min_length=2, max_length=80)
    locality: str = Field(min_length=2, max_length=80)
    address: str = Field(min_length=3, max_length=1000)
    market: str = Field(pattern="^(rent|sale)$")
    property_type: Literal["home", "land"] | None = None
    price: int = Field(gt=0)
    price_negotiable: bool | None = None
    home_style: Literal["apartment", "independent_house", "villa", "duplex"] | None = None
    furnishing: Literal["unfurnished", "semi_furnished", "fully_furnished"] | None = None
    parking: Literal["none", "two_wheeler", "car", "both"] | None = None
    apartment_name: str | None = Field(None, max_length=120)
    floors: list[Annotated[int, Field(ge=0, le=999)]] = Field(default_factory=list, max_length=30)
    lift_available: bool | None = None
    available_from: date | None = None
    monthly_maintenance: int | None = Field(None, ge=0)
    minimum_lease_months: int | None = Field(None, ge=1, le=120)
    pets_allowed: bool | None = None
    plot_use: Literal["residential", "commercial", "agricultural", "other"] | None = None
    plot_dimensions: str = Field("", max_length=120)
    road_width_ft: int | None = Field(None, gt=0, le=500)
    approval_details: str = Field("", max_length=250)
    bhk: int = Field(ge=0, le=30)
    deposit: int | None = Field(None, ge=0)
    area: int | None = Field(None, gt=0)
    facing: str = ""
    amenities: str = ""
    description: str = Field(default="", max_length=1500)
    aliases: str = ""
    photo: str = Field("", pattern=r"^(https://.*)?$")
    published: bool = True


    @model_validator(mode="after")
    def check_property_type(self):
        if self.property_type == "land" and (self.market != "sale" or self.bhk != 0):
            raise ValueError("Land listings must be for sale and have no bedrooms.")
        if self.property_type != "land" and self.home_style == "apartment":
            if not self.apartment_name or not self.apartment_name.strip():
                raise ValueError("Enter the apartment name.")
        return self

    def listing_details(self):
        details = self.model_dump(mode="json", exclude={"published"})
        if self.property_type == "land":
            for field in ("home_style", "furnishing", "parking", "apartment_name", "floors", "lift_available"):
                details.pop(field)
        else:
            details["floors"] = sorted(set(self.floors))
            details["apartment_name"] = self.apartment_name.strip() if self.home_style == "apartment" and self.apartment_name else None
            for field in ("plot_use", "plot_dimensions", "road_width_ft", "approval_details"):
                details.pop(field)
        if self.market != "rent":
            for field in ("deposit", "monthly_maintenance", "minimum_lease_months", "pets_allowed"):
                details.pop(field)
        if self.property_type == "land":
            details.pop("available_from")
        return details


@router.get("/owner/listings")
def listings(user=Depends(owner)):
    return query("""select l.id,l.details,l.published,
                    (select count(*) from views v where v.listing=l.id) as viewers,
                    coalesce((select jsonb_agg(jsonb_build_object('id',s.id,'starts_at',s.starts_at) order by s.starts_at)
                    from slots s where s.listing=l.id and s.starts_at>now()), '[]'::jsonb) as slots
                    from listings l where l.owner=%s order by l.id desc""",
                 (user["phone"],))


def save_listing(phone, data, retained, uploads, listing_id=None):
    details = data.listing_details()
    with database_connection() as db:
        if listing_id is None:
            row = db.execute("insert into listings(owner,details,published) values(%s,%s,%s) returning id",
                             (phone, Jsonb(details), data.published)).fetchone()
            listing_id, previous = row["id"], {}
        else:
            previous = found(db.execute("select details from listings where id=%s and owner=%s for update",
                                        (listing_id, phone)).fetchone())["details"]
        payload = update_listing_media(db, listing_id, details, previous, retained, uploads)
        db.execute("update listings set details=%s,published=%s where id=%s", (payload, data.published, listing_id))
    return {"id": listing_id}


@router.post("/owner/listings")
async def create(request: Request, background: BackgroundTasks, user=Depends(owner)):
    data, retained, uploads = await parse_listing_request(request, Listing)
    row = await run_in_threadpool(save_listing, user["phone"], data, retained, uploads)
    if data.published:
        background.add_task(index_listing, row["id"])
    return row


@router.put("/owner/listings/{listing}")
async def edit(listing: int, request: Request, background: BackgroundTasks, user=Depends(owner)):
    data, retained, uploads = await parse_listing_request(request, Listing)
    row = await run_in_threadpool(save_listing, user["phone"], data, retained, uploads, listing)
    if data.published:
        background.add_task(index_listing, listing)
    return row


def serve_listing_media(media_id: UUID, request: Request, owner_phone=None):
    with database_connection() as db:
        row = found(db.execute("""select m.content_type, octet_length(m.content) as size
                                  from property_media m join listings l on l.id=m.listing_id
                                  where m.id=%s and case when %s::text is null then l.published else l.owner=%s end
                                  for share of m,l""", (media_id, owner_phone, owner_phone)).fetchone())
        headers = {"Accept-Ranges": "bytes", "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"}
        size = row["size"]
        range_header = request.headers.get("range")
        status_code = 200
        start, end = 0, size - 1
        if range_header:
            bounds = byte_range(range_header, size)
            if bounds is None:
                return Response(status_code=416, headers={**headers, "Content-Range": f"bytes */{size}"})
            start, end = bounds
            status_code = 206
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        length = end - start + 1
        headers["Content-Length"] = str(length)
        content = b""
        if request.method == "GET":
            content = db.execute("select substring(content from %s for %s) as content from property_media where id=%s",
                                 (start + 1, length, media_id)).fetchone()["content"]
        return Response(content, status_code=status_code, headers=headers, media_type=row["content_type"])


@router.api_route("/listing-media/{media_id}", methods=["GET", "HEAD"])
def listing_media(media_id: UUID, request: Request):
    return serve_listing_media(media_id, request)


@router.get("/owner/listing-media/{media_id}")
def owner_listing_media(media_id: UUID, request: Request, user=Depends(owner)):
    return serve_listing_media(media_id, request, user["phone"])


@router.get("/listings/{listing}")
def view(listing: int, user=Depends(customer)):
    with database_connection() as db:
        row = found(db.execute("select id,details from listings where published and id=%s", (listing,)).fetchone())
        db.execute("insert into views values(%s,%s) on conflict do nothing", (listing, user["phone"]))
        return row


class Slot(BaseModel):
    starts_at: datetime


@router.post("/owner/listings/{listing}/slots")
def add_slot(listing: int, data: Slot, user=Depends(owner)):
    if data.starts_at.tzinfo is None:
        raise HTTPException(422, "A time zone is required.")
    if data.starts_at <= datetime.now(timezone.utc):
        raise HTTPException(422, "Choose a future viewing time.")
    with database_connection() as db:
        found(db.execute("select id from listings where id=%s and owner=%s", (listing, user["phone"])).fetchone())
        row = db.execute("""insert into slots(listing,starts_at) select %s,%s
                            where %s > clock_timestamp() on conflict do nothing returning id""",
                         (listing, data.starts_at, data.starts_at)).fetchone()
        if row is None:
            raise HTTPException(409, "This viewing time already exists or has passed.")
        return row


class ViewingSchedule(BaseModel):
    first_date: date
    last_date: date
    opens_at: time
    closes_at: time
    interval_minutes: Literal[15, 30, 60] = 30
    weekdays: set[Literal[0, 1, 2, 3, 4, 5, 6]] = Field(min_length=1)


@router.post("/owner/listings/{listing}/viewing-schedule")
def add_schedule(listing: int, data: ViewingSchedule, user=Depends(owner)):
    try:
        starts = viewing_times(data.first_date, data.last_date, data.opens_at, data.closes_at,
                               data.interval_minutes, data.weekdays, datetime.now(timezone.utc))
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    with database_connection() as db:
        found(db.execute("select id from listings where id=%s and owner=%s", (listing, user["phone"])).fetchone())
        rows = db.execute("""insert into slots(listing,starts_at)
                             select %s, starts_at from unnest(%s::timestamptz[]) as times(starts_at)
                             where starts_at > clock_timestamp()
                             on conflict do nothing returning id""", (listing, starts)).fetchall()
    return {"created": len(rows), "skipped": len(starts) - len(rows)}


def available_slots(listing, day=None):
    day_start = datetime.combine(day, time.min, INDIA_TIME) if day else None
    day_end = day_start + timedelta(days=1) if day_start else None
    return query("""select s.id,s.starts_at from slots s join listings l on l.id=s.listing where
                    l.published and l.id=%s and s.starts_at>now()
                    and (%s::timestamptz is null or s.starts_at >= %s)
                    and (%s::timestamptz is null or s.starts_at < %s)
                    and not exists (select 1 from bookings b where b.slot=s.id and b.status='confirmed')
                    order by s.starts_at limit %s""",
                 (listing, day_start, day_start, day_end, day_end, 96 if day else 20))


@router.get("/listings/{listing}/slots")
def slots(listing: int, day: date | None = None, user=Depends(customer)):
    return available_slots(listing, day)


@router.delete("/owner/slots/{slot}")
def remove_slot(slot: int, user=Depends(owner)):
    with database_connection() as db:
        found(db.execute(
            """select s.id from slots s join listings l on l.id=s.listing
               where s.id=%s and l.owner=%s for update of s""",
            (slot, user["phone"]),
        ).fetchone())
        existing = db.execute("select id from bookings where slot=%s or proposed_slot=%s limit 1", (slot, slot)).fetchone()
        if existing:
            raise HTTPException(409, "This time is attached to a viewing request.")
        return db.execute("delete from slots where id=%s returning id", (slot,)).fetchone()
