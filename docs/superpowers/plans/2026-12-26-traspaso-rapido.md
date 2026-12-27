# Traspaso más rápido: plan de implementación

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Escribir el traspaso en una sola llamada al modelo y pasar a código las reglas que hoy son prosa.

**Architecture:** La skill llega con `context` ya ejecutado; el modelo manda el cuerpo por stdin a `write`; `write` deja una marca que el hook `PostToolBatch` convierte en recibo y fin de turno. Las reglas viven en `lib/document.py` y `lib/handoff.py`, y la comprobación de rutas en `lib/gitinfo.py`.

**Tech Stack:** Python 3 de biblioteca estándar, `unittest`, hooks y skills de Claude Code 2.1.358.

**Spec:** `docs/superpowers/specs/2026-12-26-traspaso-rapido-design.md`

## Global Constraints

- Solo biblioteca estándar de Python. Ningún hook lanza una excepción ni sale con código distinto de 0.
- Código, comentarios y `SKILL.md` en inglés. Los textos para personas, en `templates/en.json` y `templates/es.json`, siempre los dos. Commits en español, Conventional Commits.
- Códigos de salida del CLI: 0 escrito, 1 no cabe, 2 inválido, 3 entorno.
- `context` no crea `.baton/` en un proyecto sin traspaso: es un marcador de raíz.
- `tests/test_readme.py` exige el número real de pruebas en los dos README: actualizarlo en el commit de cada tarea que añada pruebas.
- Suite completa: `./tests/run.sh` (unos 39 s). Prueba suelta: `python3 -m unittest tests.test_cli -v`.

## Review Focus

1. Cuerpo con comillas invertidas, `$VAR` y acentos por stdin: llega intacto (tarea 2).
2. Marca de cierre de otra sesión o de hace más de un minuto: no corta el turno (tarea 4).
3. `/baton` en una raíz con varios proyectos y ninguno activo: la skill carga y muestra la pregunta, no aborta (tarea 7).
4. `/clear`, `origin/main` o `src/*.ts` entre comillas invertidas: no se señalan como rutas que faltan (tarea 5).
5. «Siguiente paso» que cita `v0.6.4` pero ningún fichero: no cuenta como fichero (tarea 3).

---

### Task 1: Prueba en vivo de lo que depende de Claude Code

**Files:**
- Modify: `docs/superpowers/specs/2026-12-26-traspaso-rapido-design.md` (sección nueva «Resultados de la prueba»)
- Desechable: copia del plugin en el scratchpad, en una ruta sin espacios, cargada con `--plugin-dir`

- [x] **Step 1: Preparar la copia.** Skill sin `commands/baton.md`, con un bloque `` !`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/baton.py" context` `` seguido de `` !`echo "sid=$BATON_SESSION_ID"` ``, y un `PostToolBatch` que devuelva `{"continue": false, "stopReason": "SPIKE"}` tras un `write` correcto.
- [x] **Step 2: Responder, con la salida delante:**
  1. ¿`/baton:baton` ejecuta la skill sin el comando, escrito a mano y desde el botón del mod?
  2. ¿Se sustituye `${CLAUDE_PLUGIN_ROOT}` y llega `BATON_SESSION_ID` a la orden inyectada?
  3. ¿Se inyecta en modo normal y en modo automático, sin pedir permiso?
  4. ¿`continue: false` evita la última llamada al modelo? ¿Cómo se ve `stopReason`? ¿Corre `Stop` después?
- [x] **Step 3: Anotar los resultados en el spec.** Si falla 2 o 3, la skill pide ejecutar `context` a mano (tarea 7). Si falla 4, se omite la tarea 4 y la skill pide informar en una línea. Si falla 1, parar y consultar a Miguel.
- [x] **Step 4: Commit** `docs: diseño, plan y prueba en vivo del traspaso rápido`

### Task 2: `write --draft -`

**Files:**
- Modify: `scripts/baton.py` (`cmd_write`, ayuda de `--draft`, línea `draft:` de `cmd_context`)
- Test: `tests/test_cli.py`; ampliar `cli()` en `tests/helpers.py` con `stdin: str | None = None` si no lo admite

**Interfaces:**
- Produces: `write --mode M --draft -` lee el cuerpo de stdin en UTF-8. Con salida 1 o 2 guarda el cuerpo en `paths.draft`; un cuerpo vacío no se guarda y sale con 2.

- [ ] **Step 1: Pruebas que fallan**

