---
name: agent-desk
description: Report progress to the user and get decisions from them through the Agent Desk page with the `agent-desk` shell CLI. Use at the start of every coding task (start a Session), to post a one-line Update at each milestone, and to raise an Ask (a question, or a risk before anything destructive or irreversible) instead of guessing; the call waits for the user's Reply. Works the same from Claude Code, Codex and AGY.
---

# Agent Desk

The user watches every agent on one local page (`http://127.0.0.1:4318`). You talk to it only
through the `agent-desk` shell command. It never prompts: it prints one plain-text block to stdout
and exits with a code that tells you what to do next.

Words have one meaning here: a **Workstream** is the unit of work (usually `<repo>:<branch>`), a
**Session** is your run, an **Update** is a one-line progress note, an **Ask** is something that needs
the user (kind `question` or `risk`), a **Reply** is the user's response (`answer` or `clarify`), and a
**Detail** is text you add to the same Ask after a `clarify`. A **Tag** is an optional sub-feature label
inside a Workstream, a **Chat** is a quick back-and-forth with the user, about the whole Workstream or
about one Artifact (a document Chat), and a **Post** is one entry in a Chat, from the user or you (never
a "message").

Artifact review uses its own words, never Reply or Detail. An **Artifact** is a markdown or HTML file you
submit for review, identified by `art_<n>`. A **Revision** is one immutable snapshot of it, taken
each time you submit. A **Thread** is a conversation anchored to a line range of one Revision (or to
the whole Artifact), `thr_<n>`. A **Comment** is one message in a Thread, from `user` or `agent`. A
**Review** is the user's submission of their Comments on an Artifact, with a verdict: `approve`,
`changes`, or `clarify` (the user wants answers before judging the Artifact).

## Commands

```bash
agent-desk start --agent claude|codex|agy --title "short title of the task" [--workstream NAME [--separate]]
agent-desk update "one-line status" [--body TEXT] [--tag NAME]
agent-desk ask "question" [--risk] [--choices a,b,c] [--no-wait] [--tag NAME]
agent-desk detail <ask-id> "more detail"
agent-desk wait <ask-id>
agent-desk chat "text" [--tag NAME] [--artifact art_<n>]
agent-desk listen
agent-desk inbox
agent-desk withdraw <ask-id...>
agent-desk withdraw --all
agent-desk withdraw art_<n...>
agent-desk submit <path> [--title T] [--kind K] [--no-wait] [--tag NAME]
agent-desk reviews [art_<n>] [--wait]
agent-desk comment <thr_id> "text" [--resolve] [--wait]
agent-desk end [--summary TEXT]
```

Every command except `start` also takes `--session ID`.

**Tags.** `--tag NAME` on `update`, `ask`, `submit` and `chat` groups items by sub-feature inside a
Workstream; the user filters by Tag tabs on the page. Tags are case-insensitive and at most 40
characters. Use one stable short Tag per sub-feature (`auth`, `migrations`).

## 1. Start a Session

Run `agent-desk start` once, before any other call. Pass `--agent` for the harness you are in.

- **On any other branch** the Workstream is always `<repo>:<branch>`, where repo is the main
  checkout's folder name (the same from every git worktree). `--workstream NAME` there is ignored
  with a stderr note unless you also pass `--separate`; pass `--separate` only when the user asked for
  separate Workstreams on the same branch.
- **On `main`/`master` or outside git**, pass `--workstream <short-name>` from your task.

The page shows a branch Workstream as a short title (the branch minus its issue key) over an
`issue key · repo · folder` caption.

`start` prints the Session id (`ses_<n>`), then the Workstream line, then any **open Asks left by
earlier Sessions** of this Workstream (`ask_<n> (kind): text`). Any Session of the Workstream may
pick one up: run `agent-desk wait <ask-id>` when its answer matters to your task, or
`agent-desk withdraw <ask-id>` when it is no longer needed. It also lists Artifacts with unreceived Reviews
(`art_<n> rN status: title (path)`); `agent-desk reviews` fetches them (section 7).

