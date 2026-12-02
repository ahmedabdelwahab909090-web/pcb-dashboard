"""PCB Inspection Dashboard - Flask backend.

Run:  python app.py        (DEMO=1 for simulated hardware)
"""
import csv
import io
import json
import os
import queue
import sqlite3
import threading
import time
from datetime import datetime

from flask import Flask, Response, abort, jsonify, request, send_from_directory

import config
from conveyor import Conveyor
from inspector import get_inspector

os.makedirs(config.IMAGE_DIR, exist_ok=True)
app = Flask(__name__, static_folder="static", static_url_path="")
conveyor = Conveyor()
_inspector = None
_inspector_lock = threading.Lock()
busy_lock = threading.Lock()
STARTED = time.time()

STATE = {"busy": False, "auto": False, "last_error": None}
_auto_stop = threading.Event()


# --------------------------------------------------------------------------
# Database
# --------------------------------------------------------------------------
def db():
    conn = sqlite3.connect(config.DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with db() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("""CREATE TABLE IF NOT EXISTS inspections(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts REAL NOT NULL,
            status TEXT NOT NULL,
            inference_ms REAL,
            total_detected INTEGER,
            counts_json TEXT,
            missing_json TEXT,
            extra_json TEXT,
            source TEXT)""")
        c.execute("CREATE INDEX IF NOT EXISTS idx_ts ON inspections(ts)")


init_db()


# --------------------------------------------------------------------------
# Realtime hub (Server-Sent Events)
# --------------------------------------------------------------------------
class Hub:
    def __init__(self):
        self.subs = []
        self.lock = threading.Lock()

    def subscribe(self):
        q = queue.Queue(maxsize=50)
        with self.lock:
            self.subs.append(q)
        return q

    def unsubscribe(self, q):
        with self.lock:
            if q in self.subs:
                self.subs.remove(q)

    def publish(self, event, data):
        msg = f"event: {event}\ndata: {json.dumps(data)}\n\n"
        with self.lock:
            for q in list(self.subs):
                try:
                    q.put_nowait(msg)
                except queue.Full:
                    pass


hub = Hub()


# --------------------------------------------------------------------------
# Evaluation + persistence
# --------------------------------------------------------------------------
def normalise_counts(raw):
    """Map incoming class names to canonical ones (case-insensitive)."""
    lookup = {k.lower(): k for k in config.REFERENCE_COUNTS}
    out = {k: 0 for k in config.REFERENCE_COUNTS}
    for name, n in (raw or {}).items():
        key = lookup.get(str(name).strip().lower())
        if key:
            out[key] += int(n)
    return out


def evaluate(counts):
    comps, missing, extra = [], {}, {}
    for name, exp in config.REFERENCE_COUNTS.items():
        det = counts.get(name, 0)
        if det == exp:
            st = "OK"
        elif det < exp:
            st = "MISSING"
            missing[name] = exp - det
        else:
            st = "EXTRA"
            extra[name] = det - exp
        info = config.COMPONENT_INFO.get(name, {})
        comps.append({"name": name, "label": info.get("label", name), "ref": info.get("ref", ""),
                      "expected": exp, "detected": det, "status": st})
    status = "PASS" if not missing and not extra else "FAIL"
    return status, comps, missing, extra


def row_to_dict(r):
    counts = json.loads(r["counts_json"])
    status, comps, missing, extra = evaluate(counts)
    return {
        "id": r["id"], "board_id": f"B-{r['id']:06d}", "ts": r["ts"],
        "iso": datetime.fromtimestamp(r["ts"]).isoformat(timespec="seconds"),
        "status": r["status"], "inference_ms": r["inference_ms"],
        "total_detected": r["total_detected"], "total_expected": sum(config.REFERENCE_COUNTS.values()),
        "components": comps, "missing": missing, "extra": extra,
        "source": r["source"], "image": f"/images/{r['id']}.jpg",
    }


def save_result(raw_counts, inference_ms, jpeg_bytes, source):
    counts = normalise_counts(raw_counts)
    status, _, missing, extra = evaluate(counts)
    with db() as c:
        cur = c.execute(
            "INSERT INTO inspections(ts,status,inference_ms,total_detected,counts_json,missing_json,extra_json,source)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (time.time(), status, inference_ms, sum(counts.values()), json.dumps(counts),
             json.dumps(missing), json.dumps(extra), source))
        rid = cur.lastrowid
    if jpeg_bytes:
        with open(os.path.join(config.IMAGE_DIR, f"{rid}.jpg"), "wb") as f:
            f.write(jpeg_bytes)
    with db() as c:
        rec = row_to_dict(c.execute("SELECT * FROM inspections WHERE id=?", (rid,)).fetchone())
    hub.publish("result", rec)
    hub.publish("stats", compute_stats())
    return rec


