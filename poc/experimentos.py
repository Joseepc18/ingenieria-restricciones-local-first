"""Experimentos del PoC offline-first. Uso: python -I experimentos.py

Genera evidencias/resultados.json. Cada experimento usa servidores y bases reales
(SQLite + HTTP en localhost); la desconexión es un apagado real del servidor.
"""
import json
import os
import random
import statistics
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from sync_core import Client, LogServer, fold, online_only_write  # noqa: E402

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "evidencias")


class World:
    """Reloj simulado compartido: permite fijar el 'tiempo real' y dar a cada dispositivo su desfase."""
    t = 0

    @staticmethod
    def clock(skew=0):
        return lambda: World.t + skew


def p95(xs):
    xs = sorted(xs)
    return xs[int(0.95 * (len(xs) - 1))]


# --------------------------------------------------------------------------
# E1. Continuidad sin conexión (servidor apagado de verdad)
# --------------------------------------------------------------------------
def e1(tmp):
    srv = LogServer(os.path.join(tmp, "e1.db")).start()
    port = srv.port
    office = Client("oficina", os.path.join(tmp, "e1_office.db"))
    office.edit("part:P1", nombre="Contactor 25A", stock=500)
    office.sync(port)
    path_a = os.path.join(tmp, "e1_tecnico_a.db")
    a = Client("tecnico-A", path_a)
    a.sync(port)

    srv.stop()  # --- se corta la conexión ---
    assert a.sync(port) is False

    actions, lat = 100, []
    for i in range(actions):
        t0 = time.perf_counter()
        a.edit(f"visit:{i}", cliente=f"Cliente {i}", estado="completada", notas="sin novedad")
        a.adjust("part:P1", "stock", -1)
        lat.append((time.perf_counter() - t0) * 1000)
    online_tries = 10  # cada intento contra un puerto cerrado tarda ~2 s en Windows
    online_ok = sum(
        online_only_write(port, {"id": f"x{i}", "dev": "x", "ts": 0, "base": 0, "k": "add",
                                 "ent": "part:P1", "f": "stock", "d": -1})
        for i in range(online_tries))
    pending_before = a.pending()
    state_before = a.state_hash()

    a.close()  # --- la app se cierra y se reabre sin red ---
    a = Client("tecnico-A", path_a)
    survived = a.pending() == pending_before and a.state_hash() == state_before

    srv = LogServer(os.path.join(tmp, "e1.db"), port=port).start()  # --- vuelve la red ---
    t0 = time.perf_counter()
    ok = a.sync(port)
    sync_s = time.perf_counter() - t0
    b = Client("tecnico-B", os.path.join(tmp, "e1_b.db"))
    b.sync(port)
    office.sync(port)
    res = {
        "acciones_offline": actions,
        "operaciones_encoladas": pending_before,
        "latencia_local_ms_media": round(statistics.mean(lat), 2),
        "latencia_local_ms_p95": round(p95(lat), 2),
        "app_solo_online_exitos": f"{online_ok}/{online_tries}",
        "estado_sobrevive_a_reinicio": survived,
        "sync_al_reconectar_ok": ok,
        "sync_segundos": round(sync_s, 3),
        "pendientes_tras_sync": a.pending(),
        "stock_final_en_otro_dispositivo": b.state()["part:P1"]["stock"],
        "stock_esperado": 500 - actions,
        "dispositivos_convergen": b.sync(port) and a.state_hash() == b.state_hash() == office.state_hash(),
    }
    srv.stop()
    return res


# --------------------------------------------------------------------------
# E2. Ediciones concurrentes offline (Monte Carlo, adverso)
# --------------------------------------------------------------------------
FIELDS = ["estado", "notas", "tecnico"]