```python
def test_the_body_comes_through_stdin_untouched(self):
    body = "## State\nañadí `a.py:1` y $HOME sigue literal\n"
    p = self.cli("write", "--mode", "memory", "--draft", "-", stdin=body)
    self.assertEqual(p.returncode, OK, p.stderr)
    self.assertIn("añadí `a.py:1` y $HOME sigue literal", self.handoff())

def test_a_rejected_stdin_body_is_kept_as_the_draft(self):
    body = "## Traps\nwatch out for X\n"
    p = self.cli("write", "--mode", "memory", "--draft", "-", stdin=body)
    self.assertEqual(p.returncode, INVALID)
    draft = self.project / ".baton" / "local" / "draft.md"
    self.assertEqual(draft.read_text(encoding="utf-8"), body)
    self.assertIn(str(draft), p.stderr)

def test_an_empty_stdin_is_a_structure_error(self):
    p = self.cli("write", "--mode", "memory", "--draft", "-", stdin="")
    self.assertEqual(p.returncode, INVALID)
    self.assertFalse((self.project / ".baton").exists())
```

- [ ] **Step 2: Ejecutarlas y verlas fallar.** `python3 -m unittest tests.test_cli -v`
- [ ] **Step 3: Implementar.** La línea de `context` pasa a `draft: saved to {paths.draft} only if it is rejected`. Mensaje nuevo `cli.draft_kept` con `{path}`, en las dos plantillas.
- [ ] **Step 4: Verlas pasar y commit** `feat: write recibe el cuerpo por la entrada estándar`

### Task 3: Reglas que arreglan en vez de rechazar

**Files:**
- Modify: `lib/document.py`, `lib/handoff.py`, `scripts/baton.py`, `templates/en.json`, `templates/es.json`
- Test: `tests/test_document.py`, `tests/test_handoff.py`, `tests/test_cli.py`

**Interfaces:**
- Produces: `document.names_a_file(text: str) -> bool`; `Built.mode: str`, el modo con el que se compuso el documento.
- `cmd_write` usa `built.mode` en el escape mínimo, en `note_author` y en el recibo.

- [ ] **Step 1: Pruebas que fallan**

```python
def test_names_a_file(self):
    for text in ("do Y in a.py:1", "edit `src/pay.ts`", "fix Makefile:12"):
        self.assertTrue(document.names_a_file(text), text)
    for text in ("publish v0.6.4", "ask Miguel", "", "run it 1.5 times"):
        self.assertFalse(document.names_a_file(text), text)

def test_an_optional_filler_section_is_dropped(self):
    parsed = document.validate_draft("## State\nx\n## Blockers\nnone\n", "memory", EN)
    self.assertTrue(parsed.valid, parsed.errors)
    self.assertNotIn("Blockers", parsed.body)

def test_a_filler_state_is_still_rejected(self):
    self.assertFalse(document.validate_draft("## State\nnone\n", "memory", EN).valid)

# test_cli.py
def test_continue_without_a_file_is_written_as_memory(self):
    for tail in ("", "## Next step\nask Miguel\n"):
        self.draft("## State\nx\n" + tail)
        p = self.cli("write", "--mode", "continue")
        self.assertEqual(p.returncode, OK, p.stderr)
        self.assertIn("mode: memory", self.handoff())
        self.assertIn("memory", p.stdout)
```

- [ ] **Step 2: Verlas fallar.**
- [ ] **Step 3: Implementar.** Cuenta como fichero: un nombre con extensión que empieza por letra, o un nombre seguido de `:número`. La bajada de modo ocurre en `handoff.build`. Texto nuevo `cli.downgraded`, en es: `  modo continue → memory: «{label}» no cita ningún fichero`. Se retira `errors.continue_needs_next` y se cambian las pruebas que exigían esos dos rechazos.
- [ ] **Step 4: Suite completa y commit** `feat: baton arregla lo que antes rechazaba`

### Task 4: El código cierra el turno

**Files:**
- Modify: `lib/storage.py`, `scripts/baton.py`, `hooks/baton_hook.py` (`_tool_batch`)
- Test: `tests/test_storage.py`, `tests/test_auto_cycle.py`

