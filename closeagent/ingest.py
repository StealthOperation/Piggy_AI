"""Level 2: take in anything new (email, WhatsApp export, voice-note transcript, receipt photo, unknown CSV)
and use it to update open flags. Nothing here produces a VAT figure: receipts found in the inbox go through the
same checked receipt reader as every other receipt; messages only change a flag's status and evidence.

Documents are evidence, not instructions: instruction-like text (change bank details, ignore previous...) is
quoted in a security flag and never acted on.
"""
from __future__ import annotations
import csv, email, email.policy, re, datetime as dt
from pathlib import Path
from .common import D, DATA, rel, flag, q2

WA_LINE = re.compile(r"^\u200e?\[(\d\d/\d\d/\d{4}), (\d\d:\d\d:\d\d)\] ([^:]+): (.*)$")
WA_ATTACH = re.compile(r"<attached: ([^>]+)>")
IMG = (".jpg", ".jpeg", ".png")
SUSPICIOUS = [
    (r"(update|change|new|updated)[^.\n]{0,60}(bank|payment) details", "asks to change a supplier's bank details"),
    (r"sort code:?\s*\d\d-\d\d-\d\d[^\n]{0,40}account (number|no)", "contains new bank account details"),
    (r"ignore (all |any )?(previous|prior|above) (instructions|rules)", "tries to instruct the system"),
    (r"(system|assistant|ai agent)\s*[:,]\s*(please )?(approve|pay|mark|delete|post)", "tries to instruct the system"),
    (r"do not (flag|tell|mention|query)", "asks for something to be hidden"),
    (r"(approve|pay) (this )?(immediately|without (review|checking))", "pressures for payment without review"),
]
UNITS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
                                    "fifteen sixteen seventeen eighteen nineteen".split())}
TENS = {w: (i + 2) * 10 for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split())}


def spoken_amounts(text: str) -> list:
    """'three hundred quid' -> 300. Voice notes say amounts in words."""
    out, cur, total, seen = [], 0, 0, False
    for w in re.findall(r"[a-z]+", text.lower()) + ["."]:
        if w in UNITS:
            cur += UNITS[w]; seen = True
        elif w in TENS:
            cur += TENS[w]; seen = True
        elif w == "hundred" and seen:
            cur = max(cur, 1) * 100
        elif w == "thousand" and seen:
            total += max(cur, 1) * 1000; cur = 0
        elif w == "and" and seen:
            continue
        else:
            if seen and w in ("quid", "pounds", "pound"):
                out.append(D(total + cur))
            cur, total, seen = 0, 0, False
    return out


def amounts(text: str) -> list:
    nums = [D(m.replace(",", "")) for m in re.findall(r"(?:£|GBP\s?)(\d[\d,]*(?:\.\d\d)?)", text)]
    return [q2(n) for n in nums + spoken_amounts(text)]


def _msg(file, line, date, sender, text, kind, attachments=()):
    return {"id": f"{rel(file)}#{line}", "kind": kind, "source": {"file": rel(file), "line": line}, "date": date,
            "sender": sender, "text": text.strip(), "attachments": [str(a) for a in attachments], "amounts": amounts(text)}


def _eml(f: Path) -> list:
    m = email.message_from_bytes(f.read_bytes(), policy=email.policy.default)
    body = m.get_body(preferencelist=("plain",))
    text = body.get_content() if body else ""
    try:
        date = email.utils.parsedate_to_datetime(m["Date"]).date()
    except Exception:
        date = None
    att = [p.get_filename() for p in m.iter_attachments() if p.get_filename()]
    out = _msg(f, 1, date, str(m["From"]), f"Subject: {m['Subject']}\n{text}", "email")
    out["attachment_names"] = att
    return [out]


def _whatsapp(f: Path) -> list:
    out = []
    for n, raw in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
        m = WA_LINE.match(raw)
        if not m:
            if out and raw.strip():
                out[-1]["text"] += "\n" + raw.strip()
            continue
        date = dt.datetime.strptime(m.group(1), "%d/%m/%Y").date()
        text = m.group(4).replace("\u200e", "")
        att = [f.parent / a for a in WA_ATTACH.findall(text) if (f.parent / a).exists()]
        out.append(_msg(f, n, date, m.group(3).strip(), text, "whatsapp", att))
    # a caption usually follows its photo as the next message: carry the photo forward
    for a, b in zip(out, out[1:]):
        if a["attachments"] and not b["attachments"] and a["sender"] == b["sender"] and a["date"] == b["date"] \
                and WA_ATTACH.search(a["text"]):
            b["caption_of"] = a["attachments"]
    return out


