#!/usr/bin/env python3
"""Single dispatcher for baton's hooks.

Inviolable contract, and the reason this file exists instead of three: **this
process ALWAYS exits 0**. A corrupt handoff, a stdin that is not JSON or a full
disk cannot stop a Claude Code session from starting. All the logic sits inside
an `except BaseException` that degrades to a readable message -- except for
`pre-compact`, whose stdout is plain text read by the summarizer: there it
degrades to silence and the log line -- and for `post-compact`, whose stdout is
shown raw: there it degrades to one line of plain text.

The event arrives as argv[1] (`session-start`, `pre-compact`, `post-compact`,
`stop`, `tool-batch`) because hooks.json uses the `command: python3` + `args: [...]`
form, which never goes through a shell and is therefore immune to paths with
spaces.
"""
from __future__ import annotations

import json
import os
import shlex
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lib import config, document, gitinfo, handoff, output, projects, storage, window  # noqa: E402,E501


def _read_input() -> dict:
    """Read the payload from stdin. Any garbage becomes {}."""
    try:
        raw = sys.stdin.read()
    except Exception:
        return {}
    if not raw or not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _write_text(text: str) -> None:
    """Write plain text as is: `pre-compact` and `post-compact`, whose stdout is
    never read as JSON."""
    if not text:
        return
    try:
        sys.stdout.write(text)
    except Exception:
        pass


#: Events whose stdout Claude Code reads as plain text, never as JSON. An error
#: there must print nothing: whatever is printed reaches the summarizer as an
#: instruction and is shown raw to the person.
PLAIN_TEXT_EVENTS = ("pre-compact",)


#: Last resort when not even the English template can be read.
_POST_COMPACT_FAILED = ("baton: something failed after compacting ({error}); "
                        "the session continues normally.")


def _post_compact_failure(cfg, exc: BaseException) -> str:
    """The one line `post-compact` prints when something unexpected breaks.

    Claude Code shows that stdout raw, so a JSON `systemMessage` would reach
    the person verbatim. Only the exception's type goes out -- the message may
    span lines and carries paths; the log keeps it whole. The configured
    language when it can be read, English otherwise. Never raises."""
    error = type(exc).__name__
    language = cfg.get("language") if isinstance(cfg, dict) else None
    for lang in (language, output.DEFAULT_LANGUAGE):
        if not isinstance(lang, str):
            continue
        try:
            line = output.load_strings(lang)["auto_handoff"]["failed"].format(error=error)
        except Exception:  # noqa: BLE001 - a broken template falls back
            continue
        if isinstance(line, str) and line.strip():
            return " ".join(line.split()) + "\n"
    return _POST_COMPACT_FAILED.format(error=error) + "\n"


def _emit(payload: dict) -> None:
    """Write the output JSON. An empty dict means silence."""
    if not payload:
        return
    try:
        sys.stdout.write(json.dumps(payload, ensure_ascii=False))
    except Exception:
        pass


# --- handlers -------------------------------------------------------------
# Each one receives an already-enabled project and returns
# (output_payload, result_for_the_log).

