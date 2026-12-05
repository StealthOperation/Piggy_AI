"""Step 4: wholesale sales invoices (PDF) + USD export invoices, matched to bank receipts."""
from __future__ import annotations
import csv, re, datetime as dt
from functools import lru_cache
import pdfplumber
from .common import D, ZERO, P, DATA, client_files, rel, money, record, flag, q2
from .loader import all_bank_lines

WIRE_FEE = D("7.00")


def _d(s):
    return dt.datetime.strptime(s.strip(), "%d/%m/%Y").date()


@lru_cache
def load_invoices() -> tuple:
    out = []
    for f in client_files("sales-invoices/*.pdf"):
        with pdfplumber.open(f) as pdf:
            inv = {"file": rel(f), "lines": [], "number": None, "date": None, "customer": None,
                   "currency": "GBP", "net": None, "vat": None, "total": None, "text": ""}
            for pno, page in enumerate(pdf.pages, start=1):
                inv["text"] += (page.extract_text() or "") + "\n"
                for tb in page.extract_tables():
                    head = [str(c or "").strip() for c in tb[0]]
                    for row in tb:
                        cells = [str(c or "").strip() for c in row]
                        if len(cells) >= 2 and cells[-2] in ("Number", "Date", "Currency"):
                            inv[cells[-2].lower()] = cells[-1]
                        if cells[0].startswith("Subtotal"):
                            inv["net"] = money(cells[-1])
                        if cells[0].startswith("Total VAT"):
                            inv["vat"] = money(cells[-1])
                        if cells[0].startswith("Total Due"):
                            inv["total"] = money(cells[-1])
                    if head and head[0] == "BILL TO" and len(tb) > 1:
                        inv["customer"] = str(tb[1][0]).split("\n")[0].strip()
                    if head[:1] == ["Description"] and "Net" in head:
                        ix = {h: i for i, h in enumerate(head)}
                        for ln, row in enumerate(tb[1:], start=1):
                            inv["lines"].append({"line": ln, "page": pno,
                                                 "description": " ".join(str(row[0]).split()),
                                                 "rate": row[ix["VAT"]].strip(), "net": money(row[ix["Net"]]),
                                                 "vat": money(row[ix["VAT Amt"]]), "gross": money(row[ix["Gross"]])})
            inv["date"] = _d(inv["date"]) if inv["date"] else None
            out.append(inv)
    return tuple(out)


def run(start: dt.date, end: dt.date):
    records, flags, summary = [], [], []
    invoices = load_invoices()
    by_no: dict[str, list] = {}
    for inv in invoices:
        by_no.setdefault(inv["number"], []).append(inv)
    bank = [l for l in all_bank_lines() if l["category"] in ("wholesale", "wholesale_unreferenced")]
    paid: dict[str, list] = {}
    for l in bank:
        for no in re.findall(r"LCR-\d+", l["description"]):
            paid.setdefault(no, []).append(l)

    for no, invs in sorted(by_no.items(), key=lambda kv: str(kv[0])):
        inv = invs[0]
        if not inv["number"] or not inv["date"] or inv["total"] is None:
            flags.append(flag(f"flag-inv-{inv['file']}", "high", "Sales invoice could not be read", None, None, None,
                              "Parsed PDF tables for Number / Date / Total Due", "A required field is missing",
                              f"Fiona: please check {inv['file']} by hand; the parser could not read it.", "Fiona",
                              [{"file": inv["file"], "page": 1}]))
            continue
        if not (start <= inv["date"] <= end):
            continue
        if inv["currency"] != "GBP":  # USD export invoices are handled by run_exports at the HMRC rate
            continue
        if len(invs) > 1:
            flags.append(flag(f"flag-dup-{no}", "high", f"Invoice number {no} appears on {len(invs)} PDFs",
                              inv["total"], inv["date"], None, "Grouped invoice PDFs by number",
                              "Duplicate number; only the first PDF is counted",
                              f"Maya: {no} exists twice ({', '.join(i['file'].split('/')[-1] for i in invs)}). Which one is real?",
                              "Maya", [{"file": i["file"], "page": 1} for i in invs]))
        lnet = sum((l["net"] for l in inv["lines"]), ZERO)
        lvat = sum((l["vat"] for l in inv["lines"]), ZERO)
        if lnet != inv["net"] or lvat != inv["vat"] or inv["net"] + inv["vat"] != inv["total"]:
            flags.append(flag(f"flag-sum-{no}", "high", f"Invoice {no} lines do not add up to its totals",
                              inv["total"] - lnet - lvat, inv["date"], None,
                              f"Summed lines: net £{lnet}, VAT £{lvat}",
                              f"Invoice states net £{inv['net']}, VAT £{inv['vat']}, total £{inv['total']}",
                              f"Fiona: {no} does not cast. Use the lines or the stated total?", "Fiona",
                              [{"file": inv["file"], "page": 1}]))
        for l in inv["lines"]:
            exp_vat = q2(l["net"] * D(l["rate"].rstrip("%")) / 100)
            if exp_vat != l["vat"]:
                flags.append(flag(f"flag-vat-{no}-{l['line']}", "medium", f"Invoice {no} line {l['line']}: VAT amount does not match its rate",
                                  l["vat"] - exp_vat, inv["date"], None, f"{l['rate']} of £{l['net']} = £{exp_vat}",
                                  f"Invoice shows £{l['vat']}", f"Fiona: {no} '{l['description']}' charges £{l['vat']} VAT at {l['rate']}. Correct?",
                                  "Fiona", [{"file": inv["file"], "page": l["page"], "line": l["line"]}]))
            records.append(record(f"{P}-inv-{no}-{l['line']:02d}", "wholesale", "sale", inv["date"],
                                  f"{no} {inv['customer']}: {l['description']}", l["net"], l["vat"], l["rate"],
                                  {"file": inv["file"], "page": l["page"], "line": l["line"]}, invoice=no,
                                  customer=inv["customer"]))
        pays = paid.get(no, [])
        received = sum((p["amount"] for p in pays), ZERO)
        status = "unpaid" if not pays else ("paid" if received == inv["total"] else "mismatch")
        if status == "mismatch":
            p0 = pays[0]
            multi = len(re.findall(r"LCR-\d+", p0["description"])) > 1
            flags.append(flag(f"flag-pay-{no}", "medium", f"Receipt for {no} differs from the invoice total",
                              received - inv["total"], p0["date"], p0["id"],
                              f"Matched bank reference {no} to invoice total £{inv['total']}",
                              f"Bank shows £{received} across {len(pays)} line(s)" + (" (combined payment)" if multi else ""),
                              f"Maya: {inv['customer']} paid £{received} against {no} (£{inv['total']}). Part payment, credit note or combined remittance?",
                              "Maya", [p["source"] for p in pays] + [{"file": inv["file"], "page": 1}]))
        summary.append({"invoice": no, "date": inv["date"], "customer": inv["customer"], "net": inv["net"],
                        "vat": inv["vat"], "total": inv["total"], "status": status, "received": received,
                        "bank_ids": [p["id"] for p in pays], "file": inv["file"]})
    # receipts in the period we cannot tie to any invoice PDF
    for l in bank:
        if not (start <= l["date"] <= end):
            continue
        nos = re.findall(r"LCR-\d+", l["description"])
        missing = [n for n in nos if n not in by_no]
        if not nos:
            flags.append(flag(f"flag-{l['id']}", "medium", "Customer receipt with no invoice number", l["amount"],
                              l["date"], l["id"], "Searched description for LCR-nnnn", "No invoice reference",
                              f"Maya: which invoice(s) does the £{l['amount']} from {l['counterparty']} on {l['date']} pay?",
                              "Maya", [l["source"]]))
        elif missing:
            flags.append(flag(f"flag-{l['id']}", "low", f"Receipt references {', '.join(missing)} but no such invoice PDF",
                              l["amount"], l["date"], l["id"], "Looked for the PDF in sales-invoices/",
                              "Not in the pack (likely a prior-quarter invoice already on a previous return)",
                              f"Fiona: confirm {', '.join(missing)} was on the previous VAT return, so this receipt only clears debtors.",
                              "Fiona", [l["source"]]))
    return records, flags, summary


