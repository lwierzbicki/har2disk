# har2disk Agent Notes

Canonical project context lives in:

- `README.md` — user-facing usage, options, examples
- `TODO.md` — roadmap and known limitations
- `CLAUDE.md` — architecture, design decisions, conventions

Read those files before changing code.

Workflow expectations for any agent working in this repository:

- Keep the tool a single file (`har2disk.py`) unless a task explicitly requires restructuring
- Keep Python 3.8+ compatibility; do not raise the floor casually
- Prefer stdlib; new dependencies must materially reduce risk or complexity
- Keep tests offline; no live network calls
- Add or update tests with any behavior change; run `pytest tests/` before finishing
- Keep `README.md` in sync with actual CLI behavior (`--help`, examples, limitations)
