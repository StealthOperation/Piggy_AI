"""Review screen for the Larkhall VAT close. Reads the JSON the pipeline writes to out/<period>/.

    streamlit run app.py
"""
import csv, io, json, os, datetime as dt
from pathlib import Path
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

ROOT = Path(__file__).parent
OUT, DATA = ROOT / "out", ROOT / "data"
DECISIONS = OUT / "decisions.json"
PERIODS = {"Worked quarter: Jun-Aug 2026 (closed by Tom)": "2026-06_2026-08",
           "Open quarter: Sep-Nov 2026 (draft)": "2026-09_2026-11"}
SEV = {"high": "🔴", "medium": "🟠", "low": "🟡"}
RESULT = {"pass": "✅ pass", "fail": "❌ fail", "needs review": "🟠 needs review", "n/a": "➖ n/a"}

st.set_page_config(page_title="Larkhall VAT close", layout="wide")


@st.cache_data
def load(period: str, stamp: float) -> dict:
    d = OUT / period
    out = {"vat": json.loads((d / "vat_return.json").read_text())}
    for k in ("records", "flags", "payouts", "market_days", "invoices", "exports", "bank"):
        out[k] = json.loads((d / f"{k}.json").read_text())
    return out


PUBLIC = os.environ.get("LARKHALL_SAVE_DECISIONS") != "1"


def decisions() -> dict:
    if PUBLIC:
        return st.session_state.setdefault("decisions", {})
    return json.loads(DECISIONS.read_text()) if DECISIONS.exists() else {}


def decide(fid: str, decision: str, note: str):
    d = decisions()
    d[fid] = {"decision": decision, "note": note, "at": dt.datetime.now().isoformat(timespec="seconds")}
    if not PUBLIC:
        DECISIONS.write_text(json.dumps(d, indent=1))


def money(x) -> str:
    return "" if x is None else f"-£{-x:,.2f}" if x < 0 else f"£{x:,.2f}"


def src(s: dict) -> str:
    if not s:
        return ""
    where = f"row {s['row']}" if "row" in s else f"page {s.get('page', 1)}" + (f", line {s['line']}" if "line" in s and "page" in s else "") \
        if "page" in s else f"line {s['line']}" if "line" in s else ""
    return f"{s.get('file', '')} · {where}".strip(" ·")


def show_evidence(s: dict, key: str):
    """Show the actual source: the CSV row, the PDF page, the photo, or the quoted message."""
    st.caption(src(s))
    if s.get("quote"):
        st.text(f"{s.get('from', '')}, {s.get('date', '')}:\n“{s['quote']}”")
        return
    f = DATA / s.get("file", "")
    if not s.get("file"):
        return
    if not f.exists():
        st.caption("Source file not in this copy. Unzip the Keane & Keith data pack into data/ to view it.")
        return
    suf = f.suffix.lower()
    if suf == ".csv" and "row" in s:
        raw = f.read_bytes()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp1252")
        rows = list(csv.reader(io.StringIO(text)))
        if 1 <= s["row"] <= len(rows):
            st.dataframe(pd.DataFrame([rows[s["row"] - 1]], columns=rows[0][:len(rows[s["row"] - 1])] if len(rows[0]) >= len(rows[s["row"] - 1]) else None),
                         hide_index=True)
    elif suf == ".pdf":
        if st.toggle("Show PDF page", key=f"pdf-{key}"):
            import pdfplumber
            with pdfplumber.open(f) as pdf:
                st.image(pdf.pages[s.get("page", 1) - 1].to_image(resolution=90).original, width=560)
    elif suf in (".jpg", ".jpeg", ".png"):
        if st.toggle("Show photo", key=f"img-{key}"):
            st.image(str(f), width=380)
    elif suf in (".txt", ".eml"):
        st.code(f.read_text(errors="replace")[:1500])


def records_table(recs: list, key: str):
    df = pd.DataFrame([{"date": r["date"], "channel": r["channel"], "description": r["description"], "net": r["net"],
                        "VAT": r["vat"], "gross": r["gross"], "rate": r["vat_rate"], "source": src(r["source"]), "id": r["id"]}
                       for r in recs])
    if df.empty:
        st.write("No records.")
        return
    st.dataframe(df, hide_index=True, height=min(420, 38 + 35 * len(df)),
                 column_config={c: st.column_config.NumberColumn(format="£%.2f") for c in ("net", "VAT", "gross")})
    pick = st.selectbox("Open the source for one record", [""] + [r["id"] for r in recs], key=f"pick-{key}",
                        format_func=lambda i: "choose a record…" if not i else i)
    if pick:
        r = next(r for r in recs if r["id"] == pick)
        st.write(f"**{r['description']}** · net {money(r['net'])} · VAT {money(r['vat'])} · {r['vat_rate']}")
        show_evidence(r["source"], f"{key}-{pick}")


