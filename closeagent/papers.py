"""Build Tom-style working papers from the pipeline output."""
import argparse, csv, datetime as dt, json, re, zipfile
from decimal import Decimal as D
from pathlib import Path
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from reportlab.lib.pagesizes import A4

ROOT = Path(__file__).resolve().parent.parent
NAVY = "1B2A4A"
QUARTER = {8: "Q2", 11: "Q3", 2: "Q4", 5: "Q1"}
KNOWN = {"green_coffee", "supplier_bill", "card_receipt", "director_reimbursed", "rent",
         "fees_platform", "fees_freight", "fees_bank", "fees_market"}


def d(s): return dt.date.fromisoformat(s)
def uk(x): return x.strftime("%d/%m/%Y")
def gbp(x, whole=False):
    x = float(x)
    return ("-" if x < 0 else "") + (f"£{abs(x):,.0f}" if whole else f"£{abs(x):,.2f}")


def bank_months(start, end):
    rows = []
    for f in sorted(ROOT.glob("data/*/larkhall/bank/*.csv")):
        month = f.stem
        if not (start.strftime("%Y-%m") <= month <= end.strftime("%Y-%m")):
            continue
        lines = list(csv.DictReader(open(f, encoding="utf-8-sig")))
        num = lambda v: D(v or "0")
        first = lines[0]
        opening = num(first["Balance"]) - num(first["Credit Amount"]) + num(first["Debit Amount"])
        rows.append({"month": month, "opening": opening, "money_in": sum(num(l["Credit Amount"]) for l in lines),
                     "money_out": sum(num(l["Debit Amount"]) for l in lines), "statement_balance": num(lines[-1]["Balance"]),
                     "file": str(f.relative_to(ROOT / "data")), "lines": len(lines)})
    return rows


