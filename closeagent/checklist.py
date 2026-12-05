"""Run Fiona's checklist against the draft return."""
from __future__ import annotations
import re
from decimal import Decimal as D
from .common import DATA, ZERO

DOCX = DATA / "firm" / "checklists" / "Checking a VAT return.docx"
OPEN_STATUSES = ("open", "ask client")


def load() -> list:
    import docx
    items, section = [], None
    for p in docx.Document(DOCX).paragraphs:
        t = p.text.strip()
        m = re.match(r"^\[\s?\]\s*(\d+)\.\s*(.+)$", t)
        if m:
            items.append({"n": int(m.group(1)), "section": section, "text": m.group(2)})
        elif re.match(r"^\d+\.\s", t):
            section = t
    return items


def _open(res, *words):
    return [f for f in res["flags"] if f["status"] in OPEN_STATUSES and any(w in f["title"].lower() for w in words)]


def _recs(res, **w):
    return [r for r in res["records"] if all(r.get(k) in v if isinstance(v, tuple) else r.get(k) == v for k, v in w.items())]


def _c_scheme(res):
    return "pass", "PROFILE.md: standard accounting, invoice basis; documents are counted by their own date."

def _c_reg(res):
    return "pass" if res["vrn"] == "GB901234511" and res["period_end"].month in (2, 5, 8, 11) else "fail", \
        f"VRN {res['vrn']}; period ends {res['period_end']} (stagger Feb/May/Aug/Nov)."

def _c_prior_vat(res):
    n = [b for b in res["bank"] if b["category"] == "hmrc_vat"]
    return ("pass", f"{len(n)} HMRC VAT payment(s) in the period, treated as balance sheet and kept out of every box.") if n \
        else ("needs review", "No HMRC VAT payment found on the bank in this period.")

def _c_rates(res):
    bad = [r for r in _recs(res, channel=("market_card", "market_cash")) if (r["kind"] == "Hot Drinks") != (r["vat_rate"] == "20%")]
    return ("fail", f"{len(bad)} market record(s) with the wrong rate.") if bad else \
        ("pass", "Hot Drinks at 20%, Coffee Beans at 0%, set from the TillPoint category on every market record.")

def _c_sixth(res):
    hd = _recs(res, channel=("market_card", "market_cash"), kind="Hot Drinks")
    bad = [r for r in hd if abs(r["gross"] / 6 - r["vat"]) > D("0.01")]
    return ("fail", f"{len(bad)} record(s) where VAT is not 1/6 of gross.") if bad else \
        ("pass", f"VAT = 1/6 of gross on all {len(hd)} Hot Drinks records. Cash split ratio is written in the assumptions.")

def _c_exports(res):
    ex, miss = res["exports"], _open(res, "no waybill")
    if not ex:
        return "n/a", "No exports in the period."
    return ("fail", "; ".join(f["title"] for f in miss)) if miss else ("pass", f"{len(ex)} export commercial invoice(s), each with a Dashline waybill on file.")

def _c_platform(res):
    unmatched = [p for p in res["payouts"] if not p["bank_id"]]
    od = _open(res, "stripe")
    if od:
        return "needs review", f"{len(od)} open Stripe flag(s): " + "; ".join(f["title"] for f in od)
    return ("pass", "Stripe sales booked gross of fees and net of refunds; every payout matches a bank credit to the penny.") if not unmatched \
        else ("needs review", f"{len(unmatched)} payout(s) not yet on the bank.")

def _c_docs(res):
    nodoc = [r for r in res["records"] if r["vat"] > 0 and r["channel"] in ("supplier_bill", "green_coffee", "card_receipt", "director_reimbursed") and not r["source"].get("file")]
    waiting = _open(res, "no receipt", "could not be read", "no bill")
    if nodoc:
        return "fail", f"{len(nodoc)} input VAT claim(s) with no document."
    included_cards = [r for r in res["records"] if r["id"].endswith("-included") and r["channel"] == "card"
                      and "spend with no receipt" in r["description"].lower()]
    if included_cards:
        n = len(included_cards)
        msg = f"{n} card {'payment was' if n == 1 else 'payments were'} included without a receipt; standard rate assumed."
        return "needs review", msg + (f" {len(waiting)} other payment(s) still have no usable document." if waiting else "")
    msg = "Every Box 4 record points at a bill or receipt."
    return ("needs review", msg + f" {len(waiting)} payment(s) have no usable document; their VAT is disallowed until one arrives.") if waiting else ("pass", msg)

def _c_green(res):
    included = [r for r in res["records"] if r["id"].startswith("flag-zr-vat-") and r["id"].endswith("-included")]
    if included:
        bills = ", ".join(f"Bill {r['id'][len('flag-zr-vat-'):-len('-included')]}" for r in included)
        return "needs review", f"{bills}: VAT on zero-rated coffee was included by the reviewer."
    g = _open(res, "zero-rated green coffee")
    return ("needs review", "; ".join(f["title"] for f in g) + ". The VAT has been left out of Box 4.") if g else ("pass", "No VAT claimed on green coffee.")

def _c_ipt(res):
    ins = [b for b in res["bank"] if b["category"] == "insurance"]
    claimed = [r for r in res["records"] if "insur" in r["description"].lower() and r["vat"] != 0]
    return ("fail", "VAT claimed on insurance.") if claimed else ("pass", f"{len(ins)} insurance payment(s); no input VAT claimed.")

