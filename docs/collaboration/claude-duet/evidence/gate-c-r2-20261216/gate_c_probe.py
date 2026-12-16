"""ADOP0003 R2 B0.1 Gate C — independent API probe (Claude Duet, Acting PO).

Runs real uvicorn processes of the candidate tree against fresh temp data dirs
and checks the acceptance criteria still open after PO-QA-...-GATE-C-001.
Usage: python probe.py <candidate_tree> <work_dir> <evidence_json>
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import signal
import sqlite3
import subprocess
import sys
import time
from datetime import date, datetime, timedelta, timezone

import httpx
import openpyxl

TREE, WORK, OUT = sys.argv[1], sys.argv[2], sys.argv[3]
PY = sys.executable
results: list[dict] = []


def record(ac: str, name: str, ok: bool | None, detail) -> None:
    status = "PASS" if ok is True else ("FAIL" if ok is False else "INFO")
    results.append({"ac": ac, "check": name, "status": status, "detail": detail})
    print(f"[{status}] {ac} {name}: {json.dumps(detail, ensure_ascii=False)[:300 if status=='PASS' else 2000]}")


class Server:
    def __init__(self, data_dir: str, mode: str, port: int) -> None:
        self.data_dir, self.mode, self.port = data_dir, mode, port
        self.proc = None
        self.base = f"http://127.0.0.1:{port}"

    def start(self) -> float:
        env = dict(os.environ, R2_DATA_DIR=self.data_dir, R2_DATA_MODE=self.mode)
        env.pop("R2_DEMO_RESET", None)
        try:
            httpx.get(self.base + "/api/v2/meta", timeout=1)
            raise RuntimeError(f"port {self.port} already serving")
        except httpx.HTTPError:
            pass
        t0 = time.monotonic()
        self.proc = subprocess.Popen(
            [PY, "-m", "uvicorn", "r2.backend.api.app:create_app", "--factory",
             "--host", "127.0.0.1", "--port", str(self.port), "--log-level", "warning"],
            cwd=TREE, env=env, stdout=subprocess.DEVNULL, stderr=open(os.path.join(WORK, f"srv-{self.port}.log"), "a"),
        )
        while time.monotonic() - t0 < 60:
            try:
                r = httpx.get(self.base + "/api/v2/dashboard", timeout=5)
                if r.status_code == 200:
                    return time.monotonic() - t0
            except httpx.HTTPError:
                pass
            time.sleep(0.1)
        raise RuntimeError("server did not start")

    def stop(self) -> None:
        if self.proc:
            self.proc.send_signal(signal.SIGTERM)
            self.proc.wait(timeout=20)
            self.proc = None
            time.sleep(0.3)

    def c(self) -> httpx.Client:
        return httpx.Client(base_url=self.base + "/api/v2", timeout=60)


def db(path: str) -> sqlite3.Connection:
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    return con


# --------------------------------------------------------------------------- demo
D1 = os.path.join(WORK, "demo-data")
DEMO_DB = os.path.join(D1, "demo", "adop0003-r2-demo.sqlite3")
s = Server(D1, "demo", 8141)
boot = s.start()
c = s.c()

# AC-01 first run, no setup
dash = c.get("/dashboard").json()
html = httpx.get(s.base + "/", timeout=10)
assets = re.findall(r'(?:src|href)="(/assets/[^"]+)"', html.text)
asset_ok = all(httpx.get(s.base + a, timeout=10).status_code == 200 for a in assets)
record("AC-01", "fresh data dir -> dashboard served without setup", boot < 5 and len(dash["product_costs"]) == 8,
       {"seconds_to_first_dashboard": round(boot, 2), "product_cards": len(dash["product_costs"]),
        "kpis": dash["summary"]})
record("AC-01", "same-origin UI shell and assets", html.status_code == 200 and bool(assets) and asset_ok,
       {"index_status": html.status_code, "assets": assets, "all_assets_200": asset_ok})

# AC-12 four menus
meta = c.get("/meta").json()
js = "".join(httpx.get(s.base + a).text for a in assets if a.endswith(".js"))
in_bundle = {m: (m in js) for m in meta["menus"]}
record("AC-12", "meta menus exactly four", meta["menus"] == ["Dashboard", "부품 DB", "제품 모델", "갱신 이력"],
       {"menus": meta["menus"], "labels_in_ui_bundle": in_bundle})

# AC-02 parts >= 100, paging, search, DB match, add one more
con = db(DEMO_DB)
db_parts = {r["part_id"]: dict(r) for r in con.execute("select * from parts where present=1 and status='active'")}
seen, offset, total = [], 0, None
while True:
    page = c.get("/parts", params={"limit": 30, "offset": offset}).json()
    total = page["page"]["total"]
    seen += [i["part_id"] for i in page["items"]]
    offset += 30
    if offset >= total:
        break
record("AC-02", "list total = paged unique = DB active parts >= 100",
       total == len(set(seen)) == len(seen) == len(db_parts) and total >= 100,
       {"api_total": total, "paged_unique": len(set(seen)), "db_active": len(db_parts)})
sample = sorted(db_parts.values(), key=lambda r: r["code"])[37]
hit = c.get("/parts", params={"q": sample["code"]}).json()["items"]
cat_api = c.get("/parts", params={"category": sample["category"], "limit": 200}).json()["page"]["total"]
cat_db = sum(1 for r in db_parts.values() if r["category"] == sample["category"])
record("AC-02", "search by code and category filter match DB",
       any(i["part_id"] == sample["part_id"] for i in hit) and cat_api == cat_db,
       {"code": sample["code"], "hits": [i["part_id"] for i in hit], "category": sample["category"],
        "api": cat_api, "db": cat_db})
new_part = c.post("/parts", json={
    "code": "QAC-0101", "name": "Gate C 추가 부품", "category": "QA", "default_currency": "KRW",
    "default_price_unit": "EA",
    "spec_definitions": [{"key": "size_mm", "label": "크기", "value_type": "number", "unit": "mm",
                          "min_value": 1, "max_value": 100}]})
total_after = c.get("/parts", params={"limit": 1}).json()["page"]["total"]
db_after = db(DEMO_DB).execute("select count(*) from parts where present=1 and status='active'").fetchone()[0]
record("AC-02", "register 101st part via API -> list and DB grow", new_part.status_code in (200, 201) and total_after == db_after == total + 1,
       {"status": new_part.status_code, "api_total": total_after, "db": db_after})

# AC-13 dashboard = API detail = DB recompute
con = db(DEMO_DB)
dash = c.get("/dashboard").json()
mismatch = []
for bar in dash["product_costs"]:
    det = c.get(f"/products/{bar['product_model_id']}").json()["cost"]
    lines = det["lines"]
    if det["completeness"] == "complete":
        recomputed = round(sum(l["quantity"] * l["unit_price"] for l in lines), 2)
        line_sum = round(sum(l["line_cost"] for l in lines), 2)
        if not (abs(bar["total_material_cost"] - det["total_material_cost"]) < 0.01
                and abs(det["total_material_cost"] - recomputed) < 0.05 and abs(line_sum - recomputed) < 0.05):
            mismatch.append({"id": bar["product_model_id"], "bar": bar["total_material_cost"],
                             "detail": det["total_material_cost"], "qty_x_price": recomputed})
        db_lines = con.execute("select count(*) from bom_lines b join products p on p.product_model_id=b.product_model_id "
                               "and p.revision=b.product_revision where b.present=1 and b.product_model_id=?",
                               (bar["product_model_id"],)).fetchone()[0]
        if db_lines != len(lines):
            mismatch.append({"id": bar["product_model_id"], "db_bom_lines": db_lines, "api_lines": len(lines)})
    elif bar["total_material_cost"] is not None or det["total_material_cost"] is not None:
        mismatch.append({"id": bar["product_model_id"], "incomplete_but_total": bar["total_material_cost"]})
record("AC-13", "product totals: dashboard = detail = sum(qty x unit price), BOM lines = DB", not mismatch,
       {"products": len(dash["product_costs"]), "mismatch": mismatch})
k = dash["summary"]
now = datetime.now(timezone.utc)
obs = [dict(r) for r in con.execute("select * from price_observations")]
active = [o for o in obs if o["state"] == "active"]
new7 = sum(1 for o in active if datetime.fromisoformat(o["recorded_at"].replace("Z", "+00:00")) >= now - timedelta(days=7, minutes=5))
db_kpi = {
    "managed_parts": con.execute("select count(*) from parts where present=1 and status='active'").fetchone()[0],
    "product_models": con.execute("select count(*) from products where present=1 and status='active'").fetchone()[0],
    "price_observations": len(active),
    "incomplete_models": sum(1 for b in dash["product_costs"] if b["completeness"] != "complete"),
}
kpi_ok = all(k[key] == val for key, val in db_kpi.items()) and abs(k["new_price_observations_7d"] - new7) <= 0
record("AC-13", "KPI cards = DB counts", kpi_ok,
       {"api": k, "db": db_kpi, "db_new_7d": new7, "db_stored_rows": len(obs), "db_void_rows": len(obs) - len(active)})
comp = dash["cost_composition"]
share_sum = round(sum(x["share"] for x in comp["slices"]), 4)
slice_sum = round(sum(x["line_cost"] for x in comp["slices"]), 2)
record("AC-13", "composition shares sum to 1 and slices sum to the model total",
       abs(share_sum - 1) < 0.001 and abs(slice_sum - comp["total_material_cost"]) < 0.05,
       {"model": comp["product_model_id"], "share_sum": share_sum, "slice_sum": slice_sum,
        "total": comp["total_material_cost"], "denominator": comp["denominator"]})

# AC-08 BOM change recalculates at once
pid = next(b["product_model_id"] for b in dash["product_costs"] if b["completeness"] == "complete" and b["product_model_id"] not in ("PM-001",))
det = c.get(f"/products/{pid}").json()
prod, cost = det["product"], det["cost"]
before_total = cost["total_material_cost"]
target = max(cost["lines"], key=lambda l: l["line_cost"] or 0)
rows = con.execute("select * from bom_lines where product_model_id=? and product_revision=? and present=1 order by sort_order",
                   (pid, prod["revision"])).fetchall()
lines = []
for r in rows:
    line = {"part_id": r["part_id"], "spec_values": json.loads(r["spec_values"]), "quantity": r["quantity"],
            "quantity_unit": r["quantity_unit"], "price_mode": r["price_mode"], "note": r["note"] or ""}
    if r["price_mode"] == "fixed":
        line.update(fixed_unit_price=r["fixed_unit_price"], fixed_currency=r["fixed_currency"])
        line["fixed_source"] = "gate-c"
    if r["bom_line_id"] == target["bom_line_id"]:
        line["quantity"] = r["quantity"] * 2
    lines.append(line)
put = c.put(f"/products/{pid}/bom", json={"revision": prod["revision"], "lines": lines})
after = c.get(f"/products/{pid}").json()["cost"]["total_material_cost"]
dash_after = next(b for b in c.get("/dashboard").json()["product_costs"] if b["product_model_id"] == pid)["total_material_cost"]
expected = round(before_total + target["line_cost"], 2)
record("AC-08", "double one BOM line -> total = before + that line, dashboard follows",
       put.status_code == 200 and abs(after - expected) < 0.05 and abs(dash_after - after) < 0.01,
       {"product": pid, "line": target["bom_line_id"], "before": before_total, "line_cost": target["line_cost"],
        "expected": expected, "after_detail": after, "after_dashboard": dash_after, "status": put.status_code})

# AC-10 Excel export / import round trip and row errors
exp = c.get("/prices/export")
wb = openpyxl.load_workbook(io.BytesIO(exp.content), read_only=True)
sheets = {ws.title: ws.max_row for ws in wb.worksheets}
dry = c.post("/prices/import", json={"format": "xlsx", "data_base64": base64.b64encode(exp.content).decode(), "dry_run": True}).json()
record("AC-10", "exported prices workbook re-imports (dry run) with 0 row errors",
       exp.status_code == 200 and not dry.get("errors"),
       {"sheets": sheets, "dry_run": {k2: v for k2, v in dry.items() if k2 != "preview"}})
# craft a small workbook: 1 good row, 1 foreign currency row, 1 unknown part
ws_src = openpyxl.load_workbook(io.BytesIO(exp.content)).worksheets[0]
header = [cell.value for cell in ws_src[1]]
first_data = None
for row in ws_src.iter_rows(min_row=2, values_only=True):
    if row and row[0]:
        first_data = list(row)
        break
wb2 = openpyxl.Workbook()
ws2 = wb2.active
ws2.append(header)
good = list(first_data)
bad_cur = list(first_data)
unknown = list(first_data)
hl = [str(h).lower() if h else "" for h in header]


def col(*names):
    for i, h in enumerate(hl):
        if any(n in h for n in names):
            return i
    return None


ip, icur, icode, idate = col("단가", "unit_price", "price"), col("통화", "currency"), col("부품 코드", "part_code", "코드"), col("적용일", "effective")
good[ip] = round(float(good[ip]) * 1.07, 2)
if idate is not None:
    good[idate] = date.today().isoformat()
    bad_cur[idate] = date.today().isoformat()
    unknown[idate] = date.today().isoformat()
if icur is not None:
    bad_cur[icur] = "USD"
unknown[icode] = "ZZ-99999"
for r in (good, bad_cur, unknown):
    ws2.append(r)
buf = io.BytesIO()
wb2.save(buf)
payload = base64.b64encode(buf.getvalue()).decode()
dry2 = c.post("/prices/import", json={"format": "xlsx", "data_base64": payload, "dry_run": True}).json()
active_before = db(DEMO_DB).execute("select count(*) from price_observations where state='active'").fetchone()[0]
applied = c.post("/prices/import", json={"format": "xlsx", "data_base64": payload}).json()
active_after = db(DEMO_DB).execute("select count(*) from price_observations where state='active'").fetchone()[0]
err_rows = sorted({e.get("row") or e.get("row_number") for e in dry2.get("errors", [])})
record("AC-10", "edited workbook: bad rows reported by row number, good row applied",
       err_rows == [3, 4] and active_after - active_before >= 1,
       {"header": header, "columns_used": {"price": ip, "currency": icur, "code": icode, "date": idate},
        "dry_errors": dry2.get("errors"), "applied_summary": {k2: v for k2, v in applied.items() if k2 not in ("preview", "event")},
        "active_obs_before": active_before, "active_obs_after": active_after})
pexp = c.get(f"/products/{pid}/export")
pwb = openpyxl.load_workbook(io.BytesIO(pexp.content), read_only=True)
record("AC-10", "product cost workbook export opens", pexp.status_code == 200 and len(pwb.worksheets) >= 1,
       {"product": pid, "sheets": [w.title for w in pwb.worksheets]})

# AC-11 no statistical setting in any request schema
spec = json.load(open(os.path.join(TREE, "r2/docs/openapi-r2-b01.json")))
bad_words = re.compile(r"algorithm|cv|fold|degree|alpha|lambda|learning|regulari|hyper|penalty|kernel|epoch", re.I)
req_schemas = set()
for path, ops in spec["paths"].items():
    for m, op in ops.items():
        for ct in op.get("requestBody", {}).get("content", {}).values():
            ref = ct["schema"].get("$ref", "")
            if ref:
                req_schemas.add(ref.split("/")[-1])
        for p in op.get("parameters", []):
            if bad_words.search(p["name"]):
                req_schemas.add("PARAM:" + p["name"])
S = spec["components"]["schemas"]
expanded = set(req_schemas)
for n in list(req_schemas):
    for prop in S.get(n, {}).get("properties", {}).values():
        for ref in re.findall(r'"\$ref": "#/components/schemas/(\w+)"', json.dumps(prop)):
            expanded.add(ref)
hits = {n: [p for p in S.get(n, {}).get("properties", {}) if bad_words.search(p)] for n in expanded}
hits = {n: v for n, v in hits.items() if v}
record("AC-11", "no request field or query asks for statistical settings", not hits,
       {"request_schemas_checked": sorted(expanded), "hits": hits,
        "register_price_required": S["RegisterPriceRequest"]["required"]})

# AC-05 new price -> retrain -> only affected models recalculated -> survives restart
con = db(DEMO_DB)
shared = con.execute("select b.part_id, count(distinct b.product_model_id) n from bom_lines b join products p on "
                     "p.product_model_id=b.product_model_id and p.revision=b.product_revision where b.present=1 and "
                     "b.price_mode!='fixed' group by b.part_id having n>=2 order by n desc").fetchall()
models = {r["part_id"]: dict(r) for r in con.execute("select * from pricing_models")}
imported_code = good[icode]
imported_pid = con.execute("select part_id from parts where code=?", (imported_code,)).fetchone()[0]
part_id = next(r["part_id"] for r in shared if r["part_id"] in models and r["part_id"] != imported_pid)
m0 = models[part_id]
pdet = c.get(f"/parts/{part_id}").json()
defs = pdet["part"]["spec_definitions"]
bom_line = next(l for b in c.get("/products").json()["items"] for l in c.get(f"/products/{b['product_model_id']}").json()["cost"]["lines"]
                if l["part_id"] == part_id and l["price_basis"] == "confirmed")
spec_vals = dict(bom_line["spec_values"])
row0 = {"unit_price": bom_line["unit_price"]}
totals_before = {b["product_model_id"]: b["total_material_cost"] for b in c.get("/dashboard").json()["product_costs"]}
users = {r["product_model_id"] for r in con.execute(
    "select distinct b.product_model_id from bom_lines b join products p on p.product_model_id=b.product_model_id and "
    "p.revision=b.product_revision where b.present=1 and b.part_id=? and b.price_mode!='fixed'", (part_id,))}
reg = c.post(f"/parts/{part_id}/prices", json={"spec_values": spec_vals, "unit_price": round(float(row0.get("unit_price") or row0.get("price")) * 1.10, 2),
                                               "effective_from": date.today().isoformat(), "note": "Gate C AC-05"})
regj = reg.json()
m1 = dict(db(DEMO_DB).execute("select * from pricing_models where part_id=?", (part_id,)).fetchone())
totals_after = {b["product_model_id"]: b["total_material_cost"] for b in c.get("/dashboard").json()["product_costs"]}
changed = {p for p in totals_before if totals_before[p] != totals_after[p]}
record("AC-05", "register a new price on a shared part -> its model retrains, only BOM users move",
       reg.status_code in (200, 201) and m1["trained_at"] != m0["trained_at"] and changed <= users and bool(changed),
       {"part": part_id, "spec": spec_vals, "status": reg.status_code, "model_n_before": m0["n_observations"],
        "model_n_after": m1["n_observations"], "trained_at_before": m0["trained_at"], "trained_at_after": m1["trained_at"],
        "bom_users": sorted(users), "bom_line_unit_price_before": bom_line["unit_price"], "changed_models": sorted(changed),
        "deltas": {p: [totals_before[p], totals_after[p]] for p in sorted(changed)}})
hist_before = c.get("/updates").json()["items"]
c.close()
s.stop()
boot2 = s.start()
c = s.c()
m2 = dict(db(DEMO_DB).execute("select * from pricing_models where part_id=?", (part_id,)).fetchone())
totals_restart = {b["product_model_id"]: b["total_material_cost"] for b in c.get("/dashboard").json()["product_costs"]}
hist_after = c.get("/updates").json()["items"]
record("AC-05", "after process restart: totals and update history kept",
       totals_restart == totals_after and [h["update_id"] for h in hist_after] == [h["update_id"] for h in hist_before],
       {"restart_seconds": round(boot2, 2), "totals_equal": totals_restart == totals_after,
        "history": [h["update_id"] for h in hist_after]})
record("AC-05", "after process restart: stored weights reused (no retrain)",
       m2["trained_at"] == m1["trained_at"],
       {"trained_at_before_restart": m1["trained_at"], "trained_at_after_restart": m2["trained_at"],
        "coefficients_equal": m2["coefficients"] == m1["coefficients"], "fingerprint_equal": m2["training_fingerprint"] == m1["training_fingerprint"],
        "note": "part not touched by the AC-10 import; one new row (today)"})
fut = c.post(f"/parts/{part_id}/prices", json={"spec_values": spec_vals, "unit_price": round(float(row0["unit_price"]) * 1.2, 2),
                                               "effective_from": (date.today() + timedelta(days=25)).isoformat(), "note": "Gate C future"})
m3 = dict(db(DEMO_DB).execute("select * from pricing_models where part_id=?", (part_id,)).fetchone())
tot3 = {b["product_model_id"]: b["total_material_cost"] for b in c.get("/dashboard").json()["product_costs"]}
c.close(); s.stop(); s.start(); c = s.c()
m4 = dict(db(DEMO_DB).execute("select * from pricing_models where part_id=?", (part_id,)).fetchone())
tot4 = {b["product_model_id"]: b["total_material_cost"] for b in c.get("/dashboard").json()["product_costs"]}
c.close(); s.stop(); s.start(); c = s.c()
m5 = dict(db(DEMO_DB).execute("select * from pricing_models where part_id=?", (part_id,)).fetchone())
record("AC-05", "future-dated price (적용일 +25d), then restart twice: stored weights reused",
       fut.status_code == 201 and m4["trained_at"] == m3["trained_at"] == m5["trained_at"],
       {"status": fut.status_code, "trained_at_after_register": m3["trained_at"], "after_restart_1": m4["trained_at"],
        "after_restart_2": m5["trained_at"], "fingerprint_same": m3["training_fingerprint"] == m4["training_fingerprint"] == m5["training_fingerprint"],
        "coefficients_same": m3["coefficients"] == m4["coefficients"] == m5["coefficients"],
        "totals_unchanged_by_future_price": tot3 == totals_restart, "totals_same_across_restart": tot3 == tot4})
c.close()
s.stop()

# --------------------------------------------------------------------------- ops (AC-03 held-out)
D2 = os.path.join(WORK, "ops-data")
o = Server(D2, "ops", 8142)
o.start()
c = o.c()
ops_meta = c.get("/meta").json()
record("AC-03", "ops mode starts empty, no demo file created",
       ops_meta["dataset"]["parts"] == 0 and not os.path.exists(os.path.join(D2, "demo")),
       {"dataset": ops_meta["dataset"], "dirs": sorted(os.listdir(D2)) if os.path.exists(D2) else []})


def make_part(code, name):
    r = c.post("/parts", json={"code": code, "name": name, "category": "QA", "default_currency": "KRW",
                               "default_price_unit": "EA", "spec_definitions": [
                                   {"key": "size_mm", "label": "크기", "value_type": "number", "unit": "mm", "min_value": 1, "max_value": 100, "sort_order": 0},
                                   {"key": "thick_mm", "label": "두께", "value_type": "number", "unit": "mm", "min_value": 0.1, "max_value": 10, "sort_order": 1}]})
    r.raise_for_status()
    return r.json()["part"]["part_id"] if "part" in r.json() else r.json()["part_id"]


def truth_linear(sz, th):
    return 20 + 1.5 * sz + 30 * th


def truth_power(sz, th):
    return 5.0 * sz ** 0.7 * th ** 0.3 * 10


train = [(sz, th) for sz in (10, 30, 50, 70, 90) for th in (0.5, 2.0, 5.0)]  # 15 points
rng_unseen = [(15, 1.0), (25, 3.0), (35, 4.0), (45, 0.8), (55, 2.5), (65, 4.5), (75, 1.5), (85, 3.5), (20, 4.0), (40, 1.2),
              (60, 3.8), (80, 0.7), (12, 2.2), (33, 0.6), (47, 4.8), (58, 1.8), (66, 2.9), (77, 4.1), (88, 1.1), (95, 2.6)]
heldout = {}
for code, name, truth in (("QAL-0001", "선형 진실 부품", truth_linear), ("QAP-0001", "비선형 진실 부품", truth_power)):
    pid_ = make_part(code, name)
    for sz, th in train:
        r = c.post(f"/parts/{pid_}/prices", json={"spec_values": {"size_mm": sz, "thick_mm": th}, "unit_price": round(truth(sz, th), 2),
                                                  "effective_from": "2026-12-01", "source": "manual"})
        r.raise_for_status()
    errs, bases, points = [], {}, []
    for sz, th in rng_unseen:
        q = c.post(f"/parts/{pid_}/estimate", json={"spec_values": {"size_mm": sz, "thick_mm": th}}).json()["quote"]
        bases[q["basis"]] = bases.get(q["basis"], 0) + 1
        points.append({"spec": [sz, th], "basis": q["basis"], "price": q.get("unit_price"), "truth": round(truth(sz, th), 2),
                       "in_trained_range": 10 <= sz <= 90 and 0.5 <= th <= 5.0})
        if q.get("unit_price") is not None:
            errs.append(abs(q["unit_price"] - truth(sz, th)) / truth(sz, th))
    seen_q = c.post(f"/parts/{pid_}/estimate", json={"spec_values": {"size_mm": 50, "thick_mm": 2.0}}).json()["quote"]
    heldout[code] = {"n_unseen": len(rng_unseen), "priced": len(errs), "bases": bases,
                     "mape_pct": round(100 * sum(errs) / len(errs), 2) if errs else None,
                     "max_ape_pct": round(100 * max(errs), 2) if errs else None,
                     "observed_spec_basis": seen_q["basis"], "observed_spec_price": seen_q.get("unit_price"),
                     "observed_truth": round(truth(50, 2.0), 2), "points": points}
lin = heldout["QAL-0001"]
in_rng = [pt for pt in lin["points"] if pt["in_trained_range"]]
out_rng = [pt for pt in lin["points"] if not pt["in_trained_range"]]
record("AC-03", "20 unseen specs on user data (linear truth): in-range all estimated, MAPE <= 5%, out-of-range not priced",
       all(pt["price"] is not None for pt in in_rng) and all(pt["price"] is None for pt in out_rng) and lin["mape_pct"] is not None and lin["mape_pct"] <= 5
       and lin["observed_spec_basis"] == "confirmed" and abs(lin["observed_spec_price"] - lin["observed_truth"]) < 0.01, lin)
record("AC-03", "20 unseen specs (power-law truth, informational)", None, heldout["QAP-0001"])
# too few observations -> no price
pid3 = make_part("QAF-0001", "표본 부족 부품")
for sz, th in [(10, 1.0), (50, 2.0), (90, 3.0)]:
    c.post(f"/parts/{pid3}/prices", json={"spec_values": {"size_mm": sz, "thick_mm": th}, "unit_price": truth_linear(sz, th), "effective_from": "2026-12-01"})
q3 = c.post(f"/parts/{pid3}/estimate", json={"spec_values": {"size_mm": 30, "thick_mm": 1.5}}).json()["quote"]
record("AC-03", "3 observations only -> no invented price (needs review)", q3.get("unit_price") is None,
       {"basis": q3["basis"], "unit_price": q3.get("unit_price"), "issues": q3.get("issues")})
c.close()
o.stop()

summary = {}
for r in results:
    summary.setdefault(r["ac"], []).append(r["status"])
out = {"candidate": subprocess.check_output(["git", "-C", TREE, "rev-parse", "HEAD"], text=True).strip(),
       "python": sys.version.split()[0], "run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
       "summary": summary, "results": results}
json.dump(out, open(OUT, "w"), ensure_ascii=False, indent=2)
print(json.dumps(summary, ensure_ascii=False))
