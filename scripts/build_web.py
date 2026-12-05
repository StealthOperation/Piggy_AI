"""Build the Piggy website."""
import shutil, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
app = (WEB / "app.html").read_text()
app = app.replace("/*BASE_CSS*/", (WEB / "base.css").read_text())
app = app.replace("<!--PIG_TEMPLATE-->", (WEB / "pig.html").read_text())
(WEB / "index.html").write_text(app)
print("built web/index.html")
if "--site" in sys.argv:
    site = ROOT / "_site"
    shutil.rmtree(site, ignore_errors=True)
    site.mkdir()
    shutil.copy(WEB / "index.html", site / "index.html")
    shutil.copytree(ROOT / "out", site / "out", ignore=shutil.ignore_patterns("cache", "*.log", "*.txt", "decisions.json"))
    shutil.copytree(ROOT / "data" / "clients" / "larkhall", site / "data" / "clients" / "larkhall")
    shutil.copytree(ROOT / "data" / "this-week" / "larkhall", site / "data" / "this-week" / "larkhall")
    shutil.copytree(ROOT / "data" / "worked-examples" / "larkhall", site / "data" / "worked-examples" / "larkhall")
    shutil.copytree(ROOT / "data" / "reference" / "exchange_rates", site / "data" / "reference" / "exchange_rates")
    (site / ".nojekyll").write_text("")
    print("built _site/ (index.html, out/, and Larkhall source files)")