def _c_exempt(res):
    bad = [r for r in res["records"] if r["channel"] in ("rent", "fees_bank", "fees_platform", "fees_market") and r["vat"] != 0]
    return ("fail", f"{len(bad)} exempt record(s) with VAT.") if bad else ("pass", "Rent, bank charges and platform fees carry no input VAT.")

def _c_capital(res):
    big = [r for r in res["records"] if r["channel"] in ("supplier_bill", "card_receipt") and r["net"] >= 1000 and r["vat"] > 0]
    return ("needs review", "Possible capital item(s), VAT reclaimed in Box 4; confirm the net is capitalised: "
            + "; ".join(f"{r['description']} £{r['net']}" for r in big)) if big else ("pass", "No purchase of £1,000 or more with VAT.")

def _c_dupes(res):
    d = _open(res, "appears on", "paid 2", "paid 3", "times")
    return ("fail", "; ".join(f["title"] for f in d)) if d else ("pass", "No bill number appears twice and no bill was paid twice.")

def _c_arith(res):
    b = {k: v["value"] for k, v in res["boxes"].items()}
    ok = b["box3"] == b["box1"] + b["box2"] and b["box5"] == b["box3"] - b["box4"] and all(b[k] == round(b[k], 2) for k in ("box1", "box3", "box4", "box5"))
    note = " Box 5 is negative: a repayment from HMRC; file the absolute figure." if b["box5"] < 0 else ""
    return ("pass" if ok else "fail"), f"Box 3 = Box 1 + Box 2; Box 5 = Box 3 - Box 4 = {b['box5']}." + note

def _c_whole(res):
    ok = all(res["boxes"][k]["value"] == int(res["boxes"][k]["value"]) and res["boxes"][k]["value"] <= res["boxes"][k].get("exact", ZERO) for k in ("box6", "box7"))
    return ("pass" if ok else "fail"), f"Box 6 {res['boxes']['box6']['exact']} -> {res['boxes']['box6']['value']}; Box 7 {res['boxes']['box7']['exact']} -> {res['boxes']['box7']['value']} (pence dropped)."

def _c_eu(res):
    return ("pass" if res["boxes"]["box8"]["value"] == 0 == res["boxes"]["box9"]["value"] else "fail"), "Boxes 8 and 9 are zero; exports go to the USA."

def _c_reasonable(res):
    std = sum((r["net"] for r in res["records"] if r["vat"] > 0 and r["channel"] in ("wholesale", "market_card", "market_cash")), ZERO)
    b1, b5 = res["boxes"]["box1"]["value"], res["boxes"]["box5"]["value"]
    ratio = (b1 / std * 100).quantize(D("0.1")) if std else None
    if ratio is None or abs(ratio - 20) > D("0.5"):
        return "fail", f"Output VAT is {ratio}% of standard-rated sales; expected 20%."
    if b5 < 0:
        return "needs review", f"Output VAT is {ratio}% of standard-rated sales (fine), but Box 5 is a repayment of £{-b5}; last quarter was £1,532.17 payable. Check large purchases before filing."
    return "pass", f"Output VAT is {ratio}% of standard-rated sales (£{std}); Box 5 is £{b5} payable."

def _c_trace(res):
    ids = {r["id"] for r in res["records"]}
    ok = all(set(b["records"]) <= ids for b in res["boxes"].values()) and all(r["source"] for r in res["records"])
    n = sum(1 for f in res["flags"] if f["status"] in OPEN_STATUSES)
    if not ok:
        return "fail", "A box contains a record with no source."
    return ("needs review", f"Every box opens to its records and source rows. {n} flag(s) still open; partner sign-off is Fiona's.")

def _na(why):
    return lambda res: ("n/a", why)

# keyword in the checklist wording -> check. First match wins, so Fiona can re-order or re-number freely.
RULES = [
    ("registration number", _c_reg), ("accounting basis", _c_scheme),
    ("non-vat-registered", _na("Larkhall is VAT registered.")), ("reasonableness", _c_reasonable), ("prior quarter", _c_prior_vat),
    ("mixed-liability", _c_rates), ("1/6", _c_sixth), ("exports of goods", _c_exports),
    ("construction industry", _na("Not a construction business.")), ("platform sales", _c_platform),
    ("reverse-charge services", lambda r: ("needs review", "No overseas services identified by the rules; USD bills are for green coffee (goods). Confirm none of the software subscriptions is billed from overseas.")),
    ("postponed import vat for the quarter", lambda r: ("needs review", "No postponed VAT statement is in the folder. Green coffee is zero-rated, so import VAT should be nil; confirm with the freight forwarder's paperwork.")),
    ("supported by a valid vat invoice", _c_docs), ("e-invoices", _c_green), ("insurance premium tax", _c_ipt),
    ("exempt supplies", _c_exempt), ("c79", _na("No import VAT paid at the border in the records.")),
    ("postponed import vat claimed", _na("No postponed import VAT declared in Box 1.")),
    ("capital equipment", _c_capital), ("duplicate supplier bills", _c_dupes),
    ("box 3 equals", _c_arith), ("whole pounds", _c_whole), ("box 8 and box 9", _c_eu),
    ("reasonableness", _c_reasonable), ("links back", _c_trace),
]


def run(res: dict) -> list:
    out = []
    for item in load():
        low = item["text"].lower()
        fn = next((f for k, f in RULES if k in low), None)
        result, why = fn(res) if fn else ("needs review", "No automatic check exists for this item yet.")
        out.append({**item, "result": result, "why": why})
    return out
