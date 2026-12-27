# Changelog

## 0.7.0 — 2026-12-26

### Changed
- **Writing a handoff takes one model call.** The skill arrives with `context`
  already run, the body goes to `write --draft -` in the same command, and the turn
  ends by itself showing the receipt. The calls around the text were what could go
  without touching it: three real conversations, replayed from just before their
  `/baton`, went from 17.7, 21.3 and 33.6 s to 9.5, 15.6 and 17.3 s. Their bodies
  went from 2,568, 3,225 and 3,075 characters to 2,071, 3,640 and 3,313.
- **`Stop` hooks do not run for the turn that writes the handoff.** It ends from
  `PostToolBatch`. If one of yours runs on `Stop`, a terminal's "finished" notice for
  example, it stays quiet that time.
- **`commands/baton.md` is gone.** It only sent the model on to the skill. The skill
  is now the only entry point, and `/baton` and `/baton:baton` work as before.
- **baton repairs what it used to reject.** An optional section that says nothing is
  dropped, a repeated one is joined, and `continue` whose next step cites no file is
  written as `memory`; the receipt says so. The code can fix each of these, so the
  model does not write the body again.
- **The `.gitignore` line that is missing shows in the receipt.** It is there for the
  person, and baton asks git instead of reading one file.

### Added
- **The delivery names the files that are gone.** Those the handoff cites that were
  in its commit and are not on disk now, so the next session does not trust what it
  says about them. It names five and says how many more there are.
- **`write` takes the body from stdin**, with `--draft -` or when one arrives there
  and no draft is named. Only without a body does it write the saved draft, so an
  older one does not go out in place of the one just sent. On Windows it takes the
  flag.
- **Each handoff written with `/baton` is logged.** A `write` entry with its mode, size
  and seconds since `context`, so how long a handoff takes can be read later; the
  first one of a project has no time. One written at a compaction leaves its
  `post-compact` entry instead. `doctor` does not take `write` entries for a hook that
  ran.
- **`write --keep-going`**, for when something else comes after the handoff, since
  writing one now ends the turn. The request after a compaction uses it.

### Fixed
- **A handoff trimmed on the third attempt says so in the receipt.** How many lines of
  the required section are left and which sections were dropped, by name. The turn
  does not end there, so the model tells you. It is always `memory`: it has lost its
  next step.
- **A body refused or not written is kept in `draft.md`.** If its structure was wrong,
  it is fixed there without sending it again; if it did not fit, the trimmed one is
  sent whole.
- **A delivery is recorded once it is ready, not before.** A hook cut short would
  leave a session on record as holding a handoff it never got.

## 0.6.4 — 2026-12-21

### Fixed
- **baton and `agents-panel` drew two boxes instead of one, baton first.** Claude
  Code now asks each mod for its own row above the prompt and shows it to no
  other, so neither found the other's section to share a box with. Each mod now
  draws its section alone, and the box goes around them where Claude Code stacks
  the rows. It takes `agents-panel` 0.4.1; an earlier one keeps its own box, above
  baton's. Another mod's card (`clear-questions`) goes above the shared box.
- **A session could be told it had just been compacted when another one was.** The
  request to write the handoff after a compaction now goes only to the session that
  compacted, the one with the summary in its context, and each one is asked when
  two of them did. A session that has written its handoff since is not asked.
- **The third attempt at a handoff that does not fit almost never came.** The
  counter started over with every rewritten draft, so the trimmed handoff baton
  promises on the third failure was out of reach. It now counts the failures in a
  row, whatever the draft says, until a handoff is written or a new one begins.
- **The 60% notice held back what the user asked for.** It told the model not to
  start any new task, and announced an offer that never comes when the mod draws.
  It now says to finish the task in progress, start no other on its own, and do
  what the user asks.
- **Resuming a conversation repeated the handoff it already held**, with the
  instruction to greet and wait. baton now remembers which sessions received the
  current handoff, or wrote it, and does not send it to them again unless they
  compacted since.
  A project with others inside still gets it with the index.
- **A damaged count in `deliveries.json` kept every session without its handoff.**
  It now starts over.
