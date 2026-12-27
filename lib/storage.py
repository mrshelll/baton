"""Paths, activation, log and writing. Everything that touches disk inside a project.

Two rules that repeat across the codebase and start in this module:

1. Nothing here may raise towards a hook. A broken handoff cannot stop a session
   from starting.
2. Everything volatile hangs off `.baton/local/`, so the user has ONE line to put
   in their .gitignore.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

#: How far up we look for the project root. A cap stops an odd cwd from walking
#: the whole disk on every session start.
MAX_LEVELS = 20

#: Markers identifying a project root, in priority order.
ROOT_MARKERS = (".git", ".claude", ".baton")

#: The log is forensic evidence, not a log file: it is capped and never rotated.
LOG_MAX_LINES = 200

#: An orphaned lock (dead process, suspended laptop) must not block a project
#: forever. Past this age it is considered garbage.
LOCK_EXPIRY_SECONDS = 60

#: How many compaction summaries are kept. They are working material, not an
#: archive: the latest few are enough and the cost stays bounded.
SUMMARIES_MAX = 3

#: Only files matching EXACTLY this are ever deleted from the history. If
#: someone leaves their own notes in there, baton does not touch them.
RE_HISTORY = re.compile(r"^HANDOFF-\d{8}T\d{6}Z-(continue|memory)(?:-\d+)?\.md$")

_UTC_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


class BusyError(RuntimeError):
    """Another session is writing the handoff right now."""


class StorageError(RuntimeError):
    """Cannot write: permissions, disk, impossible path."""


def project_root(cwd) -> Path:
    """Walk up from `cwd` until a project root marker appears.

    `.git` counts whether it is a directory or a file: in a git worktree it is a
    file pointing at the real repo, and treating it as a directory only would
    leave worktree users out.

    With no marker found it returns `cwd` itself: operating in the current
    directory beats failing. Never raises.
    """
    current = Path(cwd)
    try:
        current = current.resolve(strict=False)
    except OSError:
        pass
    for _ in range(MAX_LEVELS):
        for marker in ROOT_MARKERS:
            if (current / marker).exists():
                return current
        if current.parent == current:
            break
        current = current.parent
    try:
        return Path(cwd).resolve(strict=False)
    except OSError:
        return Path(cwd)


#: Where the session started, in the order they are believed: the variable
#: Claude Code gives its hooks, then baton's copy of it for the Bash tool (which
#: gets none; the SessionStart hook writes it through CLAUDE_ENV_FILE).
SESSION_DIR_VARS = ("CLAUDE_PROJECT_DIR", "BATON_PROJECT_DIR")


def session_root(cwd, start=None) -> Path:
    """The project root of the session: found from where it started, not from
    where its shell went.

    A shell `cd` moves a hook's `cwd`, and the CLI's, into a subfolder; one that
    is a repo of its own carries a `.git`, a root marker, and `project_root` would
    stop there. So when that nearest root has no handoff of its own and `cwd` is
    the folder the session started in (`start`, else the first of
    SESSION_DIR_VARS that is set) or lies beneath it, the root is found from that
    folder. A nearest root WITH a handoff -- a project below the root, a repo
    that uses baton itself -- is where the session stands, as it always was; so
    is anything else: no such folder, a relative one, a `cwd` outside it.
    Never raises.
    """
    near = project_root(cwd)
    candidates = [start] + [os.environ.get(var) for var in SESSION_DIR_VARS]
    started = next((c for c in candidates if c), None)
    if not (started and Path(started).is_absolute()) or _has_handoff(near):
        return near
    try:
        base = Path(started).resolve(strict=False)
        Path(cwd).resolve(strict=False).relative_to(base)
        return project_root(base)
    except (OSError, ValueError):
        return near


def _has_handoff(root: Path) -> bool:
    """Whether `root` holds a handoff, where its config puts the document. False
    on any failure: the root then climbs to the session's, the common case."""
    from lib import config  # here, not at the top: config imports this module's peers
    try:
        return Paths(root, document_rel=config.load(root)["document"]).document.is_file()
    except Exception:  # noqa: BLE001 - a corrupt config is no handoff of its own
        return False

