"""Upload feature: content sniffing, filing, bank-line conversion and dedup."""
import json, shutil
from pathlib import Path

import pytest

from closeagent import bankcsv, loader, upload
from closeagent.common import DATA

CLIENT_SEP = DATA / "clients" / "larkhall"


def test_bankcsv_matches_preloaded_jsonl():
    """Our converter must reproduce the pack's own parsed bank lines row for row."""
    csv_path = CLIENT_SEP / "bank" / "2026-09.csv"
    records = bankcsv.parse_bank_csv(csv_path, "larkhall", "clients/larkhall/bank/2026-09.csv")
    preloaded = {}
    for line in open(DATA / "starter" / "data" / "bank_lines.jsonl"):
        rec = json.loads(line)
        if rec["source"]["file"] == "clients/larkhall/bank/2026-09.csv":
            preloaded[rec["id"]] = rec
    assert len(records) == len(preloaded) > 0
    for rec in records:
        pre = preloaded[rec["id"]]
        for key in ("date", "description", "counterparty", "amount", "type"):
            assert rec[key] == pre[key], f"{rec['id']} field {key}: {rec[key]!r} != {pre[key]!r}"
        assert rec["source"]["row"] == pre["source"]["row"]


@pytest.mark.parametrize("relpath,kind", [
    ("bank/2026-09.csv", "bank-statement"),
    ("stripe/payout_reconciliation_2026-09.csv", "stripe-payouts"),
    ("stripe/balance_change_from_activity_2026-09.csv", "stripe-activity"),
    ("till/items-2026-09-01-2026-09-30.csv", "till-items"),
    ("sales-invoices/LCR-1201.pdf", "sales-invoice"),
    ("card/Thameside_Card_2026-09-20.pdf", "card-statement"),
    ("payroll/Payloom_Summary_2026-09.pdf", "payroll"),
    ("remittances/larkspur_bakery_remittance_LCR-1208.pdf", "remittance"),
    ("exports/Commercial_Invoice_LCR-1220.pdf", "export-doc"),
])
def test_sniff_real_files(relpath, kind):
    assert upload.sniff(CLIENT_SEP / relpath)["kind"] == kind


def test_sniff_bill_pdf():
    bills = sorted((CLIENT_SEP / "bills").glob("*.pdf"))
    assert bills
    assert upload.sniff(bills[0])["kind"] == "bill"


def test_sniff_receipt_photo_and_unknown():
    img = sorted((CLIENT_SEP / "receipts").glob("*.jpg"))[0]
    assert upload.sniff(img)["kind"] == "receipt-photo"

    assert upload.sniff(DATA / "starter" / "data" / "bank_lines.jsonl")["kind"] == "unknown"


@pytest.fixture()
def scratch(tmp_path, monkeypatch):
    """A throwaway data tree: upload.DATA redirected so nothing real is touched."""
    monkeypatch.setattr(upload, "DATA", tmp_path)
    monkeypatch.setattr(loader, "DATA", tmp_path)
    (tmp_path / "clients" / "larkhall").mkdir(parents=True)
    return tmp_path


def test_sort_bank_csv_registers_lines(scratch, tmp_path):
    src = tmp_path / "october export final FINAL.csv"
    shutil.copy(CLIENT_SEP / "bank" / "2026-10.csv", src)
    [result] = upload.sort_many([src], "larkhall")
    assert result["status"] == "filed"
    assert result["placed"] == "clients/larkhall/bank/2026-10.csv"
    assert "bank lines registered" in result["note"]

    lines = (scratch / "clients" / "larkhall" / "bank_lines_uploaded.jsonl").read_text().splitlines()
    assert lines
    rec = json.loads(lines[0])
    assert rec["id"].startswith("lar-bank-202610-")
    assert rec["source"]["file"] == "clients/larkhall/bank/2026-10.csv"

    # uploading the same file again is a no-op duplicate, not a second copy
    src2 = tmp_path / "again.csv"
    shutil.copy(CLIENT_SEP / "bank" / "2026-10.csv", src2)
    [r2] = upload.sort_many([src2], "larkhall")
    assert r2["status"] == "duplicate"
    assert r2["note"].startswith("already in the close as ")
    assert len((scratch / "clients" / "larkhall" / "bank_lines_uploaded.jsonl").read_text().splitlines()) == len(lines)


