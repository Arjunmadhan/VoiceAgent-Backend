import argparse
import os
from collections import Counter
from datetime import datetime, time, timedelta
from getpass import getpass
from pathlib import Path

from psycopg.types.json import Jsonb

from doorline.database import database_connection, database_pool
from doorline.routes.listings import Listing
from doorline.services.listing_search import index_listing
from doorline.services.passwords import hash_password
from doorline.services.property_media import MediaUpload, update_listing_media
from doorline.services.viewing_schedule import INDIA_TIME, viewing_times

OWNER_PHONE = "+919523625678"
OWNER_NAME = "Kavin"
LOCATIONS = (
    ("Madurai", ("KK Nagar", "Anna Nagar", "Tallakulam", "SS Colony", "K Pudur", "Othakadai"), "மதுரை"),
    ("Coimbatore", ("Saibaba Colony", "Peelamedu", "Saravanampatti", "Vadavalli", "Thudiyalur", "Kalapatti"), "Kovai, கோயம்புத்தூர்"),
    ("Chennai", ("Velachery", "Porur", "Medavakkam", "Tambaram", "Pallikaranai", "Guduvanchery"), "சென்னை"),
    ("Tiruchirappalli", ("Thillai Nagar", "Srirangam", "Woraiyur", "KK Nagar", "Cantonment", "Panjappur"), "Trichy, திருச்சி"),
    ("Salem", ("Fairlands", "Alagapuram", "Hasthampatti", "Suramangalam", "Ammapet", "Kannankurichi"), "சேலம்"),
)
HOME_DETAILS = (
    ("apartment", [3], True),
    ("independent_house", [2, 3], False),
    ("duplex", [0, 1], False),
    ("independent_house", [0, 1], False),
    ("villa", [0, 1], False),
)

PROPERTY_TYPES = (
    ("rent", "1 BHK apartment", 1, 8500, 650, "Lift, two-wheeler parking"),
    ("rent", "2 BHK independent house", 2, 12000, 950, "Covered parking, balcony"),
    ("rent", "3 BHK duplex house", 3, 21000, 1550, "Car parking, terrace"),
    ("sale", "2 BHK independent house", 2, 5200000, 1100, "Car parking, utility area"),
    ("sale", "3 BHK villa", 3, 7800000, 1750, "Garden, covered parking"),
    ("sale", "Residential land plot", 0, 2750000, 1800, "Road access"),
)


def sample_properties():
    for city_index, (city, localities, aliases) in enumerate(LOCATIONS):
        for property_index, (market, label, bhk, base_price, area, amenities) in enumerate(PROPERTY_TYPES):
            locality = localities[property_index]
            price = base_price + city_index * (1400 if market == "rent" else 350000)
            home_style, floors, lift = HOME_DETAILS[property_index] if bhk else (None, [], None)
            legacy_title = f"{label} in {locality}"
            demo_address = f"Demo Site {property_index + 1}, {locality}, {city}"
            if city == "Madurai" and home_style == "villa":
                label, home_style, floors, lift = "3 BHK apartment", "apartment", [3], True
                amenities = "Lift, covered parking"
            apartment_name = f"{locality} Heights" if home_style == "apartment" else None
            address = f"Demo Flat 3A, {apartment_name}, {locality}, {city}" if apartment_name else demo_address
            listing = Listing(
                title=f"{label} in {locality}",
                city=city,
                locality=locality,
                address=address,
                property_type="home" if bhk else "land",
                home_style=home_style,
                apartment_name=apartment_name,
                floors=floors,
                lift_available=lift,
                market=market,
                price=price,
                bhk=bhk,
                deposit=price * 3 if market == "rent" else None,
                area=area + city_index * 50,
                facing=("East", "North", "West", "South")[property_index % 4],
                amenities=amenities,
                description=f"Sample listing. {label} {'for rent' if market == 'rent' else 'for sale'} in {locality}, {city}.",
                aliases=aliases,
            )
            yield f"kavin-demo-{city_index + 1}-{property_index + 1}", listing.listing_details(), legacy_title, demo_address


def demo_media():
    directory = Path(__file__).with_name("seed_media")
    return {
        category: [
            MediaUpload(f"demo-{category}.webp", "image/webp", (directory / f"{category}.webp").read_bytes()),
            MediaUpload(f"demo-{category}-preview.mp4", "video/mp4", (directory / f"{category}.mp4").read_bytes()),
        ]
        for category in ("rent", "sale", "land")
    }


