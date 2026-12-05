"""Step 6: purchases -> Box 4 / Box 7. Supplier bills (PDF), card receipts (PDF + OCR'd photos),
rent, platform/bank fees. Invoice basis: a document counts in the period of its own date."""
from __future__ import annotations
import json, re, datetime as dt
from functools import lru_cache
import pdfplumber
from .common import D, ZERO, P, DATA, client_files, rel, money, record, flag, q2
from .loader import all_bank_lines
from .wholesale import hmrc_rate, _d

GREEN = ("ACT-", "MGC-", "BCI-")          # green coffee suppliers (zero-rated food)
NO_RECEIPT_EXEMPT = {"BRIXTON MARKET PITCH": "Market pitch licence (exempt, no VAT receipt issued)"}
CACHE = DATA.parent / "out" / "cache"


def _category(number: str) -> str:
    if number.startswith(GREEN):
        return "green_coffee"
    if number.startswith("SA-RENT"):
        return "rent"
    if number.startswith("DL-EXP"):
        return "fees_freight"
    return "supplier_bill"


@lru_cache
def load_bills() -> tuple:
    out = []
    for f in client_files("bills/*.pdf"):
        with pdfplumber.open(f) as pdf:
            page = pdf.pages[0]
            text = page.extract_text() or ""
            tables = page.extract_tables()
        g = lambda rx: (re.search(rx, text, re.M) or [None, None])[1]
        b = {"file": rel(f), "text": text, "supplier": text.split("\n")[0].rsplit(" TAX INVOICE", 1)[0]
             .rsplit(" COMMERCIAL INVOICE", 1)[0].rsplit(" INVOICE", 1)[0].strip(),
             "number": g(r"Number\s+(\S+)"), "date": g(r"^Date\s+(\d\d/\d\d/\d{4})"),
             "currency": g(r"^Currency\s+(\w+)"), "net": g(r"Subtotal \(ex VAT\)\s+(\S+)"),
             "vat": g(r"(?:^|\s)VAT\s+([£$][\d,.]+)$"), "total": g(r"Total Payable\s+(\S+)"), "lines": []}
        for tb in tables:
            head = [str(c or "").strip() for c in tb[0]]
            if head[:1] == ["Description"] and "Net" in head:
                ix = {h: i for i, h in enumerate(head)}
                for ln, row in enumerate(tb[1:], start=1):
                    b["lines"].append({"line": ln, "description": " ".join(str(row[0]).split()),
                                       "rate": str(row[ix["VAT"]]).strip(), "net": money(row[ix["Net"]]),
                                       "vat": money(row[ix["VAT Amt"]])})
        b["ok"] = all(b[k] for k in ("number", "date", "currency", "net", "vat", "total")) and bool(b["lines"])
        if b["ok"]:
            b["date"] = _d(b["date"])
            for k in ("net", "vat", "total"):
                b[k] = money(b[k])
        out.append(b)
    return tuple(out)


def _parse_receipt(text: str) -> dict:
    lines = [l.strip() for l in text.split("\n") if l.strip()]
    g = lambda rx: (re.search(rx, text, re.M | re.I) or [None, None])[1]
    r = {"text": text, "merchant": re.sub(r"\s+RECEIPT$", "", lines[0]) if lines else None,
         "date": g(r"(\d\d/\d\d/\d{4})"), "card": g(r"card ending\s+(\d{4})"),
         "personal": bool(re.search(r"personal card", text, re.I)),
         "net": g(r"^(?:Net|Sub-?total)\s+£?([\d,]+\.\d\d)"), "vat": g(r"^VAT\s*(?:\(\d+%\))?\s+£?([\d,]+\.\d\d)"),
         "rate": g(r"VAT\s*\((\d+)%\)") or g(r"\s(\d+)%\s+£"),
         "total": g(r"^(?:TOTAL(?: PAID)?|Paid)\s+£?([\d,]+\.\d\d)")}
    problems = [k for k in ("date", "net", "vat", "total") if not r[k]]
    if not problems:
        r["date"] = _d(r["date"])
        for k in ("net", "vat", "total"):
            r[k] = money(r[k])
        if r["net"] + r["vat"] != r["total"]:
            problems.append("net + VAT != total")
        elif r["rate"] is not None and abs(q2(r["net"] * D(r["rate"]) / 100) - r["vat"]) > D("0.01"):
            problems.append(f"VAT is not {r['rate']}% of net")
        elif r["rate"] is None and r["vat"] not in (ZERO, q2(r["net"] / 5)):
            problems.append("VAT rate unreadable")
    r["problems"] = problems
    return r


