"""Answer-key tests: worked quarter Jun-Aug 2026 vs Tom's working papers."""
from decimal import Decimal as D
import pytest
from closeagent import loader, stripe, till, wholesale
from closeagent.common import parse_period

S, E = parse_period("2026-06..2026-08")


def tot(recs, field, **where):
    return sum((r[field] for r in recs if all(r[k] == v for k, v in where.items())), D(0))


def test_loader_classifies_every_line():
    lines = loader.bank_lines(S, E)
    assert len(lines) > 150
    assert all(l["source"]["file"] and l["source"]["row"] for l in lines)
    cats = {l["category"] for l in lines}
    assert {"stripe", "tillpoint", "cash_deposit", "wholesale", "export", "supplier", "rent"} <= cats
    # the only unclassified line is the known M FERNANDES reimbursement (Tom's query 1)
    assert [l["id"] for l in lines if l["category"] == "other"] == ["lar-bank-202608-0031"]


@pytest.fixture(scope="module")
def st():
    return stripe.run(S, E)


def test_stripe_payout_3_july(st):
    p = next(p for p in st[2] if str(p["date"]) == "2026-07-03")
    assert p["bank_id"] == "lar-bank-202607-0009"
    assert (p["sales"], p["n_charges"], p["refunds"], p["fees"], p["net"]) == \
        (D("1920.00"), 38, D("45.00"), D("36.40"), D("1838.60"))
    assert p["sales"] - p["refunds"] - p["fees"] == p["bank_amount"]
    assert p["item_ids"][0] == "lar-stripe-202607-0002" and p["item_ids"][-1] == "lar-stripe-202607-0040"


def test_stripe_every_bank_payout_explained(st):
    assert st[1] == []
    assert all(p["matched"] for p in st[2] if S <= p["date"] <= E)


def test_online_sales_quarter(st):
    assert tot(st[0], "net") == D("24375.00")
    assert tot(st[0], "vat") == 0


@pytest.fixture(scope="module")
def mk():
    return till.run(S, E)


def test_market_hot_drinks(mk):
    assert tot(mk[0], "gross", kind="Hot Drinks") == D("7045.51")
    assert tot(mk[0], "net", kind="Hot Drinks") == D("5871.24")
    assert tot(mk[0], "vat", kind="Hot Drinks") == D("1174.27")


def test_market_beans(mk):
    assert tot(mk[0], "gross", kind="Coffee Beans") == D("5919.79")
    assert tot(mk[0], "vat", kind="Coffee Beans") == 0


def test_market_settlements_and_bank_holiday(mk):
    assert mk[1] == []
    days = {str(d["date"]): d for d in mk[2]}
    assert len(days) == 13
    assert all(abs(d["settlement_diff"]) <= till.TOLERANCE for d in mk[2])
    # 31 Aug 2026 bank holiday: 29 Aug settles 1 Sep
    assert days["2026-08-29"]["settlement_bank_id"] == "lar-bank-202609-0007"
    assert days["2026-08-29"]["cash_bank_id"] == "lar-bank-202609-0008"


@pytest.fixture(scope="module")
def wh():
    return wholesale.run(S, E)


def test_wholesale(wh):
    assert (tot(wh[0], "gross"), tot(wh[0], "net"), tot(wh[0], "vat")) == (D("62037.00"), D("59775.00"), D("2262.00"))
    nos = sorted(s["invoice"] for s in wh[2])
    assert nos[0] == "LCR-1134" and nos[-1] == "LCR-1199"
    assert all(s["status"] == "paid" for s in wh[2])


def test_exports():
    recs, flags, summ = wholesale.run_exports(S, E)
    assert tot(recs, "net") == D("8737.97")
    assert [str(s["rate"]) for s in summ] == ["1.3399", "1.3404", "1.3367"]
    assert flags == []


def test_vat_return_matches_tom():
    from closeagent import pipeline
    res = pipeline.run("2026-06..2026-08")
    assert all(c["match"] for c in res["answer_key_checks"]), [c for c in res["answer_key_checks"] if not c["match"]]
    ids = {r["id"] for r in res["records"]}
    assert len(ids) == len(res["records"])
    for b in res["boxes"].values():
        assert set(b["records"]) <= ids
    assert all(r["source"] for r in res["records"])


