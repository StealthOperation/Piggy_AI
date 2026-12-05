"""Step 2: Stripe reports -> charges/refunds/fees, payouts matched to bank credits."""
from __future__ import annotations
import csv, re, datetime as dt
from zoneinfo import ZoneInfo
from .common import D, ZERO, P, client_files, rel, money, record, flag, q2
from .loader import all_bank_lines

LONDON, UTC = ZoneInfo("Europe/London"), ZoneInfo("UTC")


def _london_date(ts: str) -> dt.date:
    """Stripe timestamps are UTC; the VAT period is in UK local time."""
    return dt.datetime.strptime(ts, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC).astimezone(LONDON).date()


def load_transactions() -> dict:
    """balance_transaction_id -> row dict. Payout-reconciliation rows win over activity rows
    (same transaction appears in both once paid out); both sources are kept for provenance."""
    txns = {}
    for kind, tag in (("payout_reconciliation", "stripe"), ("balance_change_from_activity", "stripeact")):
        for f in client_files(f"stripe/{kind}_*.csv"):
            ym = re.search(r"(\d{4})-(\d{2})", f.name).group(1, 2)
            with open(f, encoding="utf-8", newline="") as fh:
                for row_no, r in enumerate(csv.DictReader(fh), start=2):
                    src = {"file": rel(f), "row": row_no}
                    tid = r["balance_transaction_id"]
                    if tid in txns:
                        txns[tid]["also_in"].append(src)
                        continue
                    txns[tid] = {
                        "id": f"{P}-{tag}-{ym[0]}{ym[1]}-{row_no:04d}", "txn": tid, "source": src, "also_in": [],
                        "category": r["reporting_category"], "description": r["description"],
                        "created_utc": r["created"], "date": _london_date(r["created"]),
                        "gross": money(r["gross"]), "fee": money(r["fee"]), "net": money(r["net"]),
                        "payout_id": r.get("automatic_payout_id") or None,
                        "payout_date": (r.get("automatic_payout_effective_at") or "")[:10] or None,
                    }
    return txns


def payouts(txns: dict) -> list[dict]:
    """Group by payout id and match each to its STRIPE PAYMENTS UK LTD bank credit (exact, to the penny)."""
    groups: dict[str, list] = {}
    for t in txns.values():
        if t["payout_id"]:
            groups.setdefault(t["payout_id"], []).append(t)
    bank = [l for l in all_bank_lines() if l["category"] == "stripe"]
    used = set()
    out = []
    for pid, items in sorted(groups.items(), key=lambda kv: kv[1][0]["payout_date"]):
        pdate = dt.date.fromisoformat(items[0]["payout_date"])
        charges = [t for t in items if t["gross"] > 0]
        refunds = [t for t in items if t["gross"] < 0]
        net = sum((t["net"] for t in items), ZERO)
        match = next((l for l in bank if l["id"] not in used and l["date"] == pdate and l["amount"] == net), None)
        if match:
            used.add(match["id"])
        out.append({
            "payout_id": pid, "date": pdate, "bank_id": match["id"] if match else None,
            "bank_amount": match["amount"] if match else None,
            "sales": sum((t["gross"] for t in charges), ZERO), "n_charges": len(charges),
            "refunds": -sum((t["gross"] for t in refunds), ZERO), "n_refunds": len(refunds),
            "fees": sum((t["fee"] for t in items), ZERO), "net": net,
            "matched": match is not None, "item_ids": [t["id"] for t in items],
        })
    return out


def run(start: dt.date, end: dt.date):
    txns = load_transactions()
    records, flags = [], []
    for t in txns.values():
        if not (start <= t["date"] <= end):
            continue
        kind = {"charge": "sale", "refund": "refund"}.get(t["category"])
        if kind is None:  # dispute, adjustment etc: never guess the VAT treatment
            flags.append(flag(f"flag-{t['id']}", "high", f"Unrecognised Stripe row type '{t['category']}'",
                              t["gross"], t["date"], None, "Mapped reporting_category to sale/refund",
                              "Category is not charge or refund", 
                              f"Fiona: how should Stripe '{t['category']}' {t['txn']} for £{t['gross']} be treated?",
                              "Fiona", [t["source"]]))
            continue
        records.append(record(t["id"], "online", kind, t["date"], t["description"], t["gross"], 0, "0%",
                              t["source"], also_in=t["also_in"], payout_id=t["payout_id"], fee=t["fee"],
                              stripe_txn=t["txn"]))
    pos = payouts(txns)
    in_period_bank = {l["id"]: l for l in all_bank_lines() if l["category"] == "stripe" and start <= l["date"] <= end}
    matched_bank = {p["bank_id"] for p in pos if p["bank_id"]}
    for p in pos:
        if not p["matched"] and start <= p["date"] <= end:
            flags.append(flag(f"flag-stripe-{p['payout_id']}", "high", "Stripe payout has no matching bank credit",
                              p["net"], p["date"], None,
                              f"Looked for a STRIPE PAYMENTS UK LTD credit of £{p['net']} on {p['date']}",
                              "No bank credit with that exact date and amount",
                              f"Fiona: Stripe says it paid £{p['net']} on {p['date']} but the bank shows no such credit. Is a statement page missing?",
                              "Fiona"))
    for bid, l in in_period_bank.items():
        if bid not in matched_bank:
            flags.append(flag(f"flag-{bid}", "high", "Stripe bank credit not explained by any payout report",
                              l["amount"], l["date"], bid,
                              "Summed net per automatic_payout_id in every payout_reconciliation file",
                              "No payout with this date and exact amount",
                              f"Maya: please export the Stripe payout reconciliation covering the £{l['amount']} payout on {l['date']}.",
                              "Maya", [l["source"]]))
    return records, flags, pos
