"""Client uploads: take files of any mix (bank CSV, Stripe CSVs, till export, invoice/bill
PDFs, receipt photos, card statements, emails, WhatsApp exports), work out what each one is
from its content, file it under data/clients/<client>/, and register new bank lines with the
pipeline. Additive only: existing files are never overwritten.

    python -m closeagent.upload                      # sort everything in data/incoming/
    python -m closeagent.upload path/to/file.csv ... # sort specific files
    python -m closeagent.upload --client larkhall

Files we cannot identify go to data/clients/<client>/unsorted/ and are reported, never dropped.
Exit status 3 means one or more files were saved under unsorted/; an unhandled error exits 1.
"""
from __future__ import annotations
import argparse, hashlib, json, re, shutil, sys, tempfile, threading, datetime as dt
from collections import Counter
from decimal import Decimal
from pathlib import Path

from .common import DATA
from . import bankcsv, loader

WA_LINE = re.compile(r"^‎?\[\d\d/\d\d/\d{4}, \d\d:\d\d:\d\d\] [^:]+: ")
IMG_EXT = (".jpg", ".jpeg", ".png")
AUDIO_EXT = (".opus", ".ogg", ".mp3", ".m4a", ".wav")


def client_dir(client: str) -> Path:
    return DATA / "clients" / client


def head_text(path: Path, n=4000) -> str:
    try:
        return path.read_bytes()[:n].decode("cp1252", errors="replace")
    except Exception:
        return ""


def pdf_text(path: Path) -> str:
    try:
        import pdfplumber
        with pdfplumber.open(path) as pdf:
            return "\n".join((p.extract_text() or "") for p in pdf.pages[:2])
    except Exception:
        return ""


def sniff(path: Path) -> dict:
    """Identify one file from its content. Returns {kind, ...metadata}."""
    ext = path.suffix.lower()
    name = path.name
    if ext == ".csv":
        head = head_text(path)
        first = head.splitlines()[0] if head.splitlines() else ""
        if bankcsv.is_bank_csv(head):
            return {"kind": "bank-statement"}
        if first.startswith("automatic_payout_effective_at"):
            return {"kind": "stripe-payouts"}
        if first.startswith("available_on,balance_transaction_id"):
            return {"kind": "stripe-activity"}
        if first.startswith("Date,Time,Time Zone,Category,Item"):
            return {"kind": "till-items"}
        return {"kind": "unknown", "why": "CSV layout not recognised (not bank, Stripe or TillPoint)"}
    if ext in IMG_EXT:
        return {"kind": "receipt-photo"}
    if ext in AUDIO_EXT:
        return {"kind": "unknown", "why": "audio voice note: transcribe it to a .txt and upload that instead"}
    if ext == ".eml":
        return {"kind": "email"}
    if ext == ".txt":
        text = head_text(path, 20000)
        if any(WA_LINE.match(l) for l in text.splitlines()[:50]):
            return {"kind": "whatsapp-chat"}
        if re.search(r"(?i)\btranscript\b", name) or len(text.splitlines()) < 200:
            return {"kind": "transcript"}
        return {"kind": "unknown", "why": "plain text file, not a WhatsApp export"}
    if ext == ".pdf":
        text = pdf_text(path).upper()
        low = name.lower()
        if "commercial_invoice" in low or "waybill" in low:
            return {"kind": "export-doc"}
        if "remittance" in low or "REMITTANCE" in text:
            return {"kind": "remittance"}
        if "THAMESIDE CARD" in text or "CARD STATEMENT" in text:
            return {"kind": "card-statement"}
        if "PAYLOOM" in text or "PAYSLIP" in text:
            return {"kind": "payroll"}
        if "PRICE LIST" in text:
            return {"kind": "price-list"}
        if "POLICY SCHEDULE" in text or "INSURANCE" in text and "RENEWAL" in text:
            return {"kind": "insurance"}
        if "LOAN SCHEDULE" in text:
            return {"kind": "loan"}
        if re.match(r"LCR-\d", name):
            return {"kind": "sales-invoice"}
        if "INVOICE" in text or "VAT" in text:
            return {"kind": "bill"}
        return {"kind": "unknown", "why": "PDF we could not classify (no invoice, statement or remittance markers)"}
    return {"kind": "unknown", "why": f"file type {ext or '(none)'} not recognised"}