def e2_trial(rng, mode):
    World.t = 0
    srv = LogServer().start()
    port = srv.port
    office = Client("oficina", clock=World.clock(), mode=mode)
    office.edit("visit:V1", cliente="ACME", estado="abierta", notas="", tecnico="-")
    office.edit("part:P1", stock=20)
    office.sync(port)
    devs = [Client(f"tecnico-{c}", clock=World.clock(), mode=mode) for c in "ABC"[: rng.choice([2, 3])]]
    for d in devs:
        d.sync(port)

    writes = {f: {} for f in FIELDS}  # campo -> {dispositivo: último valor}
    consumed = 0
    for d in devs:  # todos offline
        for k in range(rng.randint(1, 3)):
            World.t += rng.randint(1_000, 60_000)
            if rng.random() < 0.5:
                f = rng.choice(FIELDS)
                v = f"{f}@{d.device}#{k}"
                d.edit("visit:V1", **{f: v})
                writes[f][d.device] = v
            else:
                q = rng.randint(1, 5)
                d.adjust("part:P1", "stock", -q)
                consumed += q
    order = devs[:]
    for _ in range(3):  # rondas de sincronización con orden aleatorio
        rng.shuffle(order)
        for d in order:
            d.sync(port)
    srv.stop()

    final = devs[0].state()
    lost = 0
    for f, by_dev in writes.items():
        if len(by_dev) == 1 and final["visit:V1"][f] != next(iter(by_dev.values())):
            lost += 1  # un único autor y su cambio desapareció
    return {
        "lost": lost,
        "stock_wrong": final["part:P1"]["stock"] != 20 - consumed,
        "stock_error": abs(final["part:P1"]["stock"] - (20 - consumed)),
        "diverged": len({d.state_hash() for d in devs}) > 1,
    }


def e2(trials=300):
    out = {}
    for mode in ("record", "field"):
        rng = random.Random(42)
        rs = [e2_trial(rng, mode) for _ in range(trials)]
        out[mode] = {
            "ensayos": trials,
            "ensayos_con_edicion_perdida_%": round(100 * sum(r["lost"] > 0 for r in rs) / trials, 1),
            "ediciones_perdidas_total": sum(r["lost"] for r in rs),
            "ensayos_con_stock_incorrecto_%": round(100 * sum(r["stock_wrong"] for r in rs) / trials, 1),
            "error_medio_de_stock_unidades": round(statistics.mean(r["stock_error"] for r in rs), 2),
            "ensayos_donde_divergen_%": round(100 * sum(r["diverged"] for r in rs) / trials, 1),
        }
    return out


# --------------------------------------------------------------------------
# E3. Respuesta perdida durante la sincronización (adverso)
# --------------------------------------------------------------------------
def e3(drops):
    out = {}
    variantes = {
        "ingenua (sin ids de operación)": dict(idempotent=False, dedup=False),
        "dedup solo en cliente": dict(idempotent=False, dedup=True),
        "servidor idempotente (op_id único)": dict(idempotent=True, dedup=True),
    }
    for nombre, cfg in variantes.items():
        srv = LogServer(idempotent=cfg["idempotent"]).start()
        port = srv.port
        office = Client("oficina")
        office.edit("part:P1", stock=100)
        office.sync(port)
        a = Client("tecnico-A")
        a.sync(port)
        for _ in range(30):
            a.adjust("part:P1", "stock", -1)
        srv.drop_next_responses = drops
        intentos = 0
        while not a.sync(port):  # el servidor aplica el lote pero el cliente no recibe respuesta
            intentos += 1
        observer = Client("tecnico-B", dedup=cfg["dedup"])
        observer.sync(port)
        out[nombre] = {
            "respuestas_perdidas": drops,
            "entradas_en_log_servidor": len(srv.entries()),
            "entradas_esperadas": 31,  # 1 alta de stock + 30 consumos
            "stock_final": observer.state()["part:P1"]["stock"],
            "stock_esperado": 70,
        }
        srv.stop()
    return out