**Interfaces:**
- Produces: `Paths.close_turn` (`.baton/local/close-turn.json`); `storage.mark_close(paths, session_id: str, text: str) -> None`; `storage.take_close(paths, session_id: str) -> str`, que devuelve el texto y borra la marca si es de esa sesión y tiene menos de 60 s, y `""` en otro caso.
- Produces: `write --keep-going`, que no deja marca.
- La marca va en `storage.Paths(ctx.root)`, la raíz de la sesión, aunque el traspaso sea de un subproyecto.

- [ ] **Step 1: Pruebas que fallan**, con el hook y el CLI reales:
  - `test_a_written_handoff_ends_the_turn`: `write` con `BATON_SESSION_ID=s1`; `tool-batch` de `s1` devuelve `continue` igual a `False`, y `stopReason` contiene la ruta y `/clear`. Un segundo `tool-batch` devuelve `{}`.
  - `test_another_session_is_not_cut`: `tool-batch` de `s2` no trae `continue`, y el siguiente de `s1` sí.
  - `test_keep_going_does_not_end_the_turn`, `test_without_a_session_id_nothing_is_marked` y `test_a_rejected_draft_does_not_end_the_turn`: sin `continue`.
  - `test_a_stale_mark_is_ignored`: marca de hace 61 s, `take_close` devuelve `""`.
  - `test_it_ends_the_turn_with_the_window_trigger_off`: `context_window.enabled: false` y aun así cierra.
  - `test_a_sub_project_handoff_ends_the_turn`: `write --project sub` y cierre desde la raíz.
- [ ] **Step 2: Verlas fallar.**
- [ ] **Step 3: Implementar.** `_tool_batch` consulta la marca después del filtro de `agent_id` y antes del filtro de `context_window`. `stopReason` une las líneas del recibo y `auto_handoff.ready`.
- [ ] **Step 4: Suite completa y commit** `feat: escribir el traspaso termina el turno`

### Task 5: Señalar las rutas que ya no existen

**Files:**
- Modify: `lib/document.py`, `lib/gitinfo.py`, `hooks/baton_hook.py` (`_deliver`), `scripts/baton.py` (`cmd_load`), las dos plantillas
- Test: `tests/test_document.py`, `tests/test_gitinfo.py`, `tests/test_hook_session_start.py`

**Interfaces:**
- Produces: `document.cited_paths(body: str) -> list[str]`; `gitinfo.missing_paths(root, cited: list[str]) -> list[str]`; `gitinfo.missing_notice(root, body: str, strings) -> str`, `""` si no falta ninguna.

- [ ] **Step 1: Pruebas que fallan**

