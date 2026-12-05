"""Build the VAT return draft and review data for one period."""
from __future__ import annotations
import argparse, json, datetime as dt
from decimal import Decimal, ROUND_DOWN, ROUND_UP
from pathlib import Path
from . import loader, stripe, till, wholesale, purchases, ingest as ingest_mod, checklist
from .common import D, ZERO, DATA, parse_period, to_jsonable, flag, q2

OUT = DATA.parent / "out"
SALES = ("wholesale", "export", "online", "market_card", "market_cash")
NOT_VATABLE = {"payroll": "Wages: outside the scope of VAT", "hmrc_vat": "VAT payment to HMRC (balance sheet)",
               "hmrc_paye": "PAYE/NIC payment to HMRC: outside the scope of VAT",
               "loan": "Loan repayment: outside the scope / exempt interest",
               "card_bill": "Credit card settlement: the underlying spend is taken from the card statement and receipts",
               "insurance": "Insurance: exempt (IPT is not VAT)"}
ANSWER_KEY = {"2026-06..2026-08": {"box1": "3436.27", "box4": "1904.10", "box5": "1532.17", "box6": "104679", "box7": "63187",
                                   "online_net": "24375.00", "market_hot_drinks_net": "5871.24",
                                   "market_hot_drinks_vat": "1174.27", "market_beans_net": "5919.79",
                                   "wholesale_net": "59775.00", "wholesale_vat": "2262.00", "export_net": "8737.97"}}


def _sum(recs, field):
    return sum((r[field] for r in recs), ZERO)


