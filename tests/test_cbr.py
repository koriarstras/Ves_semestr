"""Четыре ситуации сбоя ЦБ на тестовой базе: 503 с повторами, добор дня, ноль запросов, 403."""
from __future__ import annotations

from prime import cbr
from prime.fxstore import FxDb
from prime.report import build_report
from prime.week import week_for_variant

DAY = "01.06.2025"          # воскресенье твоей недели, оно же про субботний курс


def xml(day: str, rate: str = "12,3456", nominal: int = 1) -> str:
    """Мини-копия ответа ЦБ: Value и VunitRate согласованы с Nominal, дробная часть через запятую."""
    value = f"{float(rate.replace(',', '.')) * nominal:.4f}".replace(".", ",")
    return f"""<Valutes Date="{day}" AggregateLevel="1" Expected="1">
<Valute><CharCode>CNY</CharCode><Nominal>{nominal}</Nominal><Value>{value}</Value>
<VunitRate>{rate}</VunitRate></Valute></Valutes>"""


def run(week, db, api, matcher_qs=None):
    return cbr.ensure_rates(db, week.days(), week.currency, sleep=lambda s: None)


def test_start_empty_and_503_leaves_one_gap(requests_mock, tmp_path):
    """Пустая база + 503: повторов три, пропусков семь, рублёвая выручка на семи днях на месте."""
    week = week_for_variant(53)
    db = FxDb(tmp_path / "fx.db")
    m = requests_mock.get(cbr.CBR_URL, status_code=503)

    saved, failed, asked = run(week, db, m)

    assert asked == 7 and saved == 0 and failed == 7
    assert m.call_count == 7 * cbr.MAX_ATTEMPTS       # 21 = 7 дней по 3 попытки
    assert db.count_rates() == 0
    rows = build_report(week, [(d, 10, 8, 12345600) for d in week.days()], {},
                        db.last_failures(week.currency))
    assert len(rows) == 7 and all(r["revenue_rub"] == 123456.00 for r in rows)
    assert all(r["revenue_currency"] is None for r in rows)
    assert "503" in rows[-1]["note"]


def test_next_run_asks_only_missing_day(requests_mock, tmp_path):
    """Ответ ЦБ вернулся на той же базе: запрошен только недостающий день, валюта появилась."""
    week = week_for_variant(53)
    db = FxDb(tmp_path / "fx.db")
    m503 = requests_mock.get(cbr.CBR_URL, status_code=503)
    cbr.ensure_rates(db, week.days()[:1], week.currency, sleep=lambda s: None)
    assert m503.call_count == cbr.MAX_ATTEMPTS and db.count_rates() == 0

    requests_mock.get(cbr.CBR_URL, text=xml(DAY))
    saved, failed, asked = run(week, db, requests_mock)

    rates = db.rates(week.currency)
    assert asked == 7 and saved == len(rates) == 7
    row = build_report(week, [(d, 10, 8, 10000) for d in week.days()], rates, {})[0]
    assert row["revenue_currency"] == round(100.0 / 12.3456, 2)
    assert row["rate_date"] == "2025-06-01"


def test_full_rerun_makes_no_requests(requests_mock, tmp_path):
    """Ещё раз: запросов к ЦБ ноль, записей столько же, отчёт не изменился."""
    week = week_for_variant(53)
    db = FxDb(tmp_path / "fx.db")
    requests_mock.get(cbr.CBR_URL, text=xml(DAY))
    cbr.ensure_rates(db, week.days(), week.currency, sleep=lambda s: None)
    requests_mock.reset()
    boom = requests_mock.get(cbr.CBR_URL, status_code=599)   # любой запрос к ЦБ был бы ошибкой
    stats = [(d, 10, 8, 12345600) for d in week.days()]
    first = build_report(week, stats, db.rates(week.currency), {})
    before = db.count_rates()

    saved, failed, asked = run(week, db, boom)

    assert asked == 0 and saved == 0 and failed == 0 and boom.call_count == 0
    assert db.count_rates() == before == 7
    assert build_report(week, stats, db.rates(week.currency), {}) == first


def test_403_is_single_request_and_ruble_report_survives(requests_mock, tmp_path):
    """403: на день один запрос, рублёвые строки отчёта на месте."""
    week = week_for_variant(53)
    db = FxDb(tmp_path / "fx.db")
    m = requests_mock.get(cbr.CBR_URL, status_code=403)

    saved, failed, asked = run(week, db, m)

    assert m.call_count == 7                          # ровно по одному запросу на день
    assert saved == 0 and failed == 7
    rows = build_report(week, [(d, 10, 8, 12345600) for d in week.days()], {},
                        db.last_failures(week.currency))
    assert len(rows) == 7 and all("403" in r["note"] for r in rows)
    assert all(r["revenue_rub"] == 123456.00 for r in rows)