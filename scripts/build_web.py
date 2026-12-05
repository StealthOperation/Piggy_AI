"""Build the Piggy website.

    python3 scripts/build_web.py          # web/index.html (app.html + base.css + pig.html)
    python3 scripts/build_web.py --site   # also _site/: index.html plus a copy of out/, as deployed to GitHub Pages
"""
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
    (site / ".nojekyll").write_text("")
    print("built _site/ (index.html + out/)")
