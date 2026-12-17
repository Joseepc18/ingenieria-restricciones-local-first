"""PoC offline-first: servidor de log append-only + cliente local con SQLite.

Idea central:
- El servidor solo guarda y reparte operaciones; no interpreta los datos.
- Cada dispositivo guarda sus operaciones en una base SQLite local (outbox)
  y calcula el estado "plegando" (fold) el log completo. Si todos los
  dispositivos tienen las mismas operaciones, todos obtienen el mismo estado,
  sin importar el orden de llegada.
- Solo la biblioteca estándar de Python (sin dependencias).
"""
import hashlib
import http.client
import json
import sqlite3
import threading
import time
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

INF = float("inf")
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # sin proxies del sistema


# --------------------------------------------------------------------------
# Servidor
# --------------------------------------------------------------------------
class LogServer:
    def __init__(self, db_path=":memory:", port=0, idempotent=True):
        self.idempotent = idempotent
        self.drop_next_responses = 0  # inyección de fallos: aplica el lote y corta la respuesta
        self.lock = threading.Lock()
        self.db_path = db_path
        self.db = sqlite3.connect(db_path, check_same_thread=False)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS log("
            "seq INTEGER PRIMARY KEY AUTOINCREMENT, op_id TEXT NOT NULL, op TEXT NOT NULL)"
        )
        if idempotent:
            self.db.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_log_op ON log(op_id)")
        self.db.commit()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), self._make_handler())
        self.port = self.httpd.server_address[1]
        self.thread = None

    def _make_handler(self):
        srv = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                if self.path != "/sync":
                    self.send_error(404)
                    return
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                payload = json.dumps(srv.handle_sync(body)).encode()
                if srv.drop_next_responses > 0:  # el lote YA se aplicó; la respuesta se pierde
                    srv.drop_next_responses -= 1
                    self.close_connection = True
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        return Handler

    def handle_sync(self, body):
        verb = "INSERT OR IGNORE" if self.idempotent else "INSERT"
        with self.lock:
            cur = self.db.cursor()
            for op in body.get("ops", []):
                cur.execute(f"{verb} INTO log(op_id, op) VALUES (?, ?)", (op["id"], json.dumps(op)))
            self.db.commit()
            rows = cur.execute(
                "SELECT seq, op FROM log WHERE seq > ? ORDER BY seq", (body.get("since", 0),)
            ).fetchall()
        return {"entries": [{"seq": s, "op": json.loads(o)} for s, o in rows]}

    def entries(self):
        with self.lock:
            rows = self.db.execute("SELECT seq, op FROM log ORDER BY seq").fetchall()
        return [(s, json.loads(o)) for s, o in rows]

    def start(self):
        self.thread = threading.Thread(
            target=lambda: self.httpd.serve_forever(poll_interval=0.01), daemon=True)
        self.thread.start()
        return self

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.db.close()


# --------------------------------------------------------------------------
# Plegado del log -> estado
# --------------------------------------------------------------------------
def fold(entries, dedup=True, detect=False):
    """entries: iterable de (seq, op). Devuelve (estado, conflictos).

    - set/put: gana por campo la operación con mayor (ts, dispositivo).
      Un `put` equivale a escribir TODOS los campos del registro con su ts.
    - add: contadores conmutativos (suma de deltas); no dependen del orden.
    """
    seen = set()
    cands, counters = {}, {}
    for seq, op in entries:
        if dedup:
            if op["id"] in seen:
                continue
            seen.add(op["id"])
        if op["k"] == "add":
            key = (op["ent"], op["f"])
            counters[key] = counters.get(key, 0) + op["d"]
            continue
        items = op["rec"].items() if op["k"] == "put" else [(op["f"], op["v"])]
        for f, v in items:
            cands.setdefault((op["ent"], f), []).append((op["ts"], op["dev"], v, seq, op["base"]))

    state, conflicts = {}, []
    for (ent, f), cs in cands.items():
        state.setdefault(ent, {})[f] = max(cs, key=lambda c: (c[0], c[1]))[2]
        if detect and len(cs) > 1:
            for i in range(len(cs)):
                for j in range(i + 1, len(cs)):
                    a, b = cs[i], cs[j]
                    concurrent = not (a[3] <= b[4]) and not (b[3] <= a[4])  # ninguno vio al otro
                    if a[1] != b[1] and a[2] != b[2] and concurrent:
                        conflicts.append(f"{ent}.{f}")
    for (ent, f), d in counters.items():
        state.setdefault(ent, {})[f] = state.get(ent, {}).get(f, 0) + d
    return state, sorted(set(conflicts))


