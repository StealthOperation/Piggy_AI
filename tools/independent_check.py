"""Independent re-derivation of the Larkhall VAT figures from the raw data pack.

Does not import closeagent: re-reads Stripe, TillPoint, bank, invoice and bill files with its own parsing and compares
the totals with out/<period>/. Bills listed at the end differ for a known reason (USD bills booked in GBP, VAT charged
in error on zero-rated green coffee, rent booked from the bank line), so they are printed for a human, not failed."""
import csv, glob, json, re, sys, datetime as dt
from decimal import Decimal as D, ROUND_HALF_UP
from zoneinfo import ZoneInfo
import pdfplumber
ROOT = sys.argv[1] if len(sys.argv) > 1 else "."; DATA = ROOT + "/data"
q2 = lambda x: D(x).quantize(D("0.01"), ROUND_HALF_UP)
m = lambda s: D(s.replace("£", "").replace(",", "").replace("$", "").strip() or "0")
QS = {"2026-06_2026-08": ("worked-examples/larkhall", dt.date(2026, 6, 1), dt.date(2026, 8, 31)),
      "2026-09_2026-11": ("clients/larkhall", dt.date(2026, 9, 1), dt.date(2026, 11, 30))}
LON, UTC = ZoneInfo("Europe/London"), ZoneInfo("UTC")
rates = {r["month"]: D(r["USD_per_GBP"]) for r in csv.DictReader(open(DATA + "/reference/exchange_rates/exchange_rates_summary.csv"))}
def pdftext(f): return "\n".join(p.extract_text() or "" for p in pdfplumber.open(f).pages)
def ddmmyyyy(s): d, mo, y = map(int, s.split("/")); return dt.date(y, mo, d)
res = {}
for period, (base, s, e) in QS.items():
    inq = lambda d: s <= d <= e
    R = {}
    # Stripe: charges and refunds by London created date
    tx = {}
    for f in glob.glob(f"{DATA}/*/larkhall/stripe/balance_change_from_activity_*.csv") + glob.glob(f"{DATA}/clients/larkhall/stripe/balance_change_from_activity_*.csv"):
        for r in csv.DictReader(open(f)): tx[r["balance_transaction_id"]] = r
    on = D(0); cats = {}
    for r in tx.values():
        d = dt.datetime.fromisoformat(r["created"]).replace(tzinfo=UTC).astimezone(LON).date()
        if not inq(d): continue
        cats[r["reporting_category"]] = cats.get(r["reporting_category"], 0) + 1
        if r["reporting_category"] in ("charge", "refund"): on += D(r["gross"])
    R["online_net"] = on; R["stripe_categories"] = cats
    # TillPoint card rows + cash deposits split by that day's card ratio
    days = {}
    for f in glob.glob(f"{DATA}/{base}/till/*.csv"):
        for r in csv.DictReader(open(f, encoding="utf-8-sig")):
            d = ddmmyyyy(r["Date"])
            if inq(d): days.setdefault(d, {"Hot Drinks": D(0), "Coffee Beans": D(0)})[r["Category"]] += m(r["Net Sales"])
    cash = []
    for f in sorted(glob.glob(f"{DATA}/*/larkhall/bank/*.csv")):
        for r in csv.DictReader(open(f, encoding="utf-8-sig")):
            if "CASH DEPOSIT" in r["Transaction Description"].upper() and r["Credit Amount"]:
                cash.append((ddmmyyyy(r["Transaction Date"]), m(r["Credit Amount"])))
    hd_g = hd_v = cb = D(0)
    for d in sorted(days):
        c = next((a for cd, a in cash if d < cd <= d + dt.timedelta(days=6)), D(0))
        hd, b = days[d]["Hot Drinks"], days[d]["Coffee Beans"]
        chd = q2(c * hd / (hd + b)) if c else D(0)
        g = hd + chd; hd_g += g; hd_v += q2(g / 6); cb += b + (c - chd)
    R.update(market_hot_drinks_gross=hd_g, market_hot_drinks_vat=hd_v, market_hot_drinks_net=hd_g - hd_v, market_beans_net=cb, market_days=len(days))
    # Wholesale GBP invoices dated in the quarter
    wn = wv = D(0); seen = set()
    for f in glob.glob(f"{DATA}/*/larkhall/sales-invoices/*.pdf"):
        t = pdftext(f); no = re.search(r"Number\s+(LCR-\d+)", t)[1]
        if no in seen: continue
        seen.add(no)
        if "Currency GBP" not in t or not inq(ddmmyyyy(re.search(r"^Date\s+(\S+)", t, re.M)[1])): continue
        wn += m(re.search(r"Subtotal \(ex VAT\)\s+(\S+)", t)[1]); wv += m(re.search(r"Total VAT\s+(\S+)", t)[1])
    R.update(wholesale_net=wn, wholesale_vat=wv, wholesale_gross=wn + wv)
    # Exports: USD customs value at HMRC monthly rate for the invoice month
    ex = D(0)
    for f in glob.glob(f"{DATA}/{base}/exports/Commercial_Invoice_*.pdf"):
        t = pdftext(f); d = ddmmyyyy(re.search(r"^Date\s+(\S+)", t, re.M)[1])
        if inq(d): ex += q2(m(re.search(r"Total Customs Value \(USD\)\s+(\S+)", t)[1]) / rates[d.strftime("%Y-%m")])
    R["export_net"] = ex
    # Supplier bills: each PDF's own net/VAT vs what the pipeline booked from that file
    recs = json.load(open(f"{ROOT}/out/{period}/records.json"))
    byfile = {}
    for r in recs:
        if r["kind"] != "sale" and r.get("source", {}).get("file"): byfile.setdefault(r["source"]["file"], []).append(r)
    bills = []
    for f in sorted(glob.glob(f"{DATA}/{base}/bills/*.pdf")):
        t = pdftext(f); rel = f[len(DATA) + 1:]
        d = re.search(r"^Date\s+(\S+)", t, re.M)
        n = re.search(r"Subtotal \(ex VAT\)\s+(\S+)", t); v = re.search(r"VAT\s+(£[\d,]+\.\d\d)\s*$", t, re.M)
        booked = byfile.get(rel, [])
        bills.append({"file": rel.split("/")[-1], "date": d[1] if d else None, "pdf_net": str(m(n[1])) if n else None,
                      "pdf_vat": str(m(v[1])) if v else None, "booked_net": str(sum(D(str(r["net"])) for r in booked)),
                      "booked_vat": str(sum(D(str(r["vat"])) for r in booked)), "n_records": len(booked)})
    R["bills"] = bills
    # Box arithmetic from the records the pipeline lists under each box
    vat = json.load(open(f"{ROOT}/out/{period}/vat_return.json")); by = {r["id"]: r for r in recs}
    B = vat["boxes"]
    tot = lambda k, f: sum(D(str(by[i][f])) for i in B[k]["records"])
    R["box_checks"] = {
        "box1 = sum of its records' VAT": (q2(tot("box1", "vat")), D(str(B["box1"]["value"]))),
        "box4 = sum of its records' VAT": (q2(tot("box4", "vat")), D(str(B["box4"]["value"]))),
        "box3 = box1 + box2": (D(str(B["box1"]["value"])) + D(str(B["box2"]["value"])), D(str(B["box3"]["value"]))),
        "box5 = box3 - box4": (D(str(B["box3"]["value"])) - D(str(B["box4"]["value"])), D(str(B["box5"]["value"]))),
        "box6 = whole pounds of its records' net": (int(tot("box6", "net")), D(str(B["box6"]["value"]))),
        "box7 = whole pounds of its records' net": (int(tot("box7", "net")), D(str(B["box7"]["value"]))),
    }
    R["pipeline"] = vat["sales_summary"]
    res[period] = R