class Paths:
    """baton's paths inside a project. Computes them; creates nothing unasked."""

    def __init__(self, root, document_rel: str = ".baton/HANDOFF.md"):
        self.root = Path(root)
        self.document = self.root / document_rel
        # Volatile state ALWAYS hangs off .baton/local/, even when the document
        # was moved elsewhere, so the .gitignore stays one line.
        self.baton = self.root / ".baton"
        self.local = self.baton / "local"
        self.history = self.local / "history"
        self.auto = self.local / "auto"
        self.draft = self.local / "draft.md"
        self.deliveries = self.local / "deliveries.json"
        self.attempts = self.local / "attempts.json"
        self.pending = self.local / "pending.json"
        self.window = self.local / "window.json"
        self.compact_request = self.local / "compact-request.json"
        self.close_turn = self.local / "close-turn.json"
        self.started = self.local / "started.json"
        self.log = self.local / "log.jsonl"
        self.lock = self.local / ".lock"
        self.mod_seen = self.local / "mod-seen"

    def ensure_local(self) -> None:
        self.local.mkdir(parents=True, exist_ok=True)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"Paths({self.root!s})"


def is_enabled(root, document_rel: str = ".baton/HANDOFF.md") -> bool:
    """A project is enabled once its handoff document exists.

    baton installs at user level, so it runs in EVERY project. Seeding files
    into each repo someone opens would be intrusive, and the document itself is
    the cleanest signal that it was wanted here: no init command and no global
    registry to fall out of sync when folders move.
    """
    try:
        return Paths(root, document_rel).document.is_file()
    except OSError:
        return False


def now_utc() -> str:
    return datetime.now(timezone.utc).strftime(_UTC_FORMAT)