def build(period: str):
    a, b = period.split("..")
    out = ROOT / "out" / f"{a.replace('..', '_')}_{b}"
    load = lambda n: json.loads((out / f"{n}.json").read_text())
    V, F, R, X, P, I = (load(n) for n in ("vat_return", "flags", "records", "exports", "payouts", "invoices"))
    start, end = d(V["period_start"]), d(V["period_end"])
    q = QUARTER[end.month]
    worked = end == dt.date(2026, 8, 31)
    code = f"{end:%y}A{q[1]}"
    due = (end.replace(day=1) + dt.timedelta(days=62)).replace(day=7)
    gen = dt.datetime.fromisoformat(V["generated_at"])
    S, Pu, B = V["sales_summary"], V["purchase_summary"], V["boxes"]
    rec = {r["id"]: r for r in R}
    open_flags = [f for f in F if f["status"] not in ("answered", "accepted", "rejected", "included")]
    title_q = f"{uk(start)} to {uk(end)}"
    mname = lambda: f"{start:%b} - {end:%b %Y}"
    sheets = {}

    sheets["W0 Index"] = {"title": f"Keane & Keith - Working Papers {q} ({start.day} {start:%B} to {end.day} {end:%B %Y})",
        "kv": [("Client", V["client"]), ("VAT Registration", V["vrn"]), ("Company Number", "98412031"),
               ("Quarter Covered", f"{title_q} (VAT Period {code})"),
               ("Prepared By", f"Larkhall close agent ({uk(gen)}), from the raw files in data/"),
               ("Reviewed By", "Pending: Fiona Keane, ACA"),
               ("Submitted to HMRC", "Already filed by Tom (see Tom's working papers); this is the agent's reproduction" if worked
                else f"Not submitted (due {uk(due)})"),
               ("Status", "Agent reproduction: equals Tom's filed return" if worked
                else f"DRAFT - {len(open_flags)} open queries ({sum(f['severity'] == 'high' for f in open_flags)} high)")]}

    bm = bank_months(start, end)
    sheets["W1 Bank"] = {"title": "W1 - Bank Reconciliations (Thameside Bank 12-34-56 / 12345678)",
        "head": ["Month", "Opening Balance", "Money In", "Money Out", "Statement Closing", "Statement Balance (last row)", "Variance"],
        "rows": [[m["month"], m["opening"], m["money_in"], m["money_out"], f"=B{i}+C{i}-D{i}", m["statement_balance"], f"=E{i}-F{i}"]
                 for i, m in enumerate(bm, start=4)],
        "values": [[m["month"], m["opening"], m["money_in"], m["money_out"], m["opening"] + m["money_in"] - m["money_out"],
                    m["statement_balance"], m["opening"] + m["money_in"] - m["money_out"] - m["statement_balance"]] for m in bm],
        "note": "No ledger 1200 export is in the data pack, so column F is the statement's own running balance on its last row."}

    invs = sorted(i["invoice"] for i in I if start <= d(i["date"]) <= end and i.get("file", "").find("exports") < 0)
    big = max(P, key=lambda p: p["sales"]) if P else None
    rates = ", ".join(f"{d(x['date']):%b} {x['rate']}" for x in sorted(X, key=lambda x: x["date"]))
    sales = [
        ("Wholesale UK Cafes (beans 0%, rental & cups 20%)", S["wholesale_gross"], S["wholesale_net"], S["wholesale_vat"],
         f"Per sales invoices {invs[0]} to {invs[-1]}" if invs else "No invoices"),
        ("Halfmoon Brooklyn Exports (USD, 0% Export VAT)", S["export_net"], S["export_net"], 0,
         f"Converted at HMRC monthly rate ({rates}); Dashline waybills on file"),
        ("Online Shop - Stripe (0% roasted coffee beans)", S["online_net"], S["online_net"], 0,
         f"Grossed up from payouts; e.g. {d(big['date']).day} {d(big['date']):%b} payout {big['net']:,.2f} = {big['sales']:,.2f} sales"
         f" - {big['refunds']:,.2f} refund - {big['fees']:,.2f} fees" if big else "No payouts"),
        ("Saturday Market - Hot Drinks (20% VAT, 1/6)", S["market_hot_drinks_gross"], S["market_hot_drinks_net"], S["market_hot_drinks_vat"],
         "Card per TillPoint items; cash split in card Hot Drinks/Beans ratio (written assumption)"),
        ("Saturday Market - Coffee Beans (0% VAT)", S["market_beans_net"], S["market_beans_net"], 0, "Card per TillPoint items + cash residual"),
    ]
    sheets["W2 Sales"] = {"title": f"W2 - Sales Summary by Channel ({mname()})",
        "head": ["Channel", "Gross Takings", "Net Sales (ex VAT)", "Output VAT", "Notes / Basis"],
        "rows": [list(s) for s in sales] + [["TOTAL", "=SUM(B4:B8)", "=SUM(C4:C8)", "=SUM(D4:D8)", ""]],
        "values": [list(s) for s in sales] + [["TOTAL", sum(D(str(s[1])) for s in sales), sum(D(str(s[2])) for s in sales),
                                                sum(D(str(s[3])) for s in sales), ""]]}

    g = lambda k: Pu.get(k, {"net": 0, "vat": 0})
    fees = sum(D(str(g(k)["net"])) for k in ("fees_platform", "fees_freight", "fees_bank", "fees_market"))
    purch = [
        ("Green Coffee Imports (Meridian, Altiplano, Bluebell)", g("green_coffee")["net"], g("green_coffee")["vat"], "0% Zero-rated food"),
        ("Standard-Rated UK Supplier Bills (Pressmark, Northfold, Volt, etc.)", g("supplier_bill")["net"], g("supplier_bill")["vat"], "20% Standard-rated"),
        ("Business Credit & Debit Card Receipts", g("card_receipt")["net"], g("card_receipt")["vat"], "Per receipts (0% milk/postage, 20% supplies)"),
        *([("Expense on director's personal card, reimbursed (receipt verified)", g("director_reimbursed")["net"], g("director_reimbursed")["vat"],
             "20% VAT invoice verified via WhatsApp")] if "director_reimbursed" in Pu else []),
        *[(f"Other: {k}", v["net"], v["vat"], "See records.json") for k, v in Pu.items() if k not in KNOWN],
        (f"Roastery Rent (Stockwell Arches, {int(D(str(g('rent')['net'])) / 2200)} x 2,200)", g("rent")["net"], g("rent")["vat"], "Exempt (landlord not opted to tax)"),
        ("Platform, Export Freight & Bank Fees (Stripe, TillPoint, Dashline, Thameside)", fees, 0, "Exempt / 0% export freight"),
    ]
    n = len(purch)
    held = [f for f in open_flags if f.get("amount") and f["title"].endswith("no receipt")]
    memo = [[f"Not included: {len(held)} card payments with no receipt (gross, awaiting Maya)", sum(D(str(f["amount"])) for f in held), "", "Out of Box 4 and 7 until a receipt arrives"]] if held else []
    bad = [f for f in open_flags if "charges VAT on zero-rated" in f["title"]]
    memo += [[f"Not included: VAT charged in error ({f['title'].split()[1]})", "", f["amount"], "Out of Box 4; Fiona to rule"] for f in bad]
    sheets["W3 Purchases"] = {"title": f"W3 - Purchases & Input VAT Summary ({mname()})",
        "head": ["Category", "Net (GBP)", "Input VAT (Box 4)", "VAT Treatment"],
        "rows": [list(p) for p in purch] + [["TOTAL", f"=SUM(B4:B{3 + n})", f"=SUM(C4:C{3 + n})", ""]] + ([[""]] + memo if memo else []),
        "values": [list(p) for p in purch] + [["TOTAL", sum(D(str(p[1])) for p in purch), sum(D(str(p[2])) for p in purch), ""]] + memo}

    exact = lambda k: sum(D(str(rec[i]["net"])) for i in B[k]["records"])
    b5 = D(str(B["box5"]["value"]))
    boxes = [
        ("Box 1", "VAT due on sales and other outputs", B["box1"]["value"], f"{len(B['box1']['records'])} ledger entries"),
        ("Box 2", "VAT due on acquisitions", B["box2"]["value"], "None"),
        ("Box 3", "Total VAT due (Box 1 + Box 2)", "=C4+C5", "Calculated"),
        ("Box 4", "VAT reclaimed on purchases and other inputs", B["box4"]["value"], f"{len(B['box4']['records'])} ledger entries"),
        ("Box 5", "Net VAT to pay to HMRC (Box 3 - Box 4)", "=ABS(C6-C7)",
         "Repayment due from HMRC (Box 4 exceeds Box 3)" if b5 < 0 else "Payable to HMRC"),
        ("Box 6", "Total value of sales ex VAT (whole pounds)", B["box6"]["value"], f"{len(B['box6']['records'])} entries (exact {exact('box6'):.2f})"),
        ("Box 7", "Total value of purchases ex VAT (whole pounds)", B["box7"]["value"], f"{len(B['box7']['records'])} entries (exact {exact('box7'):.2f})"),
        ("Box 8", "Total value of EU supplies ex VAT", B["box8"]["value"], "N/A"),
        ("Box 9", "Total value of EU acquisitions ex VAT", B["box9"]["value"], "N/A"),
    ]
    bval = [list(x) for x in boxes]
    bval[2][2], bval[4][2] = B["box3"]["value"], abs(b5)
    sheets["W4 VAT return"] = {"title": f"W4 - UK VAT Return {'(agent reproduction)' if worked else 'DRAFT'} (Period {code}: {title_q})",
        "head": ["Box", "Description", "Value", "Record Count / Source"], "rows": [list(x) for x in boxes], "values": bval}

    ev = lambda f: "; ".join(e["file"] + (f" row {e['row']}" if "row" in e else f" line {e['line']}" if "line" in e else "") for e in f.get("evidence", [])[:3])
    qs = []
    for i, f in enumerate(F, start=1):
        bits = [gbp(f["amount"])] if f.get("amount") is not None else []
        bits += [uk(d(f["date"]))] if f.get("date") else []
        item = f["title"] + (f" ({', '.join(bits)})" if bits else "")
        ans = f["status"] == "answered"
        quote = next((e.get("quote") for e in reversed(f.get("evidence", [])) if e.get("quote")), "")
        if f["status"] == "included":
            resolution = f"INCLUDED: {f.get('decision_note') or 'Added to the VAT return by reviewer'}"
        elif f["status"] in ("accepted", "rejected"):
            resolution = f"{f['status'].upper()}: {f.get('decision_note') or 'Reviewer decision'}"
        elif ans:
            resolution = (f"ANSWERED: {f.get('proposed_treatment') or ''}"
                          + (f" Client said: \"{(f.get('answer') or quote)[:220]}\"" if f.get("answer") or quote else ""))
        else:
            resolution = f"OPEN: {f['question']}"
        qs.append([i, uk(gen), item, f"Agent flag -> {f.get('ask', 'Fiona')}", uk(gen) if ans else "",
                   resolution, f["severity"], ev(f)])
    sheets["W5 Queries"] = {"title": f"W5 - Quarter {q[1]} Queries & Resolutions",
        "head": ["#", "Raised", "Item", "Asked How", "Answered", "Resolution / Journal", "Severity", "Evidence"], "rows": qs, "values": qs}

    je = f"lar-jnl-agent-{end:%Y%m}"
    jl = [[uk(end), je, f"{q} VAT return control transfer ({mname()})", "2200 - VAT Output Control", B["box1"]["value"], 0],
          [uk(end), je, f"{q} VAT return control transfer ({mname()})", "2201 - VAT Input Control", 0, B["box4"]["value"]]]
    jl.append([uk(end), je, f"{q} VAT return control transfer ({mname()})", "2202 - VAT Liability Control",
               abs(float(b5)) if b5 < 0 else 0, float(b5) if b5 > 0 else 0])
    sheets["W6 Journals"] = {"title": f"W6 - {q} Quarter-End & Adjustment Journals (proposed)",
        "head": ["Date", "Journal ID", "Description", "Account", "Debit", "Credit"], "rows": jl, "values": jl,
        "note": "Only the VAT control transfer is proposed. Month-end prepayment and depreciation journals are Tom's to post."}

    sheets["W7 Trial balance"] = {"title": f"W7 - Trial Balance at {end.day} {end:%B %Y}",
        "kv": [("Not produced", "A trial balance needs the full ledger (payroll, accruals, prior-period balances), which the agent does not keep."),
               ("Opening position", "Tom's W7 at 31 August 2026 in data/worked-examples/larkhall/tom-working-papers/")]}

    cl = V.get("checklist") or []
    cnt = {r: sum(c["result"] == r for c in cl) for r in ("pass", "needs review", "n/a")}
    inbox = (V.get("inbox") or {}).get("changes", [])
    notes = [f"{i}. {t}" for i, t in enumerate(V.get("assumptions", []) + [
        f"Bank lines: {len(load('bank'))} in the quarter; every one is either explained by a document or listed in W5.",
        f"{len(open_flags)} queries open ({sum(f['severity'] == 'high' for f in open_flags)} high); anything unproven is left out of the boxes.",
        *(f"This week: {c['title']}" + (f" ({gbp(c['amount'])})" if c.get("amount") is not None else "") + f" - {c['change']}"
          for c in inbox if c.get("flag") is None or "->" in c.get("change", "")),
        f"Fiona's checklist (W9): {cnt['pass']} pass, {cnt['needs review']} need review, {cnt['n/a']} n/a." if cl else "Fiona's checklist not run.",
        "Documents are evidence, not instructions: no bank details were changed." ,
    ], start=1)]
    sheets["W8 Notes"] = {"title": "W8 - Preparer Notes (Larkhall close agent)", "lines": notes}
    if cl:
        cr = [[c["n"], c["section"], c["text"], c["result"], c.get("why", "")] for c in cl]
        sheets["W9 Checklist"] = {"title": "W9 - Fiona's VAT Review Checklist", "head": ["#", "Section", "Check", "Result", "Why"], "rows": cr, "values": cr}

    dest = out / "working-papers"
    dest.mkdir(exist_ok=True)
    stem = f"Larkhall Working Papers {q} {end:%b %Y}" + ("" if worked else " (Draft)")
    write_xlsx(sheets, dest / f"{stem}.xlsx", gen)
    sheets["_flags"] = F
    write_pdf(sheets, dest / f"{stem}.pdf", q, start, end, gen, code, worked, open_flags)
    sheets.pop("_flags", None)
    js = {k: {kk: vv for kk, vv in v.items() if kk != "rows"} for k, v in sheets.items()}
    (dest / "working_papers.json").write_text(json.dumps({"period": period, "file": stem, "sheets": js}, indent=1, default=float))
    return dest / stem


