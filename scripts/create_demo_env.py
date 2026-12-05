"""Create disposable, synthetic Compose secrets without printing them."""

from pathlib import Path
from secrets import token_hex


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    template = root.joinpath(".env.example").read_text(encoding="utf-8")
    keys = {
        "POSTGRES_PASSWORD", "PAYOPS_DB_PASSWORD", "LEDGER_DB_PASSWORD",
        "LEDGER_CLIENT_TOKEN", "LEDGER_PROVISION_TOKEN", "PAYOPS_SESSION_KEY",
    }
    lines = [
        line + token_hex(24) if line.rstrip("=").strip() in keys and line.endswith("=") else line
        for line in template.splitlines()
    ]
    try:
        with root.joinpath(".env").open("x", encoding="utf-8") as env:
            env.write("\n".join(lines) + "\n")
    except FileExistsError:
        print("Using the existing .env.")
    else:
        print("Created local .env for Docker Compose.")