def _session_start(entry: dict, paths: storage.Paths, cfg, root, found) -> tuple[dict, str]:
    """Inject the handoff, the index, or both."""
    source = entry.get("source") or "startup"
    if source not in cfg["inject_on"]:
        return {}, f"silent: '{source}' is not in inject_on"
    if source == "compact" and _block_replaces(entry, paths, root, found):
        return {}, "silent: handoff travels in the compaction summary"

    # With the mod, the panel shows what the receipt showed; the handoff still
    # goes to the model.
    receipt = cfg["receipt"] and not (_mod_active(entry, cfg) or _mod_expected(entry, paths))
    session = entry.get("session_id") or ""

    # On /clear an active project survives only when a compaction asked for it
    # (see `main`), so one here is that one: it is delivered the way `baton.py
    # load` delivers it, and without the index, which says none was loaded.
    kept = projects.read_active(root, found) if source == "clear" else None
    if kept is not None:
        kcfg = config.load(kept.path, parent=root)
        kpaths = storage.Paths(kept.path, document_rel=kcfg["document"])
        if kpaths.document.is_file():
            payload, mode = _deliver(kpaths, kept.rel, output.load_strings(kcfg["language"]),
                                     source, receipt, cfg["receipt_lines"],
                                     session=session, session_root=root)
            return payload, f"injected {mode} mode for {kept.name}, kept after the compaction"

    strings = output.load_strings(cfg["language"])
    index = ""
    cards = []
    if found.projects:
        cards = [projects.describe(p, cfg["document"]) for p in found.projects]
        index = output.index_block(root, cards, strings, truncated=found.truncated)

    if not paths.document.is_file():
        # Only the index: this root holds projects but has no handoff of its own.
        payload = {"hookSpecificOutput": {"hookEventName": "SessionStart",
                                          "additionalContext": index}}
        if receipt:
            payload["systemMessage"] = output.receipt(
                strings=strings, cards=cards, max_lines=cfg["receipt_lines"])
        return payload, f"index injected: {len(found.projects)} projects"

    payload, mode = _deliver(paths, str(paths.document.relative_to(paths.root)), strings,
                             source, receipt, cfg["receipt_lines"], index, cards,
                             session=session)
    if "hookSpecificOutput" not in payload:
        return payload, "silent: this conversation already holds the handoff"
    return payload, f"injected {mode} mode"


def _deliver(paths: storage.Paths, source_label: str, strings: dict, source: str,
             receipt: bool, receipt_lines: int, index: str = "", cards=(), session: str = "",
             session_root=None):
    """`(payload, mode)`: the handoff at `paths` wrapped for the model, with its
    receipt when `receipt`. `session_root` when it is not the project's own.

    A resumed conversation that already holds this same handoff gets the receipt
    alone: a second copy would tell it, mid-task, to greet and wait."""
    text = paths.document.read_text(encoding="utf-8", errors="replace")
    mode = document.read_mode(text)
    fields = document.read_fields(text)

    notice = gitinfo.freshness(paths.root, fields.get("date"), fields.get("branch", ""),
                               fields.get("commit", ""), strings).notice()

    fingerprint = document.fingerprint(text, strings["context_section"])
    held = (source == "resume" and not index
            and storage.delivered_in(paths, fingerprint, session, mode))

    body = document.extract_body(text, strings["context_section"]) or text
    # Apart from `notice`: a path that is gone does not make the handoff stale.
    missing = "" if held else gitinfo.missing_notice(
        paths.root, body, fields.get("commit", ""), strings, session_root)

    # Recorded once the slow part, git, is behind: a hook killed there would
    # leave a session on record as holding a handoff it never got. A compaction
    # is not a new session: counting it would fire the "I already gave you this"
    # notice for something the user never did.
    repeat = storage.record_delivery(
        paths, fingerprint, count=(source != "compact" and not held), session_id=session, mode=mode)

    context = output.wrap(
        body=body, mode=mode, written=fields.get("date", "?"), source=source_label,
        freshness_notice="\n".join(filter(None, (notice, missing))),
        repeat=repeat, strings=strings, index=index,
    )

    payload = {}
    if not held:
        payload["hookSpecificOutput"] = {"hookEventName": "SessionStart",
                                         "additionalContext": context}
    if receipt:
        # The receipt is the cheapest way to turn a silent failure into a
        # visible one: if this line is missing, the hook did not fire. It also
        # carries what the session left behind, because this is the ONLY thing
        # baton shows the person: the handoff itself goes to the model and never
        # to the screen, so without this the author of the document cannot see
        # what they left without spending a turn asking for it back.
        payload["systemMessage"] = output.receipt(
            document_text=text, mode=mode, strings=strings, cards=cards,
            stale=bool(notice), max_lines=receipt_lines,
            lines=len(context.splitlines()), held=held)
    return payload, mode


def _hook_target(root, paths: storage.Paths, cfg, found):
    """Where an unattended hook writes: the active project, else the root.

    Returns `(paths, label)` with paths None when neither exists. Both hooks have
    to agree on this, because `post-compact` arms the flag that `stop` reads back:
    pointing them at different directories would arm a flag nobody reads.
    """
    active = projects.read_active(root, found)
    if active is not None:
        return storage.Paths(active.path, document_rel=cfg["document"]), active.name
    if paths.document.is_file():
        return paths, ""
    return None, ""