- **A subagent's compaction is no longer taken for the session's.** Its summary
  could have replaced the project's handoff.

## 0.6.3 — 2026-12-21

### Fixed
- **A model newer than baton was measured against the wrong window.** baton
  looked the size up in a table of its own, and assumed 200k for a model that was
  not there: on Opus 5.6, 160k tokens of a 1M window read as 80% and the model was
  told to wrap up. The size now comes from Claude Code, which hands it to the
  hooks with the active model, so a new model needs no change here. The table
  stays only for a Claude Code that does not send it. `baton.py doctor` names the
  new source: `size from claude-code`.
- **baton asked after Claude Code had already compacted.** Claude Code may compact
  a 1M model near 400k, long before 65% of its window. The mod now asks Claude Code
  where it compacts and marks it on `Stop` and `PostToolBatch` (`baton_compact_at`),
  and the thresholds count on the way to that point when it comes first. The
  percentage shown is still the real one, and the notice, the band, the panel and
  `doctor` say where the compaction is. Where Claude Code compacts close to the end
  of the window, baton asks slightly earlier than before: at 63% of 1M, not 65%.

## 0.6.2 — 2026-11-03

### Fixed
- **The panel cut its texts with `…` and left no way to read the rest.** Every
  item, the header's line and the buttons were fitted to one row, which a panel
  beside the conversation is too narrow for. They now wrap, an item's lines under
  its words and not under its marker, and a handoff taller than the panel scrolls.
  The band above the prompt still keeps to its one row.

## 0.6.1 — 2026-10-25

### Fixed
- **The receipt showed above the prompt although the band was there.** On a
  Claude Team or Enterprise account, Claude Code seats a built-in plugin
  (`cc-plugin-sec-default`) above the others, and it may send `SessionStart` and
  `Stop` on past baton's mod: the payload then reached the Python hooks without
  the mod's mark, and they printed their own receipt and threshold notice beside
  the band. The mod now also tells the process itself, `BATON_MOD=terminal` in
  the environment every hook inherits, which no plugin above can skip; it counts
  under the terminal's REPL alone, so a `claude -p` started from there is not
  fooled. For the first start of a process (`startup` or `resume`), which comes
  before the mod can say anything, a project where the mod was confirmed in the
  last 14 days counts too (`.baton/local/mod-seen`); nowhere else, so a process
  where the mod did not load still gets its threshold notice. Claude Code's own
  dim line saying the hook was skipped is the engine's and stays.
- **`no handoff in this project` after a `cd` into a subfolder.** baton found the
  root from the shell's folder, so a `cd` into a subfolder that is a repo of its
  own (`.git`) moved it there: the band said there was no handoff, the `Stop`
  logged `project not enabled` and missed the context thresholds, and `/baton`
  would have written a handoff in the subfolder. The root is now found from the
  folder the session started in, while the shell's folder lies beneath it: the
  hooks read `CLAUDE_PROJECT_DIR`, the mod `$.session.root()` (passed as
  `panel --root`), and `/baton` the `BATON_PROJECT_DIR` that the SessionStart
  hook hands the Bash tool through `CLAUDE_ENV_FILE`. A nearer folder with a
  handoff of its own — a project below the root, a repo that uses baton itself —
  is still where the session stands, as before.
- **The band's buttons were missing most of the time.** It offered only the
  action of the moment, so with blockers left or a saved handoff it had none, and
  both meant opening the panel. Wherever there is a handoff, `[ Write handoff ]`
  and `[ New session ]` are now both there; the one of the moment goes first and
  is drawn as the main one.
- **The test suite read the HOME of whoever ran it.** A `~/.claude/baton.json`
  with a `language` changed what dozens of tests saw. The suite now runs with an
  empty HOME of its own and drops the session variables Claude Code sets.

## 0.6.0 — 2026-10-22

Claude Code now compacts a session that sits idle: close to an hour without
moving and past 200,000 tokens, it compacts just before the prompt cache expires,
so coming back does not re-read the whole conversation uncached. It saves tokens
and is worth keeping on. But with a 1M window it lands at 20–30% of the context,
long before baton's 65% threshold, so the handoff written with the conversation in
view was never asked for. On one real project the context never passed 48%, and
every handoff came out of a compaction summary, asked for after coming back. This
release writes the handoff at the moment of compacting, whatever started it, and
gives baton a band and a panel so it can be used with clicks.