def test_upload_dedupes_bank_lines_by_content(scratch, tmp_path, monkeypatch):
    pack_lines = scratch / "starter" / "data" / "bank_lines.jsonl"
    pack_lines.parent.mkdir(parents=True)
    shutil.copyfile(DATA / "starter" / "data" / "bank_lines.jsonl", pack_lines)
    bank_dir = scratch / "clients" / "larkhall" / "bank"
    bank_dir.mkdir(parents=True)
    pack_csv = CLIENT_SEP / "bank" / "2026-11.csv"
    shutil.copyfile(pack_csv, bank_dir / pack_csv.name)

    pack_rows = pack_csv.read_text(encoding="cp1252").splitlines()
    demo_rows = [
        "27/11/2026,FPI,12-34-56,12345678,HERNE HILL DELI LCR-1240,,540.00,21319.62",
        "28/11/2026,DEB,12-34-56,12345678,ROASTMASTER SUPPLIES,186.00,,21133.62",
        "29/11/2026,FPI,12-34-56,12345678,TRANSFER REF 88231,,250.00,21383.62",
    ]
    rows = [pack_rows[0], *demo_rows, pack_rows[1]]
    contents = "\n".join(rows)
    upload_path = tmp_path / "larkhall-bank-late-november-2026-11-2.csv"
    upload_path.write_text(contents + "\n", encoding="cp1252")

    merges = []
    merge_bank_lines = upload.merge_bank_lines

    def capture_merge(records, client):
        result = merge_bank_lines(records, client)
        merges.append(result)
        return result

    monkeypatch.setattr(upload, "merge_bank_lines", capture_merge)
    [result] = upload.sort_many([upload_path], "larkhall")

    assert result["status"] == "filed"
    assert result["placed"] == "clients/larkhall/bank/2026-11-2.csv"
    assert merges == [{"added": 3, "duplicates": 1}]
    assert "3 bank lines registered, 1 already known" in result["note"]

    uploaded_lines = scratch / "clients" / "larkhall" / "bank_lines_uploaded.jsonl"
    uploaded = [json.loads(line) for line in uploaded_lines.read_text().splitlines()]
    assert {line["description"] for line in uploaded} == {row.split(",")[4] for row in demo_rows}
    assert len({line["id"] for line in uploaded}) == 3
    assert all(line["id"].startswith("lar-bank-202611s2-") for line in uploaded)

    loader.all_bank_lines.cache_clear()
    all_lines = loader.all_bank_lines()
    added = [line for line in all_lines if line["description"] in {row.split(",")[4] for row in demo_rows}]
    assert len(added) == 3
    assert len({line["id"] for line in added}) == 3
    loader.all_bank_lines.cache_clear()

    reupload = tmp_path / "late-november-reupload-2026-11.csv"
    reupload.write_text(contents, encoding="cp1252")
    [reupload_result] = upload.sort_many([reupload], "larkhall")
    assert reupload_result["status"] == "filed"
    assert merges[-1] == {"added": 0, "duplicates": 4}
    assert len(uploaded_lines.read_text().splitlines()) == 3


def test_other_client_bank_line_does_not_match_larkhall_upload(scratch):
    pack_lines = scratch / "starter" / "data" / "bank_lines.jsonl"
    pack_lines.parent.mkdir(parents=True)
    other = {
        "id": "other-bank-line-1",
        "client": "other-client",
        "date": "2026-11-28",
        "description": "ROASTMASTER SUPPLIES",
        "amount": -186.0,
    }
    pack_lines.write_text(json.dumps(other) + "\n")

    incoming = {
        "id": "lar-bank-202611s2-0003",
        "client": "larkhall",
        "date": "2026-11-28",
        "description": "ROASTMASTER SUPPLIES",
        "amount": -186.0,
    }

    assert upload.merge_bank_lines([incoming], "larkhall") == {"added": 1, "duplicates": 0}


def test_duplicate_uploaded_id_does_not_hide_new_bank_content(scratch):
    pack_lines = scratch / "starter" / "data" / "bank_lines.jsonl"
    pack_lines.parent.mkdir(parents=True)
    pack_id = "lar-bank-202611-0002"
    pack = next(
        json.loads(line)
        for line in (DATA / "starter" / "data" / "bank_lines.jsonl").read_text().splitlines()
        if json.loads(line)["id"] == pack_id
    )
    pack_lines.write_text(json.dumps(pack) + "\n")

    stale_upload = {
        **pack,
        "date": "2026-11-28",
        "description": "ROASTMASTER SUPPLIES",
        "amount": -186.0,
    }
    uploaded_lines = scratch / "clients" / "larkhall" / "bank_lines_uploaded.jsonl"
    uploaded_lines.write_text(json.dumps(stale_upload) + "\n")
    incoming = {
        **stale_upload,
        "id": "lar-bank-202611s2-0003",
    }

    assert upload.merge_bank_lines([incoming], "larkhall") == {"added": 1, "duplicates": 0}