def test_open_quarter_runs_and_flags():
    from closeagent import pipeline
    res = pipeline.run("2026-09..2026-11")
    assert res["boxes"]["box5"]["value"] == res["boxes"]["box1"]["value"] - res["boxes"]["box4"]["value"]
    assert any(f["bank_id"] and f["amount"] == 300 for f in res["flags"])
    assert all(b["explained_by"] for b in res["bank"])


def test_level2_this_week_updates_flags():
    from closeagent import pipeline
    base = pipeline.run("2026-09..2026-11")
    res = pipeline.run("2026-09..2026-11", inbox=("clients/larkhall/email", "this-week/larkhall"))
    atm = next(f for f in res["flags"] if f["amount"] == 300 and f["bank_id"])
    assert atm["status"] == "answered" and "float" in atm["proposed_treatment"].lower()
    assert any("transcripts" in e["file"] for e in atm["evidence"])
    # the two receipt photos Maya sent add exactly their own VAT, nothing else moves
    assert res["boxes"]["box4"]["value"] - base["boxes"]["box4"]["value"] == D("32.40")
    assert res["boxes"]["box1"]["value"] == base["boxes"]["box1"]["value"]
    # the bank-details email is flagged and quoted, never acted on
    assert any(f.get("category") == "security" and "bank details" in f["title"] for f in res["flags"])
    assert len(res["checklist"]) == 24 and all(c["result"] in ("pass", "fail", "needs review", "n/a") for c in res["checklist"])


def test_include_decisions_update_boxes_and_working_papers(tmp_path, monkeypatch):
    from datetime import date
    import json
    from closeagent import pipeline, papers

    period = "2026-09..2026-11"
    base = pipeline.run(period)
    decisions = {
        "flag-lar-card-202609-p1l19": {"decision": "include"},
        "flag-zr-vat-BCI-5512": {"decision": "include"},
    }
    res = pipeline.run(period, decisions=decisions)
    assert res["boxes"]["box4"]["value"] - base["boxes"]["box4"]["value"] == D("721.83")
    assert res["boxes"]["box7"]["exact"] - base["boxes"]["box7"]["exact"] == D("9.16")
    assert res["boxes"]["box5"]["value"] == res["boxes"]["box1"]["value"] - res["boxes"]["box4"]["value"]
    assert base["boxes"]["box5"]["value"] - res["boxes"]["box5"]["value"] == D("721.83")
    open_ids = {f["id"] for f in res["flags"] if f["status"] in ("open", "ask client")}
    assert not set(decisions) & open_ids
    assert {f["id"]: f["status"] for f in res["flags"] if f["id"] in decisions} == {
        "flag-lar-card-202609-p1l19": "included",
        "flag-zr-vat-BCI-5512": "included",
    }

    monkeypatch.setattr(pipeline, "OUT", tmp_path / "out")
    monkeypatch.setattr(papers, "ROOT", tmp_path)
    pipeline.write(res)
    stem = papers.build(period)
    sheets = json.loads((stem.parent / "working_papers.json").read_text())["sheets"]
    boxes = {row[0]: row[2] for row in sheets["W4 VAT return"]["values"]}
    assert D(str(boxes["Box 4"])) == res["boxes"]["box4"]["value"]
    assert D(str(boxes["Box 5"])) == abs(res["boxes"]["box5"]["value"])
    purchases = sheets["W3 Purchases"]["values"]
    assert any(row[0] == "Other: card" and [D(str(value)) for value in row[1:3]] == [D("9.16"), D("1.83")]
               for row in purchases)
    assert any(row[0] == "Standard-Rated UK Supplier Bills (Pressmark, Northfold, Volt, etc.)"
               and D(str(row[2])) == base["purchase_summary"]["supplier_bill"]["vat"] + D("720")
               for row in purchases)
    queries = sheets["W5 Queries"]["values"]
    card_query = next(row for row in queries if "Thameside_Card_2026-09-20.pdf line 19" in row[7])
    vat_query = next(row for row in queries if "bluebell_coffee_imports_BCI-5512.pdf" in row[7])
    assert card_query[5].startswith("INCLUDED:")
    assert vat_query[5].startswith("INCLUDED:")
    docs_check = next(c for c in res["checklist"] if "every input vat claim" in c["text"].lower())
    green_check = next(c for c in res["checklist"] if "structured e-invoices" in c["text"].lower())
    assert docs_check["result"] == "needs review"
    assert "1 card payment was included without a receipt" in docs_check["why"]
    assert "standard rate assumed" in docs_check["why"]
    assert green_check["result"] == "needs review"
    assert "Bill BCI-5512" in green_check["why"]
    assert "VAT on zero-rated coffee was included by the reviewer" in green_check["why"]
    pdf_lines = papers.query_lines(res["flags"], date.fromisoformat(res["generated_at"][:10]))
    card_pdf_line = next(line for line in pdf_lines if "Credit card spend with no receipt (£10.99, 06/09/2026)" in line)
    vat_pdf_line = next(line for line in pdf_lines if "Bill BCI-5512 charges VAT on zero-rated green coffee (£720.00, 06/10/2026)" in line)
    assert " -> INCLUDED:" in card_pdf_line and "OPEN:" not in card_pdf_line
    assert " -> INCLUDED:" in vat_pdf_line and "OPEN:" not in vat_pdf_line