# ---------------- exports ----------------

@lru_cache
def hmrc_rate(year: int, month: int, code: str = "USD"):
    f = DATA / "reference" / "exchange_rates" / f"monthly_csv_{year}-{month:02d}.csv"
    with open(f, encoding="utf-8-sig", newline="") as fh:
        for row_no, r in enumerate(csv.DictReader(fh), start=2):
            if r["Currency Code"] == code and r["Country/Territories"] == "USA":
                return D(r["Currency Units per £1"]), {"file": rel(f), "row": row_no}
    raise LookupError(f"No {code} rate for {year}-{month:02d}")


def run_exports(start: dt.date, end: dt.date):
    records, flags, summary = [], [], []
    bank = [l for l in all_bank_lines() if l["category"] == "export"]
    for f in client_files("exports/Commercial_Invoice_*.pdf"):
        with pdfplumber.open(f) as pdf:
            text = "\n".join(p.extract_text() or "" for p in pdf.pages)
        ref = re.search(r"Invoice Ref\s+(LCR-\d+)", text)
        date = re.search(r"^Date\s+(\d\d/\d\d/\d{4})", text, re.M)
        usd = re.search(r"Total Customs Value \(USD\)\s+\$([\d,]+\.\d\d)", text)
        if not (ref and date and usd):
            flags.append(flag(f"flag-exp-{f.name}", "high", "Export invoice could not be read", None, None, None,
                              "Regex for Invoice Ref / Date / Total Customs Value", "Field missing",
                              f"Fiona: please check {rel(f)} by hand.", "Fiona", [{"file": rel(f), "page": 1}]))
            continue
        no, date, usd = ref.group(1), _d(date.group(1)), money(usd.group(1))
        if not (start <= date <= end):
            continue
        rate, rate_src = hmrc_rate(date.year, date.month)
        gbp = q2(usd / rate)
        waybill = f.with_name(f"Dashline_Waybill_{no}.pdf")
        if not waybill.exists():
            flags.append(flag(f"flag-exp-wb-{no}", "high", f"No waybill for export {no}", gbp, date, None,
                              f"Looked for {waybill.name}", "Zero-rating needs proof of export (VAT Notice 703)",
                              f"Maya: please send the Dashline waybill for {no}.", "Maya", [{"file": rel(f), "page": 1}]))
        pay = next((l for l in bank if no in l["description"]), None)
        records.append(record(f"{P}-exp-{no}", "export", "sale", date,
                              f"{no} Halfmoon Coffee Bar ${usd} @ {rate} (HMRC {date:%b %Y})", gbp, 0, "0% export",
                              {"file": rel(f), "page": 1}, invoice=no, usd=usd, fx_rate=rate, fx_source=rate_src,
                              bank_id=pay["id"] if pay else None))
        summary.append({"invoice": no, "date": date, "usd": usd, "rate": rate, "gbp": gbp,
                        "bank_id": pay["id"] if pay else None, "received": pay["amount"] if pay else None,
                        "wire_fee": WIRE_FEE if pay else None,
                        "fx_diff": (pay["amount"] + WIRE_FEE - gbp) if pay else None, "file": rel(f)})
    return records, flags, summary