def compute_stats():
    with db() as c:
        total = c.execute("SELECT COUNT(*) FROM inspections").fetchone()[0]
        passed = c.execute("SELECT COUNT(*) FROM inspections WHERE status='PASS'").fetchone()[0]
        avg_ms = c.execute("SELECT AVG(inference_ms) FROM inspections").fetchone()[0] or 0
        rows = c.execute("SELECT missing_json, extra_json FROM inspections WHERE status='FAIL'").fetchall()
        recent = [r[0] for r in c.execute("SELECT status FROM inspections ORDER BY id DESC LIMIT 40")][::-1]
    miss_boards = {k: 0 for k in config.REFERENCE_COUNTS}   # boards with this class missing
    miss_parts = {k: 0 for k in config.REFERENCE_COUNTS}    # individual parts missing
    for r in rows:
        for k, n in json.loads(r["missing_json"]).items():
            miss_boards[k] += 1
            miss_parts[k] += n
    failed = total - passed
    return {
        "total": total, "passed": passed, "failed": failed,
        "pass_rate": round(100 * passed / total, 1) if total else 0.0,
        "defect_rate": round(100 * failed / total, 1) if total else 0.0,
        "avg_inference_ms": round(avg_ms, 1),
        "missing_boards": miss_boards, "missing_parts": miss_parts,
        "recent": recent,
    }


def latest_record():
    with db() as c:
        r = c.execute("SELECT * FROM inspections ORDER BY id DESC LIMIT 1").fetchone()
    return row_to_dict(r) if r else None


# --------------------------------------------------------------------------
# Inspection cycle
# --------------------------------------------------------------------------
def get_inspector_lazy():
    global _inspector
    with _inspector_lock:
        if _inspector is None:
            _inspector = get_inspector()
        return _inspector


def set_busy(v):
    STATE["busy"] = v
    hub.publish("busy", {"busy": v})


def run_inspection(source="manual", resume_belt=True):
    """Stop belt -> capture -> infer -> save -> (reject if FAIL) -> resume belt."""
    if not busy_lock.acquire(blocking=False):
        return None
    was_running = conveyor.running
    try:
        set_busy(True)
        STATE["last_error"] = None
        if was_running:
            conveyor.stop()
            hub.publish("conveyor", conveyor.state())
        time.sleep(config.SETTLE_SECONDS)
        counts, ms, jpeg = get_inspector_lazy().run()
        rec = save_result(counts, ms, jpeg, source)
        if rec["status"] == "FAIL":
            conveyor.reject()
        return rec
    except Exception as e:  # camera / model failure must never kill the server
        STATE["last_error"] = str(e)
        hub.publish("inspect_error", {"message": str(e)})
        return None
    finally:
        if was_running and resume_belt:
            conveyor.start()
        hub.publish("conveyor", conveyor.state())
        set_busy(False)
        busy_lock.release()


def auto_loop():
    while not _auto_stop.is_set():
        conveyor.run_for(config.AUTO_ADVANCE_SECONDS)
        hub.publish("conveyor", conveyor.state())
        if _auto_stop.is_set():
            break
        run_inspection("auto", resume_belt=False)
        _auto_stop.wait(config.AUTO_DWELL_SECONDS)
    STATE["auto"] = False
    hub.publish("auto", {"auto": False})


# --------------------------------------------------------------------------
# Routes
# --------------------------------------------------------------------------
@app.route("/")
def index():
    return app.send_static_file("index.html")


@app.get("/images/<path:name>")
def images(name):
    resp = send_from_directory(config.IMAGE_DIR, name)
    resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    return resp


@app.get("/api/state")
def api_state():
    return jsonify({
        "model": config.BOARD_MODEL,
        "mode": "DEMO" if config.DEMO else "LIVE",
        "uptime_s": int(time.time() - STARTED),
        "busy": STATE["busy"], "auto": STATE["auto"], "last_error": STATE["last_error"],
        "conveyor": conveyor.state(),
        "reference": [{"name": k, "expected": v, **config.COMPONENT_INFO.get(k, {})}
                      for k, v in config.REFERENCE_COUNTS.items()],
        "latest": latest_record(),
        "stats": compute_stats(),
        "conf": config.CONF,
    })