def _ocr(path) -> str:
    """OCR a receipt photo. Photos are skewed, so try small rotations and keep the first reading whose
    figures pass the arithmetic checks; if none do, keep the plain reading (it will be flagged)."""
    CACHE.mkdir(parents=True, exist_ok=True)
    c = CACHE / (path.parent.parent.name + "_" + path.stem + ".txt")
    if c.exists():
        return c.read_text()
    import pytesseract
    from PIL import Image
    img = Image.open(path).convert("L")
    img = img.resize((img.width * 2, img.height * 2))
    first = None
    for angle in (0, -3, 3, -2, 2, -4, 4, -1, 1, -5, 5, -6, 6):
        text = pytesseract.image_to_string(img.rotate(angle, fillcolor=255) if angle else img, config="--psm 6")
        first = first if first is not None else text
        if not _parse_receipt(text)["problems"]:
            first = text
            break
    c.write_text(first)
    return first


@lru_cache
def load_receipts() -> tuple:
    """Receipts are read by parser (PDF) or OCR (photo). The figures are then re-checked arithmetically
    (net + VAT = total, VAT = rate x net); anything that fails goes to a human, never into a box."""
    out = []
    for f in client_files("receipts/*"):
        if f.suffix.lower() == ".pdf":
            with pdfplumber.open(f) as pdf:
                text = pdf.pages[0].extract_text() or ""
            method = "pdf"
        elif f.suffix.lower() in (".jpg", ".jpeg", ".png"):
            text, method = _ocr(f), "ocr"
        else:
            continue
        out.append({"file": rel(f), "method": method, **_parse_receipt(text)})
    return tuple(out)


@lru_cache
def load_card_statements() -> tuple:
    out = []
    for f in client_files("card/*.pdf"):
        with pdfplumber.open(f) as pdf:
            for pno, page in enumerate(pdf.pages, start=1):
                for ln, line in enumerate((page.extract_text() or "").split("\n"), start=1):
                    m = re.match(r"(\d\d/\d\d/\d{4})\s+(.+?)\s+(-?)£([\d,]+\.\d\d)$", line)
                    if m and not m.group(3):
                        out.append({"id": f"{P}-card-{f.stem[-10:-3].replace('-', '')}-p{pno}l{ln}",
                                    "source": {"file": rel(f), "page": pno, "line": ln}, "date": _d(m.group(1)),
                                    "merchant": m.group(2), "amount": money(m.group(4))})
    return tuple(out)