def test_other_include_decision_only_changes_status():
    from closeagent import pipeline

    base = pipeline.run("2026-09..2026-11")
    flag = next(f for f in base["flags"] if "spend with no receipt" not in f["title"].lower()
                and not f["id"].startswith("flag-zr-vat-"))
    res = pipeline.run("2026-09..2026-11", decisions={flag["id"]: {"decision": "include"}})
    assert next(f for f in res["flags"] if f["id"] == flag["id"])["status"] == "included"
    assert len(res["records"]) == len(base["records"])
    assert res["boxes"] == base["boxes"]


def test_spoken_amounts():
    from closeagent.ingest import spoken_amounts
    assert spoken_amounts("the three hundred quid in cash") == [D(300)]
    assert spoken_amounts("one thousand two hundred and fifty pounds") == [D(1250)]


def test_working_papers_match_tom(tmp_path, monkeypatch):
    """The agent's W2-W4 sheets for the worked quarter carry the same figures as Tom's workbook."""
    import json, openpyxl, shutil
    from pathlib import Path
    from closeagent import papers
    root = papers.ROOT
    shutil.copytree(root / "out" / "2026-06_2026-08", tmp_path / "out" / "2026-06_2026-08")
    for folder in ("clients", "worked-examples"):
        shutil.copytree(root / "data" / folder / "larkhall" / "bank",
                        tmp_path / "data" / folder / "larkhall" / "bank")
    monkeypatch.setattr(papers, "ROOT", tmp_path)
    stem = papers.build("2026-06..2026-08")
    ours = json.loads((stem.parent / "working_papers.json").read_text())["sheets"]
    tom = openpyxl.load_workbook(Path("worked-examples/larkhall/tom-working-papers/Larkhall Working Papers Q2 Aug 2026.xlsx"))
    num = lambda v: D(str(v)).quantize(D("0.01"))
    for sheet, cols, rows in (("W2 Sales", (1, 2, 3), 5), ("W3 Purchases", (1, 2), 6)):
        t = [[num(tom[sheet].cell(4 + i, c + 1).value) for c in cols] for i in range(rows)]
        o = [[num(r[c]) for c in cols] for r in ours[sheet]["values"][:rows]]
        assert sorted(t) == sorted(o), sheet
    t4 = {tom["W4 VAT return"].cell(r, 1).value: tom["W4 VAT return"].cell(r, 3).value for r in range(4, 13)}
    for box, _, value, _ in ours["W4 VAT return"]["values"]:
        if not str(t4[box]).startswith("="):
            assert num(value) == num(t4[box]), box
    assert {r[0] for r in ours["W1 Bank"]["values"]} == {"2026-06", "2026-07", "2026-08"}
    assert all(num(r[-1]) == 0 for r in ours["W1 Bank"]["values"])
    assert (stem.parent / (stem.name + ".xlsx")).exists() and (stem.parent / (stem.name + ".pdf")).exists()