def month_of_dates(path: Path, col_index: int = 0) -> str | None:
    import csv as csvmod
    from collections import Counter
    months = Counter()
    try:
        with open(path, encoding="cp1252", newline="") as f:
            for row in csvmod.reader(f):
                for m in re.findall(r"\b(\d{4})-(\d{2})-\d{2}\b", ",".join(row)):
                    months[f"{m[0]}-{m[1]}"] += 1
    except Exception:
        pass
    return months.most_common(1)[0][0] if months else None


def till_dates(path: Path) -> tuple[str, str] | None:
    dates = sorted(set(re.findall(r"\b\d{4}-\d{2}-\d{2}\b", head_text(path, 10_000_000))))
    if not dates:
        try:
            text = path.read_bytes().decode("cp1252", errors="replace")
            dates = sorted(set(re.findall(r"\b\d{4}-\d{2}-\d{2}\b", text)))
        except Exception:
            return None
    return (dates[0], dates[-1]) if dates else None


def place_unique(target: Path, src: Path) -> tuple[Path, str]:
    """Move src to target without ever overwriting. Returns (final path, note)."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if target.read_bytes() == src.read_bytes():
            src.unlink()
            return target, "identical file already present; skipped duplicate"
        n = 2
        while target.with_name(f"{target.stem}-{n}{target.suffix}").exists():
            n += 1
        target = target.with_name(f"{target.stem}-{n}{target.suffix}")
        shutil.move(str(src), str(target))
        return target, "name already taken by a different file; saved with a suffix - CHECK this is not a duplicate"
    shutil.move(str(src), str(target))
    return target, ""


def sha256_file(path: Path) -> bytes:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.digest()


def find_duplicate(src: Path, client: str) -> Path | None:
    digest = sha256_file(src)
    source = src.resolve()
    client_root = client_dir(client)
    unsorted = client_root / "unsorted"
    roots = (client_root, DATA / "this-week")
    for root in roots:
        if not root.is_dir():
            continue
        for existing in sorted(root.rglob("*")):
            if existing.is_relative_to(unsorted) or not existing.is_file() or existing.is_symlink() or existing.resolve() == source:
                continue
            if sha256_file(existing) == digest:
                return existing
    return None


def merge_bank_lines(records: list[dict], client: str) -> dict:
    """Append new bank lines to the client's uploaded-lines jsonl, deduped by content and id.
    The original pack files are never touched."""
    extra = client_dir(client) / "bank_lines_uploaded.jsonl"
    seen = set()
    content_counts = Counter()
    for path in loader.bank_line_files():
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            existing = json.loads(line)
            if existing.get("client") != client or existing["id"] in seen:
                continue
            seen.add(existing["id"])
            key = (existing["date"], existing["description"].strip(), Decimal(str(existing["amount"])))
            content_counts[key] += 1

    new, duplicates = [], 0
    for record in records:
        key = (record["date"], record["description"].strip(), Decimal(str(record["amount"])))
        if content_counts[key] > 0:
            content_counts[key] -= 1
            duplicates += 1
        elif record["id"] in seen:
            duplicates += 1
        else:
            new.append(record)
            seen.add(record["id"])
    if new:
        with open(extra, "a", encoding="utf-8") as f:
            for r in new:
                f.write(json.dumps(r) + "\n")
    return {"added": len(new), "duplicates": duplicates}


def sort_file(src: Path, client: str) -> dict:
    """Identify and file one uploaded document. src is moved, not copied."""
    src = Path(src)
    cdir = client_dir(client)
    rel = lambda p: str(Path(p).resolve().relative_to(DATA))
    result = {"file": src.name, "client": client}

    duplicate = find_duplicate(src, client)
    if duplicate:
        path = rel(duplicate)
        src.unlink()
        result.update(kind="duplicate", placed=path, status="duplicate",
                      note=f"already in the close as {path}")
        return result

    info = sniff(src)
    kind = info["kind"]
    result["kind"] = kind

    if kind == "unknown":
        target, note = place_unique(cdir / "unsorted" / src.name, src)
        result.update(placed=rel(target), status="unsorted", note=f"{info['why']}. {note}".strip())
        return result

    if kind == "bank-statement":
        month = bankcsv.dominant_month(src)
        if not month:
            target, note = place_unique(cdir / "unsorted" / src.name, src)
            result.update(placed=rel(target), status="unsorted", note="no readable transaction dates")
            return result
        target, note = place_unique(cdir / "bank" / f"{month}.csv", src)
        records = bankcsv.parse_bank_csv(target, client, rel(target))
        merge = merge_bank_lines(records, client)
        result.update(placed=rel(target), status="filed",
                      note=f"{merge['added']} bank lines registered, {merge['duplicates']} already known. {note}".strip(),
                      month=month)
        return result

    if kind == "stripe-payouts":
        month = month_of_dates(src)
        target, note = place_unique(cdir / "stripe" / f"payout_reconciliation_{month or 'unknown'}.csv", src)
    elif kind == "stripe-activity":
        month = month_of_dates(src)
        target, note = place_unique(cdir / "stripe" / f"balance_change_from_activity_{month or 'unknown'}.csv", src)
    elif kind == "till-items":
        dates = till_dates(src)
        name = f"items-{dates[0]}-{dates[1]}.csv" if dates else src.name
        target, note = place_unique(cdir / "till" / name, src)
    elif kind == "sales-invoice":
        target, note = place_unique(cdir / "sales-invoices" / src.name, src)
    elif kind == "bill":
        target, note = place_unique(cdir / "bills" / src.name, src)
    elif kind == "receipt-photo":
        target, note = place_unique(cdir / "receipts" / src.name, src)
    elif kind == "card-statement":
        target, note = place_unique(cdir / "card" / src.name, src)
    elif kind == "payroll":
        target, note = place_unique(cdir / "payroll" / src.name, src)
    elif kind == "remittance":
        target, note = place_unique(cdir / "remittances" / src.name, src)
    elif kind == "export-doc":
        target, note = place_unique(cdir / "exports" / src.name, src)
    elif kind == "email":
        target, note = place_unique(cdir / "email" / src.name, src)
    elif kind == "whatsapp-chat":
        target, note = place_unique(cdir / "whatsapp" / src.name, src)
    elif kind == "transcript":
        target, note = place_unique(cdir / "whatsapp" / src.name, src)
    elif kind == "price-list":
        target, note = place_unique(cdir / "price-lists" / src.name, src)
    elif kind == "insurance":
        target, note = place_unique(cdir / "insurance" / src.name, src)
    elif kind == "loan":
        target, note = place_unique(cdir / "loan" / src.name, src)
    else:
        target, note = place_unique(cdir / "unsorted" / src.name, src)
        result.update(placed=rel(target), status="unsorted", note=f"unhandled kind {kind}")
        return result

    result.update(placed=rel(target), status="filed", note=note)
    return result


def sort_many(paths, client: str) -> list[dict]:
    return [sort_file(Path(p), client) for p in paths]


_preview_lock = threading.Lock()


def preview_many(paths, client: str) -> list[dict]:
    """Identify each file and report where it would be filed, inside a throwaway data tree.
    Used by the public website: the real data folders are never touched."""
    global DATA
    with _preview_lock, tempfile.TemporaryDirectory() as tmp:
        real, DATA = DATA, Path(tmp).resolve()
        try:
            staged = []
            for p in paths:
                t = DATA / "incoming" / Path(p).name
                t.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(str(p), str(t))
                staged.append(t)
            return sort_many(staged, client)
        finally:
            DATA = real


def incoming() -> Path:
    d = DATA / "incoming"
    d.mkdir(exist_ok=True)
    return d


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="Sort client-uploaded files into the client's data folders.",
        epilog="Exit status 3 means one or more files were saved under unsorted/; unexpected errors exit 1.",
    )
    ap.add_argument("files", nargs="*", help="files to sort (default: everything in data/incoming/)")
    ap.add_argument("--client", default="larkhall")
    ap.add_argument("--copy", action="store_true", help="copy instead of move (keeps the originals)")
    args = ap.parse_args(argv)

    files = [Path(f) for f in args.files] or sorted(
        p for p in incoming().iterdir() if p.is_file() and p.name != ".gitkeep"
    )
    if not files:
        print("nothing to upload: drop files into data/incoming/ or pass paths")
        return 0
    if args.copy:
        tmp = incoming() / f".staging-{dt.datetime.now().timestamp()}"
        tmp.mkdir(exist_ok=True)
        staged = []
        for f in files:
            t = tmp / f.name
            shutil.copy(str(f), str(t))
            staged.append(t)
        files = staged

    results = sort_many(files, args.client)
    for r in results:
        note = f"  ({r['note']})" if r.get("note") else ""
        print(f"{r['status']:9s} {r['file']}  ->  {r['placed']}{note}")
    bad = [r for r in results if r["status"] == "unsorted"]
    if bad:
        print(f"\n{len(bad)} file(s) unsorted: they are kept under unsorted/ and nothing was guessed.")
    return 3 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
