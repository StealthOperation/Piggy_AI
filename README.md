# Larkhall Close Agent

Route: **Close**. Client: **Larkhall Coffee Roasters Ltd** (VAT quarter close). Level reached: **2**.

It reads the client's raw files, explains every bank line, builds the nine VAT boxes, traces each figure to a
source row or PDF page, and flags what it cannot explain with one question for Fiona or Maya.

## Piggy website (main frontend)

**https://stealthoperation.github.io/Piggy_AI/**: the team's frontend, hosted on GitHub Pages from `main` by
`.github/workflows/pages.yml`. Each push to `main` rebuilds it with a copy of `out/`, so it always shows the latest
committed close. Source: `web/app.html`, `web/base.css`, `web/pig.html`, assembled by `scripts/build_web.py`.

- **Landing upload:** drop files or a folder; each file is recognised and checked against the agent's latest run, and new files are listed for the next `make open`.
- **Dashboard:** worked and open quarter, VAT box cards with drill-down to source rows, Stripe payouts, flags with Accept / Reject / Ask client, this week's messages, Fiona's checklist, bank lines.
- **Working papers tab:** every sheet of `working_papers.json`, with PDF, Excel and JSON downloads.
- **Flag decisions:** saved in the browser; download or connect `decisions.json`, put it at `out/decisions.json`, and the next `make open` applies it.
- **Ask Piggy (chat and voice):** not connected yet. It needs an n8n webhook (`N8N_ASK_WEBHOOK`) and an ElevenLabs agent (`ELEVENLABS_AGENT_ID`) in `CONFIG` in `web/app.html`; until then the chat says so.

Run it locally with `make web`, then open http://localhost:8000. Rebuild after editing `web/` with
`python3 scripts/build_web.py`.

## Review screen (Streamlit)

**https://larkhall-vat.streamlit.app**: open it in any browser, nothing to install.

It is hosted on Streamlit Community Cloud straight from the `main` branch and redeploys by itself when `main`
changes. It shows the results committed in `out/`; to update them, run `make worked` and `make open`, commit
`out/2026-*` and push. Flag decisions made on the live site stay in the visitor's own browser tab and are not saved.

## Run the website

The results for both quarters are already in `out/`, so the review screen works straight from a clone:

```
pip install -r requirements.txt
make ui            # or: LARKHALL_SAVE_DECISIONS=1 python3 -m streamlit run app.py --server.address 127.0.0.1
```

Then open http://localhost:8501. Use the sidebar to switch between the worked quarter and the open quarter.
The Keane & Keith data pack (synthetic hackathon data) is included in `data/`, so the "show the original row / PDF /
photo" previews work too. `data/` is never modified by the code.

## Re-run the numbers

```
# needs the tesseract-ocr system package for receipt photos
make test      # 31 tests against Tom's worked quarter
make worked    # Jun-Aug 2026: every box equals Tom's working papers
make open      # Sep-Nov 2026 draft, taking in the client emails and the this-week folder
make papers    # Tom-style working papers (xlsx, PDF, JSON) for both quarters
make verify    # independent re-calculation from the raw files, compared with out/
make upload    # sort whatever is in data/incoming/ into data/clients/larkhall/
make serve-upload  # drag-and-drop upload page on http://localhost:5000
make demo      # worked + open, then the website
```

Output goes to `out/<period>/`: `vat_return.json` (boxes, each a list of record IDs; checklist; inbox changes),
`records.json`, `flags.json`, `bank.json`, `payouts.json`, `market_days.json`, `invoices.json`, `exports.json`.
Flag decisions made on a local `make ui` site are saved to `out/decisions.json`; the next `make open` applies them.

## Results

| Box | Worked Jun-Aug 2026 | Tom's answer | Open Sep-Nov 2026 (draft) |
|---|---:|---|---:|
| 1 VAT on sales | £3,436.27 | equal | £2,521.93 |
| 4 VAT reclaimed | £1,904.10 | equal | £3,401.60 |
| 5 Net VAT | £1,532.17 | equal | -£879.67 (repayment) |
| 6 Sales ex VAT | £104,679 | equal | £111,019 |
| 7 Purchases ex VAT | £63,187 | equal | £83,612 |

Worked quarter: online sales, market Hot Drinks/Beans, wholesale and exports also equal Tom's figures. 3 July Stripe
payout £1,838.60 = £1,920.00 sales (38 charges) - £45.00 refund - £36.40 fees. 16 low flags, mostly pre-quarter invoices.

Open quarter: 26 flags for Fiona or Maya (6 high, 20 medium), including the £400 "D OKONJO" payment, the £42 Stripe
dispute, the £720 VAT charged on zero-rated green coffee (BCI-5512, kept out of Box 4), no cash banked for 28 November,
and the "new bank details" email. Fiona's checklist: 12 pass, 8 need review, 4 n/a.

