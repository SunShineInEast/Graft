# Changelog

This file records notable changes to GRAFT using the [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) format.

## [0.9.0] - 2026-12-14

Windows Public Beta for Windows 10/11, Python 3.11+, ChatGPT, and Gemini.

### Added

- A project-local CLI with an interactive prompt, a separate Live Log console, and a single-task `run` command. Operators can pause, resume, steer, cancel, and ask side questions.
- Two exchange modes. `semi` uses the Windows clipboard. `auto` drives Edge over the Chrome DevTools Protocol (CDP) and can fall back to manual exchange when the connection is unavailable.
- Text references, image attachments, and clipboard image capture. Semi mode prompts the operator to attach images manually.
- A tagged reply protocol for project inspection, whole-file writes, exact patch hunks, command requests, state handoff, questions, messages, and completion. The workflow targets 200 lines per reply with a 600-line parser ceiling.
- Six persistent project sections in `GRAFT.md`, a managed file inventory, an AST-based Python repo map, and reminders after repeated reads. Automatic chat rollover carries forward recent changes, command results, errors, and the next plan item.
- Separate task and chat limits, defaulting to 15 and 10 turns respectively. A configured supervisor endpoint can classify provider notices, suggest limited format repairs, and answer ASK when enabled.
- Per-turn JSON journals, live events, command output logs, and a bounded bug report. The `/buglog` and `/debug` commands support diagnosis.
- A PowerShell installer, English and Vietnamese guides, architecture notes, GitHub issue templates, and Windows CI for Python 3.11 and 3.12.

### Changed

- Split automatic prompt submission and response polling from CDP connection management. Moved browser logic to bundled JavaScript files and centralized ChatGPT and Gemini selectors.
- The CLI now exits with a Windows support message on other platforms before opening the console or browser.

### Removed

- Automatic migration of legacy V1 state headings. Preserve a copy of older notes and transfer applicable information to the current sections before replacing an installation.
- The unused command streaming callback and legacy browser login method alias. The operator command `/login` remains available.

### Security

- `FileScope` checks project-relative paths, private directories, configurable `protected_paths`, aliases, and hard links. Explicit read access to two diagnostic logs supports troubleshooting.
- RUN requests support one-time approval, denial, and persistent exact-command approval. The shell runner sets `NoDefaultCurrentDirectoryInExePath=1` on Windows and limits execution to 30 seconds.
- Managed Edge launches use a separate profile and loopback CDP. The driver checks the provider origin before acting on a page.
- Users can opt into automatic verification. Shell commands run with the user's permissions and can access resources outside the project.
