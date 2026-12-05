"""Курс ЦБ: XML_daily.asp, тайм-аут, до трёх попыток на 503/429/обрыв и одна попытка на 403."""
from __future__ import annotations

import logging
import time
import xml.etree.ElementTree as ET
from datetime import date

import requests

CBR_URL = "https://www.cbr.ru/scripts/XML_daily.asp"
TIMEOUT = 5
MAX_ATTEMPTS = 3          # включая первую
log = logging.getLogger("prime.cbr")


class RateUnavailable(RuntimeError):
    """Курс за этот день получить не удалось; в отчёте день остаётся без валютной суммы."""


def date_req(day: date) -> str:
    """Формат параметра date_req. Официально ДД.ММ.ГГГГ; в README пример с косыми чертами - оба
    работают, но менять надо только здесь, тогда тесты тоже подстроятся (они матчатся по qs)."""
    return day.strftime("%d.%m.%Y")


def parse_response(xml_text: str, currency: str, request_day: date) -> dict:
    """CharCode, VunitRate (рублей за ОДНУ единицу) и дата курса из атрибута Date. Дробная часть
    в XML через запятую. Контрольно сверяем VunitRate с Value / Nominal."""
    root = ET.fromstring(xml_text)
    rate_date = (root.get("Date") or "").strip()
    for valute in root.iter("Valute"):
        if (valute.findtext("CharCode") or "").strip().upper() != currency.upper():
            continue
        value = float((valute.findtext("Value") or "0").replace(",", "."))
        nominal = int((valute.findtext("Nominal") or "1").strip())
        vunit = float((valute.findtext("VunitRate") or "0").replace(",", "."))
        if nominal and abs(vunit - value / nominal) > 1e-4:
            log.warning("ЦБ: %s за %s - VunitRate %s не равно Value/Nominal",
                        currency, request_day, vunit)
        return {
            "request_day": request_day.isoformat(),
            "currency": currency.upper(),
            "rate_date": _iso_rate_date(rate_date, request_day),
            "vunit_rate": vunit,
            "value": value,
            "nominal": nominal,
            "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()),
        }
    raise RateUnavailable(f"валюты {currency} нет в ответе ЦБ за {request_day}")


def _iso_rate_date(raw: str, request_day: date) -> str:
    if not raw:
        log.warning("ЦБ: в ответе нет атрибута Date, ставим дату запроса %s", request_day)
        return request_day.isoformat()
    day, month, year = raw.split(".")
    return f"{year}-{month}-{day}"


def fetch_rate(day: date, currency: str, *, session: requests.Session | None = None,
               sleep=time.sleep, timeout: float = TIMEOUT) -> dict:
    """Один день и одна валюта. 503/429/таймаут/обрыв - до MAX_ATTEMPTS запросов с паузой,
    403 и прочие 4xx - ровно один: сервер отказал в доступе, повторять бессмысленно."""
    get = (session or requests).get
    params = {"date_req": date_req(day)}
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            resp = get(CBR_URL, params=params, timeout=timeout)
        except (requests.Timeout, requests.ConnectionError) as exc:
            reason = f"{type(exc).__name__} (попытка {attempt}/{MAX_ATTEMPTS})"
            log.warning("ЦБ: %s %s - %s", currency, day, reason)
            if attempt == MAX_ATTEMPTS:
                raise RateUnavailable(reason) from None
            sleep(2 * attempt)
            continue

        if resp.status_code == 403:
            log.warning("ЦБ: %s %s - HTTP 403, отказ в доступе; повтор не делаем", currency, day)
            raise RateUnavailable("HTTP 403 (запросов было 1)")
        if resp.status_code == 429 or resp.status_code >= 500:
            reason = f"HTTP {resp.status_code} (попытка {attempt}/{MAX_ATTEMPTS})"
            log.warning("ЦБ: %s %s - %s", currency, day, reason)
            if attempt == MAX_ATTEMPTS:
                raise RateUnavailable(reason)
            sleep(2 * attempt)
            continue
        if resp.status_code >= 400:
            raise RateUnavailable(f"HTTP {resp.status_code} (запросов было {attempt})")

        resp.encoding = resp.encoding or "windows-1251"
        rec = parse_response(resp.text, currency, day)
        log.info("ЦБ: %s %s - курс %s руб/ед от %s за %d-%d попыток",
                 currency, day, rec["vunit_rate"], rec["rate_date"], attempt, attempt)
        return rec
    raise RateUnavailable(f"не получилось за {MAX_ATTEMPTS} попытки")   # недостижимо, но пусть будет


def ensure_rates(db, days, currency: str, *, fetch=fetch_rate, **fetch_kwargs):
    """Сначала смотрим, какие дни уже есть, и просим только недостающие. Возвращает
    (сохранено, пропущено, сколько дней запросили)."""
    have = db.known_days(currency)
    missing = [d for d in days if d not in have]
    saved = failed = 0
    for day in missing:
        try:
            db.save_rate(fetch(day, currency, **fetch_kwargs))
            db.log_attempt(day, currency, "saved")
            saved += 1
        except RateUnavailable as exc:
            db.log_attempt(day, currency, "failed", str(exc))
            failed += 1
    return saved, failed, len(missing)