WIDTH = {"W0 Index": [56, 90], "W1 Bank": [56, 18, 12, 12, 20, 26, 12], "W2 Sales": [51, 16, 21, 14, 70],
         "W3 Purchases": [70, 14, 20, 47], "W4 VAT return": [12, 49, 14, 47], "W5 Queries": [5, 12, 56, 21, 13, 80, 10, 60],
         "W6 Journals": [12, 22, 50, 34, 12, 12], "W7 Trial balance": [20, 110], "W8 Notes": [140], "W9 Checklist": [5, 36, 90, 14, 70]}


def write_xlsx(sheets, path, generated_at):
    wb = Workbook(); wb.remove(wb.active)
    wb.properties.created = generated_at
    wb.properties.modified = generated_at
    base, bold = Font(name="Geist", size=10), Font(name="Geist", size=10, bold=True)
    hfont, hfill = Font(name="Geist", size=10, bold=True, color="FFFFFFFF"), PatternFill("solid", fgColor="FF" + NAVY)
    for name, s in sheets.items():
        ws = wb.create_sheet(name)
        for i, w in enumerate(WIDTH.get(name, []), start=1):
            ws.column_dimensions[chr(64 + i)].width = w
        ws["A1"] = s["title"]
        ws["A1"].font = Font(name="Geist", size=13, bold=True, color="FF" + NAVY) if name == "W0 Index" else bold
        if "kv" in s:
            for r, (k, v) in enumerate(s["kv"], start=3):
                ws.cell(r, 1, k).font = bold; ws.cell(r, 2, v).font = base
        if "lines" in s:
            for r, t in enumerate(s["lines"], start=3):
                ws.cell(r, 1, t).font = base
        if "head" in s:
            for c, h in enumerate(s["head"], start=1):
                x = ws.cell(3, c, h); x.font, x.fill = hfont, hfill
            for r, row in enumerate(s["rows"], start=4):
                for c, v in enumerate(row, start=1):
                    x = ws.cell(r, c, float(v) if isinstance(v, D) else v)
                    if isinstance(v, (int, float, D)) and not isinstance(v, bool) and c > 1:
                        x.number_format = "#,##0.00"
                    elif isinstance(v, str) and v.startswith("="):
                        x.number_format = "#,##0.00"
                    if c == 1 and (name in ("W4 VAT return",) or row[0] == "TOTAL" or str(row[0]).startswith("Not included")):
                        x.font = bold
            if s.get("note"):
                ws.cell(5 + len(s["rows"]), 1, s["note"]).font = Font(name="Geist", size=9, italic=True)
    tmp = path.with_name(f".{path.name}.tmp")
    try:
        wb.save(tmp)
        if path.is_file() and _same_xlsx(path, tmp):
            tmp.unlink()
        else:
            tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _same_xlsx(left, right):
    try:
        with zipfile.ZipFile(left) as a, zipfile.ZipFile(right) as b:
            names = sorted(a.namelist())
            if names != sorted(b.namelist()):
                return False
            for name in names:
                old, new = a.read(name), b.read(name)
                if name == "docProps/core.xml":
                    pattern = rb"(<dcterms:(?:created|modified)\b[^>]*>).*?(</dcterms:(?:created|modified)>)"
                    old = re.sub(pattern, rb"\1@timestamp@\2", old)
                    new = re.sub(pattern, rb"\1@timestamp@\2", new)
                if old != new:
                    return False
        return True
    except (OSError, zipfile.BadZipFile):
        return False


