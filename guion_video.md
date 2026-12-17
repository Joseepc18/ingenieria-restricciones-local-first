# Guion del video (objetivo: ≈ 7 min; permitido 5–8)

Reparto sugerido: cada integrante presenta una parte. Pantalla: este README + terminal con `python -I experimentos.py` ya ejecutado (o ejecutarlo en vivo: tarda ≈ 1 min).

| Tiempo | Pregunta obligatoria | Qué decir | Qué mostrar |
|---|---|---|---|
| 0:00–0:50 | ¿Qué problema intentamos resolver? | Empresa de mantenimiento, 4 técnicos en zonas sin señal; deben registrar visitas y repuestos sin red, sin cuotas mensuales y sin personal de TI. | Sección 1 del post |
| 0:50–1:50 | ¿Qué alternativas consideramos y por qué? | A (solo online), B (hoja de cálculo), C (local-first con servidor propio), D (local-first con servicio gestionado). Explicar la tabla de criterios y aclarar que los puntajes son valoración del grupo. | Tabla comparativa |
| 1:50–2:30 | ¿Qué decisión tomamos inicialmente? | C, con diseño simple: registro completo, valores absolutos, gana la última hora del dispositivo, reintento al fallar. | Diagrama Mermaid del README |
| 2:30–3:20 | ¿Qué comprobamos? — E1 | Servidor apagado de verdad; 100 acciones locales a ≈ 11 ms; una app solo online falla 10/10; se cierra y reabre la app y no se pierde nada; al volver la red sincroniza en 0,05 s. | Salida de E1 |
| 3:20–4:20 | E2 (adverso) | 300 ensayos de edición concurrente: el diseño inicial pierde ediciones en 40 % y deja el stock mal en 67 %; todos convergen, pero a un valor incorrecto. Con cambios por campo + incrementos: 0 %. | Tabla de E2 |
| 4:20–5:10 | E3 y E4 (adversos) | Respuesta perdida: stock 40 o −20 sin identificadores; correcto con `op_id`. Reloj +10 min: se pierde la edición posterior; el reloj híbrido lo corrige en el caso causal, el caso concurrente solo se detecta. | Tablas de E3/E4 |
| 5:10–5:50 | E5 | Escala medida en este equipo: 50 000 operaciones → 10,6 MB y 0,35 s para calcular el estado. | Tabla de E5 |
| 5:50–6:30 | ¿Qué limitaciones encontramos? | Conflictos concurrentes sin decisión humana; servidor único sin respaldo probado; sin autenticación ni cifrado; hardware distinto al real; sin precios medidos; sin pruebas en móviles. | Lista de limitaciones |
| 6:30–7:15 | ¿Qué decisión tomaríamos finalmente? | Mantener C. Cambiar: cambios por campo + incrementos, `op_id` idempotente, reloj híbrido + detección de conflictos. Pendiente: pantalla de resolución de conflictos, respaldos, seguridad, compactación del log. | Sección 4 |

Consejos
- Mostrar el repositorio/carpeta con los enlaces al final del video.
- No leer el post: explicar con sus palabras qué cambió y por qué.
- Si ejecutan el PoC en vivo, correr `cd poc` y luego `python -I experimentos.py`; los números de latencia pueden variar un poco entre ejecuciones.
