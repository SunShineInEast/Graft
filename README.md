[English](README.md) | [Tiếng Việt](README.vi.md)

# GRAFT v0.9.0

![Platform: Windows 10/11](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D4)
![Python: 3.11+ stdlib only](https://img.shields.io/badge/Python-3.11%2B%20stdlib%20only-3776AB)
[![CI](https://github.com/SunShineInEast/Graft/actions/workflows/ci.yml/badge.svg)](https://github.com/SunShineInEast/Graft/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-28854B)](LICENSE)

GRAFT connects ChatGPT or Gemini to a local Windows project. Describe a task, review proposed shell commands, and follow the work turn by turn. GRAFT keeps project context in [`.graft/GRAFT.md`](Template/.graft/GRAFT.md) so a new chat can pick up where the last one stopped.

## Why GRAFT?

- **Zero third-party dependencies.** Python's standard library and the bundled browser scripts handle the exchange. There is no package installation step.
- **Your existing Web AI account.** Use a signed-in browser session through the clipboard, or sign in once in GRAFT's separate Edge profile for automatic exchange.
- **Two console windows.** Keep typing in `GRAFT >` while the Live Log follows progress. Pass `--no-log-window` to keep the log on disk only.
- **AST Repo Map and automatic rollover.** GRAFT indexes Python symbols without importing project code. By default, auto mode starts a fresh chat after 10 turns and hands over recent edits, errors, and the next plan item.
- **Defense in depth.** File scope checks, protected paths, exact patch matches, and RUN approvals cover different risks. Read [Security & Privacy Disclosure](#security--privacy-disclosure) before running a task.

## Quick Start

Use Windows 10/11 and Python 3.11+ with `python.exe` on PATH. Auto mode also requires Microsoft Edge.

**1. Install into an existing project.** Run this from the GRAFT repository root, replacing the example path with your project directory.

```powershell
.\install.ps1 -Target 'D:\Projects\MyApp'
```

The installer stops if `.graft` already exists. **Back up that directory first.** Adding `-Force` replaces it completely, including settings, project state, and logs.

For a manual install into a project without `.graft`, copy the template from a clean checkout instead.

```powershell
Copy-Item -LiteralPath .\Template\.graft -Destination 'D:\Projects\MyApp' -Recurse -Force
```

**2. Start one mode.** For clipboard exchange, switch to your project and run the following commands.

```powershell
Set-Location -LiteralPath 'D:\Projects\MyApp'
python.exe .\.graft\graft.py --mode semi
```

For automatic exchange, run **one** of these commands in the project root. GRAFT saves the selected mode and provider in `.graft/settings.json`.

```powershell
python.exe .\.graft\graft.py --mode auto --provider chatgpt
python.exe .\.graft\graft.py --mode auto --provider gemini
```

**3. Enter a task** at `GRAFT >`. In `semi`, paste the prompt into the web chat, copy the complete reply, then press Enter or type `/reply`. Repeat each turn. In `auto`, use `/show` to sign in before the first task. Use `/hide` to move the managed window offscreen.

## Demo & Example Session

Suppose `app.py` calls `main()`. These excerpts illustrate a two-turn inspection in auto mode. The first turn reads the file. The second uses the result to answer.

**GRAFT console**

```text
GRAFT > /status
mode: auto
provider: chatgpt
GRAFT > Which function starts the app in app.py?
[AUTO | CHATGPT]
The entry point calls main() in app.py.
Task finished (exit 0)
```

**GRAFT Live Log**

```text
[10:14:03] Turn 1 started
[10:14:08] [READ] OK ('app.py')
[10:14:08] Turn 2 started
[10:14:12] [SAY] OK
[10:14:12] [DONE] OK
[10:14:12] Task finished (exit 0)
```

![GRAFT console and Live Log](docs/demo.png)

## Web-Brain, Local-Hands

The web model proposes actions. GRAFT validates each reply locally, runs the actions, and includes their results in the next prompt. A state update replaces only the sections named in the handoff.

```mermaid
flowchart TD
    CLI[graft.py] --> REPL[repl]
    REPL --> S[session]
    CLI -->|run| S
    S --> A["AutoDriver (Edge CDP)"]
    S --> B["SemiDriver (Windows clipboard)"]
    A --> P[parser]
    B --> P
    P --> F["security / FileScope"]
    F --> I[inspector]
    F --> W[patcher]
    P -->|RUN| V[approval]
    V -->|approved| R[runner]
    I --> T[Turn results]
    W --> T
    R --> T
    T -->|next prompt| S
    P -->|UPDATE_GRAFT| M[GRAFT.md]
    S -->|refresh inventory| M
    M -->|project state| S
```

### Repository layout

```text
Graft/
├── Template/.graft/
│   ├── graft.py
│   ├── GRAFT.md
│   ├── settings.json
│   ├── core/
│   ├── drivers/
│   │   ├── dom/
│   │   └── selectors.py
│   └── logs/.gitkeep
├── tests/test_graft.py
├── docs/ARCHITECTURE.md
├── .github/
│   ├── workflows/ci.yml
│   └── ISSUE_TEMPLATE/
├── install.ps1
├── README.md
├── README.vi.md
├── CHANGELOG.md
├── CONTRIBUTING.md
└── LICENSE
```

The installer copies `Template/.graft/` into the target project. The optional `sandbox/` is a disposable test copy ignored by Git.

## Operator Commands

Type a task without a leading slash. Include `@file.py`, `@"path with spaces"`, or `/clip` in the task to attach a file or clipboard image. Semi mode asks you to attach images manually.

| Commands | Purpose |
| --- | --- |
| `/help`, `/status`, `/clear`, `/exit`, `/quit` | List commands, inspect settings and turn counts, clear the console, or exit. |
| `/mode semi`, `/mode auto`, `/semi`, `/auto` | Change the exchange mode. |
| `/provider chatgpt`, `/provider gemini`, `/chatgpt`, `/gemini` | Select a provider. |
| `/show` (`/login`), `/hide`, `/tile`, `/rotate` | Show, hide, or arrange the managed Edge window. |
| `/refresh` (`/reload`), `/newchat` | Reload the provider tab or start a new chat. |
| `/steer <text>`, `/pause`, `/resume`, `/cancel` | Queue instructions for the next turn or control the active task. |
| `/btw <question>`, `/reply [answer]`, `/afk [on\|off]` | Ask a side question, answer ASK or import a clipboard reply, or control supervisor answers. |
| `/tree`, `/read <file>`, `/diff`, `/run <command>` | Inspect the project, show Git status and diff statistics, or run your own command directly. |
| `/accept` (`/y`), `/deny` (`/n`, `/d`), `/always` (`/a`) | Decide a pending RUN request. |
| `/allowlist`, `/allowlist remove <number>`, `/allowlist clear`, `/yes [on\|off]` | Manage saved approvals or toggle automatic approval for this session. |
| `/config list`, `/config get <key>`, `/config set <key> <value>` | Inspect or update project settings. |
| `/refresh log`, `/log tail [N]`, `/log copy`, `/log clean` (`/log strip`), `/log clear` (`/clear log`) | Reopen, inspect, copy, clean, or clear the live log. |
| `/buglog`, `/debug` (`/fix-bug`) | Read the bug report or start a debugging task. |

## Reply Protocol

The [workflow specification](Template/.graft/core/rules_spec.py) includes five complete examples. Wrap the entire reply in a single `text` code block with four backticks at each end. Put each tag on its own line and double-quote arguments containing spaces. Aim for 200 lines per turn. The parser rejects more than 600 lines including fences.

| Tag | Meaning |
| --- | --- |
| `@@@TREE@@@`, `@@@TREE: [dir] [depth]@@@` | List a directory. Defaults to `.` and depth 2. |
| `@@@READ: path@@@` | Read a file of up to 200 lines. |
| `@@@SLICE: path:start-end@@@` | Read up to 200 lines using inclusive, one-based line numbers. |
| `@@@TAIL: path [N]@@@` | Read the last 1–200 lines. Defaults to 50. |
| `@@@FIND: pattern [dir_or_file]@@@` | Search by regular expression. Defaults to the project root. |
| `@@@WRITE: path@@@` | Create or replace an entire file. |
| `@@@PATCH: path@@@` | Apply one or more exact, unique replacements. Put `<<<SEARCH`, `===`, and `>>>` on separate lines around the old and new text. |
| `@@@RUN@@@` | Request one short, self-terminating shell command in the project root. |
| `@@@UPDATE_GRAFT@@@` | Replace the supplied live sections. Start with a heading such as `## [TRACE]`. |
| `@@@SAY@@@` | Display a message. A SAY-only turn can finish the task. |
| `@@@ASK@@@` | End the turn with a question. GRAFT records the answer before continuing. Omit DONE. |
| `@@@END@@@` | Close each WRITE, PATCH, RUN, UPDATE_GRAFT, SAY, or ASK block. All other actions are single-line tags. |
| `@@@DONE@@@` | Request completion as the last action of the turn. |

After WRITE or PATCH, include exactly one UPDATE_GRAFT after the operations and before SAY, ASK, or DONE. Update only the relevant sections among SPEC, CONTRACTS, PITFALLS, PLAN, TRACE, and ANCHOR. Preserve facts that still apply.

DONE requires successful actions, no unresolved verification failure, no inspections or declined RUN in this turn, and a completed PLAN. Wait for inspection results before requesting completion.

See [Architecture](docs/ARCHITECTURE.md) for the turn lifecycle, validation rules, and context handoff.

## Security & Privacy Disclosure

**Review the project before starting.** GRAFT can write or replace files without a separate confirmation. Keep a recoverable copy and review changes with Git.

- **File access.** [FileScope](Template/.graft/core/security.py) checks requested and resolved paths against the project root and case-insensitive `protected_paths` patterns. Defaults include `.env`, `.env.*`, `*.key`, and `*.db`. It blocks aliases, hard-linked files, and private directories such as `.git` and `.graft`. Inspection can read `.graft/logs/bug_report.log` and `.graft/logs/last_run.log`. Review `/config get protected_paths` for project-specific secrets.
- **Three RUN decisions.** `/accept` approves once. `/deny` skips the command. `/always` saves the exact command in `allowed_commands` for future runs. A previously approved command can execute different code after a file changes. Use `/allowlist` to audit approvals. `/yes on` and `--yes` bypass individual prompts.
- **Shell access.** Commands run with your Windows account's permissions, outside FileScope. They can access other files and the network. With `auto_verify` enabled and `verify_command` set, a successful WRITE or PATCH triggers that command without a RUN prompt. Review scripts and their dependencies before enabling it. GRAFT sets `NoDefaultCurrentDirectoryInExePath=1` for Windows shell commands to limit implicit executable lookup in the current directory. Explicit paths and programs on PATH still run.
- **Data sent and stored.** Prompts include the task, project state, inventory, and previous results, which can contain source excerpts and command output. Auto mode sends this data and attachments through your signed-in Web AI session. In semi mode you send it when you paste or attach it. GRAFT stores requests, replies, inspection results, command logs, and diagnostics under `.graft/logs/`. Clipboard images can also be saved there. The clipboard and its history may retain copied content. Keep logs and sensitive state out of version control in the destination project. Redact log excerpts before sharing them. A configured supervisor can receive task context, replies, and UI diagnostics at `local_supervisor_url`.

## Tests

Run the suite from the repository root. [CI](.github/workflows/ci.yml) compiles the template and runs these tests on Windows with Python 3.11 and 3.12.

```powershell
python.exe -m unittest discover -s tests -v
```

See [Contributing](CONTRIBUTING.md) for development rules and the [Changelog](CHANGELOG.md) for release details.

## Roadmap

**v0.9.0** Windows Public Beta → **v1.0.0** Linux Desktop Chromium CDP + Local AI Supervisor

**Author** SunShineInEast · [MIT License](LICENSE)