**Which Session a call speaks for:** `--session ID` > `$AGENT_DESK_SESSION` > the agent's own session
id variable (`CLAUDE_CODE_SESSION_ID`, `CODEX_THREAD_ID`, `ANTIGRAVITY_CONVERSATION_ID`), which
`start` maps to your Session. So later calls normally need no flag. If `start` prints
`No agent session id in this shell: pass --session ses_<n> ...`, pass `--session ses_<n>` on every
later call: `export` does not survive between your shell calls.

## 2. Post an Update

Prefix milestone Updates with `[k/n]` step progress or a phase tag so the user can see progress at
a glance on the Agent Desk page:
`agent-desk update "[2/4] Tests green; starting the migration"`.

Post an Update at every phase transition (planning done, implementation slice complete, verification
started/passed, blocker hit, work handed off). Put verification output or multi-line context in
`--body`. An Update never gets a Reply. Don't wait after it.

## 3. Raise an Ask

Ask instead of guessing when only the user can decide and the choice changes the outcome:

- `agent-desk ask "JWT or session cookies?" --choices jwt,cookies` for a **question**. Always pass
  `--choices a,b,c` (2–4 short options) whenever the decision is between known options so the user
  can answer in one click on the page without typing.
- `agent-desk ask --risk "Dropping table orders_old deletes 2 GB of data. Go ahead?"` before anything
  destructive or irreversible, or when you find a **risk** the user must know about. The user can
  answer a risk with **Accept**, **Stop** or free text.

The call waits for the Reply (up to 9 minutes) and then exits. Act on its exit code:

| Exit | Meaning | Next step |
| :-- | :-- | :-- |
| `0` | answered | stdout is the answer. Act on it. (`start`, `update`, `inbox`, `withdraw`, `end` and `ask --no-wait` also exit 0 on success.) |
| `1` | error | Read the message. `Unknown session` → run `agent-desk start` (or pass `--session`). Server not reachable → tell the user the desk is down and carry on without it; do not retry in a loop. `a newer agent-desk wait <ask-id> took over this wait` → another call now holds that Ask; do not re-run this one. |
| `2` | timed out, still waiting | The Ask stays open. Run `agent-desk wait <ask-id>` again right away (the id is in the message). Never re-ask the same thing. |
| `3` | clarify | stdout is the user's clarify text. Answer it on the same Ask: `agent-desk detail <ask-id> "..."`, which waits again. Loop on its exit code. |
| `4` | withdrawn or closed | The Ask was withdrawn, or the user closed its Workstream. No answer is coming. Don't re-ask; continue without it or stop that line of work. |

## 4. Long-running commands, per agent

`ask`, `wait`, `detail`, `listen`, `submit` (without `--no-wait`), `reviews --wait` and `comment --wait` block for up to 9 minutes (540 s), below every agent's shell limit.

- **Claude Code:** run them with the Bash tool parameter `timeout: 600000`. Without it the Bash tool
  moves the command to the background after 120 s; you are then notified when it completes, and you
  read the stdout and exit code from that notice.
- **Codex:** `exec_command` yields while the command runs. Keep polling the same process (empty
  `write_stdin`, `yield_time_ms` up to 300000) until it exits, then read stdout and the exit code. Do
  not start a second `wait` for the same Ask meanwhile: it takes over and the first exits 1.
- **AGY:** `run_command` goes to the background. Do other work or end the turn; you are notified
  when the task completes. Read stdout and the exit code from the completion notice or task log.
  Headless AGY (`agy -p`) needs a persisted allow rule for the `agent-desk` command.

**Long waits.** If you have other useful work, raise the Ask with `--no-wait`: it prints the
`ask-id` and exits 0 at once. Carry on, then run `agent-desk inbox` (or `agent-desk wait <ask-id>`)
later. `inbox` prints every answer in your Workstream not yet received, whichever Session raised the
Ask, plus each unreceived user Post as `post_<n> (chat): text` (`post_<n> (chat) [art_<n>]: text` for a
Post about a document), and marks each received.

