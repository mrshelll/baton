# Traspaso más rápido y con reglas en el código — diseño

Fecha: 2026-12-26. Claude Code de referencia: 2.1.358. baton de partida: 0.6.4 (`9ae44ac`).
Aprobado por Miguel en la conversación del 2026-12-26.

## Intención

Miguel quiere que escribir el traspaso tarde menos sin perder calidad, y que baton resuelva con código
lo que hoy pide en prosa al modelo.

## Lo medido

75 traspasos reales, desde el mensaje de Miguel hasta el final del turno: mediana de 27 s.

| Tramo | Mediana aprox. |
|---|---|
| Antes de la primera orden de baton | 4 s |
| Pensar | 2 s |
| Redactar el cuerpo | 14 s |
| Órdenes `context` y `write` | 3 s |
| Informe final | 3 s |

- El CLI tarda 0,1 s: el coste son las llamadas al modelo y los tokens que escribe.
- En casi la mitad de los casos Claude gastó una llamada en cargar o leer la skill, porque
  `commands/baton.md` remite a ella.
- En 92 escrituras no hubo ningún rechazo por tamaño o estructura.
- De un traspaso al siguiente se repite literalmente un 9 % de media.

## Metas

1. Un `/baton` normal cuesta una sola llamada al modelo: redactar y escribir. Objetivo: mediana de
   20 s o menos, con cuerpos del mismo tamaño que hoy (unos 3.700 caracteres).
2. Lo que se puede decidir con código no se le pide al modelo ni le obliga a reescribir.
3. Cada escritura deja su duración en el registro.

## No metas

- Cambiar de modelo: cada uno tiene su caché y releería toda la conversación.
- Bajar el esfuerzo: ahorra unos 2 s, justo donde se decide qué guardar.
- Acortar el presupuesto o el cuerpo.
- Que el código rellene «Estado» o copie partes del traspaso anterior.

## Enfoques

1. **Menos llamadas alrededor del mismo texto (elegido).** Ataca los 7-9 s que no son redactar y no
   toca el contenido.
2. **Modelo o esfuerzo menor.** Poco ahorro o releer la conversación, y riesgo para la calidad.
3. **Prerrelleno por código.** Los datos dicen que ahorraría poco texto.

## Diseño

1. **Un solo fichero de instrucciones.** `skills/baton/SKILL.md` absorbe `commands/baton.md`, que
   desaparece. `/baton:baton` sigue funcionando igual, también desde los botones del mod.
2. **`context` incluido.** La skill lo ejecuta al cargarse. Un fallo ahí abortaría la carga entera,
   así que `context --inject` sale siempre con 0 y deja el problema escrito. Si la inyección está
   desactivada, la skill dice que se ejecute la orden a mano.
3. **Redactar y escribir en una orden.** `write --draft -` lee el cuerpo por la entrada estándar. Si
   lo rechaza, lo guarda en `draft.md`: una estructura mala se corrige ahí sin repetir el cuerpo; si no
   cupo, se envía entero ya recortado.
4. **El código cierra el turno.** Tras escribir bien, `write` deja una marca para esa sesión y el hook
   `PostToolBatch`, que ya corre, la consume, muestra el recibo y termina el turno. No lo cierra con
   `--keep-going` (el usuario pidió algo más, o la petición viene de una compactación y hay que
   retomar el trabajo) ni sin `BATON_SESSION_ID`.
5. **Reglas en el código:**
   - Una sección opcional vacía o de relleno se elimina. «Estado» sigue siendo obligatoria.
   - `continue` sin un fichero citado en «Siguiente paso» se escribe como `memory`, y el recibo lo dice.
   - Las rutas citadas que estaban en el commit del traspaso y ya no están en disco se señalan.
   - Cada escritura registra modo, tamaño y segundos desde `context`.

### Precisado al escribir el plan

- **Las rutas que faltan se comprueban al entregar, no al escribir.** La sección que añade baton no
  llega a la sesión siguiente, solo el cuerpo. Al entregar, el dato además está al día, no gasta
  presupuesto y vale para los traspasos ya escritos.
- **Solo se señala lo que el proyecto tenía.** Con «no existe en disco» como único criterio saltaba una
  falsa alarma en 5 de los 10 traspasos archivados de baton, por ficheros de otros repos. Ahora la ruta
  tiene que estar en el árbol del commit del traspaso. Un fichero que nunca se subió no se señala.
- **`doctor` ignora las entradas de `write` en el registro.** Las usa como prueba de que los hooks
  corren, y `write` no es un hook.

- **Un cuerpo en la entrada estándar nunca se ignora.** Sin `--draft`, `write` usa el que llegue por ahí
  y solo a falta de él el borrador guardado. Lo detecta sin esperar.
- **Un traspaso recortado no cierra el turno.** El recibo dice qué quedó fuera y el modelo se lo cuenta a
  la persona.

## Riesgos

Los puntos 2 y 4 dependen de Claude Code; se prueban en una sesión real antes de construir nada. Si
la inyección no sirve, la skill pide ejecutar `context`. Si el cierre no sirve, el modelo informa en
una línea, como hoy.

## Resultados de la prueba en vivo

2026-12-26, Claude Code 2.1.358, con una copia desechable del plugin y sesiones interactivas reales.

1. **La skill sin el comando funciona**, escrita a mano como `/baton:baton` y desde el botón
   «Escribir traspaso» del mod.
2. **La inyección recibe lo que necesita**: `${CLAUDE_PLUGIN_ROOT}` se sustituye y
   `BATON_SESSION_ID` llega a la orden inyectada.
3. **Se inyecta sin pedir permiso** en modo normal y en modo automático.
4. **`continue: false` en `PostToolBatch` termina el turno** sin otra llamada al modelo. Se ve
   «PostToolBatch hook stopped Claude» y debajo el `stopReason`, con sus saltos de línea. El hook
   `Stop` no corre después; la franja del mod sí se actualiza.

## Medición

2026-12-26, commit `9942bda`. Conversaciones reales cortadas justo antes de su `/baton` y repetidas con
`claude -p --resume`, Opus 5.6 en `high`, con la caché caliente. Los cuerpos se miden desde «Estado».

| Conversación | Contexto | Antes | Ahora | Llamadas ahora | Cuerpo antes | Cuerpo ahora |
|---|---|---|---|---|---|---|
| `1a125f0c` | 170k | 17,7 s | 9,5 s | 1 | 2.568 | 2.071 |
| `16cdfcac` | 249k | 21,3 s | 15,6 s | 1 | 3.225 | 3.640 |
| `cdd0e2ea` | 189k | 33,6 s | 17,3 s | 1 | 3.075 | 3.313 |

- La mediana baja de 21,3 a 15,6 s: se cumple la meta de 20 s o menos.
- «Antes» es el turno original, en sesión interactiva. Como control, repetir `1a125f0c` con la 0.6.4 por
  la misma vía dio 18,2 s y 5 llamadas.
- Es una repetición por conversación, así que las cifras sueltas llevan ruido.
