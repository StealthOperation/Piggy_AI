"""Shared helpers: paths, money, dates, records, flags. All maths is Decimal."""
from __future__ import annotations
import csv, json, re, datetime as dt
from decimal import Decimal, ROUND_HALF_UP
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"
CLIENT_DIRS = [DATA / "worked-examples" / "larkhall", DATA / "clients" / "larkhall"]
P = "lar"
D = Decimal
ZERO = D("0")


def q2(x) -> Decimal:
    return D(x).quantize(D("0.01"), rounding=ROUND_HALF_UP)


def money(s) -> Decimal:
    """'£1,234.50' / '$3,850.00' / '-45.00' / '' -> Decimal."""
    s = (s or "").strip().replace("£", "").replace("$", "").replace(",", "")
    return D(s) if s else ZERO


def rel(path: Path) -> str:
    return str(Path(path).resolve().relative_to(DATA))


def parse_period(period: str) -> tuple[dt.date, dt.date]:
    """'2026-06..2026-08' -> (date(2026,6,1), date(2026,8,31))."""
    a, b = period.split("..")
    y1, m1 = map(int, a.split("-"))
    y2, m2 = map(int, b.split("-"))
    start = dt.date(y1, m1, 1)
    end = (dt.date(y2 + (m2 == 12), m2 % 12 + 1, 1)) - dt.timedelta(days=1)
    return start, end


def client_files(pattern: str) -> list[Path]:
    out = []
    for d in CLIENT_DIRS:
        out += sorted(d.glob(pattern))
    return out


@lru_cache
def bank_holidays() -> frozenset:
    j = json.loads((DATA / "reference" / "bank-holidays.json").read_text())
    return frozenset(dt.date.fromisoformat(e["date"]) for e in j["england-and-wales"]["events"])


def is_working_day(d: dt.date) -> bool:
    return d.weekday() < 5 and d not in bank_holidays()


def next_working_day(d: dt.date) -> dt.date:
    d += dt.timedelta(days=1)
    while not is_working_day(d):
        d += dt.timedelta(days=1)
    return d


def record(id, channel, kind, date, description, net, vat, rate, source, **extra) -> dict:
    net, vat = q2(net), q2(vat)
    return {"id": id, "channel": channel, "kind": kind, "date": str(date), "description": description,
            "net": net, "vat": vat, "gross": net + vat, "vat_rate": rate, "source": source, **extra}


def flag(id, severity, title, amount, date, bank_id, tried, reason, question, ask, evidence=None, **extra) -> dict:
    return {"id": id, "severity": severity, "title": title, "amount": q2(amount) if amount is not None else None,
            "date": str(date) if date else None, "bank_id": bank_id, "tried": tried, "reason": reason,
            "question": question, "ask": ask, "evidence": evidence or [], "status": "open", **extra}


def to_jsonable(o):
    if isinstance(o, Decimal):
        return float(o)
    if isinstance(o, (dt.date, dt.datetime)):
        return o.isoformat()
    if isinstance(o, Path):
        return str(o)
    raise TypeError(type(o))
