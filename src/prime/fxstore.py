"""Своя база курсов ЦБ (SQLite). Ключ записи - день запроса + валюта, храним обе даты курса."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import date, datetime, timezone
from pathlib import Path

DDL = """
create table if not exists cbr_rates (
    request_day text    not null,
    currency    text    not null,
    rate_date   text    not null,
    vunit_rate  real    not null,
    value       real    not null,
    nominal     integer not null,
    fetched_at  text    not null,
    primary key (request_day, currency)
);
create table if not exists cbr_attempts (
    request_day text    not null,
    currency    text    not null,
    outcome     text    not null,
    reason      text,
    at          text    not null
);
"""


def _iso(value: date | str) -> str:
    if isinstance(value, str):
        d, m, y = value.strip().split(".")
        return f"{y}-{m}-{d}"
    return value.isoformat()


class FxDb:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._conn()) as conn, conn:
            conn.executescript(DDL)

    def _conn(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def known_days(self, currency: str) -> set[date]:
        """Какие дни уже есть в базе, чтобы просить только недостающие."""
        with closing(self._conn()) as conn:
            rows = conn.execute(
                "select request_day from cbr_rates where currency = ?", (currency,)
            ).fetchall()
        return {date.fromisoformat(r["request_day"]) for r in rows}

    def save_rate(self, rec: dict) -> None:
        """Upsert: повторный запуск не должен добавлять вторую запись за тот же день."""
        with closing(self._conn()) as conn, conn:
            conn.execute(
                """
                insert into cbr_rates (request_day, currency, rate_date, vunit_rate,
                                       value, nominal, fetched_at)
                values (:request_day, :currency, :rate_date, :vunit_rate,
                        :value, :nominal, :fetched_at)
                on conflict (request_day, currency) do update
                   set rate_date  = excluded.rate_date,
                       vunit_rate = excluded.vunit_rate,
                       value      = excluded.value,
                       nominal    = excluded.nominal,
                       fetched_at = excluded.fetched_at
                """,
                rec,
            )

    def log_attempt(self, day: date, currency: str, outcome: str, reason: str = "") -> None:
        """Журнал: дата, валюта, исход, причина без пароля. Нужен и для пометки о пропуске."""
        with closing(self._conn()) as conn, conn:
            conn.execute(
                "insert into cbr_attempts values (?, ?, ?, ?, ?)",
                (_iso(day), currency, outcome, reason,
                 datetime.now(timezone.utc).isoformat(timespec="seconds")),
            )

    def rates(self, currency: str) -> dict[date, sqlite3.Row]:
        with closing(self._conn()) as conn:
            rows = conn.execute(
                "select * from cbr_rates where currency = ?", (currency,)
            ).fetchall()
        return {date.fromisoformat(r["request_day"]): r for r in rows}

    def last_failures(self, currency: str) -> dict[date, str]:
        with closing(self._conn()) as conn:
            rows = conn.execute(
                """select request_day, reason, max(at) as at from cbr_attempts
                    where currency = ? and outcome = 'failed' group by request_day, reason""",
                (currency,),
            ).fetchall()
        return {date.fromisoformat(r["request_day"]): r["reason"] or "ЦБ не ответил" for r in rows}

    def count_rates(self) -> int:
        with closing(self._conn()) as conn:
            return int(conn.execute("select count(*) from cbr_rates").fetchone()[0])