### Added
- **The handoff is written right before any compaction** — idle, window full or
  `/compact`. A `PreCompact` hook asks the summarizer to append the handoff after
  its summary, between `<baton-handoff>` marks, with the sections, budget and
  mode rule of the `baton` skill; `PostCompact` writes that block through the same
  path as `/baton`, so the budget and the history apply. No extra model call: it
  comes out of the same request as the summary, with the cache warm. When it is
  written you see `baton: handoff ready. Type /clear to continue in a fresh
  session.`, and the `/clear` stays yours. It only happens where `/baton` would
  write without asking; anywhere else, or when the block does not come out, the
  compaction goes the old way: the summary is kept and the next turn asks for the
  handoff. When it wrote the active project's handoff, the `/clear` that follows
  carries on with that project — its handoff, not the index — once, within 12
  hours, and only while it is still the active one; any other fresh start forgets
  the active project as before.
- **The band**: a small box always visible above the prompt, titled `baton`, from
  a mod that ships inside the plugin. Its line says how the handoff stands —
  saved, ready after a compaction, open blockers, context past a threshold, none
  yet — and carries the action for the moment: `[ New session ]` runs `/clear`, `[ Write handoff ]` runs
  `/baton:baton`. No button has a key, so a digit typed into an empty prompt never
  presses one. Between a threshold and a handoff it shows whichever came last:
  writing the handoff after the warning settles it, and a threshold crossed after
  a compaction wrote the handoff replaces `✓ handoff ready`. `window.json` now
  records when each threshold was announced; a record without those times keeps
  the old order.
- **The panel**: what the receipt showed, whole. Blockers first, then the next
  step and the state; decisions and traps folded; when and how the handoff was
  written, its size and the current context. Other projects under the same root
  open in it, read-only, with a way back. It opens on its own at startup and
  after `/clear` when the handoff has blockers, beside the conversation from 144
  columns; narrower, it waits for a click. Without the mouse, `ctrl+x tab` gives
  the band the focus, `Tab` reaches baton's line and `Enter` opens the panel.
- **`display`** (`receipt` by default, or `panel`): who tells you what baton did.
  The mod marks the hooks' input itself when the session has a terminal, and that
  mark wins; `panel` covers the case where it does not arrive. Without the mod it
  costs you the receipt and the threshold ask.
- `baton.py panel --json`: everything the mod draws, from the same Python that
  reads the handoff for the hooks, so there is one parser, not two.

### Changed
- **A handoff written at compaction is always `memory`**, whatever the block asks
  for. Claude Code keeps the last answer verbatim and summarises what came before
  it, so the summarizer never sees how the turn ended. In testing, a block chose
  `continue` with a step that was already done; a new session would have repeated
  it. `memory` only waits for you.
- **After a compaction that wrote the handoff, nothing interrupts.** The next turn
  no longer asks for a handoff — it is written — and the compacted session no
  longer gets the old handoff injected on top of the summary carrying the new one.
- **With the mod in the terminal, the hooks step back**: no receipt at session
  start, no line after a compaction, and a threshold no longer interrupts the
  turn — the band shows it. The 60% warning to the model stays, and so does the
  ask after a compaction whose block did not come out. Without the mod, or on the
  desktop app, VS Code or mobile, everything works as in 0.5.1; the handoff at
  compaction works there too, because it uses plain hooks.
- **The README no longer says `PreCompact` is useless here.** A compaction has no
  model turn, but whatever `PreCompact` prints reaches the summarizer, which is a
  model with the conversation in front of it. That is the lever this release
  uses.
- **Next to `agents-panel`**: the space above the prompt is shared, and earlier
  versions of `agents-panel` gave it up whole when something was drawn under
  them, so depending on load order their box disappeared. `agents-panel` 0.3.0
  and baton share one box with a section each, both always visible — agents
  first, baton second, a dim rule between them — in either load order. A
  `clear-questions` card still comes first. baton's own box stays under that card
  only when `clear-questions` runs below baton; in the other order
  `clear-questions` 0.2.0 draws its card alone, and baton's box comes back once
  the question is answered.