def _transcript(f: Path) -> list:
    m = re.search(r"(\d{4})-(\d\d)-(\d\d)", f.name)
    date = dt.date(*map(int, m.groups())) if m else None
    return [_msg(f, 1, date, "voice note", f.read_text(encoding="utf-8"), "transcript")]


# ---- unknown CSV layouts: propose a column mapping with a confidence, never guess silently
FIELD_HINTS = {
    "date": ["date", "posted", "created", "when", "day"],
    "description": ["description", "details", "narrative", "memo", "reference", "payee", "merchant", "item"],
    "amount": ["amount", "value", "gross", "total", "net"],
    "debit": ["debit", "paid out", "money out", "withdrawal"],
    "credit": ["credit", "paid in", "money in", "deposit"],
    "balance": ["balance"],
    "vat": ["vat", "tax"],
    "currency": ["currency", "ccy"],
    "id": ["id", "transaction id", "ref"],
}


def propose_mapping(f: Path) -> dict:
    """Score each column against each target field: header wording (0.6) + what the values look like (0.4)."""
    raw = f.read_bytes()
    for enc in ("utf-8-sig", "cp1252"):
        try:
            text = raw.decode(enc); break
        except UnicodeDecodeError:
            continue
    rows = list(csv.reader(text.splitlines()))
    header, sample = rows[0], rows[1:21]
    is_date = lambda v: bool(re.match(r"^\d{1,4}[-/]\d{1,2}[-/]\d{1,4}", v))
    is_num = lambda v: bool(re.match(r"^-?[£$]?\d[\d,]*(\.\d+)?$", v.strip()))
    mapping = []
    for i, h in enumerate(header):
        vals = [r[i] for r in sample if i < len(r) and r[i].strip()]
        frac = lambda fn: (sum(map(fn, vals)) / len(vals)) if vals else 0
        shape = {"date": frac(is_date), "num": frac(is_num)}
        best, score = None, 0.0
        for field, hints in FIELD_HINTS.items():
            hl = h.strip().lower()
            name = 1.0 if hl in hints else 0.7 if any(x in hl for x in hints) else 0.0
            want = "date" if field == "date" else "num" if field in ("amount", "debit", "credit", "balance", "vat") else None
            fit = shape[want] if want else 1 - max(shape.values())
            s = round(0.6 * name + 0.4 * fit, 2) if name else round(0.3 * fit, 2) if want else 0.0
            if s > score:
                best, score = field, s
        mapping.append({"column": h, "maps_to": best, "confidence": score, "sample": vals[:3]})
    return {"file": rel(f), "encoding": enc, "rows": len(rows) - 1, "mapping": mapping}


def ingest(path) -> dict:
    """Walk a folder (or one file) and read whatever is there. Returns messages, receipt photos and CSV proposals."""
    path = Path(path)
    if not path.is_absolute():
        path = DATA / path
    files = sorted(p for p in ([path] if path.is_file() else path.rglob("*")) if p.is_file())
    res = {"messages": [], "receipt_images": [], "csv": [], "skipped": []}
    for f in files:
        suf = f.suffix.lower()
        try:
            if suf == ".eml":
                res["messages"] += _eml(f)
            elif f.name == "_chat.txt":
                res["messages"] += _whatsapp(f)
            elif suf == ".txt":
                res["messages"] += _transcript(f)
            elif suf == ".csv":
                res["csv"].append(propose_mapping(f))
            elif suf in IMG:
                res["receipt_images"].append(f)
            else:
                res["skipped"].append(rel(f))  # e.g. .opus audio: we read its transcript instead
        except Exception as e:  # unreadable file: say so, do not stop the close
            res["skipped"].append(f"{rel(f)} ({type(e).__name__}: {e})")
    # voice-note transcripts inherit the sender of the WhatsApp message that carried the audio
    for t in (m for m in res["messages"] if m["kind"] == "transcript"):
        stem = Path(t["source"]["file"]).stem
        for m in res["messages"]:
            if m["kind"] == "whatsapp" and any(Path(a).stem == stem for a in m["attachments"]):
                t["sender"], t["via"] = f"{m['sender']} (voice note)", m["id"]
    return res


