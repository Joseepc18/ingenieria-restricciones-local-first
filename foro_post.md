**Asunto:** Grupo 03 — Aplicaciones Local-First y Offline-First

**Integrantes:** Jose Ponce Carlos, Luis Anchundia Cruz, Dayron Quiñonez Valencia

---

## 1. Escenario empresarial

**Cliente:** una empresa de mantenimiento con 4 técnicos de campo y una oficina con un computador. Los técnicos visitan sótanos, salas de máquinas y zonas rurales donde la señal móvil es nula o intermitente. En cada visita registran el cliente, el estado del trabajo, notas y los repuestos consumidos.

**Necesidades**

- Registrar visitas y descontar repuestos sin conexión, sin perder datos.
- Que la oficina vea el estado actualizado cuando los técnicos recuperan señal.
- Que dos técnicos puedan modificar datos a la vez sin pisarse.

**Restricciones**

- Presupuesto: sin cuotas mensuales de servidor ni licencias por usuario.
- Tecnología: teléfonos y portátiles de gama media/baja; un solo computador de oficina; sin personal de TI.
- Conectividad: intermitente e impredecible, con cortes de minutos a días.
- Operación: el registro no puede bloquearse esperando red (el técnico está frente al cliente).

**Preguntas que nos hicimos antes de elegir:** ¿cuánto tiempo pasan sin conexión?, ¿qué pasa si dos técnicos editan el mismo registro?, ¿el inventario puede quedar negativo temporalmente?, ¿quién administra el servidor?, ¿qué datos son sensibles?

**Supuestos declarados:** 4 técnicos, unas 25 visitas por día cada uno (≈ 400 operaciones diarias en total); el computador de oficina permanece encendido en horario laboral; los datos no incluyen información financiera ni personal sensible; no se evaluaron precios de proveedores concretos.

## 2. Alternativas consideradas

| Alternativa                                      | Idea                                                                                            |
| ------------------------------------------------ | ----------------------------------------------------------------------------------------------- |
| **A. App web solo online en la nube**            | Backend y base de datos en un PaaS; los técnicos usan el navegador.                             |
| **B. Hoja de cálculo compartida**                | Planilla en la nube con edición sin conexión y sincronización posterior.                        |
| **C. Local-first con servidor propio**           | SQLite en cada dispositivo + servidor de sincronización liviano en el computador de la oficina. |
| **D. Local-first con sincronización gestionada** | Misma idea que C, pero sincronizando contra un servicio de terceros.                            |

Comparación (puntaje 1–5, 5 es mejor; es una valoración cualitativa del grupo, no una medición):

| Criterio                     | A   | B   | C   | D   |
| ---------------------------- | --- | --- | --- | --- |
| Costo recurrente             | 2   | 3   | 5   | 2   |
| Infraestructura requerida    | 4   | 5   | 3   | 4   |
| Seguridad / control de datos | 3   | 2   | 4   | 3   |
| Disponibilidad sin red       | 1   | 3   | 5   | 5   |
| Mantenimiento                | 4   | 4   | 2   | 4   |
| Dependencia de terceros      | 2   | 1   | 5   | 1   |
| Crecimiento                  | 4   | 2   | 3   | 4   |

- **A** falla en el requisito principal: sin red no se puede escribir.
- **B** funciona sin red pero las ediciones simultáneas son difíciles de controlar y no hay lógica de inventario.
- **D** resuelve bien la conectividad pero agrega costo recurrente y dependencia de un proveedor.
- **C** cubre disponibilidad y costo; su precio es que alguien debe mantener el servidor de oficina y resolver los conflictos.

**Decisión inicial:** alternativa **C**, con un diseño simple: cada cambio reescribe el registro completo con valores absolutos (por ejemplo, `stock = stock_leído − consumo`) y, ante un conflicto, gana la escritura más reciente según la hora del dispositivo. Reintentar la sincronización enviando de nuevo las operaciones pendientes.

## 3. Experimentación

Implementamos una prueba de concepto con servidor HTTP + SQLite y clientes con SQLite local (Python, solo biblioteca estándar). La desconexión es un apagado real del servidor. Todo es reproducible con `python -I experimentos.py`.

**E1 — Continuidad sin conexión.** Servidor apagado; un técnico ejecuta 100 acciones (visita + consumo de repuesto = 400 operaciones), cierra y reabre la app, y luego vuelve la red.

- Una app que exige conexión: **0 de 10** escrituras exitosas (se intentaron 10 porque cada intento contra un puerto cerrado tarda ≈ 2 s en Windows).
- Diseño local-first: 100/100 acciones registradas, latencia local media **10,8 ms** (p95 12,2 ms), incluyendo escritura durable en disco.
- Tras reiniciar la app, las 400 operaciones pendientes seguían intactas; al reconectar se sincronizaron en **0,05 s**, el stock final coincidió (400 = 500 − 100) y los dispositivos convergieron al mismo estado.

**E2 — Ediciones concurrentes sin conexión (situación adversa).** 300 ensayos aleatorios con 2–3 técnicos modificando offline el mismo registro y el mismo repuesto; se compara el diseño inicial (registro completo, valor absoluto) con uno alternativo (cambios por campo + descuentos como incrementos).

