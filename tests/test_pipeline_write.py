import json

from closeagent import pipeline


def sample_result(generated_at):
    return {
        "client": "Larkhall Coffee Roasters Ltd",
        "vrn": "GB901234511",
        "period": "2026-09..2026-11",
        "period_start": "2026-09-01",
        "period_end": "2026-11-30",
        "generated_at": generated_at,
        "status": "DRAFT",
        "boxes": {},
        "sales_summary": {},
        "purchase_summary": {},
        "answer_key_checks": [],
        "assumptions": [],
        "flag_counts": {},
        "inbox": {},
        "checklist": [],
        "records": [],
        "flags": [],
        "payouts": [],
        "market_days": [],
        "invoices": [],
        "exports": [],
        "bank": [],
    }


def test_write_preserves_time_until_output_changes(tmp_path, monkeypatch):
    monkeypatch.setattr(pipeline, "OUT", tmp_path)
    period = tmp_path / "2026-09_2026-11"
    pipeline.write(sample_result("2026-12-05T10:00:00"))
    pipeline.write(sample_result("2026-12-05T10:15:00"))

    output = json.loads((period / "vat_return.json").read_text())
    assert output["generated_at"] == "2026-12-05T10:00:00"

    changed = sample_result("2026-12-05T10:30:00")
    changed["bank"] = [{"id": "new-line"}]
    pipeline.write(changed)
    output = json.loads((period / "vat_return.json").read_text())
    assert output["generated_at"] == "2026-12-05T10:30:00"