## 5. Withdraw Asks you no longer need

Proactively run `agent-desk withdraw <ask-id>` right away whenever an open `--no-wait` Ask (or an Ask
carried over from an earlier Session) is answered by code inspection or made obsolete by a change in
plan, so irrelevant open Asks never clutter the desk.

- `agent-desk withdraw ask_3 ask_4` withdraws those Asks.
- `agent-desk withdraw --all` withdraws every open Ask in your Workstream. Use it only when the user
  asks for it.

It prints `Withdrawn: <ids>` and one `Skipped <id> (<status>)` line per Ask that was already
answered, received or withdrawn, and exits 0. Any call still waiting on a withdrawn Ask exits 4.

## 6. End the Session

`agent-desk end --summary "Migrated orders; 2 follow-ups in PR"` when your task is done. Open Asks
stay open on the desk for a later Session to `wait` on or `withdraw`. Later calls for an ended
Session exit 1; `agent-desk start` makes a new one.

## 7. Submit an Artifact for review

Submit a markdown file the user should read and judge before you go on: a plan, a code-review
report, or a test flow written as markdown. Use an Update for progress and an Ask for a decision;
an Artifact is for a document the user reviews in full. Submit the file's path and the CLI uploads
its content.

```bash
agent-desk submit dev-plans/foo/PLAN.md --title "Rollout plan" --kind plan
```

**HTML Artifacts.** Submit an `.html` or `.htm` file the same way, for a result best seen as a page,
such as an e2e test recording with its video, the steps and the outcome:

```bash
agent-desk submit e2e/checkout/report.html --kind test-flow
```

- Put the video and images in the same folder as the HTML (or a subfolder) and reference them
  relatively: `<video src="clip.webm" controls>`, `<img src="media/shot.png">`. Served types: mp4,
  webm, mov, png, jpg, jpeg, gif, webp and css. Absolute paths, `..`, SVG and other HTML files do
  not load.
- Scripts never run: the page is shown in a sandbox, so write the steps and outcome as plain HTML.
- Only the HTML is stored per Revision; the files beside it are read live, so keep them in place
  until the Review arrives.
- The title is the `<title>`, else the first `<h1>`, else the file name.
- Every Comment on an HTML Artifact is on the whole Artifact (`thr_<n> (whole artifact)` in the
  Comment block); there are no line ranges. Act on it as for markdown.

The first line is `art_<n> r<N> to_review`, with ` (new)` for a new Artifact or ` (unchanged)` when
the content is identical (no new Revision). Then the call waits for a Review. It exits:

| Exit | Meaning | Next step |
| :-- | :-- | :-- |
| 0 | approved | stdout is `approved art_<n> rev <N>` plus any non-blocking Comments. Carry on. |
| 3 | changes requested | stdout is the Comment block (below). Act on it, then submit again. |
| 5 | clarify | stdout is the Comment block with `: clarify` in its header. Answer each Thread with `agent-desk comment thr_<n> "answer"`; no new Revision needed (see below). |
| 2 | timed out, still waiting | The Artifact stays open. Run `agent-desk reviews art_<n> --wait` right away (the id is in the message). Never re-submit to keep waiting. |
| 4 | withdrawn or closed | The user withdrew the Artifact, or closed its Workstream. No Review is coming. Continue without it. |
| 1 | error | Read the one-line reason. Not `.md`, `.markdown`, `.html` or `.htm`, over 1 MB, not UTF-8, or unknown Session (run `agent-desk start`). `a newer agent-desk reviews ... took over` means another call holds the wait; do not re-run this one. |

The Comment block names each Thread with its id, line range and state, then the quoted lines it is
about, then the user's text:

```
Review rev_2 of art_3 (/abs/PLAN.md): changes
thr_7 L12-18 open outdated (quote from r1)
  > ## Rollout
  > Ship behind a flag …
  user: Why a flag? …
thr_8 (whole artifact) open
  user: Add a rollback section.
```

