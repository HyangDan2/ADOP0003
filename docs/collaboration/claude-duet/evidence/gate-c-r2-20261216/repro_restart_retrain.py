"""Repro: does a process restart retrain a part model after a price registration?

python repro_restart.py <tree> <work_dir> <effective_from> <same_spec|new_spec> <price_factor>
"""
import json, os, signal, sqlite3, subprocess, sys, time
import httpx

TREE, WORK, EFF, MODE, FACTOR = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], float(sys.argv[5])
DB = os.path.join(WORK, "demo", "adop0003-r2-demo.sqlite3")
PORT = 8151


def start():
    env = dict(os.environ, R2_DATA_DIR=WORK, R2_DATA_MODE="demo")
    p = subprocess.Popen([sys.executable, "-m", "uvicorn", "r2.backend.api.app:create_app", "--factory", "--host", "127.0.0.1",
                          "--port", str(PORT), "--log-level", "warning"], cwd=TREE, env=env,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(300):
        try:
            if httpx.get(f"http://127.0.0.1:{PORT}/api/v2/meta/health").status_code == 200:
                return p
        except httpx.HTTPError:
            time.sleep(0.1)
    raise SystemExit("no start")


def stop(p):
    p.send_signal(signal.SIGTERM); p.wait(20)


def model(pid):
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    r = con.execute("select trained_at, training_fingerprint, n_observations, coefficients from pricing_models where part_id=?", (pid,)).fetchone()
    n_models = con.execute("select count(*) from pricing_models").fetchone()[0]
    con.close()
    return {"trained_at": r[0], "fingerprint": r[1], "n": r[2], "coef_hash": hash(r[3]), "n_models": n_models}


PID = "P-0001"
p = start()
c = httpx.Client(base_url=f"http://127.0.0.1:{PORT}/api/v2")
m_seed = model(PID)
stop(p); p = start()
m_restart_nowrite = model(PID)
row = c.get(f"/parts/{PID}/price-table").json()["rows"][0]
spec = dict(row["spec_values"])
if MODE == "new_spec":
    spec["size_mm"] = round(spec["size_mm"] + 0.1, 2)
price = round(float(row.get("unit_price") or row.get("price")) * FACTOR, 2)
r = c.post(f"/parts/{PID}/prices", json={"spec_values": spec, "unit_price": price, "effective_from": EFF})
m_after_reg = model(PID)
stop(p); p = start()
m_after_restart = model(PID)
stop(p); p = start()
m_after_restart2 = model(PID)
stop(p)
out = {"eff": EFF, "mode": MODE, "status": r.status_code, "seed": m_seed, "restart_no_write": m_restart_nowrite,
       "after_register": m_after_reg, "after_restart": m_after_restart, "after_second_restart": m_after_restart2,
       "retrained_on_first_restart": m_after_restart["trained_at"] != m_after_reg["trained_at"],
       "fingerprint_changed_on_first_restart": m_after_restart["fingerprint"] != m_after_reg["fingerprint"]}
print(json.dumps(out, indent=1, default=str))