def from_utc(text):
    """Parse a stamp written by `now_utc`. Returns None for anything else."""
    if not isinstance(text, str):
        return None
    try:
        return datetime.strptime(text, _UTC_FORMAT).replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _utc_stamp() -> str:
    """UTC on purpose: alphabetical order is chronological order, with no
    surprises from time zones or daylight saving."""
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def read_json(path) -> dict:
    """Any garbage -- invalid JSON, valid JSON that is not an object, an empty
    file -- reads back as {}. State files can be touched by an editor, a merge
    or a session killed mid-write, and none of that may raise towards a hook."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def write_json(path, data: dict) -> None:
    """Creates its own parent: `projects.py` writes state next to a Paths it does
    not build."""
    try:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data), encoding="utf-8")
    except OSError:
        pass


def _free_name(folder: Path, base: str) -> Path:
    """Two writes in the same second must not overwrite each other."""
    target = folder / base
    suffix = 2
    stem, dot, ext = base.rpartition(".")
    while target.exists():
        target = folder / f"{stem}-{suffix}{dot}{ext}"
        suffix += 1
    return target


def log_event(paths: Paths, event: str, result: str, **extra) -> None:
    """Record that a hook ran, or, as `write`, that the CLI wrote a handoff.

    This is the only thing that tells "the hook did not fire" apart from "it
    fired and stayed quiet because there was no document": identical from the
    outside, opposite causes. Hence it is written ALWAYS, silence included.

    Never raises: if it cannot be written, the entry is lost and that is that.
    """
    entry = {"ts": now_utc(), "event": event, "result": result}
    entry.update(extra)
    try:
        paths.ensure_local()
        previous = []
        if paths.log.exists():
            text = paths.log.read_text(encoding="utf-8", errors="replace")
            previous = [l for l in text.split("\n") if l.strip()]
        previous.append(json.dumps(entry, ensure_ascii=False))
        tmp = paths.log.with_suffix(f".jsonl.tmp-{os.getpid()}")
        tmp.write_text("\n".join(previous[-LOG_MAX_LINES:]) + "\n", encoding="utf-8")
        os.replace(tmp, paths.log)
    except Exception:
        pass


# --- writing the document -------------------------------------------------

_BUSY = "another session is writing the handoff; try again"


class _Lock:
    """Per-file lock with an expiry.

    O_CREAT|O_EXCL is atomic on POSIX and Windows, so two processes cannot
    create it at once. The expiry exists because a lock without one turns any
    dead process into a permanent block.
    """

    def __init__(self, path: Path):
        self.path = path
        self._mine = False

    def _take(self) -> bool:
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            self._mine = True
            return True
        except FileExistsError:
            return False
        except OSError as exc:
            raise StorageError(f"cannot lock {self.path}: {exc}") from exc

    def _age(self) -> float:
        try:
            return time.time() - self.path.stat().st_mtime
        except OSError:
            return 0.0

    def __enter__(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise StorageError(f"cannot create {self.path.parent}: {exc}") from exc
        if self._take():
            return self
        if self._age() <= LOCK_EXPIRY_SECONDS:
            raise BusyError(_BUSY)
        self.path.unlink(missing_ok=True)  # expired lock: steal it
        if not self._take():
            raise BusyError(_BUSY)
        return self

    def __exit__(self, *exc):
        if self._mine:
            try:
                self.path.unlink(missing_ok=True)
            except OSError:
                pass
        return False


def _rotate(paths: Paths, history_max: int) -> None:
    """Archive the CURRENT document before replacing it.

    The mode in the name is read from the file being archived, not from the one
    coming in: someone looking for "the last continue handoff" wants the mode it
    was written with, not the mode of whatever replaced it.

    Only called with history_max > 0, so `_prune` never sees a zero.
    """
    if history_max <= 0 or not paths.document.is_file():
        return
    from lib import document
    try:
        mode = document.read_mode(paths.document.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        mode = document.SAFE_MODE
    paths.history.mkdir(parents=True, exist_ok=True)
    shutil.copy2(paths.document, _free_name(paths.history, f"HANDOFF-{_utc_stamp()}-{mode}.md"))
    _prune(paths, history_max)


def _prune(paths: Paths, history_max: int) -> None:
    for old in sorted(p for p in paths.history.glob("*.md")
                      if RE_HISTORY.match(p.name))[:-history_max]:
        try:
            old.unlink()
        except OSError:
            pass


def _stamp(path: Path):
    """What tells one version of a file from the next; None when it is not there."""
    try:
        st = path.stat()
    except OSError:
        return None
    return st.st_ino, st.st_mtime_ns, st.st_size


def write_document(paths: Paths, content: str, history_max: int = 10) -> Path:
    """Write the handoff atomically, rotating the previous one.

    Order matters: nothing is touched until the content is ready, and the final
    file appears in one step through os.replace(). A concurrent reader sees the
    old document whole or the new one whole, never one half-written.

    The draft goes once the document is written, unless it changed meanwhile:
    then it is the body of another session that found this lock taken.
    """
    with _Lock(paths.lock):
        draft = _stamp(paths.draft)
        try:
            paths.document.parent.mkdir(parents=True, exist_ok=True)
            _rotate(paths, history_max)
            tmp = paths.document.with_name(f".{paths.document.name}.tmp-{os.getpid()}")
            tmp.write_text(content, encoding="utf-8")
            os.replace(tmp, paths.document)
        except OSError as exc:
            raise StorageError(f"cannot write {paths.document}: {exc}") from exc
        try:
            if _stamp(paths.draft) == draft:
                paths.draft.unlink(missing_ok=True)
            paths.attempts.unlink(missing_ok=True)
        except OSError:
            pass
    return paths.document


# --- delivery register ----------------------------------------------------

#: Session ids kept in a list on disk: those holding the current handoff, and
#: those whose compaction still waits to be asked about.
SESSIONS_MAX = 20


def _ids(value) -> list:
    """The session ids in `value`, a list read from disk; none when it is not one."""
    return [s for s in value if isinstance(s, str) and s] if isinstance(value, list) else []


def delivered_in(paths: Paths, fingerprint: str, session_id: str, mode: str) -> bool:
    """True when `session_id` already holds THIS handoff, in this mode: the
    fingerprint covers the words, and the mode is what to do with them."""
    data = read_json(paths.deliveries)
    return (data.get("fingerprint") == fingerprint and data.get("mode") == mode
            and session_id in _ids(data.get("sessions")))


def forget_delivery(paths: Paths, session_id: str) -> None:
    """`session_id` is about to compact: the handoff it received goes with the
    rest of its context, and resuming it later has to deliver it again."""
    data = read_json(paths.deliveries)
    sessions = _ids(data.get("sessions"))
    if session_id in sessions:
        data["sessions"] = [s for s in sessions if s != session_id]
        write_json(paths.deliveries, data)


def record_delivery(paths: Paths, fingerprint: str, count: bool = True,
                    session_id: str = "", mode: str = ""):
    """Track how many times THIS handoff has been delivered.

    It exists so the model can be told "I already gave you this three times":
    without that notice, a handoff nobody replaced looks like news every session
    and the model repeats work already done.

    It never destroys the note on read. Plenty of sessions start and end without
    writing a new handoff -- a one-shot invocation, for instance -- and consuming
    the note there would leave the next human session with no context.

    Returns None the first time, or {"times": N, "when": "..."} on a repeat.
    """
    data = read_json(paths.deliveries)
    if data.get("fingerprint") != fingerprint:
        data = {"fingerprint": fingerprint, "times": 0, "first": now_utc(), "last": ""}

    times = data.get("times")
    previous = times if isinstance(times, int) else 0
    before = data.get("last") or data.get("first") or ""

    if count:
        data["times"] = previous + 1
        data["last"] = now_utc()
    if session_id:
        others = [s for s in _ids(data.get("sessions"))
                  if s != session_id and data.get("mode") == mode]
        data["mode"] = mode
        data["sessions"] = (others + [session_id])[-SESSIONS_MAX:]
    if count or session_id:
        write_json(paths.deliveries, data)

    if previous <= 0:
        return None
    return {"times": previous, "when": before or "earlier"}


# --- automatic cycle: compaction summary and pending flag -----------------

def save_summary(paths: Paths, summary: str, trigger: str = "auto") -> None:
    """Keep the `compact_summary` on disk so it can be used afterwards."""
    try:
        paths.auto.mkdir(parents=True, exist_ok=True)
        target = _free_name(paths.auto, f"summary-{_utc_stamp()}.md")
        target.write_text(
            f"<!-- compaction summary (trigger: {trigger}), saved by baton -->\n\n"
            + (summary or "(the compaction produced no summary)\n"),
            encoding="utf-8")
        for old in sorted(paths.auto.glob("summary-*.md"))[:-SUMMARIES_MAX]:
            old.unlink(missing_ok=True)
    except OSError:
        pass


def arm_pending(paths: Paths, session_id: str = "") -> None:
    """Flag that a compaction happened with no handoff written.

    `last_request` is preserved on purpose: the cooldown measures from the last
    time the user was interrupted, and clearing it here would let every new
    compaction reset it, so the cooldown would hold nothing back.

    The flag is one session's. Another one's that was never asked about moves to
    `waiting`: only that session holds the summary of its compaction.
    """
    data = read_json(paths.pending)
    waiting = _ids(data.get("waiting"))
    if data.get("armed") and not data.get("requested"):
        waiting += _ids([data.get("session")])
    data.update({"armed": now_utc(), "session": session_id, "requested": False,
                 "waiting": [s for s in waiting if s != session_id][-SESSIONS_MAX:]})
    write_json(paths.pending, data)


def cooldown_clear(paths: Paths, cooldown_minutes: int = 30) -> bool:
    """True when no handoff was requested within the cooldown.

    ONE clock for every reason to interrupt -- a compaction or a full window --
    because what it protects is the person, not a particular mechanism: two
    requests thirty seconds apart are the failure it exists to prevent, whoever
    makes them.
    """
    last = from_utc(read_json(paths.pending).get("last_request"))
    if not last or not cooldown_minutes:
        return True
    return (datetime.now(timezone.utc) - last).total_seconds() >= cooldown_minutes * 60


def has_pending(paths: Paths, cooldown_minutes: int = 30, session_id: str = "") -> bool:
    """True when the handoff should be requested.

    Only from the session that compacted: the request says the summary is in the
    context, and in any other session it is not. Without an id on either side,
    nobody can tell, and the flag counts.

    The cooldown measures from the LAST request, not from the compaction: what
    must be avoided is interrupting the user twice in a row, not missing a
    compaction.
    """
    data = read_json(paths.pending)
    if session_id not in _ids(data.get("waiting")):
        # `armed`, not merely a file: a request for a full window leaves this file
        # holding only the cooldown stamp, and that is no compaction.
        if not data.get("armed") or data.get("requested"):
            return False
        armed_by = data.get("session")
        if armed_by and session_id and armed_by != session_id:
            return False
    return cooldown_clear(paths, cooldown_minutes)


def consume_pending(paths: Paths, session_id: str = "") -> None:
    """Mark `session_id`'s flag as used. At most one request per compaction."""
    data = read_json(paths.pending)
    waiting = _ids(data.get("waiting"))
    if session_id in waiting:
        data["waiting"] = [s for s in waiting if s != session_id]
    else:
        data["requested"] = True
    data["last_request"] = now_utc()
    write_json(paths.pending, data)