### Fixed
- **An unexpected error after compacting showed up as raw JSON.** Claude Code
  prints `PostCompact` output as it is, never reading it as JSON, so baton's
  error message appeared on screen as `{"systemMessage": "baton: could not
  complete 'post-compact' …"}`. It is now one line of text in the configured
  language — English if even the language cannot be read — and the details stay
  in the log. The hook still exits 0, and the other events keep their message.

## 0.5.1 — 2026-09-25

### Fixed
- **After a turn that read images, the context was read blind.** baton looked
  for the latest answer in the last 256 KB of the transcript, and an image read
  leaves its result there as a single line of up to 1.4 MB: the answer sat just
  before it, out of reach, and baton logged "context unknown" and stayed quiet.
  The ask was delayed, not lost — a blind turn does not consume the threshold —
  but across 237 real transcripts it happened at 1.3% of the moments a hook
  runs, all of them in sessions that read screenshots. When the tail holds no
  answer it now grows four times over, up to 16 MB; the farthest answer seen was
  2 MB back. What is read is still parsed in memory for the same three numbers.

## 0.5.0 — 2026-09-25

Until now baton wrote the handoff when asked, or right after a compaction. By
then it was late: a compaction is the harness deciding by itself what survives of
the conversation, and it decides when the window is full, not when you are ready
to stop. This release gets there first.

### Added
- **The handoff is asked for when the context window fills up.** At 60% the
  model is told once, after a batch of tools, not to start a new task. At 65%,
  when the turn ends — the one moment no tool and no subagent is running — it is
  asked to **ask you**, in one line, whether to write the handoff, and it writes
  nothing until you answer. At 85%, if you carried on, it asks once more and the
  handoff is rewritten whole, because the one from 65% has aged. Every value is
  configurable under `context_window`; `confirm: false` skips the question.
- **How full the window is, read from the transcript.** Hooks receive no figure
  about the context, but every answer in the session transcript records the
  `usage` of its request, and the sum of its three input fields is the context
  that request occupied — the same sum the statusline paints. `output_tokens` is
  not part of it. Answers that measure zero are skipped: Claude Code writes
  "No response requested." as an assistant entry with every counter at zero, 30
  of them in one machine's transcripts, and reading one as the latest would say
  0%. The reading trails the statusline by one answer: Claude Code writes the
  transcript a step after its hooks run, which a real session showed — when the
  tool hooks fire, the answer that called the tool is not written yet. A few
  thousand tokens, nothing next to a threshold.
- **The window size, from the table Claude Code itself uses.** Extracted from
  2.1.282, with the model read from the transcript's identity entry, the only
  place the `[1m]` suffix survives. The frontier does not follow the family:
  within Opus it moves at 4.7, within Sonnet at 5 — a `claude-sonnet-5` session
  without a suffix really reached 295,549 tokens. A model newer than the table
  starts at 200k and is learnt: reaching N tokens proves the window holds at
  least N, so the size only goes up. The two `CLAUDE_CODE_*` window variables,
  the `autoCompactWindow` setting and `context_window.budget_tokens` win over the
  table.
- `doctor` prints the last reading, the size it used and where that size came
  from, so "why did it not ask me at 80%?" is one command away. Every turn's log
  entry carries the percentage.

### Changed
- **A promise in "What baton will never do" is withdrawn.** It read: *"a `Stop`
  that interrupts outside the moment right after a compaction"*. It described the
  mechanism when what it protected was the principle — never interrupt with work
  in flight — and a `Stop` at the end of a turn, before the compaction, keeps that
  principle. It now reads: *"a `Stop` that interrupts with work in flight, or
  twice at the same threshold"*. The promise about `PostToolUse` stands: the
  early warning uses `PostToolBatch`, once per batch, and never blocks.
- The reasoning "drafting at 70-80% is expensive and can trigger the compaction
  it pre-empts" is gone from the code and both READMEs. It held at 80% of a 200k
  window; at 65% of today's windows a handoff costs a few thousand tokens. What
  survives of it is the cap: no threshold above 95.
