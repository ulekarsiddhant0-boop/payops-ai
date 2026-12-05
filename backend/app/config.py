import os
from dataclasses import dataclass
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def enabled(name: str, default: bool = False) -> bool:
    return os.environ.get(name, "true" if default else "false").lower() in {"1", "true"}


@dataclass(frozen=True)
class Settings:
    database_url: str = str(ROOT / ".data" / "payops.sqlite3")
    frontend_dist: Path = ROOT / "frontend" / "dist"
    session_key: str = ""
    secure_cookie: bool = False
    demo_login: bool = True
    auto_seed: bool = True
    seed_count: int = 320
    ledger_url: str = ""
    ledger_token: str = ""
    ledger_admin_token: str = ""
    public_origin: str = ""

    @classmethod
    def from_environment(cls) -> "Settings":
        return cls(
            database_url=os.environ.get("PAYOPS_DATABASE_URL", cls.database_url),
            frontend_dist=Path(os.environ.get("PAYOPS_FRONTEND_DIST", cls.frontend_dist)),
            session_key=os.environ.get("PAYOPS_SESSION_KEY", ""),
            secure_cookie=enabled("PAYOPS_SECURE_COOKIE"),
            demo_login=enabled("PAYOPS_DEMO_LOGIN", True),
            auto_seed=enabled("PAYOPS_AUTO_SEED", True),
            seed_count=int(os.environ.get("PAYOPS_SEED_COUNT", "320")),
            ledger_url=os.environ.get("LEDGER_URL", ""),
            ledger_token=os.environ.get("LEDGER_CLIENT_TOKEN", ""),
            ledger_admin_token=os.environ.get("LEDGER_PROVISION_TOKEN", ""),
            public_origin=os.environ.get("PAYOPS_PUBLIC_ORIGIN", "").rstrip("/"),
        )