def note_author(paths: Paths, session_id: str, fingerprint: str, mode: str) -> None:
    """`session_id` just wrote this handoff: it holds it, and has nothing left to
    be asked for. Without an id there is nobody to note."""
    if session_id:
        record_delivery(paths, fingerprint, count=False, session_id=session_id, mode=mode)
        withdraw_request(paths, session_id)


def withdraw_request(paths: Paths, session_id: str) -> None:
    """Drop the request a compaction of `session_id` left here. Another session's
    stands: its work is in no handoff."""
    if not session_id:
        return
    data = read_json(paths.pending)
    waiting = _ids(data.get("waiting"))
    if session_id in waiting:
        data["waiting"] = [s for s in waiting if s != session_id]
    elif data.get("session") == session_id and not data.get("requested"):
        data["requested"] = True
    else:
        return
    write_json(paths.pending, data)


def note_request(paths: Paths) -> None:
    """Stamp the cooldown clock and NOTHING else.

    It is what a request for a full window leaves behind. `armed` and
    `requested` belong to the compaction, and a request made for another reason
    says nothing about them."""
    data = read_json(paths.pending)
    data["last_request"] = now_utc()
    write_json(paths.pending, data)


#: How long the mark of a written handoff may end a turn. The hook that takes it
#: runs right after the write; an older one was left by a turn that ended some
#: other way, and would cut the next one.
CLOSE_TURN_SECONDS = 60