- The compaction request and the new one share one cooldown: what it protects is
  the person, not a mechanism. When both are due at once the compaction wins and
  the threshold stays available.

### Fixed
- A `pending.json` holding only the cooldown stamp counted as a pending
  compaction. Nothing wrote one before this release; the new request does, and
  the next turn would have asked for a compaction handoff with no compaction.
  Caught by a test before it shipped.

### Security
- **baton now reads the session transcript**: the last 256 KB, plus the first
  1 MB when the model's identity is not in the tail. It keeps three numbers and
  the model id; nothing the conversation says is kept, logged or sent anywhere.
  The format is Claude Code's internal one and will change — when baton does not
  understand it, it stays quiet rather than guess. Only a path is opened: an
  integer `transcript_path` would have been taken as a file descriptor, and
  closed.

## 0.4.7 — 2026-09-14

### Fixed
- **A wide terminal broke the shape the wrapping exists to build.** The hook does
  get `COLUMNS` on a real install — a local subprocess does not, which is why
  0.4.6 measured this wrong — so the lines grew to fill a 160-column window,
  overflowed the indent the harness prints them inside, and the TERMINAL wrapped
  the remainder to column zero, under nothing. The last word of a question
  appeared to be a heading of its own. The terminal's width can now only ever
  narrow the measure, never widen it past what is comfortable to read.

### Changed
- `receipt_lines` defaults to 12. It is a cap and not a target — a handoff with
  one thing left in it spends two lines whatever the cap says — so the old 8 cost
  nothing on a quiet handoff and, on a loud one, let a single verbose item crowd
  out the two questions behind it.

### Documentation
- Both READMEs describe what baton does rather than what changed in it: the
  repeat notice on a handoff delivered twice, and the minimal handoff baton
  writes itself after three failed attempts, were features with no documentation
  at all. A diagram that compared a case with "exactly as before", a config row
  that called a behaviour "the old one-liner", and a layer described as "one line
  on injection" when it is now a block, all named a past release instead of the
  present behaviour.

## 0.4.6 — 2026-09-14

0.4.5 shipped on a premise read off the binary and never checked against a real
terminal: that the harness reprints every line of a hook message with its own
`SessionStart:clear says:` prefix. It does not — only the first line carries it,
the rest come out indented and clean. The receipt had been squeezed to fit a
cost that was not there.

### Changed
- **Long items are wrapped, not cut.** The per-line cut at a fixed column landed
  mid-question on its first real use — "do I carry on with the heavy one, do the
  four light ones fir…" — which is the exact half-sentence the whole plugin
  exists to refuse, committed by the one part of it a person actually reads. The
  budget is now spent in whole items, like the document's own, and the items that
  did not fit are counted instead of chopped.
- **A shape a person can scan.** The section owns a line, each item keeps the
  author's own marker — they numbered the questions so an answer could name one —
  and a continuation hangs under the text it continues, so a marker at the left
  margin is visibly a new item rather than more of the last one. Emphasis markers
  no longer reach the terminal as literal asterisks.
- `receipt_lines` now means lines added under the first one, and defaults to 8.
  The old 5 was chosen to ration a prefix that never repeats.
- Both READMEs stated the prefix claim as fact. Corrected.

## 0.4.5 — 2026-09-14

Found by using it: open a session, type "let's carry on", and get back "context
loaded, what do you want to do?". The mode was right and the document was there.

### Added
- **The receipt shows what the session left behind.** The handoff goes to the
  model's context, so it never reaches the screen: the person who wrote it could
  not see what they had left without spending a turn asking for it back. It is
  extracted verbatim and cut on whole lines, never summarised, and which section
  it shows depends on what was left — blockers or unanswered questions first, a
  written next step if there are none, and otherwise the state, which always says
  what is still missing. `continue` mode leads with the next step. A root with
  several projects lists them with mode and age. New `receipt_lines` sets the
  budget, `0` restores the old single line.

  The second effect is the one that matters: the first message stops being "let's
  carry on" and becomes the decision. That also names the session in `/resume`,
  which is generated from the first message before any reply, and generated once
  — so every session that opened with "let's carry on" was called exactly that.