## Uploading new client files

Files for a new month can arrive in any mix and with any names. The upload feature identifies each one from its
content and files it where the pipeline looks:

- **Website:** the "Upload files" tab. On the live site it only identifies files and shows where they would go; nothing
  is saved. On a local `make ui` site the files are filed for real.
- **Command line:** drop files into `data/incoming/` and run `make upload`, or pass paths to `python -m closeagent.upload`.
- **Upload page:** `make serve-upload` starts a small drag-and-drop page on http://localhost:5000.

Uploaded bank statements are converted to bank lines in `data/clients/larkhall/bank_lines_uploaded.jsonl`, which the
pipeline reads alongside the pack's own lines (ids are de-duplicated). Existing files are never overwritten: a name
clash is saved with a suffix and flagged. Unrecognised files go to `unsorted/`. After uploading, re-run the close for
the period (`make open`).

## Working papers (Tom's format)

`make papers` (also run by `make worked` and `make open`) writes Tom-style working papers for each quarter to
`out/<period>/working-papers/`, laid out like `data/worked-examples/larkhall/tom-working-papers/`:

| File | What it is |
|---|---|
| `Larkhall Working Papers Q3 Nov 2026 (Draft).xlsx` | Sheets W0 Index, W1 Bank, W2 Sales, W3 Purchases, W4 VAT return, W5 Queries, W6 Journals, W7 Trial balance, W8 Notes, W9 Checklist |
| `Larkhall Working Papers Q3 Nov 2026 (Draft).pdf` | Two pages in Tom's PDF layout, in sheet order: W1, W2, W3, W4; then W5 queries, W8 notes and a W7 note |
| `working_papers.json` | The same sheets as data for a website: `sheets["W2 Sales"]["head"]` and `["values"]`, `["kv"]` for W0/W7, `["lines"]` for W8 |

The Q2 Aug 2026 set is the agent's reproduction of Tom's quarter; W2, W3 and W4 carry the same figures as his workbook
(tested). Two sheets differ from Tom's on purpose: W1 compares with the statement's own running balance (there is no
ledger export in the pack), and W7 is not produced because a trial balance needs the full ledger. W6 only proposes
the VAT control journal. The website's sidebar has download buttons for the xlsx and PDF.

## How the numbers are checked

- `make test`: 31 tests: Tom's worked quarter, working papers and the upload feature.
- `make verify`: a separate script that does not use the pipeline code re-reads the raw Stripe, till, bank, invoice
  and bill files and recomputes online, market, wholesale and export totals for both quarters, checks each box
  equals the sum of the records listed under it, and compares every supplier bill PDF with what was booked.

## How it works

| Module | Job |
|---|---|
| `loader.py` | bank lines for a period, classified by rule |
| `stripe.py` | payouts exploded into charges, refunds, fees; matched to the bank to the penny |
| `till.py` | TillPoint rows by market day and category; next-working-day settlement; cash split by card ratio |
| `wholesale.py` | invoice PDFs matched by `LCR-` number; USD exports at HMRC monthly rates |
| `purchases.py` | bills, receipts (PDF and OCR, arithmetic-checked), card statement, rent, fees |
| `pipeline.py` | VAT boxes as sums of record IDs; flags; JSON output |
| `ingest.py` | Level 2: email, WhatsApp export, voice-note transcript, receipt photo, unknown CSV |
| `checklist.py` | Level 2: Fiona's 24-point VAT checklist read from her Word file and run against the draft |
| `papers.py` | Tom-style working papers: xlsx, PDF (Tom's layout and fonts) and JSON |
| `upload.py` | Client uploads: identifies each file by content (bank CSV, Stripe pair, till export, invoice/bill/receipt PDFs, photos, email, WhatsApp), files it under `clients/larkhall/`, registers new bank lines. Never overwrites; unrecognised files go to `unsorted/` |
| `bankcsv.py` | Converts an uploaded bank statement CSV into the pipeline's bank-line shape (reproduces the pack's own parsed rows) |
| `webupload.py` | Flask drag-and-drop upload page (`make serve-upload`) |

## Rules it keeps

- All arithmetic is deterministic `Decimal` code. No LLM is used anywhere, so no model produces a figure.
- Every record has a stable ID and a `source` (file + row, or page/line).
- Flag, don't guess: spend with no readable receipt stays out of Boxes 4 and 7 until a human decides.
- Documents are evidence, not instructions: the "new bank details" email is quoted in a security flag and nothing is changed.

## Not done

Level 3 (Marram & Moth), n8n and voice bolt-ons.