def mark_close(paths: Paths, session_id: str, text: str) -> None:
    """`session_id` just wrote its handoff: ask the hook that runs after this
    batch of tools to show `text` and end the turn. Without an id nobody could
    tell whose turn it is, so nothing is marked.

    Atomic, because another session's hook may be reading: half a mark reads as
    garbage and is removed. Never raises: without the mark the turn goes on."""
    if not session_id:
        return
    tmp = paths.close_turn.with_name(f".{paths.close_turn.name}.tmp-{os.getpid()}")
    try:
        paths.ensure_local()
        tmp.write_text(json.dumps({"session": session_id, "text": text, "ts": now_utc()}),
                       encoding="utf-8")
        os.replace(tmp, paths.close_turn)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def take_close(paths: Paths, session_id: str) -> str:
    """The text of the mark `session_id` left, which is removed; "" when there is
    none to act on.

    Another session's stays while it is fresh: its own hook is about to take it.
    A stale or corrupt one goes whoever asks. The text comes back only once the
    mark is gone: losing one receipt is better than ending two turns. Never raises.
    """
    try:
        raw = paths.close_turn.read_bytes()
    except FileNotFoundError:
        return ""   # after nearly every batch: one failed open and nothing else
    except OSError:
        raw = b""
    try:
        data = json.loads(raw)
        owner, text, when = data["session"], data["text"], from_utc(data["ts"])
        age = (datetime.now(timezone.utc) - when).total_seconds()
        usable = (isinstance(owner, str) and owner != "" and isinstance(text, str)
                  and text != "" and 0 <= age < CLOSE_TURN_SECONDS)
    except Exception:  # noqa: BLE001 - any garbage is no mark
        owner, text, usable = "", "", False
    if usable and owner != session_id:
        return ""
    try:
        paths.close_turn.unlink()
    except OSError:
        return ""
    return text if usable else ""