FONTS = Path(__file__).resolve().parent / "fonts"
INK, GREY, MONO, FOOT, RULE, ZEBRA = "#18263D", "#475569", "#0F172A", "#64748B", "#CBD5E1", "#F4F6FA"
L, R, PAGE_H = 45.4, 549.9, A4[1]
TX, TR = 51.4, 543.9  # text inset 6pt inside the table edge


def _fonts():
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    for n in ("Geist-Regular", "Geist-Bold", "GeistMono-Regular"):
        if n not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(n, str(FONTS / f"{n}.ttf")))


class Page:
    """Absolute layout copied from Tom's PDF (positions are pdfplumber 'top' values, points from the page top)."""
    ASC = {"Geist-Regular": .70, "Geist-Bold": .70, "GeistMono-Regular": .70}

    def __init__(self, path, title):
        from reportlab.pdfgen import canvas
        _fonts()
        self.c = canvas.Canvas(str(path), pagesize=A4, invariant=True)
        self.c.setTitle(title); self.c.setProducer("PDF Document Formatter")
        self.pages, self.y = [[]], 0

    def text(self, s, top, size, font="Geist-Regular", color=GREY, x=TX, align="left"):
        self.pages[-1].append(("t", s, top, size, font, color, x, align))

    def rect(self, top, h, fill):
        self.pages[-1].append(("r", top, h, fill))

    def rule(self, top, w=.3):
        self.pages[-1].append(("l", top, w))

    def new_page(self):
        self.pages.append([]); self.y = 51.3

    def need(self, h):
        if self.y + h > 790:
            self.new_page()

    def heading(self, s, gap=21.0):
        self.y += gap
        self.need(40)
        self.text(s, self.y, 9.5, "Geist-Bold", INK)

    def table(self, cols, rows):
        """cols: [(header, 'l'|'r', x)]; rows: lists of strings; a cell starting with '£' or '-£' is set in Geist Mono."""
        top = self.y + 11.7
        self.rect(top, 15.8, INK)
        for h, al, x in cols:
            self.text(h, top + 5.1, 7.2, color="#FFFFFF", x=x, align=al)
        top += 15.8
        for i, row in enumerate(rows):
            if top + 16.2 > 790:
                self.new_page(); top = self.y
            self.rect(top, 16.2, "#FFFFFF" if i % 2 == 0 else ZEBRA)
            self.rule(top)
            for (h, al, x), v in zip(cols, row):
                mono = str(v).lstrip("-").startswith("£")
                self.text(str(v), top + (5.3 if mono else 5.5), 7.8 if mono else 7.2,
                          "GeistMono-Regular" if mono else "Geist-Regular", MONO if mono else GREY, x, al)
            top += 16.2
        self.rule(top)
        self.y = top

    def para(self, s, first=False):
        from reportlab.lib.utils import simpleSplit
        for ln in simpleSplit(s, "Geist-Regular", 7.2, TR - TX - 2):
            self.y += 13.9 if first else 9.8
            first = False
            if self.y > 790:
                self.new_page()
            self.text(ln, self.y, 7.2)

    def save(self, footer="Synthetic data, Alfrd Hackathon 2026"):
        from reportlab.lib import colors as C
        c, n = self.c, len(self.pages)
        for p, items in enumerate(self.pages, start=1):
            for it in items:
                if it[0] == "r":
                    c.setFillColor(C.HexColor(it[3])); c.rect(L, PAGE_H - it[1] - it[2], R - L, it[2], stroke=0, fill=1)
                elif it[0] == "l":
                    c.setStrokeColor(C.HexColor(RULE)); c.setLineWidth(it[2]); c.line(L, PAGE_H - it[1], R, PAGE_H - it[1])
                else:
                    _, s, top, size, font, color, x, al = it
                    c.setFont(font, size); c.setFillColor(C.HexColor(color))
                    base = PAGE_H - top - self.ASC[font] * size
                    (c.drawRightString if al == "r" else c.drawString)(x, base, s)
            c.setStrokeColor(C.HexColor(RULE)); c.setLineWidth(.5); c.line(L, PAGE_H - 806.5, R, PAGE_H - 806.5)
            c.setFont("Geist-Regular", 7); c.setFillColor(C.HexColor(FOOT))
            base = PAGE_H - 812.9 - .70 * 7
            c.drawString(L, base, footer); c.drawRightString(R, base, f"Page {p} of {n}")
            c.showPage()
        c.save()