# ------------------------------------------------------------------ header
label = st.sidebar.radio("Quarter", list(PERIODS))
period = PERIODS[label]
if PUBLIC:
    st.sidebar.info("Public copy: figures come from the results committed to GitHub. "
                    "Flag decisions you make here are only visible to you and are lost when you close the page.")
papers_dir = OUT / period / "working-papers"
for f in sorted(papers_dir.glob("*.xlsx")) + sorted(papers_dir.glob("*.pdf")):
    st.sidebar.download_button(f"Download {f.suffix[1:].upper()} working papers", f.read_bytes(), file_name=f.name, key=f"dl-{f.name}")
if not (OUT / period / "vat_return.json").exists():
    st.error(f"No output for {period}. Run `make demo` first.")
    st.stop()
D = load(period, (OUT / period / "vat_return.json").stat().st_mtime)
vat, recs, by_id = D["vat"], D["records"], {r["id"]: r for r in D["records"]}
dec = decisions()
for f in D["flags"]:
    if f["id"] in dec:
        f["status"], f["decision_note"] = dec[f["id"]]["decision"], dec[f["id"]].get("note")
UNRESOLVED = ("open", "ask client")
open_flags = [f for f in D["flags"] if f["status"] in UNRESOLVED]
components.html(
    """
    <elevenlabs-convai agent-id="agent_1901m934rw9rfy2tf8w5bczc9r4z"></elevenlabs-convai>
    <script src="https://unpkg.com/@elevenlabs/convai-widget-embed" async type="text/javascript"></script>
    """,
    height=600,
)

st.title("Larkhall Coffee Roasters Ltd")
st.caption(f"VAT {vat['vrn']} · period {vat['period_start']} to {vat['period_end']} · generated {vat['generated_at']}")
if open_flags:
    st.warning(f"DRAFT: needs review. {len(open_flags)} flag(s) unresolved. Flagged items are left out of the boxes until decided.")
else:
    st.success("DRAFT: no open flags.")

b = vat["boxes"]
cols = st.columns(5)
for col, k in zip(cols, ("box1", "box4", "box5", "box6", "box7")):
    v = b[k]["value"]
    col.metric(f"Box {k[3:]} · {b[k]['label']}", money(v) if k in ("box1", "box4", "box5") else f"£{v:,.0f}",
               f"{len(b[k]['records'])} records", delta_color="off")
if b["box5"]["value"] < 0:
    st.caption("Box 5 is negative: HMRC owes Larkhall a repayment.")

tabs = st.tabs(["VAT boxes", "Stripe payouts", "Flags", "This week", "Fiona's checklist",
                "Bank lines", "Markets & invoices", "Upload files"])

# ------------------------------------------------------------------ boxes
with tabs[0]:
    if vat.get("answer_key_checks"):
        ok = sum(c["match"] for c in vat["answer_key_checks"])
        with st.expander(f"Check against Tom's working papers: {ok} of {len(vat['answer_key_checks'])} match", expanded=True):
            st.dataframe(pd.DataFrame([{"item": c["item"], "this program": c["actual"], "Tom": c["expected"],
                                        "difference": c["difference"], "result": "✅" if c["match"] else "❌"}
                                       for c in vat["answer_key_checks"]]), hide_index=True)
    k = st.selectbox("Open a box", list(b), format_func=lambda k: f"Box {k[3:]}: {b[k]['label']} = {b[k]['value']:,.2f}")
    box_recs = [by_id[i] for i in b[k]["records"]]
    if box_recs:
        field = "vat" if k in ("box1", "box3", "box4", "box5") else "net"
        g = pd.DataFrame(box_recs).groupby("channel")[field].agg(["sum", "count"]).reset_index()
        if k == "box5":
            sales_ch = {r["channel"] for r in box_recs if r["id"] in set(b["box1"]["records"])}
            g["sum"] = [s if c in sales_ch else -s for c, s in zip(g["channel"], g["sum"])]
        g.columns = ["channel", "VAT" if field == "vat" else "net", "records"]
        left, right = st.columns([1, 2])
        left.write("**Made up of**")
        left.dataframe(g, hide_index=True, column_config={g.columns[1]: st.column_config.NumberColumn(format="£%.2f")})
        left.caption(f"Total {money(float(g[g.columns[1]].sum()))}" + (f" → whole pounds £{b[k]['value']:,.0f}" if "exact" in b[k] else ""))
        ch = right.multiselect("Filter by channel", sorted(g["channel"]), key="chfilter")
        with right:
            records_table([r for r in box_recs if not ch or r["channel"] in ch], f"box-{k}")
    else:
        st.write("Nothing in this box.")
    with st.expander("Assumptions written into this return"):
        for a in vat["assumptions"]:
            st.write("- " + a)