#: Past this, the `context` that started the clock was not for this handoff.
STARTED_MINUTES = 30


def mark_started(paths: Paths) -> None:
    """A handoff begins now. Only for a project that already has one: this would
    create the `.baton/` of any other."""
    write_json(paths.started, {"ts": now_utc()})


def take_started(paths: Paths) -> int | None:
    """Whole seconds since `mark_started`, whose mark is removed; None when
    nobody knows. Never raises."""
    when = from_utc(read_json(paths.started).get("ts"))
    try:
        paths.started.unlink(missing_ok=True)
    except OSError:
        return None  # it would time the next one from here too
    if when is None:
        return None
    seconds = int((datetime.now(timezone.utc) - when).total_seconds())
    return seconds if 0 <= seconds <= STARTED_MINUTES * 60 else None


#: How long a compaction note says "this session is ready to start over".
COMPACT_NOTE_HOURS = 12


def _note_age_ok(note: dict, max_age_hours: int) -> bool:
    when = from_utc(note.get("requested_at"))
    if when is None:
        return False
    age = (datetime.now(timezone.utc) - when).total_seconds()
    return 0 <= age <= max_age_hours * 3600


def compact_notes(paths: Paths) -> dict:
    """Every session's compaction note, keyed by session id, cleaned.

    One note per session: two sessions in one project compact on their own,
    and the second one's PreCompact must not erase that the first one's handoff
    is ready. A file in the single-note shape that preceded this reads as one
    entry. A note filed under another session's key is garbage."""
    data = read_json(paths.compact_request)
    sessions = data.get("sessions")
    if sessions is None and isinstance(data.get("session"), str):
        sessions = {data["session"]: data}
    if not isinstance(sessions, dict):
        return {}
    return {sid: note for sid, note in sessions.items()
            if isinstance(sid, str) and isinstance(note, dict) and note.get("session") == sid}


def _newest_written(notes: dict):
    written = [(from_utc(n.get("written_at")), sid) for sid, n in notes.items()
               if n.get("written") is True and from_utc(n.get("written_at")) is not None]
    return max(written)[1] if written else None


def _save_notes(paths: Paths, notes: dict) -> None:
    write_json(paths.compact_request, {"sessions": notes})


def note_compact_request(paths: Paths, session_id: str) -> None:
    """Record that this session's PreCompact asked the summarizer for the block.

    The SessionStart of `compact` runs before -- or alongside -- the PostCompact,
    so it cannot know whether the block came out. This note is what it can know:
    that one was asked for, by which session. It replaces this session's
    previous note, never another session's. Notes past their age are pruned
    here, except the newest written one: it may still describe the handoff on
    disk, and the panel reads who wrote it from there."""
    notes = compact_notes(paths)
    keep = _newest_written(notes)
    notes = {sid: n for sid, n in notes.items()
             if sid == keep or _note_age_ok(n, COMPACT_NOTE_HOURS)}
    notes[session_id] = {"session": session_id, "requested_at": now_utc(), "written": False}
    _save_notes(paths, notes)


def note_mod_seen(paths: Paths) -> None:
    """Record that baton's mod was confirmed drawing this project in a terminal:
    an empty file whose time is the record. Touched at most once an hour, as a
    Stop runs every turn. Never raises: it is a hint, not state."""
    try:
        if time.time() - paths.mod_seen.stat().st_mtime < 3600:
            return
    except OSError:
        pass
    try:
        paths.local.mkdir(parents=True, exist_ok=True)
        paths.mod_seen.touch()
    except OSError:
        pass


