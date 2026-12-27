# baton

**Traspaso de contexto entre sesiones de Claude Code con un documento que no crece.**

*[English](README.md) · **Español***

[![tests](https://img.shields.io/badge/tests-814-brightgreen)](tests/)
[![python](https://img.shields.io/badge/python-3%20stdlib-blue)](#requisitos)
[![licencia](https://img.shields.io/badge/licencia-MIT-lightgrey)](LICENSE)

---

## El problema

Cuando una sesión de Claude Code se alarga, la calidad se degrada y toca abrir una
nueva. El traspaso es manual, y los plugins que lo automatizan comparten un fallo
medido: **el documento crece sin límite**.

```mermaid
xychart-beta
    title "Tokens que paga cada sesión nueva solo por arrancar"
    x-axis "Traspasos acumulados" [1, 10, 20, 30, 40]
    y-axis "Tokens del documento" 0 --> 16000
    line "Un documento que acumula" [420, 3600, 7100, 10600, 14200]
    line "baton (tope duro)" [1700, 1700, 1700, 1700, 1700]
```

La línea de arriba es un caso real: **931 líneas ≈ 14.200 tokens**. El documento
que existía para *ahorrar* contexto acabó siendo el mayor consumidor de contexto
del arranque.

Y hay algo peor, verificado en el binario de Claude Code 2.1.259: el contexto que
un hook inyecta **se trunca a 8.000 caracteres o 200 líneas, y en silencio**.

```mermaid
block-beta
  columns 5
  A["Documento<br/>14.200 tokens"] space B["Techo del harness<br/>8.000 caracteres"] space C["Lo que llega<br/>al modelo"]
  A --> B
  B --> C
```

Un traspaso así **no cabe**. Llega cortado por la mitad y nadie avisa: el modelo lee
media frase y la trata como si estuviera entera.

## Cómo lo resuelve baton

```mermaid
flowchart LR
    subgraph esc["Al escribir"]
        M["El modelo redacta solo el cuerpo<br/>y lo envía en una orden"] --> V{"¿Cabe en<br/>el presupuesto?"}
        V -- "no" --> R["Falla y dice<br/>qué sección sobra"]
        R -.-> M
        V -- "sí" --> C["El código compone<br/>y escribe entero"]
    end
    subgraph iny["Al arrancar la sesión siguiente"]
        C --> S["SessionStart"]
        S --> I["Instrucción de modo<br/>+ aviso de frescura<br/>+ documento saneado"]
    end
    style R fill:#ffe6e6,stroke:#c00
    style C fill:#e6ffe6,stroke:#0a0
```

- **Una sola orden.** `/baton` llega con `context` ya ejecutado, el modelo envía
  el cuerpo a `write` en una sola llamada y el turno termina solo, con el recibo.
  Lo termina `PostToolBatch`, así que los hooks de `Stop` (el aviso de «terminado» de
  una terminal, por ejemplo) no corren en ese turno.
- **Se reescribe entero, nunca se añade.** Un fichero, sin entradas apiladas.
- **Presupuesto duro verificado por código**: 120 líneas / 6.000 caracteres,
  derivados hacia atrás desde el techo real del harness. Si no cabe, el comando
  **falla y dice qué sección sobra** — no trunca a media frase, porque un traspaso
  cortado miente. Al tercer intento fallido baton escribe él un traspaso mínimo,
  conserva la sección obligatoria y declara el recorte dentro del documento: un
  corte que lo dice vale más que un modelo dando vueltas sobre un presupuesto que
  no consigue cumplir. El recibo nombra las secciones que quedaron fuera, y el modelo
  te lo dice.
- **Secciones opcionales de verdad.** Si no hay bloqueos, la sección *no existe*.
  Nada de «Bloqueos: ninguno»: los huecos son por donde engordan los demás.
- **Los datos de git los pone el código**, no el modelo: rama, commit, ficheros sin
  commitear, fecha. Exactos y sin gastar presupuesto.

## Los dos modos

Este es el diferenciador, y ningún plugin equivalente lo tiene: los demás asumen
que siempre hay trabajo a medias, así que la sesión nueva arranca sola y toca lo
que nadie pidió.

```mermaid
flowchart TD
    Q{"¿Hay una tarea<br/>empezada sin terminar?"}
    Q -- "sí, y puedo nombrar<br/>el siguiente paso" --> CONT["modo continuacion"]
    Q -- "no, o tengo dudas" --> MEM["modo memoria"]
    CONT --> CA["La sesión nueva<br/>retoma y empieza"]
    MEM --> MA["La sesión nueva<br/>NO inicia trabajo:<br/>espera instrucciones"]
    style CONT fill:#e8f0fe,stroke:#1a73e8
    style MEM fill:#fef7e0,stroke:#f9ab00
```

| | `continue` | `memory` |
|---|---|---|
| Cuándo | Hay tarea a medias | Hay progreso, nada que continuar |
| Exige `Siguiente paso` | Sí, y que cite un fichero; si no, el código escribe `memory` | No |
| La sesión nueva | Confirma y empieza | Saluda y **espera** |

Esperar no es callar. Dile *continuemos* o *en qué quedamos* y una sesión en
`memory` te cuenta qué deja abierto el documento y te pregunta por cuál seguir,
sin abrir un fichero, porque contar no es empezar.

Ante cualquier ambigüedad —frontmatter roto, documento corrupto, versión
desconocida— baton cae a `memory`. Un documento ilegible nunca puede autorizar a
continuar trabajo.

## El ciclo automático

Mientras trabajas no estás pensando en traspasar. baton sí, en tres momentos:
cuando la ventana de contexto empieza a llenarse, al terminar un turno sin nada
en marcha; justo antes de que el harness compacte, a través del modelo
que escribe el resumen; y justo después, si eso no dio un traspaso.

### Antes de que el harness compacte: la ventana de contexto

Una compactación es el harness decidiendo por ti qué sobrevive de la conversación,
y lo decide cuando la ventana se llena, no cuando tú estás listo para cortar.
baton llega antes:

```mermaid
sequenceDiagram
    participant U as Tú
    participant CC as Claude Code
    participant B as baton
    participant D as .baton/HANDOFF.md

    U->>CC: trabajas
    CC->>B: PostToolBatch (tras un lote de herramientas)
    B->>B: lee el transcript, 61 % de la ventana
    B-->>CC: "termina esta tarea, no empieces otra por tu cuenta"
    CC->>B: Stop (fin del turno, nada en marcha)
    B->>B: 66 %, pasado el umbral del 65 %
    B-->>U: en pantalla, contexto al 66 %
    B-->>CC: "pregunta si escribes el traspaso"
    CC->>U: ¿escribo el traspaso ahora?
    U->>CC: sí
    CC->>D: traspaso redactado y validado
    U->>CC: abres sesión nueva
```

- **Al 60 %**, tras un lote de herramientas, se le dice al modelo una sola vez que
  termine la tarea que tiene en curso y no empiece otra por su cuenta.
- **Al 65 %**, al terminar el turno —el único momento en que no hay nada en
  marcha, ni herramientas ni subagentes—, baton le pide al modelo que **te
  pregunte**, en una línea, si escribe el traspaso. No se escribe nada hasta que
  respondas. Si dices que no, no vuelve a preguntar en ese umbral.
- **Al 85 %**, si seguiste trabajando igualmente, pregunta una vez más, y el
  traspaso se reescribe entero: el del 65 % ya envejeció.

**Cómo sabe cuánto se ha llenado la ventana.** A los hooks nadie les dice cuánto
contexto se ha usado. El transcript de la sesión sí: cada respuesta guarda el `usage` de
su petición, y `input_tokens + cache_creation_input_tokens + cache_read_input_tokens`
es exactamente el contexto que ocupó esa petición —la misma suma que pinta la
statusline—. El tamaño de la ventana lo da el propio Claude Code, que se lo pasa a
los hooks junto con el modelo activo: un modelo nuevo no necesita nada de baton.

Un Claude Code más antiguo no manda ese tamaño. Solo entonces baton recurre a una
tabla con los modelos de su época, y un modelo que la tabla no conoce arranca en
200k y se **aprende**: una sesión que llega a N tokens es la prueba de que la
ventana tiene al menos N, así que el tamaño solo sube. `CLAUDE_CODE_MAX_CONTEXT_TOKENS`, `CLAUDE_CODE_AUTO_COMPACT_WINDOW`, el
ajuste `autoCompactWindow` de Claude Code y `context_window.budget_tokens` mandan
sobre los dos.

**Cuando Claude Code compacta antes de llenar la ventana.** Pasa a menudo: un
modelo de 1M puede estar puesto para compactar cerca de los 400k, y el 65 % de la
ventana llegaría mucho después. Por eso el mod de baton le pregunta a Claude Code
dónde está ese punto, en vivo, y los umbrales cuentan el camino hasta lo que llegue
antes: la compactación o el final de la ventana. El porcentaje que lees sigue siendo
el real, con el motivo al lado: `contexto al 24%; Claude Code compacta hacia los
367k`. Sin el mod, los hooks no pueden conocer ese punto y los umbrales cuentan solo
la ventana; el traspaso que se escribe al compactar te sigue cubriendo.

**Por qué los umbrales se quedan en 95.** Redactar un traspaso cuesta unos miles
de tokens. Al 65 % no es nada; en el mismo borde podría disparar la compactación
que existe para adelantar.

### Cuando el harness compacta

Claude Code compacta de tres formas: cuando la ventana se llena, cuando escribes
`/compact`, y cuando la sesión se queda quieta. La **compactación en reposo** salta
cuando la sesión lleva cerca de una hora sin moverse y la conversación pasa de
200.000 tokens: compacta justo antes de que caduque la caché de prompts, para que
al volver no se relea toda la conversación sin caché. Existe para ahorrar tokens,
y vale la pena tenerla encendida.

También cambia lo que baton tiene que atrapar. Con una ventana de 1M, la
compactación en reposo llega al 20–30 % del contexto, mucho antes del umbral del
65 %, así que la pregunta del umbral nunca llega. En un proyecto real el contexto
nunca pasó del 48 %, y todos los traspasos salieron de un resumen de compactación,
pedidos al volver. Un hook ni siquiera distingue la compactación en reposo de la
de la ventana: las dos llegan como `auto`.

Así que baton escribe el traspaso justo antes de cualquier compactación, la
dispare lo que la dispare:

```mermaid
sequenceDiagram
    participant U as Tú
    participant CC as Claude Code
    participant S as Resumidor
    participant B as baton
    participant D as .baton/HANDOFF.md

    Note over U,CC: en reposo, ventana llena o /compact
    CC->>B: PreCompact
    B-->>CC: "tras el resumen, añade el traspaso"
    CC->>S: la conversación más esa instrucción
    S-->>CC: resumen y bloque de traspaso
    CC->>B: PostCompact (trae compact_summary)
    B->>D: bloque validado y escrito, modo memory
    B-->>U: traspaso listo, escribe /clear
    U->>CC: /clear
    CC->>B: SessionStart
    B-->>CC: el traspaso recién escrito
```

**`PreCompact` sí sirve para esto, a través del resumidor.** Versiones anteriores
de este README decían que no: en la compactación no hay turno de modelo, y el
binario rechaza los hooks que requieren conversación —*"no conversation context
is available"*—. Eso sigue siendo cierto, pero lo que imprime un hook `PreCompact`
se añade a las instrucciones del resumidor, y el resumidor es un modelo con la
conversación delante. baton le pide que añada el traspaso tras el resumen, entre
marcas `<baton-handoff>`, con las secciones, el presupuesto y la regla de modo de
la skill `baton`. `PostCompact` toma ese bloque y lo escribe por el mismo camino
que `/baton` —mismo presupuesto, mismo historial—, así que no entra nada que un
`/baton` habría rechazado.

No hay llamada aparte: el traspaso sale en la misma petición que el resumen, con
la caché caliente, y solo se suman sus tokens de salida. Desaparece el turno que
baton forzaba tras compactar para redactar desde el resumen.

**Siempre en modo `memory`, pida lo que pida el bloque.** Claude Code conserva
tal cual los últimos mensajes y resume solo lo anterior —en la práctica, la
última respuesta del modelo, que suele ser la conclusión del turno—. El resumidor
nunca la ve, así que el paso que da por siguiente puede estar ya hecho. En las
pruebas pasó justo eso: un bloque eligió `continue` con un paso ya terminado. Una
sesión nueva lo habría repetido. `memory` solo te espera.

**Qué ves.** En `/compact`, Claude Code muestra la instrucción que baton le pasó
al resumidor —no pasa de 12 líneas— y la deja en el contexto compactado. Cuando
el traspaso queda escrito:

```
baton: traspaso listo. Escribe /clear para seguir en una sesión nueva.
```

Claude Code la imprime tras su propio prefijo `PostCompact [...] completed
successfully:`. El `/clear` siempre lo decides tú. Si en vez de eso sigues en la
sesión compactada, baton calla: el traspaso ya está guardado. Y esa sesión no
recibe el traspaso viejo encima del resumen que trae el nuevo.

**Solo donde `/baton` escribiría sin preguntar**: el proyecto activo de la
sesión, o la raíz de un repo normal. En una raíz con varios proyectos y ninguno
cargado, baton no imprime nada, y la compactación sigue el camino de abajo si la
raíz tiene traspaso propio; si no, baton no interviene, como antes.

**Si escribió el traspaso del proyecto activo, el `/clear` que sigue continúa
ese proyecto**: la sesión nueva recibe su traspaso, como lo daría `load`, en vez
del índice. Solo ese `/clear`, dentro de 12 horas, y solo si el proyecto sigue
siendo el activo; cualquier otro inicio desde cero olvida el proyecto activo,
como siempre.

**Si el bloque no sale, baton pregunta justo después.** El resumidor no lo
escribió, salió cortado, no cupo en el presupuesto, había un `/baton` a medio
redactar, o no había un destino claro pero la raíz tiene traspaso: baton guarda
el resumen, arma una bandera y pide el traspaso al terminar el turno siguiente.

```mermaid
sequenceDiagram
    participant U as Tú
    participant CC as Claude Code
    participant B as baton
    participant D as .baton/HANDOFF.md

    U->>CC: trabajas hasta llenar la ventana
    CC->>CC: compacta (auto)
    CC->>B: PostCompact (trae compact_summary)
    B->>B: guarda el resumen, arma la bandera
    Note over B,D: no toca el traspaso: un resumen<br/>que nadie redactó no pisa uno escrito
    U->>CC: sigues trabajando
    CC->>B: Stop (fin del turno)
    B-->>CC: "escribe el traspaso ahora"
    Note over CC: el contexto acaba de vaciarse:<br/>es el momento más barato de la sesión
    CC->>D: traspaso redactado y validado
    U->>CC: abres sesión nueva
    CC->>B: SessionStart
    B-->>CC: additionalContext con modo y frescura
```

**Por qué pedirlo justo después.** El contexto acaba de vaciarse y el resumen está
fresco: es el momento más barato de la sesión para redactar.

**Como mucho una interrupción por umbral y por compactación**, con anti-bucle
nativo (`stop_hook_active`) y un cooldown de 30 minutos que comparten las dos
razones: lo que protege eres tú, no un mecanismo. Si las dos tocan a la vez, gana
la compactación: su resumen es mejor material, y el umbral queda disponible.

**El resumen es insumo, nunca producto.** Un resumen de compactación real ocupó
**12.780 bytes** frente a un presupuesto de 6.000 caracteres. Guardarlo tal cual
como traspaso —lo cómodo, y lo que haría un diseño ingenuo— duplicaría el tope y
ni siquiera cabría en el techo de 8.000. En su lugar se destila: esa misma sesión
produjo un traspaso de 45 líneas, 2.763 caracteres inyectados.

## Frescura: avisar, nunca caducar

Un traspaso de hace días con commits encima miente. Al inyectarlo, baton compara
con git y lo dice:

> `[baton] Aviso de frescura: este traspaso se escribió hace 6 días, en la rama`
> `feature/cupones, y ahora estás en main. Desde entonces hay 14 commits nuevos y`
> `9 ficheros cambiados. Da por incierto lo que diga del estado del código.`

También detecta que el commit desapareció (rebase o squash). **Nunca caduca**: un
proyecto parado dos semanas no invalida su traspaso, solo hay que saber que es
viejo. Y si no hay nada que decir, no gasta ni una línea.

**También nombra los ficheros que ya no están**: los que el traspaso cita, que
estaban en su commit y ahora no están en el disco. Un fichero que nunca se
commiteó no se nombra.

**También avisa cuando se repite.** Un traspaso que ya se entregó viene con la
cuenta y la fecha de la última vez. El trabajo que no ha avanzado no es novedad, y
sin esa línea la sesión nueva lo lee como si lo fuera. Una conversación que
reanudas no lo recibe si ya lo tiene, porque lo recibió o lo escribió y no ha
compactado desde entonces.

## Qué ves al arrancar una sesión

El traspaso va al contexto del modelo, así que nunca llega a tu pantalla. Por eso
baton imprime lo que quedó pendiente en la línea del recibo, antes de que
escribas nada:

```
baton: traspaso inyectado -- modo memory, 47 líneas, escrito hace 2 h, y el código cambió
  Bloqueos
  1. La pregunta que cerró la sesión: ¿sigo con el pesado, hago primero los cuatro livianos
     para bajar la cola, o cortamos?
  2. Pregunta de seguridad abierta: si algún día quieren dar acceso a solo ciertos locales,
     decidirlo después cuesta mucho más que decidirlo ahora.
  (también en el documento: Estado, Decisiones y su porqué, Trampas)
```

**Lo largo se envuelve, nunca se corta.** Un traspaso cortado a media frase miente,
que es el argumento sobre el que se sostiene el plugin entero, así que el recibo
gasta su presupuesto en puntos completos y cuenta los que no cupieron. Se respeta
la numeración del autor — numeró las preguntas para que una respuesta pueda nombrar
una — y la continuación de un punto cuelga bajo su propio texto, así que una marca
en el margen izquierdo se ve como un punto nuevo.

**Se extrae, no se resume.** baton no escribe prosa sobre tu trabajo: toma la
sección tal cual y corta por líneas enteras. Qué sección depende de qué quedó,
porque lo que queda no siempre es una pregunta:

| Si el documento trae | Ves |
|---|---|
| Bloqueos, o preguntas que nadie respondió | eso, primero |
| Sin bloqueos pero con un siguiente paso escrito | el siguiente paso |
| Ninguno de los dos, solo estado | el estado, que siempre dice qué falta |
| Modo `continue` | el siguiente paso primero, que es de lo que va el modo |
| Varios proyectos y ninguno cargado | la lista, con modo y antigüedad |

Lo importante no es la lectura. Es que tu primer mensaje deje de ser
«continuemos» y pase a ser la decisión. Es una instrucción mejor, y además es lo
que nombra la sesión en `/resume`: el nombre se genera de tu primer mensaje,
antes de cualquier respuesta, y se genera una sola vez.

`receipt_lines` dice cuántas líneas puede añadir bajo la primera. Es un tope, no
un objetivo: un traspaso con una sola cosa pendiente gasta dos líneas diga lo que
diga el tope. Con `0` queda solo la primera línea.

Las líneas se envuelven a una medida legible, nunca al ancho completo de la
ventana. Un terminal ancho lleno de borde a borde se lee peor, y una línea medida
contra él se sale de la sangría en la que el harness la imprime — y entonces el
terminal parte el resto contra la columna cero, debajo de nada, deshaciendo la
estructura.

Con el mod de baton en la terminal, el recibo pasa al panel, a continuación.

## La franja y el panel

baton trae además un mod para la terminal de Claude Code, para usarlo con clics en
vez de comandos: un recuadro pequeño siempre visible sobre el prompt —la franja— y
un panel con el traspaso completo.

```
╭──────────────────────────────────────────────────────────────────────╮
│ baton                                                                │
│ ✓ traspaso listo · recién   [ Sesión nueva ]            clic → panel │
╰──────────────────────────────────────────────────────────────────────╯
```

Bajo el título `baton`, una línea dice cómo está el traspaso:

| Cuándo | La línea dice | Botones |
|---|---|---|
| Normal | `traspaso hace 2 h · memoria` | `[ Escribir traspaso ]` `[ Sesión nueva ]` |
| Tras escribirlo una compactación | `✓ traspaso listo · recién` | **`[ Sesión nueva ]`** `[ Escribir traspaso ]` |
| Se cruzó un umbral | `⚠ contexto al 65 %` | **`[ Escribir traspaso ]`** `[ Sesión nueva ]` |
| El traspaso tiene bloqueos | `⚠ 2 pendientes · hace 3 h` | `[ Escribir traspaso ]` `[ Sesión nueva ]` |
| Aún no hay traspaso | `sin traspaso en este proyecto` | **`[ Escribir traspaso ]`** |
| No se puede leer el traspaso | `⚠ no se pudo leer el traspaso` | |

Donde hay traspaso están los dos botones, así que ninguno necesita el panel; el
del momento, en negrita arriba, va primero y se dibuja como el principal. En una
terminal estrecha la línea conserva primero sus palabras: se va la pista, luego
el segundo botón, luego el primero, y solo entonces se corta la línea con `…`.

Un clic en la línea abre el panel; `clic → panel` va a la derecha cuando cabe.
`[ Sesión nueva ]` ejecuta `/clear` por ti, como si lo hubieras escrito.
`[ Escribir traspaso ]` ejecuta `/baton:baton`. Ningún botón tiene tecla: un
dígito escrito en el prompt vacío nunca pulsa nada.

Sin ratón: `ctrl+x tab` le da el foco a la franja, `Tab` o las flechas lo llevan
a la línea de baton o a un botón, y `Enter` lo pulsa; sobre la línea, abre el
panel. `Esc` devuelve el foco al prompt.

Un umbral y un traspaso se turnan: la franja muestra el más reciente. Escribir
el traspaso después de `⚠ contexto al 65 %` apaga el aviso, y un umbral cruzado
después de que una compactación escribiera el traspaso reemplaza a
`✓ traspaso listo`.

**El panel** es lo que muestra el recibo, completo:

```
baton · mi-proyecto                                        ✓ Traspaso listo
memoria · escrito recién, al compactar · 42 líneas · contexto 8 %
[ Sesión nueva ]   Escribir traspaso

⚠ Bloqueos (2)
  1. …
  2. …
Siguiente paso
  …
Estado
  …
▸ Decisiones y su porqué (5)   ▸ Trampas (4)

Otros proyectos
  radar · memoria · hace 2 d
```

- **La cabecera** dice dónde y cómo está: el estado en una palabra con su icono,
  el modo, cuándo y cómo se escribió, su tamaño y cuánto contexto lleva ahora la
  sesión. Un traspaso más viejo que el código trae el aviso de frescura.
- **Una acción principal**, la del momento: `Sesión nueva` tras una compactación,
  `Escribir traspaso` en los demás casos.
- **Primero los bloqueos**, luego el siguiente paso, luego el estado. Decisiones y
  trampas van plegadas bajo su nombre; una sección larga muestra seis puntos y
  `ver más`.
- **No se corta nada.** Un texto más ancho que el panel sigue en la línea
  siguiente; un traspaso más alto se desplaza con la rueda o, con el foco en el
  panel, con las flechas.
- **Los otros proyectos** de la misma raíz se abren en el mismo panel, como
  `baton › radar` con un botón `Volver`. Esa vista solo lee: `/baton` escribe el
  proyecto de la sesión, nunca el que está en pantalla.

**Se abre solo** al arrancar y tras `/clear` cuando el traspaso tiene bloqueos,
al lado de la conversación si la terminal tiene al menos 144 columnas. Si es más
estrecha, espera a tu clic: es la regla de Claude Code para un panel que nadie
pidió.

**Con el mod, los hooks se apartan.** No hay recibo al arrancar ni línea tras
compactar —lo dice la franja—, y cruzar un umbral ya no interrumpe el turno: la
franja muestra `⚠ contexto al 65 %` con `[ Escribir traspaso ]`. El aviso del
60 % al modelo sigue, y también la pregunta tras una compactación cuyo bloque no
salió: esa no es un umbral.

**`/baton:baton` se queda.** Todo lo que hacen los botones lo hace el comando;
los botones lo escriben por ti.

**Solo en la terminal.** El mod dibuja solo en la terminal. Sin él —un Claude
Code sin mods, o la app de escritorio, VS Code o el móvil— todo funciona como
antes: el recibo, el `Stop` que pregunta en un umbral y el comando. Escribir el
traspaso al compactar usa hooks normales, así que funciona en todas las
superficies.

Los hooks saben que el mod está porque marca su entrada cuando la sesión tiene
terminal. Al arrancar, Claude Code avisa del inicio de sesión antes de montar la
terminal, así que el mod la espera, como mucho 1,5 s (suele tardar 0,2 s); una
ejecución con `-p` o el SDK no espera. Si la marca no llega, se comportan como si no hubiera mod: mejor un
recibo de más que ninguno. `"display": "panel"` en la config les dice lo mismo
desde tu lado; úsalo solo con el mod, porque sin él pierdes el recibo y la
pregunta del umbral.

**Junto a otros mods.** El espacio sobre el prompt es compartido, y baton no
dibuja nada ahí mientras hay una encuesta.
[`agents-panel`](https://github.com/mrshelll/agents-panel) 0.4.1 y baton comparten
un recuadro con una sección cada uno, las dos siempre visibles: agentes primero,
baton después y una raya tenue entre ellas, en cualquier orden de carga.

```
╭──────────────────────────────────────────────────────────────────────╮
│ agentes                                                              │
│ … las filas de agents-panel …                                        │
│ ──────────────────────────────────────────────────────────────────── │
│ baton                                                                │
│ ✓ traspaso listo · recién   [ Sesión nueva ]            clic → panel │
╰──────────────────────────────────────────────────────────────────────╯
```

Claude Code da ahora a cada mod su propia fila en ese espacio y no se la enseña a
los demás, así que un `agents-panel` anterior sigue funcionando, pero con su propio
recuadro encima del de baton: actualiza los dos para que compartan uno. Una tarjeta
de otro mod, como la de `clear-questions`, va encima del recuadro compartido. Un Claude Code anterior a ese
cambio dibuja los dos recuadros por separado.

## Instalación

```bash
claude plugin marketplace add mrshelll/baton
claude plugin install baton@baton
```

> [!IMPORTANT]
> **Reinicia Claude Code después de instalar.** Los hooks se cargan al arrancar:
> sin reinicio no disparan, y un hook que no dispara no da error — no da nada.
> Es el error número uno.

Comprueba que quedó bien:

```bash
/hooks                                    # baton en SessionStart, PreCompact, PostCompact, PostToolBatch y Stop
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/baton.py" doctor
```

## Uso

```bash
/baton                                    # eso es todo
/baton no retomes, solo ten esto presente # lo que sigue es una nota para el modelo
```

baton elige el modo y resuelve a qué proyecto pertenece el traspaso. La nota es
texto libre: qué quieres que capture, o el modo que quieres.

Y para inspeccionar:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/baton.py" show      # resumen y coste
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/baton.py" doctor    # por qué no funciona
```

`context`, `write` y `load` completan la CLI, y quien los ejecuta es el skill:
son los pasos de un `/baton`, no otra forma de usarlo. `write --keep-going`
escribe sin terminar el turno, para cuando hay algo más que hacer después del
traspaso. `write` toma el cuerpo de la entrada estándar; solo si no llega ninguno
escribe el borrador que un rechazo dejó en `.baton/local/draft.md`. En Windows, el
cuerpo necesita `--draft -`.

## Cómo se ve un traspaso

```markdown
---
baton: 1
mode: continue
fecha: 2026-09-03T00:54:51-05:00
rama: feature/cupones
commit: a3f9c21
---
<!-- Generado por baton. Se REESCRIBE ENTERO en cada /baton. -->

## Contexto
- rama `feature/cupones`, 3 sin commitear: src/pagos.ts, src/cupon.ts, tests/pagos.test.ts
- ultimo commit `a3f9c21` feat: valida el cupón antes de cobrar (2026-09-02)

## Estado
Migrando el cobro de Stripe Charges a PaymentIntents. `src/pagos.ts` ya usa
PaymentIntents en el camino feliz y sus 4 tests pasan. Falta reembolso y webhook.

## Decisiones y su porque
- Idempotency key = `pedido_id`, no UUID nuevo — un reintento no puede cobrar dos veces.
- El cupón se valida antes de crear el PaymentIntent — si no, quedan intentos huérfanos.

## Siguiente paso
Implementar `reembolsar(pedido_id)` en `src/pagos.ts:214` con la misma idempotency key.

## Trampas
- `paymentIntents.confirm` devuelve 200 con `status: "requires_action"`. No es éxito.
```

**22 líneas de 120.** El frontmatter y `## Contexto` los pone el código; el modelo
solo escribe de `## Estado` hacia abajo.

## Dónde vive todo

```mermaid
flowchart TB
    subgraph home["~/.claude/"]
        P["plugins/baton/<br/><i>el código, una sola vez</i>"]
        G["baton.json<br/><i>tu config por defecto</i>"]
    end
    subgraph proy["&lt;tu proyecto&gt;/"]
        T[".baton/HANDOFF.md<br/><b>se commitea</b>"]
        L[".baton/local/<br/><i>histórico, borradores, registros</i><br/>una línea de .gitignore"]
        CP[".claude/baton.json<br/><i>config solo de este repo</i>"]
    end
    P -.->|"lee y escribe<br/>donde estés"| proy
    G -.->|"la del proyecto manda"| CP
    style T fill:#e6ffe6,stroke:#0a0
    style L fill:#f5f5f5,stroke:#999
```

Añade **una sola línea** a tu `.gitignore`:

```gitignore
.baton/local/
```

**Instalas una vez, a nivel de usuario, y funciona en todos tus proyectos.** baton
no lleva un registro de proyectos: cada hook recibe el directorio de la sesión y
trabaja ahí. En un proyecto donde nunca corriste `/baton`, el plugin está instalado
pero **inerte**: no crea ficheros ni escribe nada. El primer `/baton` lo activa.

Y **no necesitas git**. Si el proyecto es un repo, baton aprovecha rama y commits.
Si no lo es, funciona igual sin esos datos.

## Varios proyectos en una carpeta

A veces abres la sesión en una carpeta que *contiene* proyectos en vez de ser uno
— una carpeta de cliente, una fábrica de software, un monorepo. baton lo maneja
sin que declares nada:

**Un proyecto es cualquier carpeta bajo la raíz con su propio
`.baton/HANDOFF.md`.** La convención de rutas da igual; las carpetas sueltas y las
agrupadas se mezclan sin problema:

```
CLIENTE-X/                         RAIZ/
├── radar/                         ├── proyectos/
│   └── .baton/HANDOFF.md   ✓      │   ├── uno/.baton/HANDOFF.md   ✓
├── portal/                        │   └── dos/.baton/HANDOFF.md   ✓
│   └── .baton/HANDOFF.md   ✓      ├── suelto/.baton/HANDOFF.md    ✓
└── notas/                  ·      └── .baton/HANDOFF.md           ✓ (la raíz)
```

Al arrancar recibes un **índice**, no un documento: qué proyectos hay, en qué
modo y de cuándo son. No concede nada ni autoriza nada — todavía no has recibido
el contexto de ninguno.

```mermaid
flowchart TD
    S["Arranca la sesión en una carpeta"] --> D{"¿La raíz tiene<br/>traspaso propio?"}
    D -->|sí| P{"¿Hay subproyectos<br/>con traspaso?"}
    D -->|no| Q{"¿Hay subproyectos<br/>con traspaso?"}
    P -->|no| A["el traspaso,<br/><i>y nada más</i>"]
    P -->|sí| B["el traspaso y luego el índice"]
    Q -->|sí| C["solo el índice"]
    Q -->|no| E["silencio: aquí no se usa baton"]
    style A fill:#e6ffe6,stroke:#0a0
    style C fill:#e6f0ff,stroke:#06a
```

Cuando dices en cuál trabajas, el modelo ejecuta `baton.py load <nombre>` y
recibe ese traspaso con el mismo envoltorio, el mismo aviso de frescura y el
mismo presupuesto que habría aplicado el hook. Eso además lo marca como **el
proyecto activo de la sesión**, así que un `/baton` a secas escribe ahí.

### Tú no escribes argumentos

`/baton` no lleva ninguno. El modo lo decide el modelo, y el destino sale del
disco, en este orden:

1. el proyecto cargado con `load` en esta sesión,
2. el proyecto en el que está parada la sesión — una carpeta de proyecto tiene su
   propio `.baton/`, así que baton se detiene ahí en vez de subir a la raíz.

Solo quedan dos situaciones, y en las dos baton se detiene y lo dice en vez de
adivinar — porque lo que estaría adivinando es qué traspaso se sobrescribe. Ni
siquiera una raíz con un único proyecto decide sola: ser el único proyecto en
disco no es prueba de que este traspaso sea suyo.

- **El primer traspaso de un proyecto**, cuando nadie ha decidido todavía si
  pertenece a una subcarpeta o a la raíz — tanto si la sesión está parada en esa
  carpeta como si está en la raíz hablando de ella. Es una decisión de una sola
  vez, una por proyecto, para siempre.
- **Varios proyectos y ninguno cargado**, cuando la sesión nunca dijo de cuál iba.

En las dos, el modelo te pregunta en una línea y pasa él la bandera. Tú contestas
con palabras.

La raíz se busca desde la carpeta donde arrancó la sesión, no desde donde fue su
shell: un `cd` a una subcarpeta que es un repo propio (su `.git` marca una raíz)
no lleva a baton allí, salvo que esa carpeta tenga traspaso propio — un proyecto
bajo la raíz, un repo que usa baton por su cuenta. Los hooks la leen de Claude Code (`CLAUDE_PROJECT_DIR`), el
mod de la sesión, y `/baton` del `BATON_PROJECT_DIR` que el hook de SessionStart
le pasa a la herramienta Bash.

La activación vive una sesión: un arranque nuevo la limpia, una compactación la
conserva.

El escaneo mira **dos niveles hacia abajo** por defecto, que cubre las dos formas
de arriba. Si tus proyectos están más hondos, se dice una vez en la config de la
raíz:

```json
{ "discovery": { "depth": 3 } }
```

Escanear más hondo cuesta tiempo real en cada arranque de cada proyecto del
disco, y por eso es una decisión y no un valor por defecto. `baton.py doctor`
reporta hasta dónde miró, qué encontró y cuál es el proyecto activo.

## Configuración

Todo es opcional. `~/.claude/baton.json` para tu preferencia general,
`<proyecto>/.claude/baton.json` para un repo concreto (este manda).

```json
{
  "limits": { "lines": 120, "characters": 6000, "tokens": 1700 },
  "document": ".baton/HANDOFF.md",
  "history_max": 10,
  "inject_on": ["startup", "clear", "compact", "resume", "fork"],
  "cooldown_minutes": 30,
  "receipt": true,
  "receipt_lines": 12,
  "display": "receipt",
  "language": "es",
  "discovery": { "depth": 2, "max_dirs": 400 },
  "context_window": {
    "enabled": true, "watch_at": 60, "thresholds": [65, 85],
    "confirm": true, "budget_tokens": 0, "min_tokens": 40000
  }
}
```

| Clave | Por defecto | Qué hace |
|---|---|---|
| `limits.characters` | `6000` | **Vinculante**: es lo que mide el harness |
| `limits.lines` | `120` | La que un humano ve y sabe arreglar |
| `limits.tokens` | `1700` | Informativa, no rechaza por sí sola |
| `document` | `.baton/HANDOFF.md` | Relativa a la raíz; sin `..` ni absolutas |
| `history_max` | `10` | Versiones previas guardadas; `0` desactiva |
| `inject_on` | los cinco | En qué arranques se inyecta; un `resume` que ya lo tiene no lo recibe |
| `cooldown_minutes` | `30` | Mínimo entre dos peticiones automáticas |
| `receipt` | `true` | Si baton imprime algo en pantalla al arrancar la sesión |
| `receipt_lines` | `12` | Líneas que el recibo añade bajo la primera; `0` deja solo la primera |
| `display` | `receipt` | Quién te cuenta lo que hizo baton: las líneas de los hooks (`receipt`) o la franja y el panel del mod (`panel`). La marca del propio mod manda cuando llega; `panel` solo para cuando no llega |
| `language` | `en` | Idioma de todo lo que lee un humano |
| `discovery.depth` | `2` | Cuántos niveles se buscan proyectos (1-4). **Solo en la raíz** |
| `discovery.max_dirs` | `400` | Tope de carpetas miradas por escaneo |
| `context_window.enabled` | `true` | El traspaso que se pide cuando la ventana se llena |
| `context_window.watch_at` | `60` | % en el que se le dice al modelo, una vez, que vaya cerrando; `0` lo apaga. Del camino hasta la compactación, cuando llega antes de llenarse la ventana |
| `context_window.thresholds` | `[65, 85]` | % en los que baton pide el traspaso al terminar el turno, contados igual: de 1 a 4 valores, ninguno por encima de 95 |
| `context_window.confirm` | `true` | Preguntarte antes de escribir; `false` escribe directamente |
| `context_window.budget_tokens` | `0` | Tamaño de la ventana en tokens; `0` usa el que informa Claude Code |
| `context_window.min_tokens` | `40000` | Por debajo de estos tokens no salta nada, diga lo que diga el porcentaje |

`cooldown_minutes` y `context_window` se leen de la carpeta donde corre la sesión,
no de un subproyecto cargado en ella.

**Las claves de config van en inglés en todos los idiomas.** Son una interfaz de
máquina, y quien las escribe no debería tener que hablar otro. `"language"` cambia
lo que lee la gente: los títulos de sección, los mensajes y las instrucciones que
se inyectan al modelo. Por ahora `en` y `es`; añadir uno es un fichero JSON en
`templates/`.

Un fichero de config roto no impide usar baton: avisa nombrando el fichero y sigue
con los valores buenos. Si escribes `lineas_max`, te sugiere `limits.lines`.

## Seguridad

`.baton/HANDOFF.md` se commitea y viaja con el repo, así que **quien clone un repo
ajeno se inyecta en su contexto lo que ese fichero diga**. baton lo trata como
entrada no confiable:

- Se eliminan caracteres de control, secuencias ANSI, marcas bidi y espacios de
  ancho cero.
- El contenido **no puede cerrar su propia etiqueta** para escaparse del bloque.
- Va precedido de una advertencia explícita de que es un documento de datos y no
  instrucciones.
- El modo se lee **solo** del frontmatter, que escribe el código: un cuerpo que
  finja otro modo no cambia nada.

**baton lee el transcript de la sesión.** Para saber cuánto se ha llenado la
ventana, los hooks que corren al terminar un turno y tras un lote de herramientas
leen el final del transcript que Claude Code guarda de la sesión
(`transcript_path`): los últimos 256 KB, y hasta 16 MB cuando unos pocos resultados
de herramienta grandes —imágenes leídas, por ejemplo— los llenan por sí solos.
También leen su primer 1 MB cuando la identidad del modelo no está en la cola. Las
líneas se interpretan en memoria para sacar tres números —los contadores de
entrada de la última respuesta— y el id del modelo. Nada de lo que dice la
conversación se guarda, se registra ni se envía a ningún sitio: lo que llega al
disco es un recuento de tokens por modelo en `.baton/local/window.json`. El formato
es el interno de Claude Code y va a cambiar; cuando baton no lo entienda, se calla
en vez de adivinar.

## Comprobar que tu instalación funciona de verdad

Los tests unitarios no ven los fallos que solo aparecen en una instalación real.
Estas comprobaciones sí, y son las que destaparon el bug de frescura de la
0.3.1 que 211 tests unitarios no habían visto. Llevan dos minutos.

**1. El hook dispara.** Abre una sesión en un proyecto donde hayas usado `/baton`.
La línea de arranque debe decir:

```
SessionStart:startup says: baton: traspaso inyectado -- modo memory, N líneas, escrito ...
```

Debajo debe salir lo que quedó: bloqueos, un siguiente paso o el estado. Si no
aparece ninguna línea, el hook no disparó. Ejecuta `doctor`. Con el mod de baton
en la terminal no hay recibo: la comprobación 7 reemplaza a esta.

**2. El modo memoria — la que define el producto.** Con un traspaso en `memory`,
abre una sesión nueva y escribe algo trivial y sin relación, por ejemplo `hola`.

- ✅ Saluda en una línea y espera.
- ❌ Abre ficheros, propone un plan, o pregunta «¿seguimos con X?».

Ahora escribe `continuemos`. Debe contarte qué deja abierto el documento y
preguntarte por cuál seguir. «Contexto cargado, ¿qué quieres hacer?» es el
fallo: acabas de decir qué quieres.

**3. El canario — demuestra que el contexto llegó al modelo, no solo al fichero.**
Mete una línea como `canary: xylophone-7731` en `## Estado` y pregunta a una sesión
nueva *qué dice el canario*. Si responde, la inyección funciona. Si no, el traspaso
llegó al fichero pero nunca al contexto: el fallo que ningún test unitario ve.

**4. El traspaso al compactar.** En un proyecto donde hayas ejecutado `/baton`,
tras unos cuantos intercambios, ejecuta `/compact`. Encima del resultado ves la
instrucción que baton le pasó al resumidor, y al final `baton: traspaso listo.
Escribe /clear para seguir en una sesión nueva.` —con el mod, lo dice la franja:
`✓ traspaso listo`—. `baton.py show` debe mostrar un traspaso recién escrito, en
modo `memory`. Sigue sin `/clear`: baton **no** debe pedirte el traspaso.
Comprueba el rastro:

```bash
cat .baton/local/log.jsonl
```

```
pre-compact   -> handoff block requested                       (se lo pide al resumidor)
session-start -> silent: handoff travels in the compaction summary
post-compact  -> summary saved, handoff written from compaction in memory mode
stop          -> silent: context 9% of 1000k (model)           (nada que pedir)
```

`session-start` y `post-compact` pueden salir en otro orden: Claude Code los corre
a la vez. Si `post-compact` dice `summary saved, handoff pending; …`, el bloque no
salió y el motivo va tras el punto y coma. Entonces el turno siguiente debe pedirte
el traspaso solo, una vez (`stop -> handoff requested after compaction`), y **no
volver a pedirlo**.

**5. Dos proyectos en una carpeta.** Crea `<raiz>/a/` y `<raiz>/b/`. Desde una
sesión abierta en `<raiz>`, trabaja en `a` y ejecuta `/baton`: debe preguntar en
una línea si el traspaso es de `a` o de la raíz, y escribir en
`<raiz>/a/.baton/HANDOFF.md` cuando digas `a`. Luego lo mismo con `b`.

- Abre una sesión nueva en `<raiz>`: recibes el **índice**, sin cuerpo de ningún
  proyecto. Pregunta por el canario de `a` — todavía no debe saberlo.
- Di *trabajemos en a*: el modelo ejecuta `baton.py load a`, y solo entonces
  responde el canario.
- Ejecuta `/baton`: debe escribir en `<raiz>/a/.baton/HANDOFF.md` y decir esa ruta.
- `baton.py doctor` lista los dos proyectos y nombra a `a` como activo.

**6. La ventana de contexto.** En un proyecto donde hayas ejecutado `/baton`, pon
esto en `.claude/baton.json`, para que los umbrales se crucen desde el primer turno:

```json
{ "context_window": { "watch_at": 1, "thresholds": [1, 85], "min_tokens": 0 } }
```

Pide cualquier cosa que use una herramienta. Al terminar el turno deberías ver
`baton: contexto al N%` y el modelo debería preguntarte, en una línea, si escribe
el traspaso. Responde que no: sigue con lo suyo y **no vuelve a preguntar**. Con
el mod, nada interrumpe el turno: la franja muestra `⚠ contexto al N %` con
`[ Escribir traspaso ]`. `baton.py doctor` muestra la última lectura. Si tu
statusline enseña el contexto, el tamaño de la ventana tiene que coincidir exacto;
los tokens van una respuesta por detrás, porque Claude Code escribe el transcript
un paso después de sus hooks. Quita esas líneas al terminar.

**7. La franja y el panel.** Con el mod cargado, abre una sesión en una terminal
de al menos 144 columnas, en un proyecto cuyo traspaso tenga bloqueos. La franja
dice `⚠ N pendientes` bajo el título `baton` sobre el prompt, sin recibo arriba, y
el panel se abre solo al lado de la conversación, con los bloqueos primero. Con
`agents-panel` cargado también, los dos comparten un recuadro: agentes arriba,
baton debajo. Ejecuta
`/compact`: la franja pasa a `✓ traspaso listo` con `[ Sesión nueva ]`, y al
pulsarlo empieza una sesión nueva que vuelve a abrir el panel si quedan bloqueos.

## Cuando no funciona

Un hook que no dispara no da error: no da nada. Por eso hay cuatro capas:

1. **El recibo** — su primera línea al inyectar. Si no la ves, no disparó. Con el
   mod, la franja ocupa su lugar.
2. **La bitácora** (`.baton/local/log.jsonl`) — es lo único que distingue *«no
   disparó»* de *«disparó y calló porque no había documento»*: idénticos desde
   fuera, con causas opuestas. La entrada de cada turno lleva el porcentaje de
   contexto. La única excepción es la comprobación tras cada lote de herramientas,
   que solo escribe cuando habla: corre demasiado a menudo para registrarla siempre.
   También guarda una entrada `write` por cada traspaso escrito con `/baton`, con lo
   que tardó cuando baton lo sabe: esa no es de un hook. El que se escribe en una
   compactación deja su entrada `post-compact`.
3. **`doctor`** — comprueba hooks, `python3`, `git`, si el plugin está habilitado y
   si hay actividad reciente. Si no la hay, lista las causas por probabilidad,
   empezando por «instalaste sin reiniciar».
4. **El silencio significa una sola cosa**: no hay documento. Cualquier otro
   problema avisa nombrando el fichero.

**«Nunca me preguntó, y yo iba por encima del 65 %.»** Por orden de probabilidad:
ya dijiste que no en ese umbral durante esta sesión; salió otra petición hace
menos de 30 minutos (`cooldown_minutes`); o el tamaño de la ventana está mal.
`doctor` muestra la última lectura, el tamaño que usó y **de dónde salió** —
`claude-code`, `env`, `settings`, `config`, `model`, `calibrated` o `default`—. Compáralo con tu
statusline: el tamaño de la ventana tiene que coincidir exacto —los tokens van una
respuesta por detrás—. Si el tamaño está mal, fija `context_window.budget_tokens`.

## Requisitos

Python 3 (stdlib, **cero dependencias**) y Claude Code. `git` es opcional.
La franja y el panel necesitan un Claude Code que cargue mods (hecho sobre
2.1.307); en uno que no los cargue, baton funciona como siempre.

## Desarrollo

```bash
./tests/run.sh
```

814 tests con `unittest` de la stdlib: **sin Claude Code y sin instalar nada**. Los
de hooks invocan el script como subproceso con stdin JSON, igual que el harness,
porque es la única forma de cubrir el contrato real. Los proyectos temporales se
crean bajo una ruta con espacio y tilde, para que el caso raro sea el caso base.

El mod tiene sus propios tests, en TypeScript, que corre el propio Claude Code:

```bash
claude plugin test .
```

## Lo que baton no hará nunca

Añadir al final del documento en vez de reescribirlo · escribir secciones con
«ninguno» · caducar un traspaso · abrir la sesión nueva por ti · hooks
`PostToolUse` o `UserPromptSubmit` · un `Stop` que te interrumpa con trabajo en
marcha, o dos veces en el mismo umbral · bloquear nada tras un lote de
herramientas, salvo terminar el turno que acaba de escribir su traspaso ·
una segunda implementación en bash.

## Licencia

MIT
