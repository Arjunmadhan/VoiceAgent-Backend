import json
import logging
import math
import os
import re
from uuid import uuid4

import httpx

from doorline.database import query
from doorline.services.usage import cost, usage

logger = logging.getLogger(__name__)

EMBEDDING_MODEL = "gemini-embedding-2"
EMBEDDING_DIMENSIONS = 768
CANDIDATE_LIMIT = 20
RESULT_LIMIT = 8
FUSION_CONSTANT = 60

FILTERS = """published
    and (%(city)s = '' or lower(details->>'city') = lower(%(city)s)
         or (not %(strict_city)s and (details->>'city' ilike %(city_match)s
             or coalesce(details->>'aliases','') ilike %(city_match)s)))
    and (%(locality)s = '' or lower(details->>'locality') = lower(%(locality)s)
         or (not %(strict_city)s and (details->>'locality' ilike %(locality_match)s
             or coalesce(details->>'aliases','') ilike %(locality_match)s)))
    and (%(market)s = '' or details->>'market' = %(market)s)
    and (%(max_price)s::bigint is null or (details->>'price')::bigint <= %(max_price)s)
    and (%(property_type)s = 'any' or %(property_type)s =
         coalesce(details->>'property_type',
                  case when (details->>'bhk')::integer = 0 then 'land' else 'home' end))
    and (%(negotiable_only)s is false or details->>'price_negotiable' = 'true')
    and (%(floor)s::integer is null or details->'floors' @> jsonb_build_array(%(floor)s::integer))
    and (%(lift_required)s is false or details->>'lift_available' = 'true')
    and (%(bhk)s::integer is null or (details->>'bhk')::integer = %(bhk)s)"""

KEYWORD_RANK = """to_tsvector('simple', search_text) @@ websearch_to_tsquery('simple', %(keywords)s)"""
KEYWORD_SCORE = """ts_rank_cd(to_tsvector('simple', search_text), websearch_to_tsquery('simple', %(keywords)s))"""

HYBRID_SEARCH = f"""
    with eligible as (
        select id, details, search_text from listings where {FILTERS}
    ), keyword_candidates as (
        select id, {KEYWORD_SCORE} as score
        from eligible where {KEYWORD_RANK}
        order by score desc, id desc limit %(candidates)s
    ), semantic_candidates as (
        select e.id, v.embedding <=> %(embedding)s::vector as distance
        from eligible e join listing_embeddings v on v.listing_id = e.id
        where v.model = %(embedding_model)s and v.source_text = e.search_text
        order by distance, e.id desc limit %(candidates)s
    ), ranked as (
        select id, 1.0 / (%(fusion_constant)s + rank() over (order by score desc)) as rank_score
        from keyword_candidates
        union all
        select id, 1.0 / (%(fusion_constant)s + rank() over (order by distance)) as rank_score
        from semantic_candidates
    ), fused as (
        select id, sum(rank_score) as score from ranked group by id
    )
    select e.id, e.details from eligible e left join fused f on f.id = e.id
    left join semantic_candidates s on s.id = e.id
    order by f.score desc nulls last, s.distance asc nulls last, e.id desc limit %(result_limit)s
"""


def keyword_query(keywords, preferences):
    phrases = keywords or re.findall(r"[^\W_]+", preferences)
    terms = []
    for phrase in phrases[:10]:
        term = " ".join(re.findall(r"[^\W_]+", phrase[:100]))
        if term and term.casefold() not in {"or", "a", "an", "the", "and", "for", "with", "in", "of", "to", "is", "on"}:
            terms.append('"' + term + '"')
    return " OR ".join(terms)


def pattern(value):
    return "%" + value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def embedding_for(text, turn):
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        return None
    try:
        response = httpx.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{EMBEDDING_MODEL}:embedContent",
            headers={"x-goog-api-key": key},
            json={"content": {"parts": [{"text": text}]}, "outputDimensionality": EMBEDDING_DIMENSIONS},
            timeout=8,
        )
        response.raise_for_status()
        data = response.json()
        values = data["embedding"]["values"]
        if len(values) != EMBEDDING_DIMENSIONS or not all(math.isfinite(value) for value in values) or not any(values):
            raise ValueError("Invalid embedding.")
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
        status = error.response.status_code if isinstance(error, httpx.HTTPStatusError) else None
        logger.warning("Gemini listing embedding failed (%s, status=%s)", type(error).__name__, status)
        usage(query, turn, "Embedding", EMBEDDING_MODEL, provider="gemini")
        return None
    input_tokens = (data.get("usageMetadata") or {}).get("promptTokenCount")
    usage(query, turn, "Embedding", EMBEDDING_MODEL, response.headers.get("x-request-id"), input_tokens=input_tokens,
          estimate=cost((input_tokens, "GEMINI_EMBEDDING_INR_PER_MILLION", 1000000)), provider="gemini")
    return json.dumps(values, separators=(",", ":"), allow_nan=False)