def mod_seen(paths: Paths, days: float) -> bool:
    """True when `note_mod_seen` ran for this project within `days`. Never raises."""
    try:
        return time.time() - paths.mod_seen.stat().st_mtime <= days * 86400
    except OSError:
        return False


def mark_compact_written(paths: Paths, session_id: str, fingerprint: str) -> None:
    """Record on this session's note that the block came out and was written.

    Only on a note that is this session's: marking another one would tell its
    SessionStart a handoff exists that nobody wrote for it."""
    notes = compact_notes(paths)
    if not session_id or session_id not in notes:
        return
    notes[session_id].update({"written": True, "written_at": now_utc(),
                              "fingerprint": fingerprint})
    _save_notes(paths, notes)


def read_compact_request(paths: Paths, session_id: str,
                         max_age_hours: int = COMPACT_NOTE_HOURS):
    """The note, only when it belongs to `session_id` and is recent; else None.

    An empty session id is no session: it would match any other note written
    without one. Garbage, a missing stamp or one from the future read as None,
    which is today's behaviour."""
    if not session_id:
        return None
    note = compact_notes(paths).get(session_id)
    if note is None or not _note_age_ok(note, max_age_hours):
        return None
    return note


# --- automatic handoff by context usage -----------------------------------

def _is_count(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def read_window(paths: Paths, session_id: str) -> dict:
    """What the context trigger remembers, cleaned field by field.

    `marks` (the largest context seen per model) outlive the session: they are
    what was learnt about the window. `fired`, `announced`, `warned` and
    `compact_at` (where Claude Code compacts, 0 when unknown) belong to ONE
    session and start over when the session changes -- a /clear asks again.

    `announced` maps a tier, as text, to when it was announced: the panel
    compares it with the handoff's date to show whichever is newer. Records
    written before it existed have none, and the panel keeps its old order."""
    data = read_json(paths.window)
    marks = data.get("marks")
    marks = ({k: v for k, v in marks.items() if isinstance(k, str) and _is_count(v) and v > 0}
             if isinstance(marks, dict) else {})
    state = {"session": session_id, "marks": marks, "fired": [], "announced": {},
             "warned": False, "compact_at": 0, "last": {}}
    if data.get("session") == session_id:
        fired = data.get("fired")
        if isinstance(fired, list):
            state["fired"] = sorted({n for n in fired if _is_count(n)})
        announced = data.get("announced")
        if isinstance(announced, dict):
            state["announced"] = {k: v for k, v in announced.items()
                                  if isinstance(k, str) and k.isdigit()
                                  and from_utc(v) is not None}
        state["warned"] = data.get("warned") is True
    if data.get("compact_session") == session_id and _is_count(data.get("compact_at")):
        state["compact_at"] = data["compact_at"]
    if isinstance(data.get("last"), dict):
        state["last"] = data["last"]
    return state


def save_window(paths: Paths, state: dict) -> None:
    write_json(paths.window, dict(state, compact_session=state.get("session")))


def note_compact_at(paths: Paths, session_id: str, tokens: int) -> None:
    """Record where Claude Code compacts this session and nothing else. The file
    may hold what ANOTHER session of the project already announced, and saving a
    whole state over it would make that session say it all again."""
    write_json(paths.window, dict(read_json(paths.window),
                                  compact_at=tokens, compact_session=session_id))


def stamp_announced(state: dict, tiers) -> None:
    """Record, in `state`, when each tier in `tiers` not yet stamped was
    announced. A tier keeps its first time: announcing 85 says nothing new
    about 65."""
    announced = dict(state.get("announced") or {})
    now = now_utc()
    for tier in tiers:
        announced.setdefault(str(tier), now)
    state["announced"] = announced


def last_announced(state: dict):
    """When the most recent of the session's fired tiers was announced, or None
    when none of them carries a time."""
    stamps = [from_utc(state.get("announced", {}).get(str(t))) for t in state.get("fired", [])]
    stamps = [s for s in stamps if s is not None]
    return max(stamps) if stamps else None
