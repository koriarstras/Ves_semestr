"""python -m prime.probe --engine both: проверка подключения и схема prime.payments."""
from __future__ import annotations

import argparse

from .sources import get_ch_client, get_pg_engine, probe_one


def main() -> None:
    ap = argparse.ArgumentParser(description="Проверить доступ к payments и посмотреть её схему")
    ap.add_argument("--engine", choices=["pg", "ch", "both"], default="both")
    args = ap.parse_args()
    if args.engine in ("pg", "both"):
        probe_one("PostgreSQL", get_pg_engine(), kind="pg")
    if args.engine in ("ch", "both"):
        probe_one("ClickHouse", get_ch_client(), kind="ch")


if __name__ == "__main__":
    main()