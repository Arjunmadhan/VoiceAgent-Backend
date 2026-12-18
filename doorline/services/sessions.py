from hashlib import sha256
from secrets import token_urlsafe

from fastapi import HTTPException

from doorline.database import database_connection, query


def digest(token):
    return sha256(token.encode()).hexdigest()


def issue_session(phone, expected_password_hash=None):
    token = token_urlsafe(48)
    with database_connection() as connection:
        if expected_password_hash is not None:
            account = connection.execute(
                "select phone from accounts where phone=%s and password_hash=%s for share",
                (phone, expected_password_hash),
            ).fetchone()
            if account is None:
                raise HTTPException(401, "Your password changed. Sign in again.")
        connection.execute(
            "insert into auth_sessions(token_digest,phone,expires_at) values(%s,%s,now() + interval '24 hours')",
            (digest(token), phone),
        )
    return token


def session_account(token):
    return query(
        '''select a.phone,a.role,a.full_name,a.email from auth_sessions s join accounts a on a.phone=s.phone
           where s.token_digest=%s and s.expires_at > now()''',
        (digest(token),),
        one=True,
    )


def revoke_session(token):
    query("delete from auth_sessions where token_digest=%s", (digest(token),))