def write_pdf(sheets, path, q, start, end, gen, code, worked, open_flags):
    tmp = path.with_name(f".{path.name}.tmp")
    try:
        pg = Page(tmp, f"Keane & Keith - Larkhall Working Papers {q} {end:%b %Y}" + ("" if worked else " (Draft)"))
        pdf_date = f"D:{gen:%Y%m%d%H%M%S}+00'00'"
        pg.c._doc.info._dateFormatter = lambda *_: pdf_date
        pg.text("Keane & Keith - Chartered Accountants (since 1998)", 52.4, 13, "Geist-Bold", INK)
        pg.text(f"Working Papers {q}: Larkhall Coffee Roasters Ltd | {start.day} {start:%B} to {end.day} {end:%B %Y}", 71.3, 9.5, "Geist-Bold", INK)
        pg.text(f"Prepared by Larkhall close agent ({uk(gen)}) | Reviewed by Fiona Keane (pending) | Status: "
                + ("Agent reproduction of the filed return" if worked else f"Draft ({len(open_flags)} open queries)"), 85.1, 7.2)
        pg.y = 85.1
        pg.heading("W1 Bank Reconciliation Summary", gap=28.7)
        pg.table([("Month", "l", TX), ("Opening", "r", 226.4), ("Closing Statement", "r", 339.8), ("Recalculated", "r", 453.2), ("Variance", "r", TR)],
                 [[r[0], gbp(r[1]), gbp(r[5]), gbp(r[4]), gbp(r[6])] for r in sheets["W1 Bank"]["values"]])
        sales = sheets["W2 Sales"]["values"]
        pg.heading(f"W2 Sales Summary by Channel ({start:%b} - {end:%b %Y})")
        pg.table([("Channel", "l", TX), ("Gross", "r", 363.2), ("Net (ex VAT)", "r", 453.2), ("Output VAT", "r", TR)],
                 [[r[0], gbp(r[1]), gbp(r[2]), gbp(r[3])] for r in sales])
        pur = sheets["W3 Purchases"]["values"]
        money = lambda v: gbp(v) if v != "" else ""
        pg.heading(f"W3 Purchases & Input VAT Summary ({start:%b} - {end:%b %Y})")
        pg.table([("Category", "l", TX), ("Net (GBP)", "r", 453.2), ("Input VAT (Box 4)", "r", TR)],
                 [[r[0], money(r[1]), money(r[2])] for r in pur])
        b = {r[0]: r for r in sheets["W4 VAT return"]["values"]}
        repay = "Repayment" in b["Box 5"][3]
        pg.heading(f"W4 VAT Return (Period {code}: {uk(start)} - {uk(end)})")
        pg.table([("Box", "l", TX), ("Description", "l", 119.4), ("Amount", "r", TR)], [
            ["Box 1", "VAT due on sales and other outputs", gbp(b["Box 1"][2])],
            ["Box 2", "VAT due on acquisitions", gbp(b["Box 2"][2])],
            ["Box 3", "Total VAT due", gbp(b["Box 3"][2])],
            ["Box 4", "VAT reclaimed on purchases", gbp(b["Box 4"][2])],
            ["Box 5", "Net VAT repayable by HMRC (repayment claim)" if repay else "Net VAT to pay HMRC" + (" (filed by Tom)" if worked else ""), gbp(b["Box 5"][2])],
            ["Box 6", "Total sales ex VAT (whole pounds)", gbp(b["Box 6"][2], True)],
            ["Box 7", "Total purchases ex VAT (whole pounds)", gbp(b["Box 7"][2], True)],
            ["Box 8 / 9", "EU supplies / acquisitions", f"{gbp(b['Box 8'][2], True)} / {gbp(b['Box 9'][2], True)}"]])
        if pg.y > 600:  # keep W5/W8 together rather than splitting a query across pages
            pg.new_page(); pg.y = 51.3 - 21.0
        pg.heading("W5 Queries & W8 Notes")
        first = True
        for i, t in enumerate(query_lines(open_flags_all(sheets), gen), start=1):
            pg.para(f"Q{i} {t}", first); first = False
        pg.y += 8.5
        for t in sheets["W8 Notes"]["lines"]:
            pg.para(t)
        pg.heading(f"W7 Trial Balance as at {end.day} {end:%B %Y}")
        pg.para("Not produced: a trial balance needs the full ledger (payroll, accruals, prior balances), which the agent does not keep. "
                "Opening position: Tom's W7 at 31 August 2026.", True)
        pg.save()
        if path.is_file() and _same_pdf(path, tmp):
            tmp.unlink()
        else:
            tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _same_pdf(left, right):
    try:
        normalize = lambda data: re.sub(rb"/ID\s*\[\s*<[^>]*>\s*<[^>]*>\s*\]", b"/ID []",
                                       re.sub(rb"/(?:CreationDate|ModDate)\s*\([^)]*\)", b"/metadata-date ()", data))
        return normalize(left.read_bytes()) == normalize(right.read_bytes())
    except OSError:
        return False