class _Destination:
    """Where a compaction handoff goes, with THAT project's config and strings.

    A sub-project may have its own `language` and `limits`: the instruction the
    summarizer reads and the writer that checks its block must use the ones
    `baton.py write` would use there, or the block is asked for in one shape and
    judged in another."""

    def __init__(self, target, why: str, cfg, strings: dict):
        self.target, self.why, self.cfg, self.strings = target, why, cfg, strings
        self.paths = storage.Paths(target.path, document_rel=cfg["document"])
        self.label = f" for {target.label}" if why == "active" else ""


def _compaction_destination(entry: dict, paths: storage.Paths, root, found):
    """`(destination, why)` for both compaction hooks; destination None when
    `baton.py write` would have to ask. One function, so the hook that asks for
    the block and the one that writes it cannot disagree on where or how."""
    here = entry.get("cwd") or os.getcwd()
    target, why = projects.writable_target(root, found, here,
                                           root_enabled=paths.document.is_file())
    if target is None:
        return None, why
    cfg = config.load(target.path, parent=root)
    return _Destination(target, why, cfg, output.load_strings(cfg["language"])), why


def _block_replaces(entry: dict, paths: storage.Paths, root, found) -> bool:
    """True when this session's PreCompact asked for the block that replaces the
    very handoff the SessionStart of `compact` would inject.

    That SessionStart runs before -- or alongside -- the PostCompact, so it cannot
    know whether the block came out; it knows whether one was asked, and where.
    Only when the destination's document is this one does the summary carry a
    newer version of it. With an active sub-project the block replaces that
    project's handoff, not the root's nor the index: those are not in the
    summary. Any failure reads as False -- injecting as today beats leaving the
    person with an error notice and nothing else."""
    try:
        dest, _ = _compaction_destination(entry, paths, root, found)
        return (dest is not None
                and dest.paths.document.resolve() == paths.document.resolve()
                and storage.read_compact_request(
                    dest.paths, entry.get("session_id") or "") is not None)
    except Exception:  # noqa: BLE001 - the fallback is today's injection
        return False


def _pre_compact(entry: dict, paths: storage.Paths, cfg, root, found) -> tuple[str, str]:
    """Ask the compaction summarizer to append the handoff block. Plain text.

    Claude Code appends this stdout, verbatim, to the summarizer's instructions:
    the one moment the whole conversation is in front of a model at no extra
    call. Only where `baton.py write` would write without asking -- the active
    project or the root of a plain repo. Not `_hook_target`: at a root with a
    handoff of its own and several projects it would pick the root, and the
    block would overwrite a handoff that is not this session's. Anywhere else,
    silence, and the compaction takes today's path.
    """
    dest, why = _compaction_destination(entry, paths, root, found)
    if dest is None:
        return "", f"silent: {why} target"
    # Built before the note, so a failure here leaves no note promising a block
    # that was never asked for. Noted before the text goes out: a block without
    # a note would get the compacted session the old handoff on top of the new.
    text = output.compaction_instruction(dest.cfg, dest.strings)
    storage.note_compact_request(dest.paths, entry.get("session_id") or "")
    return text, f"handoff block requested{dest.label}"


#: How long a terminal that showed baton's mod in a project is believed to show
#: it at the next cold start there (`.baton/local/mod-seen`).
MOD_SEEN_DAYS = 14


def _under_repl() -> bool:
    """True when this hook runs under the interactive REPL (CLAUDE_CODE_ENTRYPOINT
    `cli`), the only place a terminal draws baton's mod."""
    return os.environ.get("CLAUDE_CODE_ENTRYPOINT") == "cli"


def _mod_confirmed(entry: dict) -> bool:
    """True when the mod itself says it draws this session.

    It marks the classic hook payloads with `baton_mod: true`; and, since a
    plugin seated above it (a Team org's built-in) may send an event on past its
    hooks, it also sets `BATON_MOD=terminal` for the process once a terminal
    draws it. The variable counts under the REPL alone (CLAUDE_CODE_ENTRYPOINT
    `cli`): a `claude -p` started from that terminal inherits it and draws
    nothing. Strictly those values: a near-miss is not the mod."""
    return entry.get("baton_mod") is True or (
        _under_repl() and os.environ.get("BATON_MOD") == "terminal")


