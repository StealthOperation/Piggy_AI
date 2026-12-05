"""Step 1: load Larkhall bank lines for a period and classify each line."""
from __future__ import annotations
import json, re, datetime as dt
from functools import lru_cache
from .common import DATA, D

RULES = [  # (category, regex on description) - first match wins
    ("stripe", r"^STRIPE PAYMENTS"),
    ("tillpoint", r"^TILLPOINT SETTLEMENT"),
    ("cash_deposit", r"^CASH DEPOSIT"),
    ("cash_withdrawal", r"^CASH WITHDRAWAL"),
    ("export", r"^HALFMOON"),
    ("wholesale", r"LCR-\d+"),
    ("rent", r"^STOCKWELL ARCHES"),
    ("payroll", r" SALARY$"),
    ("hmrc_vat", r"^HMRC VAT"),
    ("hmrc_paye", r"^HMRC PAYE"),
    ("loan", r"^ALDERWAY"),
    ("card_bill", r"^THAMESIDE CARD"),
    ("insurance", r"^HARBOURSIDE"),
    ("bank_fee", r"^MONTHLY ACCOUNT FEE|^INTL PAY FEE"),
    ("debit_card", r"^CARD \d+ "),
    ("supplier", r"\b[A-Z]{2,4}-(?:[A-Z]+-)?\d[\d-]*\b"),
]


def classify(line: dict) -> str:
    desc = line["description"].upper()
    for cat, rx in RULES:
        if re.search(rx, desc):
            return cat
    if line["amount"] > 0 and line.get("type") == "sale":
        return "wholesale_unreferenced"
    return "other"


def bank_line_files() -> list:
    """Pre-loaded pack lines plus anything registered by the upload feature."""
    files = [DATA / "starter" / "data" / "bank_lines.jsonl"]
    files += sorted(DATA.glob("clients/larkhall/bank_lines_uploaded*.jsonl"))
    return files


@lru_cache
def all_bank_lines() -> tuple:
    out, seen = [], set()
    for path in bank_line_files():
        if not path.exists():
            continue
        with open(path, encoding="utf-8") as f:
            for raw in f:
                l = json.loads(raw)
                if l.get("client") != "larkhall" or l["id"] in seen:
                    continue
                seen.add(l["id"])
                l["amount"] = D(str(l["amount"]))
                l["date"] = dt.date.fromisoformat(l["date"])
                l["category"] = classify(l)
                out.append(l)
    return tuple(sorted(out, key=lambda l: l["id"]))


def bank_lines(start: dt.date, end: dt.date) -> list[dict]:
    return [l for l in all_bank_lines() if start <= l["date"] <= end]
