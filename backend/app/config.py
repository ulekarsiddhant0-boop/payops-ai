import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parents[2]


def enabled(name: str, default: bool = False) -> bool:
    return os.environ.get(name, "true" if default else "false").lower() in {"1", "true"}


@dataclass(frozen=True)
class Settings:
    database_url: str = str(ROOT / ".data" / "payops.sqlite3")
    frontend_dist: Path = ROOT / "frontend" / "dist"
    evaluation_dir: Path = ROOT / "evaluations"
    session_key: str = ""
    secure_cookie: bool = False
    demo_login: bool = True
    auto_seed: bool = True
    seed_count: int = 320
    ledger_url: str = ""
    ledger_token: str = ""
    ledger_admin_token: str = ""
    public_origin: str = ""
    access_mode: str = "local"
    hosted_requests_per_minute: int = 120
    investigations_per_minute: int = 15

    def __post_init__(self):
        if self.access_mode not in {"local", "hosted_readonly", "hosted_interactive"}:
            raise ValueError("PAYOPS_ACCESS_MODE must be local, hosted_readonly or hosted_interactive.")
        if not 1 <= self.hosted_requests_per_minute <= 600 or not 1 <= self.investigations_per_minute <= 60:
            raise ValueError("Request rates must be inside the configured bounds.")
        if self.hosted:
            origin = urlsplit(self.public_origin)
            if (
                not self.secure_cookie or len(self.session_key.encode()) < 32 or origin.scheme != "https"
                or not origin.hostname or origin.username or origin.password or origin.path
                or origin.query or origin.fragment
            ):
                raise ValueError("Hosted modes require an HTTPS origin, secure cookies and a session key.")
        if self.hosted_interactive and (
            self.database_url.startswith(("postgresql:", "postgres:")) or self.ledger_url
            or not 2 <= self.seed_count <= 320
        ):
            raise ValueError("Hosted interactive mode requires SQLite, fixture ledger evidence and 2–320 synthetic payments.")

    @property
    def hosted(self) -> bool:
        return self.hosted_read_only or self.hosted_interactive

    @property
    def hosted_read_only(self) -> bool:
        return self.access_mode == "hosted_readonly"

    @property
    def hosted_interactive(self) -> bool:
        return self.access_mode == "hosted_interactive"

    @classmethod
    def from_environment(cls) -> "Settings":
        return cls(
            database_url=os.environ.get("PAYOPS_DATABASE_URL", cls.database_url),
            frontend_dist=Path(os.environ.get("PAYOPS_FRONTEND_DIST", cls.frontend_dist)),
            evaluation_dir=Path(os.environ.get("PAYOPS_EVALUATION_DIR", cls.evaluation_dir)),
            session_key=os.environ.get("PAYOPS_SESSION_KEY", ""),
            secure_cookie=enabled("PAYOPS_SECURE_COOKIE"),
            demo_login=enabled("PAYOPS_DEMO_LOGIN", True),
            auto_seed=enabled("PAYOPS_AUTO_SEED", True),
            seed_count=int(os.environ.get("PAYOPS_SEED_COUNT", "320")),
            ledger_url=os.environ.get("LEDGER_URL", ""),
            ledger_token=os.environ.get("LEDGER_CLIENT_TOKEN", ""),
            ledger_admin_token=os.environ.get("LEDGER_PROVISION_TOKEN", ""),
            public_origin=os.environ.get("PAYOPS_PUBLIC_ORIGIN", "").rstrip("/"),
            access_mode=os.environ.get("PAYOPS_ACCESS_MODE", "local"),
            hosted_requests_per_minute=int(os.environ.get("PAYOPS_HOSTED_REQUESTS_PER_MINUTE", "120")),
            investigations_per_minute=int(os.environ.get("PAYOPS_INVESTIGATIONS_PER_MINUTE", "15")),
        )