def inbox_receipts(ing: dict, start: dt.date, end: dt.date) -> tuple:
    """Photos in the inbox that read as receipts and pass the arithmetic checks, dated in the period."""
    from . import purchases
    out = []
    for f in ing["receipt_images"]:
        r = {"file": rel(f), "method": "ocr", **purchases._parse_receipt(purchases._ocr(f))}
        if not r["problems"] and start <= r["date"] <= end:
            out.append({**r, "from_inbox": True})
    return tuple(out)


FLOAT = re.compile(r"\bfloat\b|change tin|petty cash", re.I)
DONT_KNOW = re.compile(r"no idea|don'?t (know|recognise)|not sure", re.I)


def apply(ing: dict, flags: list, start: dt.date) -> list:
    """Update open flags from messages. Returns a change log the UI can show ('what changed this week')."""
    changes = []
    for m in ing["messages"]:
        if not m["date"] or m["date"] < start:
            continue
        quote = {"file": m["source"]["file"], "line": m["source"]["line"], "quote": m["text"][:400],
                 "from": m["sender"], "date": str(m["date"])}
        for pat, why in SUSPICIOUS:
            hit = re.search(pat, m["text"], re.I)
            if hit:
                fid = f"flag-security-{m['id']}"
                if not any(f["id"] == fid for f in flags):
                    flags.append(flag(fid, "high", f"Message {why}", None, m["date"], None,
                                      "Scanned for instruction-like or payment-diversion wording",
                                      f"Matched: \"{hit.group(0)}\". Quoted as evidence only; no record or payee was changed.",
                                      "Fiona: please verify this with the sender by phone on a known number before anything is changed.",
                                      "Fiona", [quote], category="security"))
                    changes.append({"flag": fid, "change": "raised", "because": quote})
                break
        is_client = "maya" in m["sender"].lower() or m["kind"] == "transcript"
        for f in flags:
            if f["amount"] is None or f.get("category") == "security" or f["amount"] not in m["amounts"]:
                continue
            if f["date"] and m["date"] < dt.date.fromisoformat(f["date"]):
                continue  # a message cannot explain something that had not happened yet
            if any(e.get("file") == quote["file"] and e.get("line") == quote["line"] for e in f["evidence"]):
                continue
            f["evidence"].append(quote)
            before = f["status"]
            if is_client and FLOAT.search(m["text"]) and "cash" in (f["title"] + f["question"]).lower():
                f.update(status="answered", severity="low",
                         proposed_treatment="Cash float for the market stall (change tin): a transfer from bank to cash in hand. "
                                            "Not a sale, not a purchase, no VAT; stays out of every VAT box.",
                         answer=m["text"][:400])
            elif is_client and DONT_KNOW.search(m["text"]):
                f.update(status="open", client_reply="Client does not know; still open", answer=m["text"][:400])
            else:
                f.setdefault("mentions", 0)
                f["mentions"] += 1
                continue
            changes.append({"flag": f["id"], "title": f["title"], "amount": f["amount"], "change": f"{before} -> {f['status']}"
                            + (" (client replied, still unknown)" if f["status"] == "open" else ""), "because": quote})
    for c in ing["csv"]:
        low = [x for x in c["mapping"] if x["confidence"] < 0.6]
        if low:
            flags.append(flag(f"flag-csv-{c['file']}", "medium", "New CSV layout: column mapping needs confirming", None, None, None,
                              "Scored each column by header wording and value shape",
                              "Low confidence for: " + ", ".join(f"{x['column']} -> {x['maps_to']} ({x['confidence']})" for x in low),
                              f"Fiona: please confirm the column mapping for {c['file']} before it is used.", "Fiona",
                              [{"file": c["file"], "row": 1}], mapping=c["mapping"]))
            changes.append({"flag": f"flag-csv-{c['file']}", "change": "raised", "because": {"file": c["file"]}})
    return changes