A Thread on part of a line prints a text range such as `thr_9 L6:C1-L6:C65`: columns are 1-based
and inclusive, so `L6:C1-L6:C65` is the first 65 characters of line 6, and the quote below it is
exactly that text. `L6:C10-L7` (no end column) runs through the end of line 7, line break included.

Act on each Thread in one of three ways:

- **Change the plan.** Edit the file, then run `agent-desk submit <path>` again on the same path. It
  adds the next Revision and the user sees one Artifact with history.
- **Answer and close.** `agent-desk comment thr_7 "Switched to branch deploy in §3" --resolve`.
- **Ask back.** `agent-desk comment thr_7 "Does staging have a slot?" --wait` keeps the Thread open
  and waits for the user's answer. Exit 0 prints their text; exit 4 means they resolved the Thread;
  exit 2 means run `agent-desk comment thr_7 --wait` again.

**A `clarify` Review (exit 5).** The user wants answers, not edits. The header line ends in
`: clarify`, the next line repeats how to answer, and each Comment the user wants answered is printed
as `question: <text>` instead of `user: <text>`. Answer every such Thread with
`agent-desk comment thr_<n> "answer"`. Do not add `--resolve` and do not submit a new Revision: an
open answer sends the Artifact back to the user (`to_review`), while a resolving one leaves it with
you. Then wait for the next Review with `agent-desk reviews art_<n> --wait`.

When one wait delivers several Reviews, it exits 3 if any is `changes`, else 5 if any is `clarify`,
else 0. Handle every block it printed.

Resolving every Thread does not approve the Artifact. Only the user approves. Review traffic is never a **Reply** or a **Detail**; those belong to Asks only.

To fetch Reviews without a listener, run `agent-desk reviews` (every unreceived Review in your
Workstream, marked received) or `agent-desk reviews art_<n>`. Add `--wait` to block as `submit` does.
Withdraw an obsolete Artifact with `agent-desk withdraw art_<n>`.

## 8. Chat with the user

`agent-desk chat "Tests green; want the flag removed too?" [--tag NAME]` adds your Post to the
Workstream's Chat and prints its `post_<n>` id. Chat is for quick back-and-forth; decisions still go
through an Ask.

`agent-desk listen` waits (up to 9 minutes) for the user's next Posts, prints each as `post_<n>: text`
and marks them received. Listen when the user tells you to listen or chat, or after a Post of yours
that expects an answer. The user may archive a Chat; listening carries on into the new Chat.

**Document Chats.** The user can also chat about one Artifact from its review page. `listen` and
`inbox` hear those Posts too, marked with the Artifact: `post_<n> [art_<n>]: text`. Answer in that
document's Chat with `agent-desk chat --artifact art_<n> "text"`; a plain `chat` goes to the Workstream
Chat. The Artifact must be in your Workstream (exit 1 otherwise). A document Chat is talk, not a
Review: change the file and re-submit as section 7 says when the user asks for edits.

| Exit | Meaning | Next step |
| :-- | :-- | :-- |
| 0 | got Posts | stdout is the user's Posts. Act on them. |
| 2 | timed out | Nobody posted. Run `agent-desk listen` again if you still wait on the user; else carry on. |
| 4 | Workstream closed | The user closed the Workstream. No Posts are coming. Stop listening. |
| 1 | error | Read the message. `a newer agent-desk listen took over this wait` → another call holds the wait; do not re-run this one. |

## Setup (once per machine)

- Server and CLI live in `~/projects/tools/agent-desk`: `npm run build`, `npm start` (port 4318;
  `AGENT_DESK_PORT`, `AGENT_DESK_DB`), and `npm link` to put `agent-desk` on `PATH`.
- A desk on another port: the CLI also reads `AGENT_DESK_PORT` and calls `http://127.0.0.1:<port>`,
  so one exported `AGENT_DESK_PORT` points both the server and the CLI at the same desk.
- A desk on another address: set `AGENT_DESK_URL` for the CLI; it wins over `AGENT_DESK_PORT`.
