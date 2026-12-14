# GRAFT v0.9.0 architecture

[English guide](../README.md) · [Hướng dẫn tiếng Việt](../README.vi.md) · [Source tree](../Template/.graft/)

GRAFT installs a Python application inside the project's `.graft/` directory. The web model proposes actions in text. The local session owns the project state, validates replies, requests command approval, and records outcomes. The project root is the parent of the installed `.graft/` directory, regardless of the shell's current directory.

## One interactive turn

A **task** starts with an operator request. A **turn** is one numbered iteration of the task loop. A **chat** is a provider conversation. A task can span several chats, and a recovery attempt can repeat an exchange within the same turn.

```mermaid
sequenceDiagram
    participant U as Operator
    participant R as repl.py
    participant W as work.py
    participant S as session.py
    participant D as Driver
    participant P as Project
    U->>R: Enter a task
    R->>W: Start Job with TaskControl
    W->>S: run_session
    S->>P: Resolve references and set ANCHOR
    loop Until completion, cancellation or turn limit
        S->>P: Refresh context and obtain previous results
        S->>D: Send prompt and any first-turn images
        D-->>S: Return provider reply
        S->>S: Parse actions and validate handoff
        opt RUN needs approval or ASK needs an answer
            S->>W: Queue a ConsoleBroker request
            U->>R: Enter decision or answer
            R->>W: Route input to pending request
            W-->>S: Resume the waiting operation
        end
        S->>P: Apply actions, verify changes and update state
        S->>P: Write turn journal and record outcome
    end
    S-->>W: Return exit status
    W-->>U: Report completion
```

1. **Entry.** [`graft.py`](../Template/.graft/graft.py) checks Windows support, parses arguments, and builds the browser manager. Without a subcommand it starts the shell. The `run` subcommand invokes the session directly. Mode and provider options persist through [`config.py`](../Template/.graft/core/config.py). Turn limits and `--afk` can override settings for one invocation.
2. **Dispatch.** [`repl.py`](../Template/.graft/core/repl.py) first gives pending requests a chance to consume the line. It then handles operator commands or starts the main task. A side question (`/btw`) and a direct command (`/run`) have separate job slots. The side chat returns prose without applying protocol actions or updating project state.
3. **Coordination.** [`work.py`](../Template/.graft/core/work.py) runs each `Job` in a thread. `ConsoleBroker` routes clipboard requests, questions, and approvals through one input reader. `TaskControl` supports cooperative checkpoints, cancellation, and a clock that accounts for pauses. `/steer` queues text for the next turn. Pausing does not suspend a shell process already running.
4. **Exchange.** [`session.py`](../Template/.graft/core/session.py) resolves explicit file and image references, writes the active target, and selects a driver. `_run_turns` checks the task limit, consumes queued guidance, and builds a prompt from state, request, and previous reports. `_exchange` coordinates clipboard or browser access. Changing mode or provider can cause driver selection to run again.
5. **Execution.** The session validates the reply and state updates before applying actions in order. It runs optional verification after successful file changes, evaluates completion, records chat history, and writes the turn journal. Unresolved verification failures travel with subsequent results. A failed action does not roll back preceding successful actions.

## Browser and clipboard drivers

| Component | Responsibility |
| --- | --- |
| [`semi.py`](../Template/.graft/drivers/semi.py) | Sends the prompt to `clip.exe` and reads the copied reply through Windows PowerShell. Empty replies and an unchanged prompt trigger another request. Images require manual attachment. A UTF-8 mock response can replace clipboard exchange in tests. |
| [`browser.py`](../Template/.graft/drivers/browser.py) | Connects to a configured local CDP port or launches Edge with its own profile. The default endpoint is `127.0.0.1:9222`. GRAFT tracks the process it started for window management and shutdown. |
| [`cdp.py`](../Template/.graft/drivers/cdp.py) | Discovers targets over loopback HTTP and exchanges CDP messages over WebSocket using the standard library. It verifies the debugger host, port, path, and page ID. |
| [`auto.py`](../Template/.graft/drivers/auto.py) | Owns the page connection, navigation, evaluation deadlines, and failure diagnosis. Candidate selection favors a usable existing conversation. Side-chat targets are excluded from normal selection. |
| [`submission.py`](../Template/.graft/drivers/submission.py) | Captures the pre-send baseline, prepares the editor, inserts the prompt in chunks of up to 3,000 characters, and checks that submission succeeded. ChatGPT checks draft retention and looks for signs of a submitted turn before retrying. |
| [`responses.py`](../Template/.graft/drivers/responses.py) | Polls the DOM, handles provider notices, and distinguishes a new answer from the baseline. ChatGPT checks reply identity and consecutive idle snapshots. Gemini waits for fresh, stable text. |

[`selectors.py`](../Template/.graft/drivers/selectors.py) holds the CSS selectors. [`dom_scripts.py`](../Template/.graft/drivers/dom_scripts.py) loads and caches UTF-8 fragments from [`drivers/dom/`](../Template/.graft/drivers/dom/). Composer and provider UI helpers assemble the fragments. The evaluation wrapper checks HTTPS and the provider hostname before running a page action. Python serializes the selector map and prompt as JSON arguments.

A connection failure can trigger clipboard fallback. An ambiguous submission raises `AutoTurnError` to avoid sending the same prompt again through another channel. A full ChatGPT context or a blocked send in an existing chat can cause one recovery rotation within a turn. The session rebuilds the prompt from current state after navigation. A rate limit stops the exchange and suggests switching provider or waiting.

## Protocol and invariants

