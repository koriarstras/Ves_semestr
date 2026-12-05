"""Неделя варианта: тот же номер, что в ДЗ-3, сдвиг на день за каждый номер, валюты по кругу."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

BASE = date(2025, 4, 7)          # вариант 1 начинается 7 апреля 2025
CURRENCIES = ("USD", "CNY", "JPY")
DAYS = 7

VARIANT_SQL = """
select variant,
       DATE '2025-04-07' + (variant::int - 1) as first_day,
       DATE '2025-04-07' + (variant::int + 5) as last_day,
       (array['USD','CNY','JPY'])[(variant::int - 1) % 3 + 1] as currency
  from prime.hw3_variants
 where login = current_user
"""


@dataclass(frozen=True)
class Week:
    variant: int
    first_day: date
    last_day: date
    currency: str

    def days(self) -> list[date]:
        """Ровно семь дней отчёта по порядку."""
        return [self.first_day + timedelta(days=i) for i in range(DAYS)]

    @property
    def utc_start(self) -> str:
        return f"{self.first_day.isoformat()} 00:00:00"

    @property
    def utc_after_end(self) -> str:
        return f"{(self.last_day + timedelta(days=1)).isoformat()} 00:00:00"


def week_for_variant(variant: int | str) -> Week:
    v = int(variant)
    if v < 1:
        raise ValueError(f"номер варианта должен быть 1 или больше, а пришло {v}")
    return Week(
        variant=v,
        first_day=BASE + timedelta(days=v - 1),
        last_day=BASE + timedelta(days=v + 5),
        currency=CURRENCIES[(v - 1) % len(CURRENCIES)],
    )


def variant_from_db(engine) -> int:
    """Свой номер варианта из базы под твоим логином: --variant не передали - берём отсюда."""
    from sqlalchemy import text

    with engine.connect() as conn:
        return int(conn.execute(text(VARIANT_SQL)).fetchone()[0])