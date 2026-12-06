"""Signed, merchant-scoped sessions for the synthetic reviewer environment."""

import base64
import hashlib
import hmac
import json
import secrets
import time
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict


Role = Literal["analyst", "approver", "admin"]
Merchant = Literal["meridian", "northstar"]
MERCHANTS = {"meridian": "Meridian Commerce", "northstar": "Northstar Retail"}
COOKIE = "payops_session"
SESSION_SECONDS = 8 * 60 * 60


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: Role = "analyst"
    merchant: Merchant = "meridian"


@dataclass(frozen=True)
class Session:
    role: Role
    merchant: Merchant
    actor: str

    def public(self) -> dict[str, str]:
        return {
            "role": self.role,
            "merchant": self.merchant,
            "merchant_name": MERCHANTS[self.merchant],
            "actor": self.actor,
        }


class Sessions:
    def __init__(self, key: str = ""):
        if key and len(key.encode()) < 32:
            raise ValueError("PAYOPS_SESSION_KEY requires at least 32 bytes.")
        self.key = key.encode() if key else secrets.token_bytes(32)

    def issue(self, login: Login, *, viewer: bool = False) -> tuple[Session, str]:
        actor_prefix = "viewer" if viewer else f"demo-{login.role}"
        actor = f"{actor_prefix}-{secrets.token_hex(4)}"
        data = [login.role, login.merchant, actor, int(time.time()) + SESSION_SECONDS]
        payload = base64.urlsafe_b64encode(json.dumps(data, separators=(",", ":")).encode())
        signature = hmac.digest(self.key, payload, hashlib.sha256).hex()
        return Session(login.role, login.merchant, actor), f"{payload.decode()}.{signature}"

    def verify(self, token: str) -> Session | None:
        if len(token) > 512:
            return None
        try:
            payload, signature = token.split(".", 1)
            expected = hmac.digest(self.key, payload.encode("ascii"), hashlib.sha256).hex()
            if not hmac.compare_digest(signature, expected):
                return None
            role, merchant, actor, deadline = json.loads(base64.urlsafe_b64decode(payload))
            if deadline <= time.time() or not isinstance(actor, str):
                return None
            identity = Login(role=role, merchant=merchant)
            return Session(identity.role, identity.merchant, actor)
        except (ValueError, TypeError, AttributeError):
            return None
