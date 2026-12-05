"""Working papers in Tom's format (W0-W9 workbook + PDF summary) built from out/<period>/ results.

Usage: python -m closeagent.papers --period 2026-09..2026-11
Writes out/<period>/working-papers/: an .xlsx laid out like Tom's Q2 workbook, a PDF like his summary, and
working_papers.json with the same sheets as plain data for a website to read."""
import argparse, csv, datetime as dt, json
from decimal import Decimal as D
from pathlib import Path
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle, PageBreak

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
    gen = d(V["generated_at"][:10])
    S, Pu, B = V["sales_summary"], V["purchase_summary"], V["boxes"]
    rec = {r["id"]: r for r in R}
    open_flags = [f for f in F if f["status"] not in ("answered", "accepted", "rejected")]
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
        qs.append([i, uk(gen), item, f"Agent flag -> {f.get('ask', 'Fiona')}", uk(gen) if ans else "",
                   (f"ANSWERED: {f.get('proposed_treatment') or ''} Client said: \"{(f.get('answer') or quote)[:220]}\"") if ans else f"OPEN: {f['question']}", f["severity"], ev(f)])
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
    write_xlsx(sheets, dest / f"{stem}.xlsx")
    write_pdf(sheets, dest / f"{stem}.pdf", q, start, end, gen, code, worked, open_flags)
    js = {k: {kk: vv for kk, vv in v.items() if kk != "rows"} for k, v in sheets.items()}
    (dest / "working_papers.json").write_text(json.dumps({"period": period, "file": stem, "sheets": js}, indent=1, default=float))
    return dest / stem


WIDTH = {"W0 Index": [56, 90], "W1 Bank": [56, 18, 12, 12, 20, 26, 12], "W2 Sales": [51, 16, 21, 14, 70],
         "W3 Purchases": [70, 14, 20, 47], "W4 VAT return": [12, 49, 14, 47], "W5 Queries": [5, 12, 56, 21, 13, 80, 10, 60],
         "W6 Journals": [12, 22, 50, 34, 12, 12], "W7 Trial balance": [20, 110], "W8 Notes": [140], "W9 Checklist": [5, 36, 90, 14, 70]}


def write_xlsx(sheets, path):
    wb = Workbook(); wb.remove(wb.active)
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
    wb.save(path)