def _mod_active(entry: dict, cfg) -> bool:
    """True when baton's mod tells the person what happened, not the hooks.

    The mod says so itself (`_mod_confirmed`), or `display: "panel"` says it
    from the config. Anything else keeps the hooks' own line, the safe default."""
    return _mod_confirmed(entry) or cfg.get("display") == "panel"


def _mod_expected(entry: dict, paths: storage.Paths) -> bool:
    """True when a process's first SessionStart may trust the mod to show the
    receipt's content although it could not say so yet.

    That one comes before the mod can set its variable, and a plugin above may
    skip the hook that marks it. Under the REPL, a project where the mod was
    confirmed within MOD_SEEN_DAYS is trusted there, and only there: by any later
    event the mod has told the process, so its silence then means it does not
    draw, and a threshold or a «ready» line must not be lost to an old trace."""
    return ((entry.get("source") or "startup") in ("startup", "resume")
            and _under_repl() and storage.mod_seen(paths, MOD_SEEN_DAYS))


def _export_session(entry: dict) -> None:
    """Hands the session's folder and id to the Bash tool, where the skill runs
    `baton.py`: Claude Code gives them to the hooks (CLAUDE_PROJECT_DIR, the
    payload) and not to Bash, whose `cd` may have moved into a repo of its own.
    A SessionStart hook's CLAUDE_ENV_FILE is sourced before each Bash command,
    and a /clear, which changes the id, brings a SessionStart. Never raises."""
    env_file = os.environ.get("CLAUDE_ENV_FILE")
    values = {"BATON_PROJECT_DIR": os.environ.get("CLAUDE_PROJECT_DIR"),
              "BATON_SESSION_ID": entry.get("session_id")}
    lines = [f"export {name}={shlex.quote(value)}\n"
             for name, value in values.items() if isinstance(value, str) and value]
    if not (env_file and lines):
        return
    try:
        with open(env_file, "a", encoding="utf-8") as f:
            f.writelines(lines)
    except (OSError, ValueError):  # ValueError: a path the file cannot encode
        pass


def _forget_delivery(entry: dict, root) -> None:
    """The compaction about to run takes the handoff out of this conversation.

    Before it and not after, when the SessionStart may already have delivered the
    handoff again. In the project the session started in too: that is where a
    resume looks, wherever the shell stands now."""
    roots = {root}
    if os.environ.get("CLAUDE_PROJECT_DIR"):
        roots.add(storage.project_root(os.environ["CLAUDE_PROJECT_DIR"]))
    for folder in roots:
        storage.forget_delivery(storage.Paths(folder), entry.get("session_id") or "")


def _write_compaction_block(entry: dict, dest) -> tuple[bool, str]:
    """Write the handoff the summarizer appended, if this session asked for it.

    Returns `(written, what_happened)`, the second empty when there was nothing
    to try: no destination or no request from this session's PreCompact. Then
    the compaction is today's, and so is its log line.

    Always in `memory` mode, whatever the block says: the summarizer cannot see
    the latest messages, so what it calls the next step may already be done.
    Every refusal leaves the previous handoff exactly as it was.
    """
    if dest is None:
        return False, ""
    session = entry.get("session_id") or ""
    wpaths = dest.paths
    if storage.read_compact_request(wpaths, session) is None:
        return False, ""
    block = document.extract_compaction_block(entry.get("compact_summary") or "")
    if block is None:
        return False, "compaction block not found"
    if wpaths.draft.exists():
        # A model may be in the middle of /baton: its draft is newer judgement
        # than a summary, and writing would also delete it.
        return False, "compaction block not written: draft in progress"
    asked, body = block
    strings = dest.strings
    built = handoff.build(body, document.SAFE_MODE, dest.target.path, dest.cfg, strings)
    result = handoff.write_if_fits(wpaths, built, dest.cfg)
    if result != "written":
        return False, f"compaction block rejected: {result}"
    fingerprint = document.fingerprint(built.final, strings["context_section"])
    storage.mark_compact_written(wpaths, session, fingerprint)
    storage.note_author(wpaths, session, fingerprint, document.SAFE_MODE)
    forced = f", the block asked for {asked}" if asked != document.SAFE_MODE else ""
    return True, f"handoff written from compaction{dest.label} in memory mode{forced}"


