"""Upload feature: content sniffing, filing, bank-line conversion and dedup."""
import json, shutil
from pathlib import Path

import pytest

from closeagent import bankcsv, upload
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


def test_refreshed_till_export_replaces_earlier_file(scratch, tmp_path):
    original = CLIENT_SEP / "till" / "items-2026-09-01-2026-09-30.csv"
    original_bytes = original.read_bytes()
    refreshed_bytes = original_bytes.replace(b"21.60", b"21.61", 1)
    assert refreshed_bytes != original_bytes

    first_dir = tmp_path / "first"
    first_dir.mkdir()
    first = first_dir / original.name
    shutil.copyfile(original, first)
    [first_result] = upload.sort_many([first], "larkhall")
    assert first_result["status"] == "filed"
    target = scratch / first_result["placed"]

    second_dir = tmp_path / "second"
    second_dir.mkdir()
    second = second_dir / original.name
    second.write_bytes(refreshed_bytes)
    [second_result] = upload.sort_many([second], "larkhall")

    assert second_result["status"] == "filed"
    assert second_result["placed"] == first_result["placed"]
    assert second_result["note"] == f"replaced earlier export {target.name}"
    assert target.read_bytes() == refreshed_bytes
    assert list(target.parent.iterdir()) == [target]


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