### Changed
- **Memory mode now knows what to do when told to carry on.** The instruction
  covered the moment before the user speaks and said nothing about the moment
  they do, so a "let's carry on" was read as still not having said anything, and
  the reply was another question. It now answers with what the document leaves
  open and asks which to take. Telling is not starting: the mode still forbids
  opening files and running commands.

### Fixed
- **A handoff in another language showed the git context as if it were the
  work.** Found the way the last six were: running the hook against a folder
  shaped like a real install, with the whole unit suite green. `extract_body`
  drops the git section by matching the CONFIGURED label, so a Spanish
  `## Contexto` survives an English session -- and the receipt showed the one
  part of the document the code wrote itself. Section labels are now matched
  across every installed language, which also means a Spanish `Bloqueos` is
  still recognised as blockers by an English config. A handoff travels inside a
  repo: whoever clones it does not share your config.
- **A section holding only invisible characters won the pick and printed an
  empty line**, hiding the section that actually had something in it. The
  emptiness test now runs through the same sanitising pass the receipt prints
  through, so what is tested and what is shown cannot disagree.
- **A project list longer than the receipt was cut in silence**, which reads as
  "these are all the projects there are".
- **The wrapper could push a full-budget handoff past the harness ceiling**, and
  the new paragraph above made it measurable: worst case — a handoff at 6,000
  characters, 400 days old, on another branch, with 1,234 commits on top and a
  repeat notice — left a deficit of 27 characters in Spanish. The handoff would
  have been trimmed, on whole lines and declared, but trimmed. Both instructions
  were tightened, and `tests/test_output.py` now pins the invariant so the next
  sentence anyone adds fails the suite instead of quietly eating the document.

## 0.4.4 — 2026-09-04

### Changed
- **`/baton` takes a note, not a grammar.** The argument hint advertised
  `[memory|continue] [project] [note]` while the skill said the command takes no
  arguments, and the README showed `/baton memory` as normal use, a hundred lines
  above "You never type arguments". The mode keyword was redundant with the
  note — "do not resume, just remember this" asks for the same thing in words —
  and `[project]` was never parsed at all. Anything after `/baton` is now a note;
  the mode stays the model's decision unless the note settles it.
- **A cold root says that a subfolder may be the target.** Traced from the way a
  factory root is actually used: session at the root, work on a subproject, a
  bare `/baton`. With no handoff and no project anywhere yet, `context` answered
  as if this were a plain repo and the handoff landed on the root in silence —
  which made the root a project, and the next `/baton` on another subfolder
  overwrote it. The one-handoff-for-two-projects failure, back in through the
  door marked "first time"; in the real install it had not bitten only because
  the first project was bootstrapped from inside its own folder. `context` now
  says so at a cold root, and the skill says what to do with it: the
  conversation decides whether there is a question, the user decides the answer,
  and a plain repo never hears about it. It still resolves to the root, so the
  first `/baton` in an ordinary repo is unchanged.

### Fixed
- The Spanish README documented `/baton memoria`, `/baton continuacion` and
  `baton.py ver`, none of which exist. The manual check for two projects in one
  folder said `/baton a` in both languages, an argument the command never read.

## 0.4.3 — 2026-09-03