def seed_properties():
    media_by_category = demo_media()
    with database_connection() as db:
        db.execute("select pg_advisory_xact_lock(hashtext(%s)::bigint)", (OWNER_PHONE,))
        account = db.execute("select role from accounts where phone=%s", (OWNER_PHONE,)).fetchone()
        if account is None:
            password = getpass("Choose a password for Kavin (8–128 characters): ")
            if not 8 <= len(password) <= 128:
                raise SystemExit("Use a password between 8 and 128 characters.")
            db.execute(
                "insert into accounts(phone,role,full_name,email,password_hash) values(%s,'owner',%s,%s,%s)",
                (OWNER_PHONE, OWNER_NAME, "kavin@example.test", hash_password(password)),
            )
        elif account["role"] != "owner":
            raise SystemExit("This number belongs to a different account role. Use a seller account for this seed.")

        created = 0
        updated = 0
        slots_created = 0
        media_created = 0
        now = datetime.now(INDIA_TIME)
        tomorrow = now.date() + timedelta(days=1)
        listing_ids = []
        for seed_key, details, legacy_title, legacy_address in sample_properties():
            listing = db.execute(
                """select id,details from listings where owner=%s and
                   (details->>'seed_key'=%s or (details->>'title'=%s and details->>'address'=%s))
                   order by id limit 1 for update""",
                (OWNER_PHONE, seed_key, legacy_title, legacy_address),
            ).fetchone()
            if listing is None:
                listing = db.execute(
                    "insert into listings(owner,details,published) values(%s,%s,true) returning id,details",
                    (OWNER_PHONE, Jsonb({**details, "seed_key": seed_key})),
                ).fetchone()
                created += 1
            listing_ids.append(listing["id"])
            saved_details = listing["details"]
            refreshed = {**saved_details, "seed_key": seed_key}
            if refreshed.get("property_type") is None:
                refreshed["property_type"] = details["property_type"]
            if refreshed["property_type"] == details["property_type"] == "home":
                if refreshed.get("home_style") is None:
                    refreshed["home_style"] = details["home_style"]
                if refreshed["home_style"] == details["home_style"]:
                    for field in ("apartment_name", "floors", "lift_available"):
                        if refreshed.get(field) in (None, "", []):
                            refreshed[field] = details[field]
                    if refreshed.get("address") == legacy_address:
                        refreshed["address"] = details["address"]
                    if legacy_title != details["title"] and refreshed.get("title") == legacy_title:
                        refreshed["title"] = details["title"]
                        if refreshed.get("amenities") == "Garden, covered parking":
                            refreshed["amenities"] = details["amenities"]
                        old_description = f"Sample listing. 3 BHK villa for sale in {details['locality']}, {details['city']}."
                        if refreshed.get("description") == old_description:
                            refreshed["description"] = details["description"]
            if refreshed != saved_details:
                db.execute("update listings set details=%s where id=%s", (Jsonb(refreshed), listing["id"]))
                updated += 1
            saved_details = refreshed
            if not saved_details.get("media") and not saved_details.get("photo"):
                category = "land" if saved_details["bhk"] == 0 else saved_details["market"]
                uploads = media_by_category[category]
                updated_details = update_listing_media(db, listing["id"], saved_details.copy(), saved_details, set(), uploads)
                db.execute("update listings set details=%s where id=%s", (updated_details, listing["id"]))
                media_created += len(uploads)
            scenario = int(seed_key.rsplit("-", 1)[-1]) % 3
            if scenario == 0:
                starts = [datetime.combine(tomorrow + timedelta(days=2), time(15, 30), INDIA_TIME)]
            else:
                weekdays = set(range(7)) if scenario == 1 else {5, 6}
                starts = viewing_times(tomorrow, tomorrow + timedelta(days=6), time(11), time(17), 30, weekdays, now)
            rows = db.execute("""insert into slots(listing,starts_at)
                                 select %s, unnest(%s::timestamptz[])
                                 on conflict do nothing returning id""", (listing["id"], starts)).fetchall()
            slots_created += len(rows)
    return created, updated, listing_ids, slots_created, media_created


def main():
    parser = argparse.ArgumentParser(description="Seed 30 sample listings for Kavin in development.")
    parser.add_argument("--index", action="store_true", help="Generate pgvector embeddings using the configured Gemini key.")
    args = parser.parse_args()
    if os.getenv("APP_ENV", "").strip().lower() != "development":
        raise SystemExit("Set APP_ENV=development before running this seed.")
    with database_pool():
        created, updated, listing_ids, slots_created, media_created = seed_properties()
        print(f"Created {created} listings and updated {updated} existing listings for Kavin.")
        print(f"Added {slots_created} upcoming viewing times.")
        print(f"Added {media_created} demo media files.")
        if args.index:
            results = Counter(index_listing(listing_id) for listing_id in listing_ids)
            print(f"Indexed: {results['indexed']}. Already current: {results['unchanged']}. Unavailable: {results['unavailable']}.")


if __name__ == "__main__":
    main()