[`rules_spec.py`](../Template/.graft/core/rules_spec.py) defines the model-facing workflow and complete examples. [`parser.py`](../Template/.graft/core/parser.py) converts a reply to an ordered list of actions. The model is asked for one four-backtick `text` block. The parser tolerates missing outer framing and some browser formatting differences. The target is 200 lines, with a hard limit of 600 including fences.

| Stage | Invariant |
| --- | --- |
| Inspect | `TREE` defaults to depth 2. `READ` accepts files up to 200 lines. `SLICE` uses one-based inclusive ranges up to 200 lines. `TAIL` defaults to 50 and allows 1–200. `FIND` evaluates a regular expression. |
| Edit | `WRITE` replaces a file. Each `PATCH` hunk uses `<<<SEARCH`, `===`, and `>>>` on separate lines. The search text must match exactly once. [`patcher.py`](../Template/.graft/core/patcher.py) applies all hunks in memory before replacing that file. |
| Hand off | A turn containing WRITE or PATCH needs exactly one `@@@UPDATE_GRAFT@@@` after operations and before closing messages. The session validates section bodies before executing any actions. |
| Ask | `ASK` is final and mutually exclusive with `DONE`. The session records the clarification in SPEC and TRACE before continuing. A configured supervisor may answer in AFK mode. If it cannot answer, the operator is asked. |
| Finish | Explicit `DONE` must be last. It requires successful actions, no unresolved verification failure, no inspections or declined RUN this turn, and no open PLAN steps. A successful SAY-only turn can also finish a task. |

Block actions end with `@@@END@@@`. Inspection tags and DONE stand alone. The optional [supervisor](../Template/.graft/core/supervisor.py) can attempt a limited format repair. GRAFT parses the proposal again and compares it with the original actions or patch payload. A repair that supplies a missing handoff may add only a TRACE update, which is appended.

## Context and continuity

[`state.py`](../Template/.graft/core/state.py) combines the fixed RULES with six live sections of [`GRAFT.md`](../Template/.graft/GRAFT.md).

| Section | Contents |
| --- | --- |
| SPEC | Goal, constraints, managed host and verification fields, and clarifications |
| CONTRACTS | Interfaces and schemas alongside the generated project inventory |
| PITFALLS | Persistent constraints and lessons |
| PLAN | Completed, active, and pending work |
| TRACE | Recent outcomes and recorded clarifications |
| ANCHOR | Active target and next action |

An update replaces the supplied sections and leaves omitted sections intact. GRAFT preserves the inventory, recorded clarifications, and baseline pitfalls. It refreshes managed SPEC fields and the file inventory when synchronizing the project. Keep valid notes in every replacement section.

[`repo_map.py`](../Template/.graft/core/repo_map.py) uses `ast.parse` on visible Python files, newest first. It lists file lengths, up to two lines of module documentation, and line ranges for classes, functions, and methods without importing project code. The map is capped at 80 lines and is added on the first task turn or when chat history is fresh.

`TurnCounters` tracks the task separately from each provider's chat. By default, `max_turns=15` bounds a task and `chat_turn_limit=10` triggers auto-mode rollover before the next submission. Zero disables the corresponding limit. Before automatic rotation, `ChatHistory.handoff` builds a `[SHIFT_HANDOFF]` of up to 25 lines with recent successful edits, the last RUN, the last error, and the next PLAN item. A manual `/newchat` resets that provider's history and refreshes the map. Repeated READ or SLICE requests, or three consecutive TREE/READ/SLICE-only turns, can trigger `[READ_WATCHDOG]`.

## Security and data flow

**File operations.** [`security.py`](../Template/.graft/core/security.py) applies `FileScope` to inspections, writes, references, and inventory. [`project_files.py`](../Template/.graft/core/project_files.py) rejects absolute paths, parent traversal, invalid Windows components, and resolved paths outside the project. Scope checks cover requested and resolved names, aliases, hard links, and case-insensitive `protected_paths` globs. Patterns without slashes match components at any depth. Paths containing `.git`, `.graft`, or `__pycache__` are private, with read exceptions for `.graft/logs/bug_report.log` and `.graft/logs/last_run.log`.

**Shell commands.** [`approval.py`](../Template/.graft/core/approval.py) asks for `/accept`, `/deny`, or `/always` unless the exact command is already in `allowed_commands` or automatic approval is active. `/always` persists the command string. Its referenced files can change. Direct `/run` commands and configured `auto_verify` checks bypass the AI approval prompt.

[`runner.py`](../Template/.graft/core/runner.py) executes in the project root with the operator's permissions and no interactive stdin. It captures stdout, stderr, and exit status. On Windows it sets `NoDefaultCurrentDirectoryInExePath=1` to restrict implicit lookup in the working directory. The monitored path uses a Windows job for process cleanup. A timeout after 30 seconds reports exit code 124. FileScope does not confine a child process or restrict its network access.

**Data boundary.** The signed-in Web AI session receives prompts, project context, selected code, attachments, and prior command results. In semi mode the operator transfers the data. A configured supervisor URL may also receive questions, state, provider UI labels, or malformed replies. Treat both endpoints as recipients of project data.

| Local artifact | Contents |
| --- | --- |
| `.graft/GRAFT.md` | Persistent project context and operator clarifications |
| `.graft/settings.json` | Project configuration, protected patterns, and persistent approvals |
| `.graft/logs/live.log` | Progress events shown in the optional second console |
| `.graft/logs/run-*-turn-*.json` | Requests, responses, and action results for each recorded turn |
| `.graft/logs/last_run.log` and `prev_run.log` | Recent command output and inspection activity |
| `.graft/logs/bug_report.log` | Up to 200 lines of failure and resolution history |
| Other files in `.graft/logs/` | Clipboard images and ChatGPT diagnostics that can include page text and HTML |

Review these files before sharing an issue or committing a project. Clearing the live log leaves the other artifacts in place.
