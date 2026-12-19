import os
import re
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPBearer
from pydantic import AliasChoices, BaseModel, Field, field_validator

from doorline.config import AuthSettings
from doorline.database import database_connection, query
from doorline.services.otp import check_attempt_limit, send_code, verify_code
from doorline.services.passwords import hash_password, verify_password
from doorline.services.sessions import issue_session, revoke_session, session_account

router = APIRouter()
bearer = HTTPBearer()


def account(credentials=Depends(bearer)):
    user = session_account(credentials.credentials)
    if user is None:
        raise HTTPException(401, "Sign in again.")
    return user


def role(name):
    def authorize(user=Depends(account)):
        if user["role"] != name or (name == "admin" and user["phone"] != os.getenv("ADMIN_PHONE")):
            raise HTTPException(403, "Access denied.")
        return user
    return authorize


owner, customer, admin = (role(name) for name in ("owner", "customer", "admin"))


class PhoneRequest(BaseModel):
    phone: str = Field(pattern=r"^\+[1-9]\d{7,14}$")


class Login(BaseModel):
    identifier: str = Field(min_length=1, max_length=254, validation_alias=AliasChoices("identifier", "phone"))

    @field_validator("identifier")
    @classmethod
    def normalize_identifier(cls, value):
        value = value.strip()
        if re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value):
            return value.lower()
        if re.fullmatch(r"[0-9]{10}", value):
            return "+91" + value
        if re.fullmatch(r"\+[1-9]\d{7,14}", value):
            return value
        raise ValueError("Enter a valid email address or mobile number.")

    password: str = Field(min_length=1, max_length=128)


class VerifiedPassword(PhoneRequest):
    code: str = Field(pattern=r"^[0-9]{4,10}$")
    password: str = Field(min_length=8, max_length=128)


class Registration(VerifiedPassword):
    account_type: Literal["buyer", "seller"]
    full_name: str = Field(min_length=1, max_length=100)
    email: str = Field(max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")

    @field_validator("full_name", "email", mode="before")
    @classmethod
    def trim_profile_field(cls, value):
        return value.strip() if isinstance(value, str) else value


def require_verified_phone(phone, code):
    if verify_code(phone, code):
        return
    development_code = AuthSettings.from_environment().development_code
    if development_code and len(code) != len(development_code):
        raise HTTPException(401, f"Enter the {len(development_code)}-digit development code.")
    raise HTTPException(401, "Invalid verification code.")


@router.post("/auth/send")
def send(data: PhoneRequest):
    send_code(data.phone)
    development_code = AuthSettings.from_environment().development_code
    if development_code is None:
        return {"sent": True, "development_code_length": None}
    return {
        "sent": True,
        "development_code_length": len(development_code),
        "development_code_is_zero": all(digit == "0" for digit in development_code),
    }


@router.post("/auth/register")
def register(data: Registration):
    require_verified_phone(data.phone, data.code)
    if data.phone == os.getenv("ADMIN_PHONE"):
        raise HTTPException(409, "This number is for the administrator. Use Set or reset password to set up access.")
    chosen_role = "owner" if data.account_type == "seller" else "customer"
    password_hash = hash_password(data.password)
    user = query(
        """insert into accounts(phone,role,full_name,email,password_hash) values(%s,%s,%s,%s,%s)
           on conflict(phone) do nothing returning phone,role,full_name,email""",
        (data.phone, chosen_role, data.full_name, data.email, password_hash),
        one=True,
    )
    if user is None:
        raise HTTPException(409, "An account already exists for this mobile number. Sign in instead.")
    return {**user, "token": issue_session(data.phone, password_hash)}


@router.post("/auth/login")
def login(data: Login):
    production = AuthSettings.from_environment().environment == "production"
    identifier = data.identifier
    if "@" in identifier:
        matches = query("""select phone,role,full_name,email,password_hash from accounts
                           where lower(email)=%s limit 2""", (identifier,))
        if len(matches) > 1:
            raise HTTPException(400, "This email is shared by multiple accounts. Sign in with your mobile number.")
        user = matches[0] if matches else None
    else:
        user = query("select phone,role,full_name,email,password_hash from accounts where phone=%s",
                     (identifier,), one=True)
    phone = user["phone"] if user else identifier
    if production:
        check_attempt_limit(phone, "password_login", 8)
    admin_phone = os.getenv("ADMIN_PHONE")
    if user is None:
        if phone == admin_phone:
            raise HTTPException(409, "Set a password to activate your administrator account.")
        raise HTTPException(404, "Account not found. Create an account first.")
    if user["role"] == "admin" and phone != admin_phone:
        raise HTTPException(403, "This number is no longer configured as an administrator.")
    stored_password = user.pop("password_hash")
    if not stored_password or (phone == admin_phone and user["role"] != "admin"):
        raise HTTPException(409, "Set a password to finish signing in to this account.")
    if not verify_password(data.password, stored_password):
        raise HTTPException(401, "Incorrect email, mobile number, or password.")
    if production:
        query("delete from otp_throttles where phone=%s and action='password_login'", (phone,))
    return {**user, "token": issue_session(phone, stored_password)}


@router.post("/auth/password")
def set_password(data: VerifiedPassword):
    require_verified_phone(data.phone, data.code)
    admin_phone = os.getenv("ADMIN_PHONE")
    password_hash = hash_password(data.password)
    with database_connection() as connection:
        if data.phone == admin_phone:
            user = connection.execute(
                """insert into accounts(phone,role,password_hash) values(%s,'admin',%s)
                   on conflict(phone) do update set role='admin',password_hash=excluded.password_hash
                   returning phone,role,full_name,email""",
                (data.phone, password_hash),
            ).fetchone()
        else:
            user = connection.execute(
                """update accounts set password_hash=%s where phone=%s and role<>'admin'
                   returning phone,role,full_name,email""",
                (password_hash, data.phone),
            ).fetchone()
        if user is None:
            raise HTTPException(404, "Account not found. Create an account with this mobile number first.")
        connection.execute("delete from auth_sessions where phone=%s", (data.phone,))
        connection.execute("delete from otp_throttles where phone=%s and action='password_login'", (data.phone,))
    return {**user, "token": issue_session(data.phone, password_hash)}


@router.post("/auth/logout")
def logout(credentials=Depends(bearer)):
    revoke_session(credentials.credentials)
    return {"signed_out": True}


@router.get("/me")
def me(user=Depends(account)):
    return user
