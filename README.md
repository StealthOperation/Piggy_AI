# Larkhall Close Agent

We use Piggy to prepare and review VAT quarter closes for Larkhall Coffee Roasters Ltd. It reads client files,
explains bank lines, builds the nine UK VAT boxes, and flags questions for Fiona or Maya.

## Website

https://stealthoperation.github.io/Piggy_AI/ is our static site, built from `web/` and published from `main` by
`.github/workflows/pages.yml`.
It shows the worked and open quarters, box details, source previews, flags, messages, bank lines, and Fiona's checklist.
The site build includes `out/` and Larkhall's source files for same-site previews.

## How it runs by itself

A new file in `data/incoming/` or a decision in `out/decisions.json` starts the close on GitHub. It also runs at
07:00 UTC on Mondays, or when someone presses **Rebuild reports now**. The workflow files uploads, runs the tests, rebuilds
both quarters and their PDF and Excel working papers, then asks Pages to publish any changes. Code pull requests run
the tests without committing client data.

To connect Piggy:

1. Make a fine-grained token for `Piggy_AI` with Contents and Actions read/write.
2. Click **Connect GitHub** in Piggy and paste the token. It stays in this browser.
3. Drop files and choose **Send to GitHub**, or save Fiona's decisions from the Flags tab.

## Run locally

Install the Python dependencies, then run:

```sh
pip install -r requirements.txt
make web
make test
make open
make ui
```

`make web` builds the static site and serves it at http://localhost:8000. `make ui` starts the Streamlit review
screen at http://localhost:8501 and saves local decisions to `out/decisions.json`. We can also start it with
`LARKHALL_SAVE_DECISIONS=1 python3 -m streamlit run app.py --server.address 127.0.0.1`.
After editing the site files, rebuild with `python3 scripts/build_web.py`.

## Checking the numbers

`make test` runs the regression suite. `make verify` independently rereads the raw Stripe, TillPoint, bank,
invoice, and bill files, recalculates the key totals and checks each box against its records. It also compares
supplier bill PDFs with what we booked.

Use `make worked` for June–August 2026, `make open` for the September–November draft, and `make papers` for
working papers for both quarters. `make demo` runs the worked quarter, the open quarter, and the Streamlit UI.
`make upload` sorts files from `data/incoming/`; `make serve-upload` starts the upload page at
http://localhost:5000. We can also pass file paths to `python -m closeagent.upload`.

Pipeline output is in `out/<period>/`: `vat_return.json`, `records.json`, `flags.json`, `bank.json`, `payouts.json`,
`market_days.json`, `invoices.json`, and `exports.json`. The Keane & Keith data pack in `data/` is synthetic.
The code does not modify `data/`.

## Current results

| Box | Worked Jun-Aug 2026 | Tom's answer | Open Sep-Nov 2026 (draft) |
|---|---:|---|---:|
| 1 VAT on sales | £3,436.27 | equal | £2,521.93 |
| 4 VAT reclaimed | £1,904.10 | equal | £3,401.60 |
| 5 Net VAT | £1,532.17 | equal | -£879.67 (repayment) |
| 6 Sales ex VAT | £104,679 | equal | £111,019 |
| 7 Purchases ex VAT | £63,187 | equal | £83,612 |

Worked quarter: online sales, market Hot Drinks/Beans, wholesale and exports also equal Tom's figures. The 3 July
Stripe payout of £1,838.60 is £1,920.00 sales (38 charges), less a £45.00 refund and £36.40 fees. There are 16 low
flags, mostly pre-quarter invoices.

Open quarter: 26 flags for Fiona or Maya (6 high, 20 medium). They include the £400 "D OKONJO" payment, the £42
Stripe dispute, the £720 VAT charged on zero-rated green coffee (BCI-5512, kept out of Box 4), no cash banked for
28 November, and the "new bank details" email. Fiona's checklist has 12 pass, 8 need review, and 4 n/a.

## Uploading files

The website's Upload tab identifies files and shows where they would go. The public site does not save them; a local
`make ui` session files them. At the command line, put files in `data/incoming/` and run `make upload`, or pass
paths to `python -m closeagent.upload`. `make serve-upload` opens a drag-and-drop page at
http://localhost:5000.

Uploaded bank statements become `data/clients/larkhall/bank_lines_uploaded.jsonl`; the pipeline reads them
alongside the pack's lines and de-duplicates IDs. Existing files are not overwritten: a name clash gets a suffix
and a flag. Unrecognised files go to `unsorted/`. Run `make open` again after an upload.

## Working papers

`make papers` writes an Excel workbook, PDF, and `working_papers.json` under `out/<period>/working-papers/`.
The workbook has sheets W0–W9, including bank reconciliations, sales, purchases, the VAT return, queries, journals,
notes, and Fiona's checklist. The PDF follows Tom's two-page layout. The June–August W2, W3, and W4 figures match
his workbook. W1 compares with the statement's own running balance because the pack has no ledger export. W6
proposes the VAT control journal only. We do not produce a trial balance because the full ledger is not available.

## Flag decisions

On the static site, we can choose Accept, Reject, Ask client, or Include. Download or connect `decisions.json`,
put it at `out/decisions.json`, and the next `make open` applies it. Including a card spend with no receipt assumes
the standard VAT rate; including BCI-5512 adds its VAT to Box 4 without changing Box 7. Other Include decisions
mark the flag as decided without adding a purchase.

The backup Streamlit review site is https://larkhall-vat.streamlit.app. It is hosted on Streamlit Community Cloud
from `main`, redeploys when `main` changes, and shows the results committed in `out/`. Decisions made on that
public site stay in the visitor's browser session.

## Repository layout

```text
app.py             Streamlit review screen
closeagent/        loaders, calculations, ingestion, uploads, checklist, and working papers
data/              client files, inbox, reference files, and worked examples
out/               quarter results and local decisions
scripts/            static-site build
tests/              regression tests
web/                static Piggy site
```

## Not done

The chat needs an n8n webhook (`N8N_ASK_WEBHOOK`), and voice needs an ElevenLabs agent (`ELEVENLABS_AGENT_ID`);
both are configured in `CONFIG` in `web/app.html`. Level 3 for Marram & Moth is not included. We do not produce
a trial balance.
