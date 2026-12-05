"""python -m prime.report --variant 53: недельный отчёт по PostgreSQL и ClickHouse с курсами ЦБ."""
from __future__ import annotations

import argparse
import logging
from datetime import date
from pathlib import Path

from .cbr import ensure_rates
from .fxstore import FxDb
from .sources import (get_ch_client, get_pg_engine, verify_same_week,
                      week_day_stats_ch, week_day_stats_pg)
from .week import variant_from_db, week_for_variant

log = logging.getLogger("prime.report")
COLUMNS = ["day", "attempts", "successful", "revenue_kopecks", "revenue_rub", "currency",
           "rate_date", "rate_per_unit", "revenue_currency", "note"]


def build_report(week, stats, rates, failures) -> list[dict]:
    """Чистая функция: семь строк по порядку, нули за день без платежей, пустая валютная сумма
    с причиной, если курса нет. Рублёвые показатели есть всегда."""
    by_day = {row[0]: row[1:] for row in stats}
    rows = []
    for day in week.days():
        attempts, successful, kopecks = by_day.get(day, (0, 0, 0))
        rate = rates.get(day)
        vunit = float(rate["vunit_rate"]) if rate is not None else None
        rows.append({
            "day": day,
            "attempts": attempts,
            "successful": successful,
            "revenue_kopecks": kopecks,
            "revenue_rub": round(kopecks / 100, 2),
            "currency": week.currency,
            "rate_date": rate["rate_date"] if rate is not None else None,
            "rate_per_unit": vunit,
            "revenue_currency": round(kopecks / 100 / vunit, 2) if vunit else None,
            "note": "" if rate is not None else f"курса нет: {failures.get(day, 'ЦБ не ответил')}",
        })
    return rows


def render(rows) -> str:
    head = ("| день | попытки | успешные | выручка, коп | выручка, ₽ | валюта | дата курса "
            "| ₽ за единицу | выручка в валюте | примечание |")
    lines = [head, "|" + "---|" * 10]
    for r in rows:
        lines.append("| {day} | {attempts} | {successful} | {revenue_kopecks} | {revenue_rub} "
                     "| {currency} | {rate_date} | {rate_per_unit} | {revenue_currency} | {note} |".format(
                         day=r["day"], attempts=r["attempts"], successful=r["successful"],
                         revenue_kopecks=r["revenue_kopecks"], revenue_rub=f"{r['revenue_rub']:.2f}",
                         currency=r["currency"], rate_date=r["rate_date"] or "—",
                         rate_per_unit=f"{r['rate_per_unit']:.6f}" if r["rate_per_unit"] else "—",
                         revenue_currency=f"{r['revenue_currency']:.2f}" if r["revenue_currency"] is not None else "—",
                         note=r["note"] or ""))
    return "\n".join(lines)


def setup_logging(log_dir: str = "logs") -> None:
    Path(log_dir).mkdir(parents=True, exist_ok=True)
    handlers = [logging.StreamHandler(),
                logging.FileHandler(Path(log_dir) / "hw4_report.log", encoding="utf-8")]
    logging.basicConfig(level=logging.INFO, handlers=handlers, force=True,
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Недельный отчёт ПРАЙМ: рубли и валюта")
    ap.add_argument("--variant", type=int, default=None,
                    help="номер варианта; по умолчанию берётся из prime.hw3_variants под твоим логином")
    ap.add_argument("--engine", choices=["both", "pg", "ch"], default="both",
                    help="both - посчитать на двух базах и сверить каждую дату")
    ap.add_argument("--fx-db", default="data/fx.db", help="локальная база курсов ЦБ (SQLite)")
    ap.add_argument("--out", default=None, help="куда положить markdown отчёта, например reports/hw4_week.md")
    args = ap.parse_args(argv)

    setup_logging()
    engine = get_pg_engine()
    variant = args.variant if args.variant is not None else variant_from_db(engine)
    week = week_for_variant(variant)
    print(f"вариант {week.variant}: {week.first_day} .. {week.last_day} (UTC), валюта {week.currency}")

    stats, source = None, None
    pg = week_day_stats_pg(engine, week) if args.engine in ("both", "pg") else None
    if args.engine in ("both", "ch"):
        try:
            ch = week_day_stats_ch(get_ch_client(), week)
        except Exception as exc:
            log.warning("ClickHouse недоступен: %s: %s - отчёт только по PostgreSQL",
                        type(exc).__name__, str(exc)[:200])
            ch = None
        if ch is not None and pg is not None:
            verify_same_week(pg, ch, week)
            stats, source = ch, "PostgreSQL и ClickHouse сошлись"
        elif ch is not None:
            stats, source = ch, "ClickHouse"
        else:
            stats, source = pg, "PostgreSQL (ClickHouse недоступен)"
    else:
        stats, source = pg, "PostgreSQL"

    db = FxDb(args.fx_db)
    saved, failed, asked = ensure_rates(db, week.days(), week.currency)
    rows = build_report(week, stats, db.rates(week.currency), db.last_failures(week.currency))

    print(f"показателя посчитаны на сервере: {source}")
    engine.dispose()
    print(render(rows))
    print(f"\nк ЦБ: запросов {asked}, сохранено {saved}, пропущено {failed}; "
          f"всего курсов в базе {db.count_rates()}")
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(f"# Недельный отчёт: вариант {week.variant}, "
                       f"{week.first_day} .. {week.last_day}, {week.currency}\n\n{render(rows)}\n",
                       encoding="utf-8")
        print(f"отчёт записан в {out}")


if __name__ == "__main__":
    main()