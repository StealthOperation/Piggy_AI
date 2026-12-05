"""Step 3: TillPoint market card sales + cash tin deposits."""
from __future__ import annotations
import csv, datetime as dt
from .common import D, ZERO, P, client_files, rel, money, record, flag, q2, next_working_day
from .loader import all_bank_lines

CARD_FEE = D("0.0175")
TOLERANCE = D("0.05")
RATES = {"Hot Drinks": ("20%", D(6)), "Coffee Beans": ("0%", None)}  # VAT fraction 1/6 of gross


def split_vat(gross: D, category: str):
    rate, frac = RATES[category]
    vat = q2(gross / frac) if frac else ZERO
    return gross - vat, vat, rate


def load_items():
    items, unknown = [], []
    for f in client_files("till/items-*.csv"):
        key = f.stem.replace("items-", "").replace("-", "")[:6]
        with open(f, encoding="utf-8-sig", newline="") as fh:
            for row_no, r in enumerate(csv.DictReader(fh), start=2):
                it = {"id": f"{P}-till-{key}-{row_no:04d}", "source": {"file": rel(f), "row": row_no},
                      "date": dt.datetime.strptime(r["Date"], "%d/%m/%Y").date(), "category": r["Category"],
                      "item": r["Item"], "qty": r["Qty"], "gross": money(r["Net Sales"]),
                      "event": r.get("Event Type", "Payment"), "txn": r["Transaction ID"]}
                (items if it["category"] in RATES else unknown).append(it)
    return items, unknown


def run(start: dt.date, end: dt.date):
    items, unknown = load_items()
    records, flags, days = [], [], []
    bank = all_bank_lines()
    by_day: dict[dt.date, list] = {}
    for it in items:
        if start <= it["date"] <= end:
            by_day.setdefault(it["date"], []).append(it)
    for it in unknown:
        if start <= it["date"] <= end:
            flags.append(flag(f"flag-{it['id']}", "high", f"Till category '{it['category']}' has no VAT rule",
                              it["gross"], it["date"], None, "Looked up Category in Hot Drinks / Coffee Beans",
                              "Unknown category, VAT rate not guessed",
                              f"Fiona: what VAT rate applies to market item '{it['item']}' (category '{it['category']}')?",
                              "Fiona", [it["source"]]))
    used = set()
    for day in sorted(by_day):
        its = by_day[day]
        tot = {c: sum((i["gross"] for i in its if i["category"] == c), ZERO) for c in RATES}
        card_total = sum(tot.values(), ZERO)
        # VAT is worked per market day per category (Tom's method), with the till rows kept as children
        for cat in RATES:
            rows = [i for i in its if i["category"] == cat]
            if not rows:
                continue
            net, vat, rate = split_vat(tot[cat], cat)
            records.append(record(f"{P}-till-{day:%Y%m%d}-{'hd' if cat == 'Hot Drinks' else 'cb'}", "market_card", cat,
                                  day, f"Market card sales {day}: {cat} ({len(rows)} till rows)", net, vat, rate,
                                  {"file": rows[0]["source"]["file"], "row": rows[0]["source"]["row"],
                                   "row_end": rows[-1]["source"]["row"]},
                                  children=[{"id": i["id"], "source": i["source"], "gross": i["gross"],
                                             "description": f"{i['item']} x{i['qty']}", "till_txn": i["txn"]}
                                            for i in rows]))
        # card settlement: next working day, net of 1.75%
        settle_on = next_working_day(day)
        expected = q2(card_total * (1 - CARD_FEE))
        cands = [l for l in bank if l["category"] == "tillpoint" and l["id"] not in used
                 and settle_on <= l["date"] <= settle_on + dt.timedelta(days=4)]
        s = min(cands, key=lambda l: abs(l["amount"] - expected), default=None)
        diff = (s["amount"] - expected) if s else None
        if s:
            used.add(s["id"])
        if s is None or abs(diff) > TOLERANCE:
            flags.append(flag(f"flag-till-{day}", "high", "TillPoint settlement does not agree to item sales",
                              diff if s else expected, day, s["id"] if s else None,
                              f"Sum of Net Sales £{card_total} less 1.75% = £{expected}, expected on {settle_on}",
                              "No settlement found" if s is None else f"Bank shows £{s['amount']}, difference £{diff}",
                              f"Maya: the card reader shows £{card_total} for Saturday {day} but the bank settlement differs by £{diff if s else expected}. Were there refunds or a second reader?",
                              "Maya", [s["source"]] if s else []))
        # cash tin: first cash deposit after the market day, before the next Saturday's deposit
        c = next((l for l in bank if l["category"] == "cash_deposit" and l["id"] not in used
                  and day < l["date"] <= day + dt.timedelta(days=9)), None)
        cash = {c_: ZERO for c_ in RATES}
        if c:
            used.add(c["id"])
            hd_ratio = tot["Hot Drinks"] / card_total
            cash["Hot Drinks"] = q2(c["amount"] * hd_ratio)
            cash["Coffee Beans"] = c["amount"] - cash["Hot Drinks"]  # residual
            for cat in RATES:
                net, vat, rate = split_vat(cash[cat], cat)
                records.append(record(f"{c['id']}-{'hd' if cat == 'Hot Drinks' else 'cb'}", "market_cash", cat, day,
                                      f"Cash tin {day}: {cat} share ({q2(hd_ratio * 100) if cat == 'Hot Drinks' else q2((1 - hd_ratio) * 100)}% per card ratio)",
                                      net, vat, rate, c["source"], bank_id=c["id"],
                                      assumption="Cash split in the same Hot Drinks/Beans ratio as that Saturday's card sales (Tom's written method)"))
        else:
            flags.append(flag(f"flag-cash-{day}", "medium", "No cash deposit found for market day", None, day, None,
                              f"Looked for CASH DEPOSIT within 9 days after {day}", "None found",
                              f"Maya: was the cash tin from Saturday {day} banked? If so, when and how much?", "Maya"))
        days.append({"date": day, "card": tot, "card_total": card_total, "settlement_expected": expected,
                     "settlement_bank_id": s["id"] if s else None, "settlement_amount": s["amount"] if s else None,
                     "settlement_diff": diff, "fee": (card_total - s["amount"]) if s else None,
                     "cash_bank_id": c["id"] if c else None, "cash_amount": c["amount"] if c else None,
                     "cash_split": cash, "cash_share": (c["amount"] / (card_total + c["amount"])) if c else None})
    # cash deposits in the period that belong to no market day
    for l in bank:
        if l["category"] == "cash_deposit" and start <= l["date"] <= end and l["id"] not in used \
                and not any(d < l["date"] <= d + dt.timedelta(days=9) for d in {i["date"] for i in items}):
            flags.append(flag(f"flag-{l['id']}", "medium", "Cash deposit with no market day to attach to",
                              l["amount"], l["date"], l["id"], "Matched each Saturday to its next cash deposit",
                              "No TillPoint sales in the 9 days before this deposit",
                              f"Maya: what was the £{l['amount']} cash banked on {l['date']}?", "Maya", [l["source"]]))
    return records, flags, days