# --------------------------------------------------------------------------
# Cliente local-first
# --------------------------------------------------------------------------
class Client:
    """mode='field' : set por campo + deltas (diseño mejorado).
    mode='record': reescribe el registro completo con valores absolutos (diseño ingenuo)."""

    def __init__(self, device, path=":memory:", clock=None, hlc=False, mode="field", dedup=True):
        self.device, self.mode, self.hlc, self.dedup = device, mode, hlc, dedup
        self.clock = clock or (lambda: int(time.time() * 1000))
        self.db = sqlite3.connect(path)
        self.db.executescript(
            "CREATE TABLE IF NOT EXISTS mirror(seq INTEGER PRIMARY KEY, op TEXT NOT NULL);"
            "CREATE TABLE IF NOT EXISTS outbox(n INTEGER PRIMARY KEY AUTOINCREMENT,"
            " op_id TEXT UNIQUE, op TEXT NOT NULL);"
        )
        self.db.commit()
        self.max_ts = 0
        for table in ("mirror", "outbox"):
            for (o,) in self.db.execute(f"SELECT op FROM {table}"):
                self.max_ts = max(self.max_ts, json.loads(o)["ts"])

    # -- escritura local (nunca requiere red) -------------------------------
    def cursor(self):
        return self.db.execute("SELECT COALESCE(MAX(seq), 0) FROM mirror").fetchone()[0]

    def _emit(self, kind, ent, **kw):
        ts = self.clock()
        if self.hlc:
            ts = max(ts, self.max_ts + 1)  # un cambio posterior a otro visto nunca queda "en el pasado"
        self.max_ts = max(self.max_ts, ts)
        op = {"id": f"{self.device}:{uuid.uuid4().hex[:12]}", "dev": self.device, "ts": ts,
              "base": self.cursor(), "k": kind, "ent": ent, **kw}
        self.db.execute("INSERT INTO outbox(op_id, op) VALUES (?, ?)", (op["id"], json.dumps(op)))

    def edit(self, ent, **fields):
        if self.mode == "record":
            rec = dict(self.state().get(ent, {}))
            rec.update(fields)
            self._emit("put", ent, rec=rec)
        else:
            for f, v in fields.items():
                self._emit("set", ent, f=f, v=v)
        self.db.commit()

    def adjust(self, ent, f, delta):
        if self.mode == "record":
            rec = dict(self.state().get(ent, {}))
            rec[f] = rec.get(f, 0) + delta  # lee, calcula y escribe el valor absoluto
            self._emit("put", ent, rec=rec)
        else:
            self._emit("add", ent, f=f, d=delta)
        self.db.commit()

    # -- lectura ----------------------------------------------------------
    def entries(self):
        mir = [(s, json.loads(o)) for s, o in self.db.execute("SELECT seq, op FROM mirror ORDER BY seq")]
        out = [(INF, json.loads(o)) for (o,) in self.db.execute("SELECT op FROM outbox ORDER BY n")]
        return mir + out

    def state(self):
        return fold(self.entries(), dedup=self.dedup)[0]

    def conflicts(self):
        return fold(self.entries(), dedup=self.dedup, detect=True)[1]

    def pending(self):
        return self.db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0]

    def state_hash(self):
        return hashlib.sha1(json.dumps(self.state(), sort_keys=True).encode()).hexdigest()[:10]

    # -- sincronización -----------------------------------------------------
    def sync(self, port, timeout=3.0):
        ops = [json.loads(o) for (o,) in self.db.execute("SELECT op FROM outbox ORDER BY n")]
        body = json.dumps({"since": self.cursor(), "ops": ops}).encode()
        req = urllib.request.Request(f"http://127.0.0.1:{port}/sync", data=body,
                                     headers={"Content-Type": "application/json"})
        try:
            with _OPENER.open(req, timeout=timeout) as r:
                data = json.load(r)
        except (OSError, http.client.HTTPException):
            return False  # sin conexión o respuesta perdida: las operaciones siguen en el outbox
        ids = []
        for e in data["entries"]:
            self.db.execute("INSERT OR IGNORE INTO mirror(seq, op) VALUES (?, ?)", (e["seq"], json.dumps(e["op"])))
            self.max_ts = max(self.max_ts, e["op"]["ts"])
            ids.append((e["op"]["id"],))
        self.db.executemany("DELETE FROM outbox WHERE op_id = ?", ids)
        self.db.commit()
        return True

    def close(self):
        self.db.close()


def online_only_write(port, op, timeout=0.5):
    """Línea base: una app que exige conexión para cada escritura."""
    req = urllib.request.Request(f"http://127.0.0.1:{port}/sync",
                                 data=json.dumps({"since": 0, "ops": [op]}).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with _OPENER.open(req, timeout=timeout):
            return True
    except (OSError, http.client.HTTPException):
        return False