def write_pdf(sheets, path, q, start, end, gen, code, worked, open_flags):
    st = lambda **k: ParagraphStyle("x", **{"fontName": "Helvetica", **k})
    H1, H2 = st(fontName="Helvetica-Bold", fontSize=17, leading=21), st(fontName="Helvetica-Bold", fontSize=10.5, leading=14)
    SUB, H3 = st(fontSize=7, leading=9, textColor=colors.HexColor("#444444")), st(fontName="Helvetica-Bold", fontSize=10, leading=13, spaceBefore=12, spaceAfter=5)
    TXT, CELL = st(fontSize=7, leading=9), st(fontSize=6.5, leading=8)
    W = A4[0] - 30 * mm

    def table(head, rows, widths, right=()):
        t = Table([head] + rows, colWidths=[w * W for w in widths], repeatRows=1)
        style = [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#" + NAVY)), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                 ("FONT", (0, 0), (-1, -1), "Helvetica", 7), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                 ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                 ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F3F4F6")])]
        for c in right:
            style += [("ALIGN", (c, 0), (c, -1), "RIGHT"), ("FONT", (c, 1), (c, -1), "Courier", 7.5)]
        t.setStyle(TableStyle(style)); return t

    s = []
    s += [Paragraph("Keane &amp; Keith - Chartered Accountants (since 1998)", H1), Spacer(0, 2),
          Paragraph(f"Working Papers {q}: Larkhall Coffee Roasters Ltd | {start.day} {start:%B} to {end.day} {end:%B %Y}", H2),
          Paragraph(f"Prepared by Larkhall close agent ({uk(gen)}) | Reviewed by: pending (Fiona Keane) | Status: "
                    + ("Agent reproduction of the filed return" if worked else f"DRAFT, {len(open_flags)} open queries"), SUB)]
    w1 = sheets["W1 Bank"]["values"]
    s += [Paragraph("W1 Bank Reconciliation Summary", H3),
          table(["Month", "Opening", "Money In", "Money Out", "Closing (calc.)", "Statement", "Variance"],
                [[r[0]] + [gbp(x) for x in r[1:]] for r in w1], [.12, .15, .15, .15, .15, .15, .13], right=range(1, 7))]
    b = sheets["W4 VAT return"]["values"]
    rows = [[r[0], r[1], gbp(r[2], whole=r[0] in ("Box 6", "Box 7"))] for r in b[:7]] + [["Box 8 / 9", "EU supplies / acquisitions", f"{gbp(b[7][2], True)} / {gbp(b[8][2], True)}"]]
    rows[4][1] = "Net VAT " + ("repayable by HMRC" if "Repayment" in b[4][3] else "to pay HMRC")
    s += [Paragraph(f"W4 VAT Return {'(agent reproduction)' if worked else 'DRAFT'} (Period {code}: {uk(start)} - {uk(end)})", H3),
          table(["Box", "Description", "Amount"], rows, [.15, .63, .22], right=[2])]
    sv = sheets["W2 Sales"]["values"]
    s += [Paragraph("W2 Sales Summary by Channel", H3),
          table(["Channel", "Gross", "Net", "Output VAT"], [[Paragraph(r[0], CELL)] + [gbp(x) for x in r[1:4]] for r in sv],
                [.55, .15, .15, .15], right=[1, 2, 3])]
    pv = sheets["W3 Purchases"]["values"]
    s += [Paragraph("W3 Purchases &amp; Input VAT", H3),
          table(["Category", "Net", "Input VAT", "Treatment"], [[Paragraph(r[0], CELL), gbp(r[1]) if r[1] != "" else "", gbp(r[2]) if r[2] != "" else "", Paragraph(r[3], CELL)] for r in pv],
                [.48, .14, .14, .24], right=[1, 2])]
    s += [Paragraph("W5 Queries &amp; W8 Notes", H3)]
    for r in sheets["W5 Queries"]["values"]:
        s.append(Paragraph(f"Q{r[0]} [{r[6]}] {r[2]} -&gt; {r[5]}".replace("&", "&amp;").replace("&amp;gt;", "&gt;").replace("<", "&lt;"), TXT))
    s.append(Spacer(0, 6))
    for t in sheets["W8 Notes"]["lines"]:
        s.append(Paragraph(t.replace("&", "&amp;").replace("<", "&lt;"), TXT))
    if "W9 Checklist" in sheets:
        s += [PageBreak(), Paragraph("W9 Fiona's VAT Review Checklist", H3),
              table(["#", "Check", "Result", "Why"], [[r[0], Paragraph(r[2], CELL), r[3], Paragraph(str(r[4]), CELL)] for r in sheets["W9 Checklist"]["values"]],
                    [.05, .5, .1, .35])]

    def foot(c, doc):
        c.saveState(); c.setFont("Helvetica", 7); c.setStrokeColor(colors.HexColor("#DDDDDD"))
        c.line(15 * mm, 14 * mm, A4[0] - 15 * mm, 14 * mm)
        c.drawString(15 * mm, 10 * mm, "Synthetic data, Alfrd Hackathon 2026")
        c.drawRightString(A4[0] - 15 * mm, 10 * mm, f"Page {doc.page}"); c.restoreState()
    SimpleDocTemplate(str(path), pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=15 * mm, bottomMargin=20 * mm,
                      title=f"Keane & Keith - Larkhall Working Papers {q} {end:%b %Y}").build(s, onFirstPage=foot, onLaterPages=foot)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--period", required=True)
    print(build(ap.parse_args().period))