# --------------------------------------------------------------------------
# E4. Relojes desfasados (adverso)
# --------------------------------------------------------------------------
def e4():
    out = {}
    for hlc in (False, True):
        # Caso causal: B (reloj +10 min) edita; A lo ve y edita DESPUÉS.
        World.t = 0
        srv = LogServer().start()
        port = srv.port
        office = Client("oficina", clock=World.clock())
        office.edit("visit:V1", estado="abierta")
        office.sync(port)
        A = Client("A", clock=World.clock(0), hlc=hlc)
        B = Client("B", clock=World.clock(600_000), hlc=hlc)
        A.sync(port), B.sync(port)
        World.t = 1_000
        B.edit("visit:V1", estado="en_proceso")
        B.sync(port)
        World.t = 60_000
        A.sync(port)
        A.edit("visit:V1", estado="completada")  # edición posterior y consciente de la de B
        A.sync(port), B.sync(port)
        causal = A.state()["visit:V1"]["estado"]
        srv.stop()

        # Caso concurrente: ambos offline, B (reloj adelantado) edita primero; A edita después.
        World.t = 0
        srv = LogServer().start()
        port = srv.port
        office = Client("oficina", clock=World.clock())
        office.edit("visit:V1", estado="abierta")
        office.sync(port)
        A = Client("A", clock=World.clock(0), hlc=hlc)
        B = Client("B", clock=World.clock(600_000), hlc=hlc)
        A.sync(port), B.sync(port)
        World.t = 1_000
        B.edit("visit:V1", estado="B (editó primero)")
        World.t = 5_000
        A.edit("visit:V1", estado="A (editó después)")
        A.sync(port), B.sync(port), A.sync(port)
        concurrente = A.state()["visit:V1"]["estado"]
        detectado = A.conflicts()
        srv.stop()
        out["con HLC" if hlc else "reloj del dispositivo"] = {
            "causal_valor_final": causal,
            "causal_correcto": causal == "completada",
            "concurrente_valor_final": concurrente,
            "concurrente_gana_el_ultimo_real": concurrente.startswith("A"),
            "concurrente_conflicto_detectado": detectado,
        }
    return out


# --------------------------------------------------------------------------
# E5. Escala y recursos (medición en este equipo)
# --------------------------------------------------------------------------
def e5(tmp):
    out = {}
    for n in (1_000, 10_000, 50_000):
        srv = LogServer(os.path.join(tmp, f"e5_{n}.db")).start()
        port = srv.port
        c = Client("tecnico-A", os.path.join(tmp, f"e5_{n}_c.db"))
        t0 = time.perf_counter()
        for i in range(n // 2):
            c._emit("set", f"visit:{i % 500}", f="estado", v=f"v{i}")
            c._emit("add", f"part:P{i % 50}", f="stock", d=-1)
        c.db.commit()
        gen = time.perf_counter() - t0
        t0 = time.perf_counter()
        ok = c.sync(port, timeout=60)
        push = time.perf_counter() - t0
        t0 = time.perf_counter()
        c.state()
        fold_s = time.perf_counter() - t0
        d = Client("tecnico-B", os.path.join(tmp, f"e5_{n}_d.db"))
        t0 = time.perf_counter()
        d.sync(port, timeout=60)
        pull = time.perf_counter() - t0
        out[f"{n} operaciones"] = {
            "sync_ok": ok,
            "registro_local_s": round(gen, 2),
            "subida_s": round(push, 2),
            "descarga_dispositivo_nuevo_s": round(pull, 2),
            "calculo_de_estado_s": round(fold_s, 3),
            "bd_servidor_MB": round(os.path.getsize(os.path.join(tmp, f"e5_{n}.db")) / 1e6, 1),
        }
        srv.stop()
        c.close(), d.close()
    return out


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    os.makedirs(OUT, exist_ok=True)
    results = {}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        for name, fn in (("E1_continuidad_sin_conexion", lambda: e1(tmp)),
                         ("E2_ediciones_concurrentes", e2),
                         ("E3_respuesta_perdida_1", lambda: e3(1)),
                         ("E3_respuesta_perdida_3", lambda: e3(3)),
                         ("E4_relojes_desfasados", e4),
                         ("E5_escala", lambda: e5(tmp))):
            t0 = time.perf_counter()
            results[name] = fn()
            print(f"\n=== {name} ({time.perf_counter() - t0:.1f} s) ===")
            print(json.dumps(results[name], indent=2, ensure_ascii=False))
    with open(os.path.join(OUT, "resultados.json"), "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, ensure_ascii=False)


if __name__ == "__main__":
    main()