def index_listing(listing_id):
    row = query("""select l.search_text,l.details->>'title' as title from listings l
                   left join listing_embeddings v on v.listing_id=l.id and v.source_text=l.search_text and v.model=%s
                   where l.id=%s and l.published and v.listing_id is null""",
                (EMBEDDING_MODEL, listing_id), one=True)
    if not row:
        return "unchanged"
    vector = embedding_for(f"title: {row['title']} | text: {row['search_text']}", uuid4())
    if vector is None:
        return "unavailable"
    updated = query("""insert into listing_embeddings(listing_id,model,source_text,embedding)
                       select id,%s,search_text,%s::vector from listings
                       where id=%s and published and search_text=%s for share
                       on conflict(listing_id) do update set model=excluded.model,
                           source_text=excluded.source_text, embedding=excluded.embedding
                       returning listing_id""", (EMBEDDING_MODEL, vector, listing_id, row["search_text"]), one=True)
    return "indexed" if updated else "unchanged"


def resolve_listing_city(query_db, city):
    rows = query_db("""select distinct lower(details->>'city') as city_key,
                              min(details->>'city') over (partition by lower(details->>'city')) as city,
                              lower(details->>'city') = lower(%s) as exact
                       from listings
                       where published and coalesce(details->>'city', '') <> ''
                         and (lower(details->>'city') = lower(%s) or exists (
                             select 1 from unnest(string_to_array(coalesce(details->>'aliases',''), ',')) as alias(name)
                             where lower(btrim(alias.name)) = lower(%s)
                         ))
                       order by exact desc, city limit 8""", (city, city, city))
    return [rows[0]["city"]] if rows and rows[0]["exact"] else [row["city"] for row in rows]


def listing_filter_params(city, locality, market, max_price, bhk, property_type, negotiable_only, floor=None, lift_required=False, strict_city=False):
    city, locality, market = city.strip(), locality.strip(), market.strip().lower()
    return {
        "city": city,
        "strict_city": strict_city,
        "city_match": pattern(city),
        "locality": locality,
        "locality_match": pattern(locality),
        "market": market,
        "max_price": max_price,
        "bhk": bhk,
        "floor": floor,
        "lift_required": lift_required,
        "property_type": property_type,
        "negotiable_only": negotiable_only,
        "result_limit": RESULT_LIMIT,
    }


def listings_by_lowest_price(city="", locality="", market="", bhk=None, max_price=None, property_type="any", negotiable_only=False,
                            floor=None, lift_required=False, strict_city=False):
    params = listing_filter_params(city, locality, market, max_price, bhk, property_type, negotiable_only,
                                   floor, lift_required, strict_city)
    return query(f"""select id, details from listings where {FILTERS}
                     order by (details->>'price')::bigint asc, id desc limit %(result_limit)s""", params)


def search_listings(turn, city="", locality="", market="", max_price=None, bhk=None, preferences="", keywords=None,
                    allow_embedding=True, property_type="any", negotiable_only=False,
                            floor=None, lift_required=False, strict_city=False):
    preferences = preferences.strip()
    params = listing_filter_params(city, locality, market, max_price, bhk, property_type, negotiable_only,
                                   floor, lift_required, strict_city)
    if not preferences and not keywords:
        rows = query(f"select id,details from listings where {FILTERS} order by id desc limit %(result_limit)s", params)
        return "filters", rows
    params["keywords"] = keyword_query(keywords, preferences)
    vector = None
    if preferences and allow_embedding:
        eligible_vector = query(f"""select 1 from listings join listing_embeddings v on v.listing_id=listings.id
                                    where {FILTERS} and v.source_text=listings.search_text
                                    and v.model=%(embedding_model)s limit 1""",
                                {**params, "embedding_model": EMBEDDING_MODEL}, one=True)
        if eligible_vector:
            vector = embedding_for("task: search result | query: " + preferences, turn)
    if vector is None:
        rows = query(f"""select id,details from listings where {FILTERS}
                         order by {KEYWORD_SCORE} desc, id desc limit %(result_limit)s""", params)
        return "keywords", rows
    params.update(embedding=vector, embedding_model=EMBEDDING_MODEL,
                  candidates=CANDIDATE_LIMIT, fusion_constant=FUSION_CONSTANT)
    return "hybrid", query(HYBRID_SEARCH, params)
