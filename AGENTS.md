# AGENTS.md

Repository instructions for AI coding agents working on **GRAFT**.

## Repository Structure
- `Template/.graft/` — Canonical runtime source code (`graft.py`, `GRAFT.md`, `settings.json`, `core/`, `drivers/`, `drivers/dom/`). Make all runtime changes here.
- `tests/test_graft.py` — Standalone `unittest` suite importing directly from `Template/.graft`.
- `sandbox/` — Optional local scratch workspace (gitignored; never commit test artifacts).

## Engineering Rules
- **Zero external dependencies:** Use Python 3.11+ standard library (`stdlib`) only.
- **File encoding & line endings:** Write all text files in UTF-8 without BOM (`encoding="utf-8"`) and LF line endings (`\n`), using `pathlib.Path` for path operations.
- **Windows execution:** Use `python.exe` instead of `py` in shell commands.
- **Protocol & rules sync:** `Template/.graft/core/rules_spec.py` is the single source of truth for `[RULES]` in `Template/.graft/GRAFT.md` (200-line target per turn, 600-line hard parser cap). Keep `GRAFT.md` and doc-tests synchronized.
- **Verification:** Run `python.exe -m unittest discover -s tests -v` and `python.exe -m py_compile` before finishing any change.