# ------------------------------------------------------------------ payouts
with tabs[1]:
    pos = D["payouts"]
    if not pos:
        st.info("No Stripe payouts in this quarter's output. Check the Flags tab for missing Stripe reports.")
    else:
        st.dataframe(pd.DataFrame([{"date": p["date"], "payout": p["payout_id"], "sales": p["sales"], "charges": p["n_charges"],
                                    "refunds": p["refunds"], "fees": p["fees"], "net": p["net"], "bank": p["bank_amount"],
                                    "matched": "✅" if p["matched"] else "❌"} for p in pos]), hide_index=True, height=260,
                     column_config={c: st.column_config.NumberColumn(format="£%.2f") for c in ("sales", "refunds", "fees", "net", "bank")})
        pid = st.selectbox("Open a payout", [p["payout_id"] for p in pos],
                           format_func=lambda i: next(f"{p['date']} · {money(p['net'])} · {i}" for p in pos if p["payout_id"] == i))
        p = next(p for p in pos if p["payout_id"] == pid)
        bank = next((l for l in D["bank"] if l["id"] == p["bank_id"]), None)
        st.code(f"Stripe payout, {p['date']}".ljust(48) + f"{money(p['net']):>12}   " + (src(bank["source"]) if bank else "not on this quarter's bank lines") + "\n"
                + f"  Sales ({p['n_charges']} charges)".ljust(48) + f"{money(p['sales']):>12}\n"
                + f"  Refunds ({p['n_refunds']})".ljust(48) + f"{money(-p['refunds']):>12}\n"
                + "  Stripe fees".ljust(48) + f"{money(-p['fees']):>12}\n"
                + f"Booked as sales of {money(p['sales'])} less refunds and fees, not as one lump of {money(p['net'])}")
        records_table([by_id[i] for i in p["item_ids"] if i in by_id], f"po-{pid}")

# ------------------------------------------------------------------ flags
with tabs[2]:
    c1, c2, c3 = st.columns(3)
    sev = c1.multiselect("Severity", ["high", "medium", "low"], default=["high", "medium", "low"])
    who = c2.multiselect("Question for", sorted({f["ask"] for f in D["flags"]}))
    status = c3.multiselect("Status", sorted({f["status"] for f in D["flags"]}), default=None)
    order = {"high": 0, "medium": 1, "low": 2}
    shown = [f for f in sorted(D["flags"], key=lambda f: (f["status"] not in UNRESOLVED, order[f["severity"]], -(abs(f["amount"] or 0))))
             if f["severity"] in sev and (not who or f["ask"] in who) and (not status or f["status"] in status)]
    st.caption(f"{len(open_flags)} unresolved. {len(shown)} of {len(D['flags'])} flags shown. " + ("Decisions are kept for this browser tab only." if PUBLIC else "Decisions are saved to out/decisions.json."))
    for f in shown:
        head = f"{SEV[f['severity']]} {f['title']} · {money(f['amount'])} · {f['date'] or ''} · **{f['status']}**"
        with st.expander(head):
            st.write(f"**Question:** {f['question']}")
            st.write(f"**What was tried:** {f['tried']}")
            st.write(f"**Why it failed:** {f['reason']}")
            if f.get("proposed_treatment"):
                st.success(f"**Proposed treatment:** {f['proposed_treatment']}")
            if f.get("client_reply"):
                st.info(f"**Client reply:** {f['client_reply']}")
            if f.get("decision_note"):
                st.write(f"**Reviewer note:** {f['decision_note']}")
            for n, e in enumerate(f["evidence"]):
                show_evidence(e, f"{f['id']}-{n}")
            note = st.text_input("Note", key=f"note-{f['id']}", value=f.get("decision_note") or "")
            a, r, q, u, _ = st.columns([1, 1, 1, 1, 3])
            for col, lab, val in ((a, "Accept", "accepted"), (r, "Reject", "rejected"), (q, "Ask client", "ask client"), (u, "Reopen", "open")):
                if col.button(lab, key=f"{val}-{f['id']}"):
                    decide(f["id"], val, note)
                    st.rerun()