| Métrica                                                   | Diseño inicial                        | Por campo + incrementos |
| --------------------------------------------------------- | ------------------------------------- | ----------------------- |
| Ensayos con una edición perdida (un solo autor del campo) | **40,3 %** (134 ediciones perdidas)   | 0 %                     |
| Ensayos con stock incorrecto                              | **66,7 %** (error medio 3,7 unidades) | 0 %                     |
| Ensayos donde los dispositivos divergen                   | 0 %                                   | 0 %                     |

Ambos diseños convergen (todos los dispositivos terminan iguales), pero el inicial converge a un resultado **equivocado**: converger no significa ser correcto.

**E3 — Respuesta perdida durante la sincronización (situación adversa).** El servidor aplica el lote pero la respuesta se pierde; el cliente reintenta. 30 consumos de 1 unidad sobre 100 de stock (esperado: 70).

| Variante                             | Pérdidas de respuesta | Entradas en el log (esperadas 31) | Stock final                         |
| ------------------------------------ | --------------------- | --------------------------------- | ----------------------------------- |
| Sin identificadores de operación     | 1                     | 61                                | **40**                              |
| Sin identificadores de operación     | 3                     | 121                               | **−20**                             |
| Deduplicación solo en el cliente     | 1 y 3                 | 61 y 121                          | 70 (correcto, pero el log se infla) |
| Servidor idempotente (`op_id` único) | 1 y 3                 | 31                                | 70                                  |

**E4 — Relojes desfasados (situación adversa).** Un dispositivo con el reloj 10 minutos adelantado.

- _Caso causal_ (B edita, A ve el cambio y edita después): con la hora del dispositivo, **gana B** y se pierde la edición posterior de A. Con reloj híbrido (la hora de una operación nunca es menor que la mayor ya vista), gana A.
- _Caso concurrente_ (ambos editan sin verse): con o sin reloj híbrido, gana B aunque editó primero. El sistema **detectó el conflicto** (`visit:V1.estado`) pero no puede decidir solo cuál valor es el correcto.

**E5 — Escala (medición en este equipo, no en uno antiguo).**

| Operaciones | Subida | Descarga a dispositivo nuevo | Cálculo del estado | BD del servidor |
| ----------- | ------ | ---------------------------- | ------------------ | --------------- |
| 1 000       | 0,10 s | 0,04 s                       | 0,01 s             | 0,2 MB          |
| 10 000      | 0,56 s | 0,26 s                       | 0,06 s             | 2,1 MB          |
| 50 000      | 2,91 s | 1,12 s                       | 0,35 s             | 10,6 MB         |

El cálculo del estado crece de forma lineal porque recorre todo el log.

**Limitaciones de los experimentos:** es una prueba de concepto sin autenticación ni cifrado; el hardware es el nuestro, no el de la empresa; no probamos navegadores móviles ni límites de almacenamiento del dispositivo; no se midieron costos en dinero.

## 4. Decisión final

**Mantuvimos:** la alternativa C (local-first con servidor propio en la oficina). E1 confirma que cubre el requisito crítico y la sincronización es barata: con nuestras cifras, 400 operaciones diarias son ≈ 100 000 al año (≈ 21 MB de base de datos, por regla de tres con E5).

**Modificamos (por evidencia):**

1. **De reescribir el registro completo a cambios por campo y descuentos de stock como incrementos** — E2 mostró 40 % de ensayos con ediciones perdidas y 67 % con stock incorrecto en el diseño inicial.
2. **Identificador único por operación e idempotencia en el servidor** — E3 mostró stock de −20 con tres reintentos.
3. **Reloj híbrido y detección de conflictos** — E4 mostró que la hora del dispositivo hace perder ediciones posteriores; el reloj híbrido lo corrige en el caso causal y la detección deja visible el caso concurrente.

**Todavía requiere investigación:**

- Cómo se resuelven los conflictos concurrentes: hoy el sistema los detecta pero no pide a una persona que decida.
- Copias de seguridad y recuperación del servidor de oficina (es un punto único de falla; no lo probamos).
- Autenticación, cifrado y robo/pérdida de un dispositivo con datos locales.
- Compactación del log (snapshots): el cálculo crece de forma lineal; con ≈ 100 000 operaciones esperamos ≈ 0,7 s (extrapolación, no medida) en un equipo como el nuestro, y no sabemos cuánto en un equipo antiguo.
- Límites de almacenamiento de navegadores y sistemas móviles, si se implementa como aplicación web.
- Costos reales de infraestructura propia frente a servicios externos con tarifas vigentes.

## 5. Video explicativo y demostrativo

https://drive.google.com/file/d/1wC_-m38eMjmlhRfUHwM25zBqPwxFB3hv/view?usp=drive_link

## 6. Recursos y evidencias

https://github.com/Joseepc18/ingenieria-restricciones-local-first — contiene `poc/sync_core.py`, `poc/experimentos.py`, `evidencias/resultados.json`, `evidencias/salida_experimentos.txt` y el diagrama de arquitectura (`README.md`).