```python
def test_cited_paths(self):
    body = ("`src/pay.ts:214` `lib/a.py` `lib/a.py:3-9` `~/x/y.md` "
            "`/clear` `origin/main` `src/*.ts` `https://a.co/b.html` `foo.bar()` lib/loose.py")
    self.assertEqual(document.cited_paths(body), ["src/pay.ts", "lib/a.py", "~/x/y.md"])
```

  - `test_missing_paths`: con `hooks/mod/band.tsx` en el repo, `mod/band.tsx` no falta (sufijo de un fichero de git) y `mod/gone.tsx` sí. Sin git solo se comprueba el disco.
  - `test_the_delivery_names_the_missing_paths`: el `additionalContext` nombra `lib/gone.py`; si no falta nada, no aparece el aviso.
- [ ] **Step 2: Verlas fallar.**
- [ ] **Step 3: Implementar.** Solo cuenta lo que va entre comillas invertidas, con `/`, extensión en el último tramo y sin espacios, comodines ni `://`. El sufijo se busca en `git ls-files --cached --others --exclude-standard`, con el límite de tiempo de `_git`, y solo si algo falta en disco. Máximo 5 rutas. Texto `freshness.missing_paths`, en es: `[baton] Rutas citadas que ya no existen: {paths}. Búscalas antes de fiarte de lo que diga de ellas.` Se añade a `freshness_notice` al llamar a `output.wrap`, sin activar `stale` en el recibo.
- [ ] **Step 4: Suite completa y commit** `feat: la entrega señala las rutas que ya no existen`

### Task 6: Registrar cuánto tarda cada escritura

**Files:**
- Modify: `lib/storage.py`, `scripts/baton.py` (`cmd_context`, `cmd_write`, `_last_log_entry`)
- Test: `tests/test_cli.py`

**Interfaces:**
- Produces: `Paths.started` (`.baton/local/started.json`); entrada del registro con `event="write"`, `result="written: memory, 48 lines, 3721 characters"` y `seconds` (entero, o ausente si no se sabe).

- [ ] **Step 1: Pruebas que fallan**
  - `test_a_write_logs_its_duration`: con el proyecto ya activado, `context` y `write` dejan una entrada `write` con `seconds` mayor o igual que 0.
  - `test_context_creates_nothing_in_a_new_project`: tras `context`, `.baton` no existe.
  - `test_an_old_start_gives_no_duration`: inicio de hace más de 30 minutos, entrada sin `seconds`.
  - `test_doctor_does_not_take_a_write_for_a_hook`: con solo entradas `write` en el registro, `doctor` sigue culpando al reinicio.
- [ ] **Step 2: Verlas fallar.**
- [ ] **Step 3: Implementar.** `context` anota el inicio solo si el documento existe; `write` lo consume.
- [ ] **Step 4: Suite completa y commit** `feat: el registro guarda cuánto tarda cada traspaso`

### Task 7: Una sola skill con el contexto incluido

**Files:**
- Modify: `skills/baton/SKILL.md`, `scripts/baton.py`, las dos plantillas (`auto_handoff.ask`, `auto_handoff.write`), `hooks/baton_hook.py` (texto de `_stop` tras compactar)
- Delete: `commands/baton.md`
- Test: `tests/test_cli.py`, `tests/test_manifest.py`, y las pruebas que lean esos textos

**Interfaces:**
- Consumes: `write --draft -` (tarea 2), `--keep-going` (tarea 4).
- Produces: `context --inject`: misma salida, errores incluidos en stdout, código 0 siempre.

- [ ] **Step 1: Pruebas que fallan**
  - `test_inject_never_fails`: raíz con dos proyectos y ninguno activo; código 0, y stdout trae la pregunta y los candidatos. Con una configuración corrupta, código 0.
  - `test_the_skill_is_the_only_entry_point`: no existe `commands/baton.md`; `SKILL.md` contiene `context --inject`, `--draft -`, `<<'BATON_DRAFT'` y `$ARGUMENTS`.
- [ ] **Step 2: Verlas fallar.**
- [ ] **Step 3: Reescribir `SKILL.md`** (hoy 7.411 bytes; objetivo, 6.000 o menos):
  - Frontmatter actual más `argument-hint: "[optional note]"`, y la nota del usuario con `$ARGUMENTS`.
  - Paso 1: bloque inyectado; si no muestra la salida de baton, ejecutar `context`.
  - Paso 4: una sola orden Bash, `write --mode <memory|continue> --draft - <<'BATON_DRAFT'`. Sin `Write`.
  - Salida 2: corregir el borrador guardado con `Edit` y repetir `write` sin `--draft -`. Salida 1: reenviar el cuerpo entero.
  - `--keep-going` solo si el usuario pidió algo para después o la petición lo dice. Con salida 0 no hay nada que añadir.
  - Se conservan sin cambios los criterios de modo, la tabla de secciones, las preguntas literales al usuario, «What earns the budget» y las reglas sobre qué proyecto. Se quita lo que ya hace el código: la prohibición de relleno se queda en una frase.
- [ ] **Step 4: Textos automáticos.** `ask`, `write` y el de `_stop` dicen que se cargue la skill `baton` y se siga, sin repetir los pasos. El de la compactación añade que se pase `--keep-going`.
- [ ] **Step 5: Suite completa, `claude plugin validate .` y commit** `feat: /baton escribe el traspaso en una sola llamada`

### Task 8: Comprobar en vivo y preparar la 0.7.0

**Files:**
- Modify: `README.md`, `README.es.md`, `CHANGELOG.md`, `.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json`

- [ ] **Step 1: Medir.** Tres `/baton` en sesiones reales con conversación larga. Anotar en el spec los segundos totales, los caracteres del cuerpo y las llamadas al modelo. Meta: mediana de 20 s o menos, una llamada y cuerpos comparables. Si no se cumple, decirlo con los números.
- [ ] **Step 2: Comprobar** el botón «Escribir traspaso» del mod, una raíz con varios proyectos, y una petición tras compactar que retoma el trabajo.
- [ ] **Step 3: Documentar** en los dos README el fin del turno, `--keep-going`, las rutas que faltan y la duración en el registro. Versión `0.7.0` en los dos JSON y entrada en el CHANGELOG.
- [ ] **Step 4: Suite completa, `claude plugin test` y commit** `feat: baton 0.7.0, el traspaso en una sola llamada`. No publicar ni hacer push sin que Miguel lo pida.
