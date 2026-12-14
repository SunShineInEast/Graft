# Contributing to GRAFT

Start with the [architecture guide](docs/ARCHITECTURE.md) and [project rules](AGENTS.md). Keep each change focused on one behavior and describe how you tested it.

## Where changes belong

- **`Template/.graft/` is the only canonical source.** Edit the template first. Its contents are what users install.
- **`sandbox/` is disposable and ignored by Git.** Recreate it from the template before a manual test. Never develop features in the copy or submit generated logs, chat history, or project state from it.
- Add regression coverage in [`tests/test_graft.py`](tests/test_graft.py). It imports the template directly and uses temporary project directories.
- Keep [English](README.md) and [Vietnamese](README.vi.md) instructions aligned when commands or behavior change. Record user-visible changes in [CHANGELOG.md](CHANGELOG.md).

## Implementation rules

- Support Python 3.11+ on Windows 10/11 using **100% Python standard library**. Keep browser scripts self-contained. Do not introduce a package manager, third-party package, or JavaScript build step.
- Use `pathlib.Path` for Python paths and `encoding="utf-8"` for text I/O. Save text files in UTF-8 without a BOM and with LF line endings, including PowerShell scripts.
- Read and write settings through `core/config.py`. Supply defaults for new keys so older settings files still load.
- Keep DOM logic in `drivers/dom/` and selector definitions in `drivers/selectors.py`. Exercise both providers when changing shared browser behavior.
- Keep `core/rules_spec.py`, the distributed `GRAFT.md`, parser behavior, and protocol examples consistent. The 200-line target applies to Web AI replies. Split larger tasks across turns with `@@@UPDATE_GRAFT@@@`.
- Preserve file scope checks and RUN approval behavior. Test failure paths as well as successful operations.

## Run the checks

From the repository root in PowerShell, run the same compile and test steps as [Windows CI](.github/workflows/ci.yml).

```powershell
$sources = (Get-ChildItem -LiteralPath Template/.graft -Recurse -Force -File -Filter *.py).FullName
python.exe -m py_compile @sources
python.exe -m unittest discover -s tests -v
```

For a manual smoke test, first confirm that `sandbox/` contains nothing you need. Remove the disposable directory if it exists, then run these commands from the repository root.

```powershell
New-Item -ItemType Directory -Path .\sandbox
.\install.ps1 -Target .\sandbox
python.exe .\sandbox\.graft\graft.py status
```

Use a sample project for interactive tests. State which provider and mode you exercised, whether you used a mock reply, and whether you tested a live Edge session. Keep credentials and private code out of test fixtures.

## Before opening a pull request

Run `git diff --check` and `git status --short`. Review the diff for unexpected changes to template settings or project state. Include a short explanation, reproduction steps for fixes, and the test results. Redact paths, account details, prompts, and command output before sharing diagnostics.
