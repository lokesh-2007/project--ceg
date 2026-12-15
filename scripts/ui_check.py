"""Browser-level check of both consoles against a live staging server (DOM via jsdom).

Requires: Node 18+, `cd tests/ui && npm install`, and PostgreSQL via pgserver (or set PIVAAN_DATABASE_URL).
Usage: python scripts/ui_check.py
"""
import os, pathlib, subprocess, sys, time, json, urllib.request
import pgserver, psycopg
ROOT = str(pathlib.Path(__file__).resolve().parents[1])
uri = os.environ.get("PIVAAN_DATABASE_URL") or pgserver.get_server("/tmp/pg-browser", cleanup_mode=None).get_uri()
with psycopg.connect(uri, autocommit=True) as c:
    c.execute("DROP SCHEMA IF EXISTS public CASCADE"); c.execute("CREATE SCHEMA public")
env = dict(os.environ, PIVAAN_ENV="staging", PIVAAN_DATABASE_URL=uri, PIVAAN_TOKEN_SECRET="s"*40,
           PIVAAN_WEBHOOK_SECRET="t"*40, PIVAAN_SIMULATOR="1", PIVAAN_SWEEP_SECONDS="0")
def key(args):
    return subprocess.run([sys.executable, "scripts/create_key.py", *args], cwd=ROOT, env=env, capture_output=True, text=True).stdout.strip()
OPS = key(["--role","ops","--name","ui-ops"]); OPS2 = key(["--role","ops","--name","ui-ops-2"]); MK = key(["--role","merchant","--merchant","ui-shop","--name","ui-shop"])
p = subprocess.Popen([sys.executable,"-m","uvicorn","pivaan.api:app","--host","127.0.0.1","--port","8051","--workers","1"], cwd=ROOT, env=env, stdout=open("/tmp/ui.log","w"), stderr=subprocess.STDOUT)
time.sleep(6)
B = "http://127.0.0.1:8051"
def post(path, body, k):
    r = urllib.request.Request(B+path, method="POST", data=json.dumps(body).encode(), headers={"content-type":"application/json","X-API-Key":k})
    return urllib.request.urlopen(r, timeout=5).status
post("/api/payments", {"idem_key":"ui-seed-0001","payer_vpa":"ui@upi","merchant_id":"x","amount_paise":2500,"kind":"MERCHANT","sim_outcome":"success"}, MK)
post("/api/payments", {"idem_key":"ui-seed-0002","payer_vpa":"ui2@upi","merchant_id":"x","amount_paise":3500,"kind":"MERCHANT","sim_outcome":"pending"}, MK)
try:
    r = subprocess.run(["node", f"{ROOT}/tests/ui/browser_check.js", B, OPS, MK], cwd=ROOT, env=dict(os.environ, NODE_PATH=f"{ROOT}/tests/ui/node_modules"), capture_output=True, text=True, timeout=180)
    print(r.stdout); print(r.stderr[-800:] if r.stderr.strip() else ""); print("browser check exit:", r.returncode)
finally:
    p.terminate(); p.wait(5)