def _post_compact(entry: dict, paths: storage.Paths, cfg, root, found):
    """Save the summary; write the handoff block it carries, or arm the flag.

    A compaction has no model turn of its own -- the binary says so when it
    rejects `prompt`-type hooks: "no conversation context is available". What it
    does have is `compact_summary`. When this session's PreCompact asked the
    summarizer for a handoff block, the block is written through the same path
    as `baton.py write`, to the same destination the PreCompact used, and
    nothing is armed. Anything else -- no request, no block, a block the writer
    refuses -- arms the flag as before, so the next Stop asks for a handoff
    written with judgement. The summary is kept either way.

    Its stdout is shown to the person raw, never parsed as JSON: the notice goes
    out as plain text, and not at all when the mod gives it instead.
    """
    target, _ = _hook_target(root, paths, cfg, found)
    if target is None:
        return {}, "silent: no target for the summary"
    session = entry.get("session_id") or ""
    storage.save_summary(target, entry.get("compact_summary") or "",
                         trigger=entry.get("trigger") or "auto")

    try:
        dest, _ = _compaction_destination(entry, paths, root, found)
        written, what = _write_compaction_block(entry, dest)
    except Exception as exc:  # noqa: BLE001 - the fallback below must still run
        # Nothing after the write itself can raise, so a failure here means the
        # handoff was not replaced, and the flag is what keeps it from being lost.
        written, what = False, f"compaction block failed: {type(exc).__name__}: {exc}"
    if not written:
        storage.arm_pending(target, session)

    # A compaction moves the baseline -- 90% becomes 20% -- so the thresholds
    # already met describe an occupation that no longer exists.
    state = storage.read_window(paths, session)
    if state["fired"] or state["warned"] or state["announced"]:
        storage.save_window(paths, dict(state, fired=[], announced={}, warned=False))

    if written:
        if dest.why == "active":
            # Its «New session» means "carry on with this project": the /clear
            # that follows keeps it active instead of starting from the index.
            projects.mark_keep_active(root, dest.target.project, session)
        if _mod_active(entry, cfg):
            return "", f"summary saved, {what}"
        ready = dest.strings["auto_handoff"]["ready"]
        return ready + "\n", f"summary saved, {what}"
    return "", "summary saved, handoff pending" + (f"; {what}" if what else "")


def _k(tokens: int) -> str:
    """Thousands, the way the statusline paints them: 231k, 1000k."""
    return f"{round(tokens / 1000)}k"


def _describe(reading) -> str:
    if not reading.known:
        return "context unknown"
    compacts = f", compacts at {_k(reading.compact_at)}" if reading.compact_at else ""
    return f"context {reading.percent}% of {_k(reading.budget)} ({reading.source}){compacts}"


def _limit(reading, percent, strings) -> str:
    """Why baton speaks at a percentage below its threshold: the compaction comes
    before the window fills. Empty when the percentage explains itself."""
    if not reading.early(percent):
        return ""
    return strings["limit"].format(compact_at=_k(reading.compact_at))


def _measure(entry: dict, cfg, root, state: dict) -> tuple[window.Reading, dict]:
    """Read how full the window is and learn from it. Returns (reading, state).

    The state lives at the session's ROOT, not at the handoff's target: it
    describes this session and its window, and a /baton load mid-session must
    not make it forget what it already asked."""
    compact_at = window.compacts_at(entry, state["compact_at"])
    reading, marks, _ = window.assess(
        entry.get("transcript_path"), seen=state["marks"], env=os.environ,
        budget_tokens=cfg["context_window"]["budget_tokens"],
        settings_window=window.settings_window(root),
        reported=window.reported_window(entry), compact_at=compact_at)
    state = dict(state, marks=marks, compact_at=compact_at)
    if reading.known:
        state["last"] = {"percent": reading.percent, "tokens": reading.tokens,
                         "budget": reading.budget, "model": reading.model,
                         "source": reading.source, "compact_at": compact_at,
                         "at": storage.now_utc()}
    return reading, state


