from datetime import date, datetime, time, timedelta, timezone

INDIA_TIME = timezone(timedelta(hours=5, minutes=30))


def viewing_times(first_date, last_date, opens_at, closes_at, interval_minutes, weekdays, now):
    if first_date < now.astimezone(INDIA_TIME).date() or not 0 <= (last_date - first_date).days < 31:
        raise ValueError("Choose an upcoming date range of up to 31 days.")
    if opens_at.tzinfo or closes_at.tzinfo or closes_at <= opens_at:
        raise ValueError("Choose a closing time after the opening time, in IST.")
    interval = timedelta(minutes=interval_minutes)
    if interval <= timedelta(0) or datetime.combine(date.min, closes_at) - datetime.combine(date.min, opens_at) < interval:
        raise ValueError("The window must fit at least one viewing slot.")

    starts = []
    for offset in range((last_date - first_date).days + 1):
        day = first_date + timedelta(days=offset)
        if day.weekday() not in weekdays:
            continue
        slot = datetime.combine(day, opens_at, INDIA_TIME)
        close = datetime.combine(day, closes_at, INDIA_TIME)
        while slot + interval <= close:
            if slot > now:
                starts.append(slot)
            slot += interval
    if not starts:
        raise ValueError("No future viewing times fit the selected dates and hours.")
    return starts