def run(period: str, decisions: dict | None = None, inbox: tuple = ()) -> dict:
    start, end = parse_period(period)
    decisions = decisions or {}
    st_r, st_f, payouts = stripe.run(start, end)
    tl_r, tl_f, days = till.run(start, end)
    wh_r, wh_f, invoices = wholesale.run(start, end)
    ex_r, ex_f, exports = wholesale.run_exports(start, end)
    ing = {"messages": [], "receipt_images": [], "csv": [], "skipped": []}
    for path in inbox:
        for k, v in ingest_mod.ingest(path).items():
            ing[k] += v
    extra = ingest_mod.inbox_receipts(ing, start, end)
    pu_r, pu_f = purchases.run(start, end, st_r, days, extra)
    sales = wh_r + ex_r + st_r + tl_r
    flags = st_f + tl_f + wh_f + ex_f + pu_f

    # ---- explain every bank line in the period
    explained: dict[str, list] = {}
    def link(bank_id, text, rec=None):
        if bank_id:
            explained.setdefault(bank_id, []).append({"text": text, "record": rec})
    for p in payouts:
        link(p["bank_id"], f"Stripe payout {p['payout_id']}: £{p['sales']} sales ({p['n_charges']} charges) - £{p['refunds']} refunds - £{p['fees']} fees")
    for d in days:
        link(d["settlement_bank_id"], f"TillPoint card settlement for market {d['date']}: £{d['card_total']} less 1.75% fee")
        link(d["cash_bank_id"], f"Cash tin from market {d['date']}, split in that day's card ratio")
    for i in invoices:
        for b in i["bank_ids"]:
            link(b, f"Receipt for sales invoice {i['invoice']} ({i['customer']}, £{i['total']})", i["invoice"])
    for e in exports:
        link(e["bank_id"], f"Export invoice {e['invoice']}: ${e['usd']} less £7.00 wire fee")
    for r in pu_r:
        for b in r.get("bank_ids") or []:
            link(b, r["description"], r["id"])
    for f in flags:
        if f["bank_id"]:
            explained.setdefault(f["bank_id"], []).append({"text": "FLAG: " + f["title"], "flag": f["id"]})
    bank_out = []
    for l in loader.bank_lines(start, end):
        ex = explained.get(l["id"], [])
        if not ex and l["category"] in NOT_VATABLE:
            ex = [{"text": NOT_VATABLE[l["category"]]}]
        if not ex and l["category"] in ("wholesale", "supplier", "export", "rent", "stripe", "tillpoint", "cash_deposit"):
            ex = [{"text": "Settles a document dated outside this period (debtor/creditor movement, no VAT effect here)"}]
        if not ex:
            fid = f"flag-{l['id']}"
            if not any(f["id"] == fid for f in flags):
                who = "Maya"
                flags.append(flag(fid, "high" if abs(l["amount"]) >= 250 else "medium", "Bank line not explained by any document",
                                  abs(l["amount"]), l["date"], l["id"],
                                  "Stripe, TillPoint, cash, invoices, bills, receipts, rent, payroll, loan, HMRC and card rules",
                                  "No rule or document matches this description",
                                  f"{who}: what was the £{abs(l['amount'])} {'paid to' if l['amount'] < 0 else 'received from'} '{l['description']}' on {l['date']}?",
                                  who, [l["source"]]))
            ex = [{"text": "FLAG: not explained", "flag": fid}]
        bank_out.append({**l, "explained_by": ex, "status": "flagged" if any("flag" in e for e in ex) else "explained"})

    changes = ingest_mod.apply(ing, flags, start)
    for r in pu_r:
        if r.get("from_inbox"):
            changes.append({"flag": None, "title": r["description"], "amount": r["gross"],
                            "change": f"receipt arrived: £{r['net']} net and £{r['vat']} VAT now included; 'no receipt' flag cleared",
                            "because": r["source"], "record": r["id"]})
    for f in flags:
        if f["id"] in decisions:
            decision = decisions[f["id"]].get("decision", "open")
            f["status"] = "included" if decision == "include" else decision
            f["decision_note"] = decisions[f["id"]].get("note")
            if decision == "include":
                if "spend with no receipt" in f["title"].lower() or f["id"].startswith("flag-zr-vat-"):
                    amount = D(str(f["amount"]))
                    description = f"{f['title']} £{amount} (included by reviewer)"
                    source = f["evidence"][0]
                else:
                    continue
                if "spend with no receipt" in f["title"].lower():
                    vat = q2(amount / D("6"))
                    pu_r.append({
                        "id": f"{f['id']}-included", "kind": "purchase", "channel": "card",
                        "date": f["date"],
                        "description": f"{description}; standard rate assumed",
                        "gross": amount, "vat": vat, "net": amount - vat, "vat_rate": "20%",
                        "source": source,
                    })
                elif f["id"].startswith("flag-zr-vat-"):
                    pu_r.append({
                        "id": f"{f['id']}-included", "kind": "purchase", "channel": "supplier_bill",
                        "date": f["date"],
                        "description": f"{description}; VAT charge accepted as input tax",
                        "gross": amount, "vat": amount, "net": ZERO, "vat_rate": "20%",
                        "source": source,
                    })

    # ---- VAT boxes: every box is a list of record IDs
    out_vat = [r for r in sales if r["vat"] != 0]
    in_vat = [r for r in pu_r if r["vat"] != 0]
    box1, box4 = _sum(out_vat, "vat"), _sum(in_vat, "vat")
    box6x, box7x = _sum(sales, "net"), _sum(pu_r, "net")
    boxes = {
        "box1": {"label": "VAT due on sales", "value": box1, "records": [r["id"] for r in out_vat]},
        "box2": {"label": "VAT due on acquisitions", "value": ZERO, "records": []},
        "box3": {"label": "Total VAT due (Box 1 + Box 2)", "value": box1, "records": [r["id"] for r in out_vat]},
        "box4": {"label": "VAT reclaimed on purchases", "value": box4, "records": [r["id"] for r in in_vat]},
        "box5": {"label": "Net VAT to pay HMRC (Box 3 - Box 4)", "value": box1 - box4,
                 "records": [r["id"] for r in out_vat + in_vat]},
        "box6": {"label": "Total sales ex VAT (whole pounds)", "value": box6x.quantize(D(1), rounding=ROUND_DOWN),
                 "exact": box6x, "records": [r["id"] for r in sales]},
        "box7": {"label": "Total purchases ex VAT (whole pounds)", "value": box7x.quantize(D(1), rounding=ROUND_DOWN),
                 "exact": box7x, "records": [r["id"] for r in pu_r]},
        "box8": {"label": "EU supplies ex VAT", "value": ZERO, "records": []},
        "box9": {"label": "EU acquisitions ex VAT", "value": ZERO, "records": []},
    }
    def ch(recs, **w):
        return [r for r in recs if all(r[k] in v if isinstance(v, tuple) else r[k] == v for k, v in w.items())]
    mk = ch(sales, channel=("market_card", "market_cash"))
    summary = {
        "online_net": _sum(ch(sales, channel="online"), "net"),
        "market_hot_drinks_gross": _sum(ch(mk, kind="Hot Drinks"), "gross"),
        "market_hot_drinks_net": _sum(ch(mk, kind="Hot Drinks"), "net"),
        "market_hot_drinks_vat": _sum(ch(mk, kind="Hot Drinks"), "vat"),
        "market_beans_net": _sum(ch(mk, kind="Coffee Beans"), "net"),
        "wholesale_gross": _sum(ch(sales, channel="wholesale"), "gross"),
        "wholesale_net": _sum(ch(sales, channel="wholesale"), "net"),
        "wholesale_vat": _sum(ch(sales, channel="wholesale"), "vat"),
        "export_net": _sum(ch(sales, channel="export"), "net"),
    }
    purchase_summary = {}
    for r in pu_r:
        s = purchase_summary.setdefault(r["channel"], {"net": ZERO, "vat": ZERO, "count": 0})
        s["net"] += r["net"]; s["vat"] += r["vat"]; s["count"] += 1
    key = ANSWER_KEY.get(period)
    checks = None
    if key:
        got = {**summary, **{b: boxes[b]["value"] for b in ("box1", "box4", "box5", "box6", "box7")}}
        checks = [{"item": k, "expected": D(v), "actual": got[k], "difference": got[k] - D(v), "match": got[k] == D(v)}
                  for k, v in key.items()]
    open_flags = [f for f in flags if f["status"] in ("open", "ask client")]
    sale_ids = {r["id"] for r in sales}
    payouts = [p for p in payouts if start <= dt.date.fromisoformat(str(p["date"])) <= end or sale_ids & set(p["item_ids"])]
    result = {
        "client": "Larkhall Coffee Roasters Ltd", "vrn": "GB901234511", "period": period,
        "period_start": start, "period_end": end, "generated_at": dt.datetime.now().isoformat(timespec="seconds"),
        "status": "DRAFT - needs review" if open_flags else "DRAFT - no open flags",
        "boxes": boxes, "sales_summary": summary, "purchase_summary": purchase_summary, "answer_key_checks": checks,
        "assumptions": ["Market cash is split between Hot Drinks and Coffee Beans in the same ratio as that Saturday's card sales (Tom's written method).",
                        "Hot Drinks VAT = 1/6 of gross, rounded per market day.",
                        "USD invoices and bills are converted at the HMRC monthly rate for the document date.",
                        "Invoice basis: documents count in the period of their own date, not the payment date.",
                        "Spend with no readable receipt is flagged and left out of Box 4 and Box 7 until a human decides."],
        "flag_counts": {s: sum(1 for f in open_flags if f["severity"] == s) for s in ("high", "medium", "low")},
        "records": sales + pu_r, "flags": flags, "payouts": payouts, "market_days": days,
        "invoices": invoices, "exports": exports, "bank": bank_out,
        "inbox": {"paths": [str(p) for p in inbox], "messages": len(ing["messages"]), "changes": changes,
                  "csv": ing["csv"], "skipped": ing["skipped"]},
    }
    result["checklist"] = checklist.run(result)
    return result


