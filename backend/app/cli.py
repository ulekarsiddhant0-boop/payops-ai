import argparse
import json

from .auth import MERCHANTS
from .config import Settings
from .db import Database
from .finance import Finance
from .ledger import LedgerClient, OfflineLedger


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Migrate or seed the synthetic PayOps database.")
    parser.add_argument("command", choices=("migrate", "seed"))
    parser.add_argument("--merchant", choices=MERCHANTS, default="meridian")
    parser.add_argument("--count", type=int, default=320)
    parser.add_argument("--seed", type=int, default=42)
    options = parser.parse_args()
    conf = Settings.from_environment()
    db = Database(conf.database_url)
    try:
        db.initialize()
        if options.command == "seed":
            ledger = (LedgerClient(conf.ledger_url, conf.ledger_token, conf.ledger_admin_token)
                      if conf.ledger_url else OfflineLedger())
            print(json.dumps(Finance(db, ledger).seed(options.merchant, count=options.count, seed=options.seed)))
    finally:
        db.close()