def _window_request(target: storage.Paths, label: str, cfg, reading,
                    state: dict, mod: bool = False) -> tuple[dict, str]:
    """Ask for the handoff if the window crossed a threshold not yet asked.

    A threshold is marked as asked -- in `state`, which the caller saves -- ONLY
    when the request goes out. Held back by the cooldown, it is tried again at
    the next turn: postponed, not lost.

    Either way the tiers reached are stamped with the time they were
    announced: the panel shows the threshold only while it is newer than the
    handoff, so writing one after the warning settles it.

    With the mod (`mod`), the panel announces it instead: the threshold is
    marked, so the panel can read it from `window.json`, and nothing blocks.
    Neither the cooldown nor its stamp apply -- they protect the person from
    interruptions, and nobody is interrupted."""
    if not reading.known:
        return {}, "silent: context unknown"
    cw = cfg["context_window"]
    measured = _describe(reading)
    if not cw["enabled"]:
        return {}, f"silent: {measured}, trigger off"
    tier = window.tier_reached(reading, cw["thresholds"], state["fired"], cw["min_tokens"])
    if tier is None:
        return {}, f"silent: {measured}"
    reached = sorted(set(state["fired"]) | {t for t in cw["thresholds"] if t <= tier})
    if mod:
        storage.stamp_announced(state, reached)
        state["fired"] = reached
        return {}, (f"threshold {tier} announced by the panel"
                    f"{f' for {label}' if label else ''}; {measured}")
    if not storage.cooldown_clear(target, cfg["cooldown_minutes"]):
        return {}, f"silent: {measured}, {tier}% waits for the cooldown"

    again = bool(state["fired"])
    storage.stamp_announced(state, reached)
    state["fired"] = reached
    storage.note_request(target)

    strings = output.load_strings(cfg["language"])["auto_handoff"]
    numbers = {"percent": reading.percent, "used": _k(reading.tokens),
               "budget": _k(reading.budget), "limit": _limit(reading, tier, strings)}
    action = strings["ask" if cw["confirm"] else "write"].format(**numbers)
    reason = strings["reason"].format(
        **numbers, action=action,
        project=strings["project"].format(label=label) if label else "",
        again=strings["again"] if again else "")
    notice = strings["notice_ask" if cw["confirm"] else "notice_write"].format(**numbers)
    return ({"decision": "block", "reason": reason, "systemMessage": notice},
            f"handoff requested at {reading.percent}% (threshold {tier})"
            f"{f' for {label}' if label else ''}")


