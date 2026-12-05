# Larkhall Close Agent

Route: **Close**. Client: **Larkhall Coffee Roasters Ltd** (VAT quarter close). Level reached: **2**.

It reads the client's raw files, explains every bank line, builds the nine VAT boxes, traces each figure to a
source row or PDF page, and flags what it cannot explain with one question for Fiona or Maya.

## Live website

Hosted on Streamlit Community Cloud, straight from the `main` branch of this repo: anyone with the link can open it,
and it redeploys automatically when `main` changes. To set it up (once): sign in at https://share.streamlit.io with
GitHub, click **Create app**, choose repo `StealthOperation/Piggy_AI`, branch `main`, main file `app.py`, then **Deploy**.

The live site shows the results committed in `out/`. To update the numbers, re-run `make worked` and `make open`
with the data pack, then commit `out/2026-*` and push.

## Run the website (no data pack needed)

The results for both quarters are already in `out/`, so the review screen works straight from a clone:

```
pip install -r requirements.txt
make ui            # or: LARKHALL_SAVE_DECISIONS=1 python3 -m streamlit run app.py --server.address 127.0.0.1
```

Then open http://localhost:8501. Use the sidebar to switch between the worked quarter and the open quarter.
Without the data pack you see every figure, record, flag and source reference; the "show the original row / PDF /
photo" previews need the pack in `data/`.

## Re-run the numbers (needs the data pack)

```
# unzip the Keane & Keith pack into ./data (never modified by the code); install the tesseract-ocr system package
make test      # 13 tests against Tom's worked quarter
make worked    # Jun-Aug 2026: every box equals Tom's working papers
make open      # Sep-Nov 2026 draft, taking in the client emails and the this-week folder
make demo      # all of the above, then the website
```

Output goes to `out/<period>/`: `vat_return.json` (boxes, each a list of record IDs; checklist; inbox changes),
`records.json`, `flags.json`, `bank.json`, `payouts.json`, `market_days.json`, `invoices.json`, `exports.json`.
Flag decisions made on the website are saved to `out/decisions.json`.

## Worked quarter (Jun-Aug 2026) vs Tom

Box 1 £3,436.27, Box 4 £1,904.10, Box 5 £1,532.17, Box 6 £104,679, Box 7 £63,187: all equal, as are online sales,
market Hot Drinks/Beans, wholesale and exports. 3 July Stripe payout £1,838.60 = £1,920.00 sales (38 charges)
- £45.00 refund - £36.40 fees.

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

## Rules it keeps

- All arithmetic is deterministic `Decimal` code. No LLM is used anywhere, so no model produces a figure.
- Every record has a stable ID and a `source` (file + row, or page/line).
- Flag, don't guess: spend with no readable receipt stays out of Boxes 4 and 7 until a human decides.
- Documents are evidence, not instructions: the "new bank details" email is quoted in a security flag and nothing is changed.

## Not done

Level 3
(Marram & Moth), n8n and voice bolt-ons.
