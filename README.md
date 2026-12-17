# Aplicaciones Local-First / Offline-First — pruebas de concepto

Escenario: empresa de mantenimiento con técnicos que trabajan en sótanos y zonas rurales sin señal.
Ver `foro_post.md` (texto de la entrega) y `guion_video.md` (guion del video).

## Contenido

| Ruta | Qué es |
|---|---|
| `poc/sync_core.py` | Servidor de log append-only (HTTP + SQLite) y cliente local-first (SQLite + outbox) |
| `poc/experimentos.py` | Cinco experimentos reproducibles (E1–E5) |
| `evidencias/resultados.json` | Resultados de la última ejecución |
| `evidencias/salida_experimentos.txt` | Salida de consola de esa ejecución |

## Cómo reproducir

Requiere solo Python 3.10+ (biblioteca estándar, sin instalar nada).

```powershell
cd poc
python -I experimentos.py
```

## Arquitectura

```mermaid
flowchart LR
  subgraph T1[Dispositivo del técnico]
    UI1[Aplicación] --> DB1[(SQLite local<br/>outbox + espejo del log)]
  end
  subgraph T2[Otro dispositivo]
    UI2[Aplicación] --> DB2[(SQLite local)]
  end
  DB1 -- "POST /sync cuando hay red<br/>(envía outbox, recibe log nuevo)" --> S[Servidor en la oficina<br/>log append-only + SQLite]
  DB2 -- "POST /sync" --> S
```

- Toda escritura se confirma localmente; la red solo se usa para sincronizar.
- Cada operación lleva un `op_id` único (sincronización idempotente), un `ts` y la `base` (último registro del servidor que el dispositivo había visto).
- El estado se calcula plegando el log: `set` por campo (gana el mayor `ts`, desempata por dispositivo), `add` para contadores (suma de deltas, conmutativo).

## Limitaciones conocidas

- Es una prueba de concepto: sin autenticación, cifrado ni interfaz.
- Las mediciones de E5 corresponden al equipo donde se ejecutó, no a un equipo antiguo real.
- El cálculo del estado recorre todo el log; no hay snapshots.