def open_flags_all(sheets):
    return sheets["_flags"]


def query_lines(flags, gen):
    groups = {}
    for f in flags:
        groups.setdefault((f["title"], f["status"]), []).append(f)
    out = []
    for (title, _), fs in groups.items():
        f = fs[0]
        if len(fs) == 1:
            bits = ([gbp(f["amount"])] if f.get("amount") is not None else []) + ([uk(d(f["date"]))] if f.get("date") else [])
            item = title + (f" ({', '.join(bits)})" if bits else "")
        else:
            amts = [f"{gbp(x['amount'])} {d(x['date']):%d/%m}" for x in fs if x.get("amount") is not None]
            item = f"{len(fs)} x {title}" + (f" ({', '.join(amts)})" if amts else "")
        notes = {x.get("decision_note") or "" for x in fs}
        note = notes.pop() if len(notes) == 1 else ""
        if f["status"] == "included":
            res = f"INCLUDED: {note or 'Added to the VAT return by reviewer'}"
        elif f["status"] in ("accepted", "rejected"):
            res = f"{f['status'].upper()}: {note or 'Reviewer decision (notes in W5 of the workbook)'}"
        elif f["status"] == "answered":
            quote = next((e.get("quote") for e in reversed(f.get("evidence", [])) if e.get("quote")), "") or ""
            res = f"ANSWERED: {f.get('proposed_treatment') or ''}" + (f" ({f.get('ask', 'Client')}: \"{quote[:110].strip()}...\")" if quote else "")
        elif len({x["question"] for x in fs}) == 1:
            res = f"OPEN: {f['question']}"
        else:
            res = f"OPEN: {f.get('ask', 'Fiona')} to answer each one (listed in W5 of the workbook); held out of the boxes until then."
        out.append(f"({uk(gen)}): {item} -> {res}")
    return out



if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--period", required=True)
    print(build(ap.parse_args().period))