bad = 0
for p, R in res.items():
    print(f"== {p}")
    for k in ("online_net", "market_hot_drinks_gross", "market_hot_drinks_net", "market_hot_drinks_vat", "market_beans_net",
              "wholesale_gross", "wholesale_net", "wholesale_vat", "export_net"):
        a, b = q2(R[k]), q2(str(R["pipeline"][k])); bad += a != b
        print(f"  {k:26} independent {a:>11} pipeline {b:>11}  {'OK' if a == b else 'DIFFERENT'}")
    for k, (a, b) in R["box_checks"].items():
        bad += D(str(a)) != D(str(b)); print(f"  {k:42} {a} vs {b}  {'OK' if D(str(a)) == D(str(b)) else 'DIFFERENT'}")
    for b in R["bills"]:
        same = b["pdf_net"] and D(b["pdf_net"]) == D(b["booked_net"]) and D(b["pdf_vat"] or 0) == D(b["booked_vat"])
        if not same:
            print(f"  bill {b['file']}: PDF net {b['pdf_net']} VAT {b['pdf_vat']}, booked net {b['booked_net']} VAT {b['booked_vat']} ({b['n_records']} records)")
print("all figures agree" if not bad else f"{bad} figure(s) differ")
sys.exit(1 if bad else 0)