def _stop(entry: dict, paths: storage.Paths, cfg, root, found) -> tuple[dict, str]:
    """Ask for the handoff at one of two moments, and never with work in flight.

    A Stop fires when the model has finished its turn: no tool is running and no
    subagent is alive, so it is the one moment a request cannot cut anything in
    half. There are two reasons to use it:

    1. Right after a compaction. The summary is fresh in the context and
       drafting is the cheapest it will ever be.
    2. When the session crosses a threshold of its context window -- BEFORE the
       harness compacts and decides by itself what survives. The thresholds stay
       at or below 95% on purpose: drafting costs a few thousand tokens, and at
       the very edge that alone could trigger the compaction being pre-empted.
       With baton's mod active the panel announces it instead, and this
       reason only records the threshold.

    The compaction wins a tie: its summary is the better material, and the
    threshold is not consumed, so it stays available. Both reasons share one
    cooldown, because what it protects is the person.
    """
    if entry.get("stop_hook_active"):
        return {}, "silent: already inside a blocked Stop"
    if entry.get("agent_id"):
        return {}, "silent: subagent"

    # A hook cannot ask which project this was about, so with no resolvable
    # target it says nothing. Interrupting with a question it cannot answer on
    # its own is worse than silence.
    target, label = _hook_target(root, paths, cfg, found)
    if target is None:
        return {}, "silent: no resolvable target"

    # Measured on every turn, whatever happens next: that is what calibrates the
    # window and what puts the percentage in the log.
    reading, state = _measure(entry, cfg, root,
                              storage.read_window(paths, entry.get("session_id") or ""))

    if storage.has_pending(target, cfg["cooldown_minutes"], entry.get("session_id") or ""):
        storage.save_window(paths, state)
        # Consumed BEFORE asking: if something fails afterwards, at worst one
        # request is lost. The other way round it would ask in a loop, which is
        # far worse.
        storage.consume_pending(target, entry.get("session_id") or "")
        return ({
            "decision": "block",
            "reason": (
                "baton: this session was compacted and the compaction left no handoff. The "
                "compaction summary is in your context, so bring the handoff up to date "
                "from it and from what happened since.\n\n"
                + (f"This session's active project is `{label}`; the handoff goes there, and "
                   "the commands below already target it.\n\n" if label else "")
                + "Write the handoff now following the `baton` skill: ask for the context with "
                "`baton.py context`, draft ONLY the body into the draft file, and write it "
                "with `baton.py write --mode <memory|continue>`. Distil the summary, do not "
                "copy it: there is a budget and it is enforced.\n\n"
                "When you are done, resume what you were doing or keep waiting for the user, "
                "whichever applies. baton will not ask again for this compaction."
            ),
        }, f"handoff requested after compaction{f' for {label}' if label else ''}; "
           f"{_describe(reading)}")

    payload, result = _window_request(target, label, cfg, reading, state,
                                      mod=_mod_active(entry, cfg))
    storage.save_window(paths, state)
    return payload, result


#: The tools that can run `baton.py write`.
SHELL_TOOLS = ("Bash", "PowerShell")


def _batch_shows(entry: dict, line: str) -> bool:
    """Whether some shell command of this batch answered with `line`: its
    `tool_response` is what the model saw, a string or a list of content blocks.
    Anything else, or an empty `line`, proves nothing and is a no: a subagent's
    report or a file may quote the line. Never raises."""
    calls = entry.get("tool_calls")
    if not line or not isinstance(calls, list):
        return False
    for call in calls:
        if not isinstance(call, dict) or call.get("tool_name") not in SHELL_TOOLS:
            continue
        response = call.get("tool_response")
        blocks = response if isinstance(response, list) else [{"text": response}]
        for block in blocks:
            text = block.get("text") if isinstance(block, dict) else None
            if isinstance(text, str) and line in text:
                return True
    return False


def _tool_batch(entry: dict) -> dict:
    """End the turn that just wrote its handoff; else tell the model, once per
    session, to wrap up instead of starting anew.

    It runs after EVERY batch of tools, so it has its own lean path: no project
    discovery and no log line unless it speaks -- one line per batch would push
    everything worth reading out of a 200-line log. It never asks for the
    handoff: that is the Stop's job, at the end of the turn. What the warning
    adds is the case a Stop cannot see: one long turn that crosses the mark
    without ending.

    The turn ends only on the mark `baton.py write` left for this very session,
    and only in the batch that ran it: the one showing the receipt's first line.
    What the config says about the context window does not matter. Any other batch
    throws the mark away: a subagent's, whose session is still waiting for the
    result, or one of a later turn, after an interruption kept the write's own
    batch from getting here.
    """
    root = storage.session_root(entry.get("cwd") or os.getcwd())
    local = storage.Paths(root)
    receipt = storage.take_close(local, entry.get("session_id") or "")
    if entry.get("agent_id"):
        return {}
    if _batch_shows(entry, receipt.split("\n", 1)[0]):
        storage.log_event(local, event="tool-batch", result="turn ended: handoff written")
        return {"continue": False, "stopReason": output.sanitize(receipt)}
    cfg = config.load(root)
    cw = cfg["context_window"]
    if not (cw["enabled"] and cw["watch_at"]):
        return {}
    paths = storage.Paths(root, document_rel=cfg["document"])
    if not (paths.document.is_file() or paths.window.is_file()):
        return {}
    state = storage.read_window(paths, entry.get("session_id") or "")
    compact_at = window.compacts_at(entry, state["compact_at"])
    if compact_at != state["compact_at"]:
        # Kept even with nothing to say: a Stop that did not go through the mod
        # (a Team org's built-in sends it on past) has no other way to know.
        state["compact_at"] = compact_at
        storage.note_compact_at(paths, state["session"], compact_at)
    if state["warned"] or state["fired"]:
        return {}
    reading, state = _measure(entry, cfg, root, state)
    if not reading.at_least(cw["watch_at"]) or reading.tokens < cw["min_tokens"]:
        return {}
    state["warned"] = True
    storage.save_window(paths, state)
    storage.log_event(paths, event="tool-batch",
                      result=f"early warning at {reading.percent}%")
    strings = output.load_strings(cfg["language"])["auto_handoff"]
    text = strings["watch"].format(percent=reading.percent,
                                   limit=_limit(reading, cw["watch_at"], strings))
    return {"hookSpecificOutput": {"hookEventName": "PostToolBatch",
                                   "additionalContext": text}}


