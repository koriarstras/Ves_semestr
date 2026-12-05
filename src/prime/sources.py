"""Две базы в одном модуле: PostgreSQL через готовый get_engine, ClickHouse через драйвер."""
from __future__ import annotations

import os
from datetime import date, datetime

from dotenv import find_dotenv, load_dotenv
from .week import Week

def need(name: str) -> str:
    """Значение из .env так же, как его поднимает prime.config: не ждём, пока позовут get_engine."""
    load_dotenv(find_dotenv(usecwd=True))
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(
            f"Не найдена переменная {name}: возьми её из команды /db у бота курса и положи "
            f"в .env в корне проекта; имена перечислены в .env.example"
        )
    return value

# paid_at - timestamp with time zone, сессия в UTC: "at time zone 'UTC'" даёт дату именно по UTC.
# Если probe покажет timestamp WITHOUT time zone или String, выражение дня меняется, см. README к шагу 2.
PG_SQL = """
select (paid_at at time zone 'UTC')::date                          as day,
       count(*)                                                    as attempts,
       count(*) filter (where status = 'success')                  as successful,
       round(coalesce(sum(amount) filter (where status = 'success'), 0) * 100)::bigint
                                                                   as revenue_kopecks
  from prime.payments
 where paid_at >= :start and paid_at < :end
 group by 1
 order by 1
"""

CH_SQL = """
select toDate(paid_at, 'UTC')                                       as day,
       count(*)                                                      as attempts,
       countIf(status = 'success')                                   as successful,
       toInt64(round(coalesce(sumIf(toFloat64(amount), status = 'success'), 0) * 100))
                                                                     as revenue_kopecks
  from prime.payments
  where paid_at >= parseDateTime64BestEffort({start:String}, 9, 'UTC')
   and paid_at <  parseDateTime64BestEffort({end:String}, 9, 'UTC')
 group by day
 order by day
"""

SCHEMA_PG = """
select column_name, data_type
  from information_schema.columns
 where table_schema = 'prime' and table_name = 'payments'
 order by ordinal_position
"""

SCHEMA_CH = """
select name, type
  from system.columns
 where database = currentDatabase() and table = 'payments'
 order by position
"""

SAMPLE = "select paid_at, status, amount from prime.payments limit 1"


def _flag(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def get_pg_engine():
    from prime.config import get_engine       # подключение из ДЗ-1, оно уже работает

    return get_engine()


def get_ch_client():
    import clickhouse_connect

    return clickhouse_connect.get_client(
        host=need("CH_HOST"),
        port=int(need("CH_PORT")),            # порт числом и TLS включаем, как требует задание
        username=need("CH_USER"),
        password=os.environ.get("CH_PASSWORD", ""),
        secure=_flag("CH_SECURE", True),
        database=os.environ.get("CH_DATABASE") or None,
        connect_timeout=10,
        send_receive_timeout=600,
    )


def to_date(value) -> date:
    """ClickHouse отдаёт Date по-разному в версиях: сводим к datetime.date."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()


def week_day_stats_pg(engine, week: Week) -> list[tuple[date, int, int, int]]:
    """Дни недели по UTC: попытки, успешные, копейки. Границы - параметрами SQL."""
    from sqlalchemy import text

    with engine.connect() as conn:
        conn.execute(text("set time zone 'UTC'"))
        rows = conn.execute(
            text(PG_SQL), {"start": week.utc_start, "end": week.utc_after_end}
        ).fetchall()
    return [(to_date(r.day), int(r.attempts), int(r.successful), int(r.revenue_kopecks)) for r in rows]


def week_day_stats_ch(client, week: Week) -> list[tuple[date, int, int, int]]:
    res = client.query(CH_SQL, parameters={"start": week.utc_start, "end": week.utc_after_end})
    return [(to_date(r[0]), int(r[1]), int(r[2]), int(r[3])) for r in res.result_rows]


def run_week_query(engine_or_client, week: Week, kind: str) -> int:
    """Один запрос за неделю. Возвращает число полученных в Python строк: для прогрева и замеров."""
    if kind == "pg":
        from sqlalchemy import text

        with engine_or_client.connect() as conn:
            conn.execute(text("set time zone 'UTC'"))
            return len(conn.execute(
                text(PG_SQL), {"start": week.utc_start, "end": week.utc_after_end}
            ).fetchall())
    res = engine_or_client.query(CH_SQL, parameters={"start": week.utc_start, "end": week.utc_after_end})
    return len(res.result_rows)


def verify_same_week(pg, ch, week: Week) -> None:
    """Сверка трёх показателей по каждой дате. Расхождение: показать дату и остановить сравнение."""
    left = {d: (a, s, r) for d, a, s, r in pg}
    right = {d: (a, s, r) for d, a, s, r in ch}
    for day in week.days():
        a, b = left.get(day, (0, 0, 0)), right.get(day, (0, 0, 0))
        if a != b:
            raise SystemExit(
                f"сверка не прошла: {day} PostgreSQL {a} != ClickHouse {b} "
                f"(попытки, успешные, копейки)"
            )
    print(f"сверка PostgreSQL ↔ ClickHouse: {len(week.days())} дат × 3 показателя, расхождений нет")


def probe_one(title: str, conn, kind: str) -> None:
    """Схема таблицы, ровно тот же запрос, что в задании, и число строк за твою неделю."""
    from .week import week_for_variant

    print(f"\n=== {title} ===")
    if kind == "pg":
        from sqlalchemy import text

        with conn.connect() as c:
            cols = c.execute(text(SCHEMA_PG)).fetchall()
            sample = c.execute(text(SAMPLE)).fetchall()
        print("ошибок подключения нет; колонки prime.payments:")
    else:
        cols = conn.query(SCHEMA_CH).result_rows
        sample = conn.query(SAMPLE).result_rows
        print("ошибок подключения нет; колонки prime.payments:")
    for name, sql_type in cols:
        print(f"  {name:16} {sql_type}")
    print("  контрольный запрос из задания:", sample[:1])
    week = week_for_variant(variant_from_db(get_pg_engine()) if kind == "pg" else 53)
    print(f"  строк за твою неделю {week.first_day}..{week.last_day} (UTC): {run_week_query(conn, week, kind)}")