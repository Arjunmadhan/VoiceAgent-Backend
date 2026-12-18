import os
import re
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class AuthSettings:
    environment: str
    demo_otp: str
    account_sid: str
    auth_token: str
    service_sid: str

    @classmethod
    def from_environment(cls):
        return cls(
            environment=os.getenv("APP_ENV", "production").strip().lower(),
            demo_otp=os.getenv("DEMO_OTP", "").strip(),
            account_sid=os.getenv("TWILIO_ACCOUNT_SID", "").strip(),
            auth_token=os.getenv("TWILIO_AUTH_TOKEN", "").strip(),
            service_sid=os.getenv("TWILIO_VERIFY_SERVICE", "").strip(),
        )

    def validate(self):
        if self.environment not in {"development", "production"}:
            raise RuntimeError("APP_ENV must be development or production.")
        if self.environment == "development":
            if not re.fullmatch(r"[0-9]{5,8}", self.demo_otp or "000000"):
                raise RuntimeError("DEMO_OTP must contain 5 to 8 digits.")
            return
        if self.demo_otp:
            raise RuntimeError("Clear DEMO_OTP before starting in production.")
        if not all((self.account_sid, self.auth_token, self.service_sid)):
            raise RuntimeError("Set the Twilio Verify credentials before starting in production.")

    @property
    def development_code(self):
        if self.environment == "development":
            return self.demo_otp or "000000"
        return None