def test_duplicate_receipt_is_removed_from_incoming(scratch):
    receipt = sorted((CLIENT_SEP / "receipts").glob("*.jpg"))[0]
    filed = scratch / "clients" / "larkhall" / "receipts" / receipt.name
    filed.parent.mkdir(parents=True)
    shutil.copyfile(receipt, filed)

    incoming = scratch / "incoming"
    incoming.mkdir()
    duplicate = incoming / receipt.name
    shutil.copyfile(receipt, duplicate)

    [result] = upload.sort_many([duplicate], "larkhall")

    assert result["status"] == "duplicate"
    assert result["placed"] == f"clients/larkhall/receipts/{receipt.name}"
    assert result["note"] == f"already in the close as clients/larkhall/receipts/{receipt.name}"
    assert not duplicate.exists()
    assert [path for path in filed.parent.iterdir() if path.is_file()] == [filed]


def test_unsorted_copy_does_not_suppress_corrected_upload(scratch):
    statement = CLIENT_SEP / "bank" / "2026-09.csv"
    unsorted = scratch / "clients" / "larkhall" / "unsorted" / statement.name
    unsorted.parent.mkdir(parents=True)
    shutil.copyfile(statement, unsorted)

    incoming = scratch / "incoming"
    incoming.mkdir()
    corrected = incoming / statement.name
    shutil.copyfile(statement, corrected)

    [result] = upload.sort_many([corrected], "larkhall")

    assert result["status"] == "filed"
    assert result["placed"] == "clients/larkhall/bank/2026-09.csv"
    assert (scratch / result["placed"]).is_file()
    assert unsorted.is_file()


def test_sort_unknown_goes_to_unsorted(scratch, tmp_path):
    weird = tmp_path / "mystery.csv"
    weird.write_text("foo,bar\n1,2\n")
    [result] = upload.sort_many([weird], "larkhall")
    assert result["status"] == "unsorted"
    assert (scratch / "clients" / "larkhall" / "unsorted" / "mystery.csv").exists()


def test_sort_conflict_never_overwrites(scratch, tmp_path):
    target_dir = scratch / "clients" / "larkhall" / "receipts"
    target_dir.mkdir(parents=True)
    (target_dir / "IMG_9999.jpg").write_bytes(b"original")
    photo = tmp_path / "IMG_9999.jpg"
    photo.write_bytes(b"different bytes")
    [result] = upload.sort_many([photo], "larkhall")
    assert result["status"] == "filed"
    assert "suffix" in result["note"]
    assert (target_dir / "IMG_9999.jpg").read_bytes() == b"original"
    assert (target_dir / "IMG_9999-2.jpg").read_bytes() == b"different bytes"


def test_upload_command_leaves_gitkeep_in_incoming(scratch, capsys):
    incoming = scratch / "incoming"
    incoming.mkdir()
    marker = incoming / ".gitkeep"
    marker.touch()

    assert upload.main([]) == 0
    assert marker.exists()
    assert "nothing to upload" in capsys.readouterr().out


def test_upload_command_returns_three_for_unsorted_files(scratch):
    incoming = scratch / "incoming"
    incoming.mkdir()
    (incoming / "mystery.csv").write_text("foo,bar\n1,2\n")

    assert upload.main([]) == 3
    assert (scratch / "clients" / "larkhall" / "unsorted" / "mystery.csv").is_file()


def test_loader_includes_uploaded_lines():
    """The pipeline loader must expose lines the upload feature registered (whichever exist)."""
    from closeagent import loader
    files = loader.bank_line_files()
    assert files[0].name == "bank_lines.jsonl"
    # dedup logic: ids unique across the union
    ids = [l["id"] for l in loader.all_bank_lines()]
    assert len(ids) == len(set(ids))


def test_preview_never_touches_real_data():
    before = sorted(p.relative_to(DATA) for p in (DATA / "clients" / "larkhall").rglob("*"))
    files = [CLIENT_SEP / "bank" / "2026-10.csv", DATA / "starter" / "data" / "bank_lines.jsonl"]
    res = upload.preview_many(files, "larkhall")
    assert [r["kind"] for r in res] == ["bank-statement", "unknown"]
    assert res[0]["placed"] == "clients/larkhall/bank/2026-10.csv"
    assert before == sorted(p.relative_to(DATA) for p in (DATA / "clients" / "larkhall").rglob("*"))
    assert upload.DATA == DATA
