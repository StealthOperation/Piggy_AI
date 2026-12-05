"""Small upload page for the client: drag files in, they are identified and filed into the
client's data folders by closeagent.upload. Run:

    python -m closeagent.webupload            # http://localhost:5000
    python -m closeagent.webupload --port 8080

Then rerun the pipeline for the new period (make open / python -m closeagent.pipeline --period ...).
"""
from __future__ import annotations
import argparse, html, shutil, datetime as dt
from pathlib import Path
from flask import Flask, request, render_template_string

from .upload import sort_many, incoming

PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Larkhall — upload records</title>
<style>
  body { font-family: system-ui, sans-serif; max-width: 760px; margin: 2.5em auto; padding: 0 1em; color: #1c1c1c; }
  h1 { font-size: 1.4em; }
  #drop { border: 2px dashed #9a9a9a; border-radius: 10px; padding: 3em 1em; text-align: center; color: #555; cursor: pointer; }
  #drop.over { border-color: #2f6f4f; background: #f0f7f2; }
  table { border-collapse: collapse; width: 100%; margin-top: 1.5em; font-size: .92em; }
  td, th { border-bottom: 1px solid #e2e2e2; text-align: left; padding: .45em .6em; vertical-align: top; }
  .filed { color: #2f6f4f; font-weight: 600; }
  .unsorted { color: #a33b3b; font-weight: 600; }
  .note { color: #666; font-size: .88em; }
  button { margin-top: 1em; padding: .55em 1.4em; border: 0; border-radius: 6px; background: #2f6f4f; color: #fff; font-size: 1em; cursor: pointer; }
</style>
</head>
<body>
<h1>Upload records — Larkhall Coffee Roasters</h1>
<p>Drop bank statements, Stripe exports, till exports, invoices, bills, receipts, card statements or emails.
Each file is identified by its content and filed in the right place. Anything unrecognised is kept aside and reported — nothing is guessed.</p>
<form method="post" action="/upload" enctype="multipart/form-data">
  <div id="drop">Drop files here or click to choose<input id="picker" type="file" name="files" multiple hidden></div>
  <div id="chosen"></div>
  <button type="submit">Upload</button>
</form>
{% if results %}
<table>
  <tr><th>File</th><th>Identified as</th><th>Filed to</th><th></th></tr>
  {% for r in results %}
  <tr>
    <td>{{ r.file }}</td>
    <td>{{ r.kind }}</td>
    <td>{{ r.placed }}<div class="note">{{ r.note }}</div></td>
    <td class="{{ r.status }}">{{ r.status }}</td>
  </tr>
  {% endfor %}
</table>
<p class="note">Now rerun the close pipeline for the period covering these files.</p>
{% endif %}
<script>
  const drop = document.getElementById('drop'), picker = document.getElementById('picker'),
        chosen = document.getElementById('chosen');
  drop.onclick = () => picker.click();
  drop.ondragover = e => { e.preventDefault(); drop.classList.add('over'); };
  drop.ondragleave = () => drop.classList.remove('over');
  drop.ondrop = e => { e.preventDefault(); drop.classList.remove('over'); picker.files = e.dataTransfer.files; show(); };
  picker.onchange = show;
  function show() { chosen.textContent = [...picker.files].map(f => f.name).join(', '); }
</script>
</body>
</html>"""

app = Flask(__name__)


@app.get("/")
def index():
    return render_template_string(PAGE, results=None)


@app.post("/upload")
def upload():
    client = request.args.get("client", "larkhall")
    staging = incoming() / f".web-{dt.datetime.now().timestamp()}"
    staging.mkdir(parents=True, exist_ok=True)
    staged = []
    for f in request.files.getlist("files"):
        if not f.filename:
            continue
        dest = staging / Path(f.filename).name
        f.save(str(dest))
        staged.append(dest)
    results = sort_many(staged, client) if staged else []
    shutil.rmtree(staging, ignore_errors=True)
    for r in results:
        r["note"] = r.get("note", "")
    return render_template_string(PAGE, results=results)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=5000)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()
    app.run(host=args.host, port=args.port)


if __name__ == "__main__":
    main()
