def public_cards(query, listing_ids):
    ids = list(dict.fromkeys(listing_ids))
    if not ids:
        return []
    return query("""select id, details from listings where published and id=any(%s::bigint[])
                    order by array_position(%s::bigint[], id)""", (ids, ids))


def property_context(query, phone, selected, recent_listings, conversation_id=None):
    context = query("""with last_search as (
                        select id, listing_results from messages
                        where customer=%s and conversation_id is not distinct from %s::bigint and role='assistant' and listing_results is not null
                        order by id desc limit 1
                      )
                      select (select listing_results from last_search) as listing_results,
                             (select listing from messages where customer=%s and conversation_id is not distinct from %s::bigint and role='assistant'
                              and listing is not null and id>=coalesce((select id from last_search), 0)
                              order by id desc limit 1) as focused""", (phone, conversation_id, phone, conversation_id), True) or {}

    ids = context.get("listing_results")
    if ids is None:
        ids = recent_listings or []
    remembered = context.get("focused")
    rows = public_cards(query, [*ids, *[value for value in (selected, remembered) if value is not None]])
    by_id = {row["id"]: row for row in rows}
    cards = [by_id[listing_id] for listing_id in ids if listing_id in by_id]
    if selected in by_id:
        active = selected
    elif remembered in by_id:
        active = remembered
    elif len(cards) == 1:
        active = cards[0]["id"]
    else:
        active = None
    return active, cards


def card_references(cards):
    return [{"position": index, "id": row["id"], "title": row["details"]["title"],
             "locality": row["details"]["locality"], "city": row["details"]["city"]}
            for index, row in enumerate(cards, start=1)]


def history_with_cards(query, history):
    ids = [listing_id for message in history for listing_id in (message.get("listing_results") or [])]
    by_id = {row["id"]: row for row in public_cards(query, ids)}
    return [
        {"id": message["id"], "role": message["role"], "body": message["body"],
         "cards": [by_id[listing_id] for listing_id in (message.get("listing_results") or []) if listing_id in by_id]}
        for message in history
    ]