# ------------------------------------------------------------------ this week
with tabs[3]:
    inbox = vat.get("inbox") or {}
    if not inbox.get("paths"):
        st.write("No inbox folder was read for this quarter.")
    else:
        st.write(f"Read **{inbox['messages']} messages** from: " + ", ".join(f"`{p}`" for p in inbox["paths"]))
        for n, c in enumerate(inbox["changes"]):
            st.markdown(f"**{c.get('title') or 'Security flag raised'}** {money(c.get('amount')) if c.get('amount') else ''} → {c['change']}")
            show_evidence(c["because"], f"chg-{n}")
        if inbox.get("skipped"):
            st.caption("Not read: " + "; ".join(inbox["skipped"]))

# ------------------------------------------------------------------ checklist
with tabs[4]:
    cl = vat.get("checklist") or []
    counts = pd.Series([c["result"] for c in cl]).value_counts()
    st.write(" · ".join(f"{RESULT[k]}: {v}" for k, v in counts.items()))
    st.caption("Read from firm/checklists/Checking a VAT return.docx each run.")
    section = None
    for c in cl:
        if c["section"] != section:
            section = c["section"]
            st.subheader(section)
        st.markdown(f"**{c['n']}. {RESULT[c['result']]}** — {c['text']}")
        st.caption(c["why"])

# ------------------------------------------------------------------ bank
with tabs[5]:
    ex = sum(1 for l in D["bank"] if l["status"] == "explained")
    st.write(f"**{ex} of {len(D['bank'])}** bank lines explained.")
    only = st.checkbox("Only flagged lines")
    st.dataframe(pd.DataFrame([{"date": l["date"], "description": l["description"], "amount": l["amount"], "category": l["category"],
                                "status": l["status"], "explained by": " | ".join(e["text"] for e in l["explained_by"]),
                                "source": src(l["source"])} for l in D["bank"] if not only or l["status"] == "flagged"]),
                 hide_index=True, height=560, column_config={"amount": st.column_config.NumberColumn(format="£%.2f")})

# ------------------------------------------------------------------ markets & invoices
with tabs[6]:
    st.subheader("Saturday markets")
    st.dataframe(pd.DataFrame([{"market day": d["date"], "card hot drinks": d["card"].get("Hot Drinks"), "card beans": d["card"].get("Coffee Beans"),
                                "card total": d["card_total"], "settlement expected": d["settlement_expected"],
                                "settlement on bank": d["settlement_amount"], "cash banked": d["cash_amount"],
                                "cash → hot drinks": (d.get("cash_split") or {}).get("Hot Drinks"),
                                "cash → beans": (d.get("cash_split") or {}).get("Coffee Beans")} for d in D["market_days"]]), hide_index=True)
    st.caption("Settlement = card total less 1.75%, on the next working day. Cash is split in that day's card ratio.")
    st.subheader("Wholesale invoices")
    st.dataframe(pd.DataFrame([{k: i.get(k) for k in ("invoice", "date", "customer", "net", "vat", "total", "received", "status")}
                               for i in D["invoices"]]), hide_index=True, height=300)
    st.subheader("Exports (USD at HMRC monthly rate)")
    st.dataframe(pd.DataFrame([{k: e.get(k) for k in ("invoice", "date", "usd", "rate", "gbp", "received", "wire_fee", "fx_diff")}
                               for e in D["exports"]]), hide_index=True)

# ------------------------------------------------------------------ upload
with tabs[7]:
    st.write("Drop new client files (bank statement CSV, Stripe exports, till export, invoices, bills, receipt photos, "
             "card statements, emails, WhatsApp chats). Each one is identified from its content and filed under "
             "`data/clients/larkhall/`. Anything unrecognised goes to `unsorted/`; nothing is guessed or overwritten.")
    if PUBLIC:
        st.info("Public site: files are identified and you see where they would be filed, but nothing is saved. "
                "Run `make ui` (or `make serve-upload`) on your own computer to file them for real.")
    files = st.file_uploader("Client files", accept_multiple_files=True, key="uploads")
    if files and st.button("Identify" if PUBLIC else "Identify and file", type="primary"):
        import tempfile
        from closeagent import upload as up
        with tempfile.TemporaryDirectory() as tmp:
            staged = []
            for f in files:
                p = Path(tmp) / Path(f.name).name
                p.write_bytes(f.getvalue())
                staged.append(p)
            results = up.preview_many(staged, "larkhall") if PUBLIC else up.sort_many(staged, "larkhall")
        st.dataframe(pd.DataFrame([{"file": r["file"], "identified as": r["kind"], "status": r["status"],
                                    ("would be filed to" if PUBLIC else "filed to"): r["placed"], "note": r.get("note", "")}
                                   for r in results]), hide_index=True)
        if not PUBLIC and any(r["status"] == "filed" for r in results):
            st.success("Filed. Re-run the close for the period these files cover (`make open`), then reload this page.")
