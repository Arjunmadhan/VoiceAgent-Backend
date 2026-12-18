from hmac import compare_digest

import httpx
from fastapi import HTTPException

from doorline.config import AuthSettings
from doorline.database import query


def check_attempt_limit(phone, action, ceiling):
    result = query(
        '''insert into otp_throttles(phone,action,window_started_at,attempts) values(%s,%s,now(),1)
           on conflict(phone,action) do update set
             attempts=case when otp_throttles.window_started_at <= now()-interval '10 minutes'
                           then 1 else otp_throttles.attempts+1 end,
             window_started_at=case when otp_throttles.window_started_at <= now()-interval '10 minutes'
                                   then now() else otp_throttles.window_started_at end
           returning attempts''',
        (phone, action),
        one=True,
    )
    if result["attempts"] > ceiling:
        raise HTTPException(429, "Too many attempts. Try again in 10 minutes.")


def twilio_request(settings, path, fields):
    try:
        response = httpx.post(
            f"https://verify.twilio.com/v2/Services/{settings.service_sid}/{path}",
            data=fields,
            auth=(settings.account_sid, settings.auth_token),
            timeout=10,
        )
        if response.status_code in {400, 404} and path == "VerificationCheck":
            return {"status": "rejected"}
        if response.status_code == 429:
            raise HTTPException(429, "Too many verification attempts. Try again later.")
        response.raise_for_status()
        return response.json()
    except httpx.HTTPError:
        raise HTTPException(502, "SMS verification is temporarily unavailable.")


def send_code(phone):
    settings = AuthSettings.from_environment()
    if settings.development_code is not None:
        return
    check_attempt_limit(phone, "send", 3)
    twilio_request(settings, "Verifications", {"To": phone, "Channel": "sms"})


def verify_code(phone, code):
    settings = AuthSettings.from_environment()
    if settings.development_code is not None:
        return compare_digest(settings.development_code, code)
    check_attempt_limit(phone, "verify", 5)
    answer = twilio_request(settings, "VerificationCheck", {"To": phone, "Code": code})
    if answer.get("status") == "approved":
        query("delete from otp_throttles where phone=%s and action='verify'", (phone,))
        return True
    return False
