"""Convert a Bank Format A statement CSV (Lloyds layout, Windows-1252) into the common
bank-line shape the pipeline reads. Counterparty/type inference follows the same rules as
the Keane & Keith starter reader (MIT-licensed) so uploaded statements produce records
consistent with the pre-loaded ones."""
from __future__ import annotations
import csv, re
from decimal import Decimal
from pathlib import Path

CLIENT_PREFIX = {"larkhall": "lar"}

COUNTERPARTY_RULES: list[tuple[str, str, str]] = [
    ("STRIPE PAYMENTS", "Stripe", "payout"),
    ("SHOPIFY", "Shopify", "payout"),
    ("ETSY", "Etsy", "payout"),
    ("TILLPOINT", "TillPoint", "payout"),
    ("HMRC VAT", "HMRC", "tax"),
    ("HMRC PAYE", "HMRC", "tax"),
    ("HMRC", "HMRC", "tax"),
    ("THAMESIDE CARD SERVICES", "Thameside Card Services", "card_payment"),
    ("ALDERWAY BUSINESS", "Alderway Business Finance Ltd", "loan"),
    ("STOCKWELL ARCHES", "Stockwell Arches Ltd", "rent"),
    ("HARBOURSIDE INS", "Harbourside Insurance", "insurance"),
    ("BLUEBELL COFFEE", "Bluebell Coffee Imports Ltd", "purchase"),
    ("MERIDIAN GREEN", "Meridian Green Coffee", "purchase"),
    ("ALTIPLANO COFFEE", "Altiplano Coffee Traders", "purchase"),
    ("PRESSMARK", "Pressmark Packaging Ltd", "purchase"),
    ("NORTHFOLD", "Northfold Labels", "purchase"),
    ("BREWLINE", "Brewline Equipment Ltd", "purchase"),
    ("DASHLINE", "Dashline Couriers", "purchase"),
    ("VOLT & CO", "Volt & Co", "purchase"),
    ("SEABRIGHT FREIGHT", "Seabright Freight Ltd", "purchase"),
    ("OLARIA ATLANTICA", "Olaria Atlantica", "purchase"),
    ("VAUXHALL PACKAGING", "Vauxhall Packaging Co", "purchase"),
    ("LONDON BARISTA", "London Barista Supply", "purchase"),
    ("KEANE & KEITH", "Keane & Keith", "purchase"),
    ("HALFMOON COFFEE", "Halfmoon Coffee Bar", "sale"),
    ("PILGRIM COFFEE", "Pilgrim Coffee House", "sale"),
    ("CORNER CUP", "Corner Cup", "sale"),
    ("LITTLE FERN", "Little Fern", "sale"),
    ("CASH DEPOSIT", "Cash Deposit", "cash"),
    ("CASH WITHDRAWAL", "Cash Withdrawal", "cash"),
    ("ATM ", "Cash Withdrawal", "cash"),
    ("INTL WIRE FEE", "Thameside Bank", "fee"),
    ("INTL PAY FEE", "Thameside Bank", "fee"),
    ("MONTHLY ACCOUNT FEE", "Thameside Bank", "fee"),
    ("BANK CHARGE", "Thameside Bank", "fee"),
]

HEADER = "Transaction Date,Transaction Type,Sort Code,Account Number,Transaction Description,Debit Amount,Credit Amount,Balance"


def is_bank_csv(text_head: str) -> bool:
    return text_head.lstrip("﻿").startswith(HEADER)


def infer_counterparty_and_type(description: str, tx_type: str, amount: Decimal) -> tuple[str, str]:
    upper = description.upper()
    for needle, cp, rtype in COUNTERPARTY_RULES:
        if needle in upper:
            return cp, rtype
    if tx_type in ("CHG", "FEE"):
        return "Bank", "fee"
    if tx_type == "CPT" or "CASH" in upper:
        return "Cash", "cash"
    if upper.startswith("CARD "):
        parts = upper.split(maxsplit=2)
        cp = parts[2].title() if len(parts) >= 3 else description.title()
        return cp, "purchase" if amount < 0 else "other"
    if tx_type in ("FPI", "BGC") and amount > 0:
        return description.title(), "sale"
    if tx_type == "SO":
        return description.title(), "rent" if "RENT" in upper or "ARCHES" in upper else "purchase"
    if tx_type in ("DD",):
        return description.title(), "purchase"
    if tx_type == "FPO":
        return description.title(), "transfer" if "FERNANDES" in upper else "purchase"
    return description.title(), "other"


def parse_bank_csv(csv_path: Path, client: str, rel_source: str) -> list[dict]:
    """Parse a Format A CSV into common-shape bank records, one per row (header = row 1)."""
    prefix = CLIENT_PREFIX.get(client, client[:3])
    m = re.search(r"(\d{4})-(\d{2})(?:-(\d+))?$", csv_path.stem)
    if m:
        suffix = f"s{m.group(3)}" if m.group(3) else ""
        file_key = f"{m.group(1)}{m.group(2)}{suffix}"
    else:
        file_key = re.sub(r"[^a-z0-9]+", "", csv_path.stem.lower())

    records = []
    with open(csv_path, encoding="cp1252", newline="") as f:
        for row_num, row in enumerate(csv.DictReader(f), start=2):
            debit = (row.get("Debit Amount") or "").strip()
            credit = (row.get("Credit Amount") or "").strip()
            if credit:
                amt = Decimal(credit)
            elif debit:
                amt = -Decimal(debit)
            else:
                continue
            desc = (row.get("Transaction Description") or "").strip()
            tx_type = (row.get("Transaction Type") or "").strip()
            cp, rtype = infer_counterparty_and_type(desc, tx_type, amt)
            dd, mm, yyyy = row["Transaction Date"].strip().split("/")
            amt_f = float(amt)
            records.append({
                "id": f"{prefix}-bank-{file_key}-{row_num:04d}",
                "client": client,
                "source": {"file": rel_source, "row": row_num},
                "date": f"{yyyy}-{mm}-{dd}",
                "description": desc,
                "counterparty": cp,
                "amount": amt_f,
                "currency": "GBP",
                "amount_gbp": amt_f,
                "type": rtype,
                "documents": [],
            })
    return records


def dominant_month(csv_path: Path) -> str | None:
    """Most common YYYY-MM across a bank CSV's transaction dates."""
    from collections import Counter
    months = Counter()
    with open(csv_path, encoding="cp1252", newline="") as f:
        for row in csv.DictReader(f):
            try:
                dd, mm, yyyy = row["Transaction Date"].strip().split("/")
                months[f"{yyyy}-{mm}"] += 1
            except Exception:
                continue
    return months.most_common(1)[0][0] if months else None
