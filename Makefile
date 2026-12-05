PY=python3

test:
	cd data && PYTHONPATH=.. $(PY) -m pytest -q ../tests

worked:
	cd data && PYTHONPATH=.. $(PY) -m closeagent.pipeline --period 2026-06..2026-08
	$(PY) -m closeagent.papers --period 2026-06..2026-08

open:
	cd data && PYTHONPATH=.. $(PY) -m closeagent.pipeline --period 2026-09..2026-11 --inbox clients/larkhall/email --inbox this-week/larkhall
	$(PY) -m closeagent.papers --period 2026-09..2026-11

papers:
	$(PY) -m closeagent.papers --period 2026-06..2026-08
	$(PY) -m closeagent.papers --period 2026-09..2026-11

verify:
	$(PY) tools/independent_check.py .

upload:
	cd data && PYTHONPATH=.. $(PY) -m closeagent.upload

serve-upload:
	cd data && PYTHONPATH=.. $(PY) -m closeagent.webupload

web:
	$(PY) scripts/build_web.py --site
	cd _site && $(PY) -m http.server 8000 --bind 127.0.0.1

demo: worked open ui

ui:
	LARKHALL_SAVE_DECISIONS=1 $(PY) -m streamlit run app.py --server.port 8501 --server.address 127.0.0.1 --server.headless true
