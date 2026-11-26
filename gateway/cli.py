"""Bootstrap without an HTTP admin key:
python -m gateway.cli init      tenant `platform` and one admin key (printed once)
python -m gateway.cli demo      tenant, app, budget, prices for every configured model, one key"""

import json
import sys
import time

from gateway.auth import KeyStore
from gateway.db import Database
from gateway.ledger import Ledger
from gateway.pricing import PriceBook
from gateway.server.build import Settings


def main(argv: list[str]) -> None:
    s = Settings.from_env()
    s.db.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    db = Database(str(s.db))
    ks = KeyStore(db)
    if argv == ["init"]:
        ks.add_tenant("platform")
        ks.add_app("platform-admin", "platform")
        print(ks.issue("platform-admin", "admin")[1])
    elif argv == ["demo"]:
        ks.add_tenant("demo")
        cfg = json.loads(s.config.read_text())
        names = [m["name"] for m in cfg["models"]]
        ks.add_app("demo-app", "demo", models=names, cache=True)
        Ledger(str(s.db), db).fund("demo", "demo", 100_000_000)
        book = PriceBook(db)
        for m in cfg["models"]:
            p = m["demo_price"]  # invented numbers so local models have a cost to account for
            book.add(m["name"], p[0], p[1], p[2], time.time(), "demo")
        print(ks.issue("demo-app", "developer")[1])
    else:
        raise SystemExit(__doc__)
    db.close()


if __name__ == "__main__":
    main(sys.argv[1:])