### Changed
- **A session that ends waiting on the user now records the questions themselves,
  in the words they were asked** — not just the problem behind them. Found in a
  real handoff: the three pending product decisions were all there, numbered and
  explained, but as problems. The next session would re-ask them in its own
  words, and an answer already written against the original wording ("yes, but
  only if it is current") no longer says which question it answers. The budget
  was not the constraint — that handoff used 85 of its 120 lines. It was drafting
  guidance the skill did not give.

  This is guidance, not a rule the validator can enforce: it cannot tell a
  question recorded well from one recorded badly.

## 0.4.2 — 2026-09-03

Both of these came out of the second real run, minutes after 0.4.1 shipped.

### Fixed
- **`context` took `proyectos/radar` and `write` refused the very same string.**
  Writing the draft in between creates `.baton/`, a root marker, so the root had
  moved down onto that folder and the relative path named nothing any more. 0.4.1
  had covered the bare-name form of this and missed the path form. A key naming
  the root itself — its folder name, or any trailing slice of its path — now
  resolves, so one string means one folder across the whole sequence.

### Changed
- **A root with exactly one project no longer decides on its own.** 0.4.1 skipped
  the question there, reasoning there was nothing to choose between. There is:
  being the only project on disk is not evidence that THIS handoff is that
  project's. A session at the root, working on a folder that has no handoff yet,
  would have had its content written over the one project that does — the exact
  failure the design forbids, reintroduced by a convenience. The count never
  changes what is being decided, which is whose handoff gets replaced.
- The question now offers all three real answers — one of the listed projects,
  the root itself, or a folder with no handoff yet — instead of only the first.

## 0.4.1 — 2026-09-03

The first real run of 0.4.0, in a folder with two factory projects, failed four
different ways in one session. None of them was visible to the 288 unit tests
that were green at the time — the same lesson 0.3.1 taught, learned again.

### Fixed
- **`--project` only accepted a full relative path**, while the index and `load`
  both take a folder name. That contradiction is charged at the cold start, the
  one call where nothing exists yet to list as a hint, and it is what blocked the
  first real session.
- **A `/baton` with the session standing inside a subfolder claimed the root in
  silence.** That is how a `.baton/` ends up in a folder nobody wanted it in —
  and, worse, makes that folder a root with a document of its own forever. It now
  asks, once: afterwards the handoff exists and everything resolves on its own.
- **The flag stopped resolving halfway through the cold start.** Writing the draft
  creates `.baton/`, which is itself a root marker, so between `context` and
  `write` the root moved down to the very folder that had been named. A folder
  named by its own name now always resolves.
- **`context` refused a project `write` would have created**, so the cold start
  died on the first command of the skill, before there was even a draft path to
  answer with.

### Changed
- **One project and a root that is not one: no question.** There is nothing to
  choose between, and choosing among several is the only case where being wrong
  costs a handoff. The folder the session is standing in still wins over it —
  picking the only project while standing somewhere else is the same failure in
  reverse.
- The messages that stop a command are written as instructions to the model, not
  to the person: ask the user in one line, then pass the flag yourself. **Nobody
  should have to type `--project`.** Arguments were always an override; now the
  skill, the command and both READMEs say so.

## 0.4.0 — 2026-09-03

### Added
- **Roots that hold several projects.** Opening a session at a folder that
  *contains* projects — a client folder, a software factory, a monorepo — used to
  make them share one handoff: a single 6,000-character budget for two unrelated
  bodies of work, and an injection about the wrong project half the time. A
  project is now any folder under the root with its own `.baton/HANDOFF.md`,
  discovered by scanning rather than declared anywhere: the same rule that
  already decides whether a project is enabled, applied one level down.
- **An index instead of a document** when the root holds several. It says which
  projects exist, in what mode and how old, and grants nothing: receiving a list
  of what exists is not receiving context, let alone authorisation to work.
- **`baton.py load <name>`** delivers one project's handoff — same wrapper, same
  freshness, same repeat notice, same trim as the hook — and marks it as the
  session's active project. A bare `/baton` then writes there.
- **`--project` on `context`, `write` and `show`**, which is also how a project
  gets its first handoff. The folder must already exist: baton creates `.baton/`
  inside one, never the project folder itself, so a typo cannot found a project
  in a directory nobody made.
- **`discovery` config**, read only from the root because it describes the shape
  of the tree, not a project. Depth 2 by default; deeper is a decision, since the
  scan runs on every session start of every project on the machine.
- `doctor` reports how deep it looked, what it found, whether the scan hit its
  cap, and which project is active — so "my project does not show up" is never a
  mystery.

### Changed
- The activation lives exactly one session: a fresh start (`startup`, `clear`)
  clears it, a continuation (`compact`, `resume`, `fork`) keeps it. Clearing on
  compaction would drop the target exactly when the automatic cycle is about to
  ask for the handoff.
- With several projects and none active, `write` lists them and stops instead of
  guessing. The conversation is never used to infer the target: in a session that
  touched two projects, guessing wrong overwrites a good handoff.
- The `Stop` hook only interrupts when there is a resolvable target. A session
  that never loaded a project in a root with no document of its own gets silence,
  not a question the hook cannot answer on its own.
- Config chains global → root → subproject, so a global `language` keeps applying
  without being repeated in every project folder.

A single-project install behaves exactly as before, and that is a test rather
than a hope: `test_hook_session_start`, `test_auto_cycle` and `test_cli` pass
untouched.

## 0.3.2 — 2026-09-03

### Added
- **A section on checking your install actually works**, in both READMEs: the
  hook fires, memory mode, the canary, and the automatic cycle. These are the
  checks that caught the 0.3.1 freshness bug, which 211 unit tests had missed.
  Undocumented, whoever installs baton has no way to tell a working install from
  a silently broken one.
- The measured contrast that justifies the design: a real compaction summary of
  **12,780 bytes** against a 6,000-character budget, distilled to a 45-line
  handoff and 2,763 characters injected.

### Fixed
- The two READMEs claimed 200 and 187 tests while the suite ran 214 — three
  numbers for one fact, with the translations drifted apart. A test now counts
  the suite and asserts the figure in every badge and body line of both files, so
  the claim cannot go stale again.

## 0.3.1 — 2026-09-03

### Fixed
- The freshness notice fired for baton's own commits. Committing the handoff --
  which the design tells you to do -- produced the self-contradicting "1 new
  commits and 0 changed files" on the next session. Since it happened on every
  single handoff, the notice would have fired always, and a notice that always
  fires is one the model learns to ignore. Commits touching nothing outside
  `.baton/` no longer count.

Found by running the manual acceptance tests on a real install, which is exactly
what they are for.

## 0.3.0 — 2026-09-03

Internationalisation. Breaking change: config keys, mode values and file names
are now in English.

### Changed
- **Config keys are English**: `limits.lines` / `limits.characters` /
  `limits.tokens`, `document`, `history_max`, `inject_on`, `cooldown_minutes`,
  `receipt`. They are a machine interface, and whoever types them should not need
  to speak another language. An old Spanish key now gets a warning pointing at
  the new one instead of an unhelpful "unknown key".
- **Mode values are English**: `continue` and `memory`. The enum stays English in
  every language, so the frontmatter can be parsed the same way everywhere.
- **The document is `.baton/HANDOFF.md`**, and the state files under
  `.baton/local/` follow (`draft.md`, `deliveries.json`, `log.jsonl`, …).
- Subcommands: `context`, `write`, `show`, `doctor`.
- Code, comments and tests are in English.

### Added
- **`language` setting**, `en` by default, with `es` included. It changes
  everything a human reads — section headings, error messages and the
  instructions injected into the model — while the keys stay English. Adding a
  language is one JSON file in `templates/`.
- `README.md` in English and `README.es.md` in Spanish, both with diagrams.
- A check that both language files carry exactly the same keys: an incomplete
  translation would otherwise fail at runtime, inside a hook.

### Migration
There are no installs to migrate yet. If you have a `.baton/TRASPASO.md`, rename
it to `.baton/HANDOFF.md` and translate the config keys.

## 0.2.1 — 2026-09-03

### Fixed
- A state file holding valid JSON that was not an object (a list, for instance)
  propagated `AttributeError` to the hook.
- A non-textual `last_request` in the pending flag raised `TypeError`, which was
  not caught.

Both broke the central guarantee — the hook always exits 0 — and now have
regression tests that fail against the previous code.

### Changed
- Simplification pass: reading and writing state files, collision-free naming and
  UTC date formatting were unified. `snapshot()` split into three. Unreachable
  code and unused parameters removed. No visible behaviour change.

## 0.2.0 — 2026-09-03

First version with the full cycle working end to end: `/baton` writes, the
automatic cycle (`PostCompact` + `Stop`) keeps it up to date, and `SessionStart`
injects it with its mode and its freshness notice.

## 0.1.0 — 2026-09-03

Installable skeleton: manifests, the three hooks registered, `doctor` and the log
that proves the hook fired.