def write(result: dict) -> Path:
    d = OUT / result["period"].replace("..", "_")
    d.mkdir(parents=True, exist_ok=True)
    outputs = {
        "vat_return.json": {k: result[k] for k in ("client", "vrn", "period", "period_start", "period_end", "generated_at",
                                                    "status", "boxes", "sales_summary", "purchase_summary",
                                                    "answer_key_checks", "assumptions", "flag_counts", "inbox", "checklist")},
        **{f"{k}.json": result[k] for k in ("records", "flags", "payouts", "market_days", "invoices", "exports", "bank")},
    }
    try:
        previous = json.loads((d / "vat_return.json").read_text())
        generated_at = previous["generated_at"]
        previous.pop("generated_at")
        current = json.loads(json.dumps(outputs["vat_return.json"], default=to_jsonable))
        current.pop("generated_at")
        unchanged = previous == current
        for name, obj in outputs.items():
            if name == "vat_return.json":
                continue
            path = d / name
            if not path.is_file() or json.loads(path.read_text()) != json.loads(json.dumps(obj, default=to_jsonable)):
                unchanged = False
                break
        if unchanged:
            outputs["vat_return.json"]["generated_at"] = generated_at
    except (OSError, ValueError, KeyError, TypeError):
        pass
    for name, obj in outputs.items():
        (d / name).write_text(json.dumps(obj, default=to_jsonable, indent=1))
    return d


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--period", default="2026-06..2026-08")
    ap.add_argument("--inbox", action="append", default=[], help="folder or file of new arrivals, e.g. this-week/larkhall")
    a = ap.parse_args()
    dec_file = OUT / "decisions.json"
    res = run(a.period, json.loads(dec_file.read_text()) if dec_file.exists() else None, tuple(a.inbox))
    d = write(res)
    print(f"{res['client']}  {a.period}  {res['status']}")
    for b, v in res["boxes"].items():
        print(f"  {b.upper():5} {v['value']:>12}  {v['label']}  ({len(v['records'])} records)")
    if res["answer_key_checks"]:
        for c in res["answer_key_checks"]:
            print(f"  {'OK  ' if c['match'] else 'DIFF'} {c['item']}: {c['actual']} vs Tom {c['expected']}")
    ex = sum(1 for b in res["bank"] if b["status"] == "explained")
    print(f"  bank lines: {ex}/{len(res['bank'])} explained; open flags: {res['flag_counts']}")
    for c in res["inbox"]["changes"]:
        print(f"  INBOX {c.get('title') or c['flag']}: {c['change']}")
    tally = {}
    for c in res["checklist"]:
        tally[c["result"]] = tally.get(c["result"], 0) + 1
    print(f"  Fiona's checklist: {tally}")
    print(f"  written to {d}")


if __name__ == "__main__":
    main()