@app.get("/api/events")
def api_events():
    q = hub.subscribe()

    def stream():
        try:
            yield "retry: 2000\n\n"
            while True:
                try:
                    yield q.get(timeout=15)
                except queue.Empty:
                    yield ": ping\n\n"
        finally:
            hub.unsubscribe(q)

    return Response(stream(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.post("/api/inspect")
def api_inspect():
    if STATE["busy"]:
        return jsonify({"error": "Inspection already running"}), 409
    threading.Thread(target=run_inspection, args=("manual",), daemon=True).start()
    return jsonify({"started": True}), 202


@app.post("/api/results")
def api_push_result():
    """External push (e.g. check_board.py). multipart/form-data:
         data  = JSON {"counts": {"Capacitor": 3, ...}, "inference_ms": 312.5, "source": "check_board.py"}
         image = annotated JPEG (optional)
       or application/json with the same body (no image)."""
    if config.API_KEY and request.headers.get("X-API-Key") != config.API_KEY:
        abort(401)
    if request.files or request.form:
        try:
            payload = json.loads(request.form.get("data", "{}"))
        except json.JSONDecodeError:
            return jsonify({"error": "invalid JSON in 'data'"}), 400
        f = request.files.get("image")
        jpeg = f.read() if f else None
    else:
        payload = request.get_json(silent=True) or {}
        jpeg = None
    if "counts" not in payload or not isinstance(payload["counts"], dict):
        return jsonify({"error": "'counts' object required"}), 400
    rec = save_result(payload["counts"], float(payload.get("inference_ms", 0)), jpeg,
                      payload.get("source", "external"))
    return jsonify(rec), 201


@app.get("/api/inspection/<int:rid>")
def api_inspection(rid):
    with db() as c:
        r = c.execute("SELECT * FROM inspections WHERE id=?", (rid,)).fetchone()
    if not r:
        abort(404)
    return jsonify(row_to_dict(r))


def _history_query(args, paged=True):
    where, params = [], []
    status = args.get("status", "").upper()
    if status in ("PASS", "FAIL"):
        where.append("status=?"); params.append(status)
    q = args.get("q", "").strip()
    if q:
        like = f"%{q}%"
        where.append("(printf('B-%06d', id) LIKE ? OR missing_json LIKE ? OR extra_json LIKE ?"
                     " OR strftime('%Y-%m-%d %H:%M:%S', ts, 'unixepoch', 'localtime') LIKE ?)")
        params += [like, like, like, like]
    sql_where = ("WHERE " + " AND ".join(where)) if where else ""
    return sql_where, params


@app.get("/api/history")
def api_history():
    page = max(int(request.args.get("page", 1)), 1)
    per = min(max(int(request.args.get("per_page", 15)), 1), 200)
    sql_where, params = _history_query(request.args)
    with db() as c:
        total = c.execute(f"SELECT COUNT(*) FROM inspections {sql_where}", params).fetchone()[0]
        rows = c.execute(f"SELECT * FROM inspections {sql_where} ORDER BY id DESC LIMIT ? OFFSET ?",
                         params + [per, (page - 1) * per]).fetchall()
    return jsonify({"total": total, "page": page, "per_page": per,
                    "pages": max((total + per - 1) // per, 1),
                    "items": [row_to_dict(r) for r in rows]})


@app.get("/api/export.csv")
def api_export():
    sql_where, params = _history_query(request.args)
    with db() as c:
        rows = c.execute(f"SELECT * FROM inspections {sql_where} ORDER BY id DESC", params).fetchall()
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["board_id", "timestamp", "status", "inference_ms", "detected", "missing", "extra", "source"])
    for r in rows:
        d = row_to_dict(r)
        w.writerow([d["board_id"], d["iso"], d["status"], round(d["inference_ms"] or 0, 1), d["total_detected"],
                    "; ".join(f"{k} x{v}" for k, v in d["missing"].items()),
                    "; ".join(f"{k} x{v}" for k, v in d["extra"].items()), d["source"]])
    return Response(out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=inspections.csv"})


@app.get("/api/stats")
def api_stats():
    return jsonify(compute_stats())


@app.post("/api/conveyor")
def api_conveyor():
    body = request.get_json(silent=True) or {}
    action = body.get("action")
    if action == "start":
        conveyor.start()
    elif action == "stop":
        conveyor.stop()
    elif action == "jog":
        conveyor.jog(int(body.get("steps", 400)))
    elif action == "reverse":
        conveyor.reverse()
    elif action == "speed":
        conveyor.set_speed(body.get("value", config.DEFAULT_SPEED))
    else:
        return jsonify({"error": "unknown action"}), 400
    time.sleep(0.05)
    hub.publish("conveyor", conveyor.state())
    return jsonify(conveyor.state())


@app.post("/api/auto")
def api_auto():
    enabled = bool((request.get_json(silent=True) or {}).get("enabled"))
    if enabled and not STATE["auto"]:
        _auto_stop.clear()
        STATE["auto"] = True
        threading.Thread(target=auto_loop, daemon=True).start()
    elif not enabled and STATE["auto"]:
        _auto_stop.set()
        conveyor.stop()
    hub.publish("auto", {"auto": STATE["auto"]})
    return jsonify({"auto": STATE["auto"]})


@app.delete("/api/history")
def api_clear():
    if config.API_KEY and request.headers.get("X-API-Key") != config.API_KEY:
        abort(401)
    with db() as c:
        c.execute("DELETE FROM inspections")
        c.execute("DELETE FROM sqlite_sequence WHERE name='inspections'")
    for f in os.listdir(config.IMAGE_DIR):
        if f.endswith(".jpg"):
            os.remove(os.path.join(config.IMAGE_DIR, f))
    hub.publish("stats", compute_stats())
    hub.publish("cleared", {})
    return jsonify({"cleared": True})


if __name__ == "__main__":
    print(f"PCB dashboard on http://{config.HOST}:{config.PORT}  ({'DEMO' if config.DEMO else 'LIVE'} mode)")
    app.run(host=config.HOST, port=config.PORT, threaded=True, debug=False)