HANDLERS = {
    "session-start": _session_start,
    "pre-compact": _pre_compact,
    "post-compact": _post_compact,
    "stop": _stop,
}


def main() -> int:
    event = sys.argv[1] if len(sys.argv) > 1 else ""
    entry = _read_input()
    paths = cfg = None
    try:
        if event == "tool-batch":
            _emit(_tool_batch(entry))
            return 0

        handler = HANDLERS.get(event)
        if handler is None:
            # An event we do not know is not our error: stay quiet.
            return 0

        if event == "session-start":
            _export_session(entry)
        elif event in ("pre-compact", "post-compact") and entry.get("agent_id"):
            # A subagent's compaction is its own: its summary is not the
            # session's, and must not replace the session's handoff.
            return 0

        # Never from os.getcwd(): a hook's working directory is not reliable.
        # Never from CLAUDE_SESSION_ID either: it is not guaranteed. And from
        # where the session started, not where its shell went (`session_root`).
        root = storage.session_root(entry.get("cwd") or os.getcwd())

        # Resolved before the config on purpose, so the log still gets written
        # if `config.load` blows up on a corrupt file.
        paths = storage.Paths(root)
        if event == "pre-compact":
            _forget_delivery(entry, root)
        cfg = config.load(root)
        paths = storage.Paths(root, document_rel=cfg["document"])
        found = projects.discover(root, depth=cfg["discovery"]["depth"],
                                  max_dirs=cfg["discovery"]["max_dirs"],
                                  document_rel=cfg["document"])

        # Before the inject_on filter, not after: a root whose config drops
        # `startup` must still not carry yesterday's active project into today.
        # The one exception is the /clear a compaction offered after writing the
        # active project's handoff: it continues that project. Its mark is used
        # up by any fresh start, and only honoured when that /clear injects.
        source = entry.get("source") or "startup"
        if event == "session-start" and source in ("startup", "clear"):
            kept = projects.take_keep_active(root, found)
            if not (kept is not None and source == "clear" and source in cfg["inject_on"]):
                projects.clear_active(root)

        if not paths.document.is_file() and not found.projects:
            # The majority case in the world: every project where /baton was
            # never used. It cannot be noise.
            storage.log_event(paths, event=event, result="silent: project not enabled")
            return 0

        if _mod_confirmed(entry):
            storage.note_mod_seen(paths)
        payload, result = handler(entry, paths, cfg, root, found)
        # `post-compact` answers in plain text too: Claude Code shows its stdout
        # raw, never parsed as JSON.
        if event in PLAIN_TEXT_EVENTS or isinstance(payload, str):
            _write_text(payload)
        else:
            _emit(payload)
        storage.log_event(paths, event=event, result=result,
                          source=entry.get("source") or entry.get("trigger") or "")
    except BaseException as exc:  # noqa: BLE001 - degrading is the requirement
        if event == "post-compact":
            _write_text(_post_compact_failure(cfg, exc))
        elif event not in PLAIN_TEXT_EVENTS:
            _emit({"systemMessage": (
                f"baton: could not complete '{event}' ({type(exc).__name__}: {exc}). "
                "The session continues normally."
            )})
        if paths is not None:
            storage.log_event(paths, event=event, result="error",
                              error=f"{type(exc).__name__}: {exc}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