def run(start: dt.date, end: dt.date, stripe_records=(), till_days=(), extra_receipts=()):
    records, flags = [], []
    bank = all_bank_lines()
    inp = lambda l: start <= l["date"] <= end

    # ---- supplier bills
    bills = load_bills()
    by_no: dict[str, list] = {}
    for b in bills:
        if not b["ok"]:
            flags.append(flag(f"flag-bill-{b['file']}", "high", "Supplier bill could not be read", None, None, None,
                              "Parsed PDF for number/date/currency/totals", "A required field is missing",
                              f"Fiona: please check {b['file']} by hand.", "Fiona", [{"file": b["file"], "page": 1}]))
            continue
        by_no.setdefault(b["number"], []).append(b)
    pay_lines = [l for l in bank if l["category"] in ("supplier", "rent")]
    for no, bs in sorted(by_no.items()):
        b = bs[0]
        if not (start <= b["date"] <= end):
            continue
        cat = _category(no)
        if len(bs) > 1:
            flags.append(flag(f"flag-dupbill-{no}", "high", f"Bill {no} appears on {len(bs)} PDFs", b["total"], b["date"],
                              None, "Grouped bills by number", "Duplicate; counted once",
                              f"Fiona: {no} is in the folder {len(bs)} times. Confirm it should be claimed once.", "Fiona",
                              [{"file": x["file"], "page": 1} for x in bs]))
        fx, fx_src = (D(1), None)
        if b["currency"] == "USD":
            fx, fx_src = hmrc_rate(b["date"].year, b["date"].month)
        elif b["currency"] != "GBP":
            flags.append(flag(f"flag-ccy-{no}", "high", f"Bill {no} is in {b['currency']}", b["total"], b["date"], None,
                              "Only GBP and USD conversion is implemented", "Unknown currency, not converted",
                              f"Fiona: please convert {no} ({b['currency']} {b['total']}) by hand.", "Fiona",
                              [{"file": b["file"], "page": 1}]))
            continue
        if sum((l["net"] for l in b["lines"]), ZERO) != b["net"] or sum((l["vat"] for l in b["lines"]), ZERO) != b["vat"] \
                or b["net"] + b["vat"] != b["total"]:
            flags.append(flag(f"flag-billsum-{no}", "high", f"Bill {no} does not add up", b["total"], b["date"], None,
                              "Summed lines vs stated subtotal/VAT/total", "Totals disagree",
                              f"Fiona: {no} from {b['supplier']} does not cast. Which figure is right?", "Fiona",
                              [{"file": b["file"], "page": 1}]))
        pays = [l for l in pay_lines if no in l["description"]]
        if cat == "rent":
            continue  # rent is taken from the standing order below (bill, where present, is attached there)
        gbp_net = q2(b["net"] / fx)
        gbp_vat = q2(b["vat"] / fx)
        rate = "/".join(sorted({l["rate"] for l in b["lines"]}))
        if cat == "green_coffee" and b["vat"] != 0:
            # Unroasted coffee is zero-rated food. VAT charged in error is not input tax, so it is not claimed.
            flags.append(flag(f"flag-zr-vat-{no}", "high", f"Bill {no} charges VAT on zero-rated green coffee", gbp_vat, b["date"],
                              pays[0]["id"] if pays else None, "Compared the bill's VAT with the rate for its category",
                              f"Supplier charged £{gbp_vat} VAT; green coffee is zero-rated. Not claimed in Box 4; net £{gbp_net} is in Box 7."
                              + (f" Bank shows £{-pays[0]['amount']} paid." if pays else ""),
                              f"Fiona: {b['supplier']} added £{gbp_vat} VAT to {no}. Confirm it is not reclaimable and ask them for a corrected invoice?",
                              "Fiona", [{"file": b["file"], "page": 1}] + [p["source"] for p in pays]))
            gbp_vat, rate = ZERO, "0% (VAT charged in error, not claimed)"
        if "Exempt" in b["text"] and b["vat"] == 0:
            rate = "exempt"
        records.append(record(f"{P}-bill-{no}", cat, "purchase", b["date"],
                              f"{b['supplier']} {no}: {b['lines'][0]['description']}"
                              + (f" (${b['net']} @ {fx} HMRC {b['date']:%b %Y})" if fx_src else ""),
                              gbp_net, gbp_vat, rate, {"file": b["file"], "page": 1}, bill=no, supplier=b["supplier"],
                              bank_ids=[p["id"] for p in pays], fx_rate=fx if fx_src else None, fx_source=fx_src,
                              paid=sum((-p["amount"] for p in pays), ZERO)))
        if len(pays) > 1:
            flags.append(flag(f"flag-paid2-{no}", "high", f"Bill {no} appears to have been paid {len(pays)} times",
                              sum((-p["amount"] for p in pays[1:]), ZERO), pays[1]["date"], pays[1]["id"],
                              f"Searched bank descriptions for {no}", f"{len(pays)} payments quote this bill",
                              f"Maya: {b['supplier']} bill {no} (£{b['total']}) was paid on "
                              + " and ".join(str(p['date']) for p in pays) + ". Was one a duplicate to reclaim?",
                              "Maya", [p["source"] for p in pays] + [{"file": b["file"], "page": 1}]))
        elif len(pays) == 1 and b["currency"] == "GBP" and -pays[0]["amount"] != b["total"] \
                and not (cat == "green_coffee" and -pays[0]["amount"] == b["net"]):
            p = pays[0]
            flags.append(flag(f"flag-billpay-{no}", "medium", f"Payment for {no} differs from the bill",
                              -p["amount"] - b["total"], p["date"], p["id"], f"Bill total £{b['total']}",
                              f"Bank shows £{-p['amount']}", f"Maya: you paid {b['supplier']} £{-p['amount']} against {no} for £{b['total']}. Why the difference?",
                              "Maya", [p["source"], {"file": b["file"], "page": 1}]))
    for l in pay_lines:
        if inp(l) and l["category"] == "supplier":
            refs = [n for n in by_no if n in l["description"]]
            if not refs:
                flags.append(flag(f"flag-{l['id']}", "low", "Supplier payment with no bill in the pack", -l["amount"],
                                  l["date"], l["id"], "Searched bills/ for the reference in the bank description",
                                  "No bill PDF with that number (likely a prior-quarter bill already claimed)",
                                  f"Fiona: confirm '{l['description']}' settles a bill claimed on the previous return.",
                                  "Fiona", [l["source"]]))

    # ---- rent (exempt): one record per standing order
    for l in bank:
        if l["category"] == "rent" and inp(l) and "RENT" in l["description"].upper():
            doc = next((b for b in bills if b["ok"] and b["number"].startswith("SA-RENT")
                        and (b["date"].year, b["date"].month) == (l["date"].year, l["date"].month)), None)
            records.append(record(f"{l['id']}-rent", "rent", "purchase", l["date"], "Rent, Stockwell Arches (exempt, landlord not opted to tax)",
                                  -l["amount"], 0, "exempt", l["source"], bank_ids=[l["id"]],
                                  bill=doc["number"] if doc else None, document=doc["file"] if doc else None))

    # ---- fees: Stripe, TillPoint, bank, wire, market pitch
    for r in stripe_records:
        if r.get("fee"):
            records.append(record(r["id"] + "-fee", "fees_platform", "purchase", r["date"], f"Stripe fee on {r['stripe_txn']}",
                                  r["fee"], 0, "exempt", r["source"]))
    for d in till_days:
        if d["fee"] is not None:
            records.append(record(f"{d['settlement_bank_id']}-fee", "fees_platform", "purchase", d["date"],
                                  f"TillPoint 1.75% fee on £{d['card_total']} card sales {d['date']}", d["fee"], 0, "exempt",
                                  next(l["source"] for l in bank if l["id"] == d["settlement_bank_id"]),
                                  bank_ids=[d["settlement_bank_id"]]))
    for l in bank:
        if not inp(l):
            continue
        if l["category"] == "bank_fee":
            records.append(record(l["id"] + "-fee", "fees_bank", "purchase", l["date"], l["description"], -l["amount"], 0,
                                  "exempt", l["source"], bank_ids=[l["id"]]))
        elif l["category"] == "export":
            m = re.search(r"LESS ([\d.]+) FEE", l["description"])
            if m:
                records.append(record(l["id"] + "-fee", "fees_bank", "purchase", l["date"],
                                      f"International receipt fee deducted: {l['description']}", D(m.group(1)), 0,
                                      "exempt", l["source"], bank_ids=[l["id"]]))

    # ---- receipts vs card statement (5678) and debit card lines (1234)
    receipts = load_receipts() + tuple(extra_receipts)
    stmt = list(load_card_statements())
    debit = [l for l in bank if l["category"] == "debit_card"]
    used = set()
    for i, r in enumerate(receipts):
        name = r["file"].split("/")[-1]
        if r["problems"]:
            if "date" in r["problems"] or not isinstance(r["date"], dt.date) or start <= r["date"] <= end:
                flags.append(flag(f"flag-rcpt-{name}", "medium", f"Receipt {name} could not be read reliably", None,
                                  r["date"] if isinstance(r["date"], dt.date) else None, None,
                                  f"Read by {r['method']}; checked net + VAT = total and VAT = rate x net",
                                  "; ".join(r["problems"]), f"Fiona: please key {name} by hand; no VAT has been claimed for it.",
                                  "Fiona", [{"file": r["file"], "page": 1}]))
            continue
        if not (start <= r["date"] <= end):
            continue
        rid = f"{P}-rcpt-{name.rsplit('.', 1)[0]}"
        rate = f"{r['rate']}%" if r["rate"] is not None else ("20%" if r["vat"] else "0%")
        pool = [("personal", l) for l in bank if l["category"] == "other" and l["amount"] < 0] if r["personal"] else \
               [("card", s) for s in stmt] + [("debit", l) for l in debit]
        hit = None
        for kind, c in pool:
            amt = c["amount"] if kind == "card" else -c["amount"]
            lag = (c["date"] - r["date"]).days
            ok = (0 <= lag <= 45) if kind == "personal" else (0 <= lag <= 3)
            if c["id"] not in used and amt == r["total"] and ok:
                hit = (kind, c)
                break
        if hit:
            used.add(hit[1]["id"])
        else:
            flags.append(flag(f"flag-rcpt-unpaid-{name}", "medium", f"Receipt {name} not found on bank or card", r["total"],
                              r["date"], None, "Looked for the same total within 3 days on card statement and debit card lines",
                              "No matching payment", f"Maya: how was {r['merchant']} £{r['total']} on {r['date']} paid? Cash, or a personal card?",
                              "Maya", [{"file": r["file"], "page": 1}]))
        cat = "director_reimbursed" if r["personal"] else "card_receipt"
        records.append(record(rid, cat, "purchase", r["date"], f"{r['merchant']} receipt ({r['method']})", r["net"], r["vat"],
                              rate, {"file": r["file"], "page": 1}, paid_via=hit[0] if hit else None,
                              paid_ref=hit[1]["id"] if hit else None, bank_ids=[hit[1]["id"]] if hit and hit[0] != "card" else [],
                              read_by=r["method"], from_inbox=bool(r.get("from_inbox"))))
    for l in debit:
        if inp(l) and l["id"] not in used:
            why = next((v for k, v in NO_RECEIPT_EXEMPT.items() if k in l["description"]), None)
            if why:
                records.append(record(l["id"] + "-exempt", "fees_market", "purchase", l["date"], f"{l['description']}: {why}",
                                      -l["amount"], 0, "exempt", l["source"], bank_ids=[l["id"]]))
            else:
                flags.append(flag(f"flag-{l['id']}", "medium", "Debit card spend with no receipt", -l["amount"], l["date"], l["id"],
                                  "Looked for a receipt with the same total up to 3 days earlier", "None found; no VAT claimed, not in Box 7",
                                  f"Maya: please send the receipt for {l['description']} £{-l['amount']} on {l['date']}.", "Maya", [l["source"]]))
    for s in stmt:
        if start <= s["date"] <= end and s["id"] not in used:
            flags.append(flag(f"flag-{s['id']}", "medium", "Credit card spend with no receipt", s["amount"], s["date"], None,
                              "Looked for a receipt with the same total up to 3 days earlier", "None found; no VAT claimed, not in Box 7",
                              f"Maya: please send the receipt for {s['merchant']} £{s['amount']} on {s['date']} (card 5678).", "Maya", [s["source"]]))
    return records, flags
