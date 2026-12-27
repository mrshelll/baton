---
name: baton
description: Use when the user wants to hand context off to a new Claude Code session - "write the handoff", "/baton", "I'm running out of context", "let's start a fresh session", "save where we are", "wrap this up, we continue tomorrow". Writes a size-capped handoff document that the next session receives automatically.
argument-hint: "[optional note]"
user-invocable: true
allowed-tools: Bash, Read, Edit, Glob, Grep
---

# Writing the handoff

You write **the body only**, in one Bash command. The code adds the frontmatter, date, branch, commit
and changed files.

Note from the user, if any (what to capture, which mode; never flags): $ARGUMENTS

## 1. Read the context

!`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/baton.py" context --inject`

That is the budget and the section names. If baton's output is not there, run
`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/baton.py" context`. If it tells you to ask the user where this
handoff goes, read "Which project" first.

## 2. Pick the mode

If the user's note asks for a mode, that is their decision: use it.

Choose `continue` **only** if you can answer yes to all three:

1. Is there a concrete task, already started, unfinished?
2. Can you name the next step in one imperative sentence with a file and a line?
3. Does the user expect you to resume it **without asking them anything first**?

If any answer is no, or if you are unsure: `memory`. No exceptions.

`memory` is not the consolation prize, it is right almost always: the work finished, it was an
exploration with no open task, or the user said "stop here". Over-choosing `continue` makes the next
session start on its own and touch work nobody asked for.

## 3. Decide what goes in

Sections, in this order. The table names them in English: write each heading exactly as the context
printed it. Only the first is required; leave out any that does not apply.

| Section | What goes in | What does not |
|---|---|---|
| `State` | What is done and what is not, with concrete paths | Narrating the session |
| `Decisions and why` | One line per decision: "what — why" | The what without the why |
| `Blockers` | What prevents progress and what it depends on, **questions to the user in the words you asked them** | Difficulties already solved |
| `Next step` | One imperative sentence with file and line | A list of options |
| `Traps` | What cost you time and would cost it again | The obvious parts of the language |

**If the session ended waiting on the user, write the questions themselves**, in the words you put
them, not the problem behind them. The answer comes back keyed to how you asked: reworded, "yes, but
only if it is current" no longer says which one it answers. Number them if there are several. This is
the one case where quoting yourself is worth the lines.

**The first lines are what the person sees.** When the next session starts, baton prints the top of
`Blockers`, or of `Next step`, or of `State`, whichever the document has. Put the thing that needs a
decision on the first line of its section, no preamble.

What earns the budget:

- **The why behind decisions.** The *what* is in the code and in git; the *why* is nowhere and dies
  when the session closes.
- **Concrete paths and lines**, not descriptions ("`src/pay.ts:214`", not "the payments module").
- **What you cannot deduce by reading the repo.** If 30 seconds of reading the code recovers it, leave
  it out.

## 4. Write it

One Bash call in the foreground and no other tool:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/baton.py" write --mode <memory|continue> --draft - <<'BATON_DRAFT'
## <section name from the context>
<its content>
BATON_DRAFT
```

Backticks and `$` stay literal. No pipe, no redirection, nothing chained: baton ends the turn when it
sees the receipt in the output.

Add `--keep-going` only if the user asked for something afterwards, or baton's request says so.

By exit code:

- **0, written.** baton shows the receipt: add nothing. With `--keep-going`, go on with what was
  asked. If the turn goes on without it, one line at most and stop.
- **1, does not fit.** Trim and send the whole body again with the command above, `--draft -` and
  heredoc included. After two rejections **do not rewrite shorter: delete a whole section**.
  Shortening sentences does not save 27 lines; deleting `Traps` does.
- **2, wrong structure.** If the message gives the draft's path, `Read` it, fix what the error says
  with `Edit`, and repeat `write` without `--draft -` or the heredoc. If it gives none, send the body
  again with the command above. Do not trim.
- **3, environment.** Stop and tell the user; do not retry. The body is safe if the message says so.

## Which project

baton finds the target on disk: the project loaded this session with `baton.py load <name>`, else the
one the session stands in. Two cases need the user, in ONE short line, before you write:

- **Neither settles it**: baton stops and says what to ask.
- **A root with no handoff and no project yet**: baton takes the root, which on disk looks like an
  ordinary repo on its first `/baton`. If this session's work belonged to a subfolder, ask: that
  folder, or the root? In an ordinary repo there is nothing to ask.

Then pass the answer yourself: `context --project <name>` first, for its budget and sections, and the
same value to every `write`. A folder name is enough, `.` is the root, and a folder with no handoff
yet is accepted: that is how it gets its first.

The conversation tells you whether there is a question, never where to write. Do not work the answer
out from which files the session touched: guessing wrong overwrites a good handoff. Never ask the
user to type the flag.

## When baton asks you

- **After a compaction.** The summary in your context is your best material: **distil it, do not copy
  it**. Pass `--keep-going`.
- **Because the context window is filling up.** The material is the conversation itself, still whole.
  If told to ask first, ask in **one** line and write nothing until the user answers. A handoff
  already written in this session has aged: rewrite it whole.
