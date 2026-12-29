# Changelog

All notable changes to this project are documented here. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.3.1] - 2026-12-29

First release on PyPI.

### Fixed

- A target path over `PATH_MAX` no longer aborts the run with an uncaught
  `OSError` on Python 3.11–3.13, where `Path.exists()` raises `ENAMETOOLONG`
  instead of returning `False`. The entry is skipped with a
  `[WARN] Failed to inspect target path` line, like every other per-entry
  filesystem failure.
- **Security:** `--curl` output no longer passes hostile CR/LF/NUL through to
  the emitted command. `shlex.quote` made the command shell-safe, but curl
  passes `-X` and `-H` values through verbatim and splits embedded CR/LF into
  extra request lines on the wire — a hostile HAR could inject arbitrary
  headers or request-line content when a generated command was executed.
  Method, URL, and header names/values in `--curl` output are now sanitized
  with the same `_sanitize_crlf` defense the `--requests` path already had.
  Valid header values (which never contain CR/LF) are emitted unchanged.

### Changed

- Contributions are issues-only: `CONTRIBUTING.md` and the README Philosophy
  section replace the pull-request guide. The `LICENSE` copyright holder is
  written `Lukasz Wierzbicki`.

## [0.3.0] - 2026-10-05

Project structure migrated onto the shared pentest-tools baseline. No change to
extraction behavior — the files written, warnings, and exit codes are identical
to 0.2.0 for the same HAR input.

### Changed
- **Breaking:** minimum Python raised to 3.11 (was 3.8). Dropped 3.8–3.10.
- Moved the single-file script to a `src/har2disk/` package: `core.py` (pure
  extraction logic plus the `extract_har_to_disk` orchestration) and `cli.py`
  (the `click` entry point). The public `har2disk` command is unchanged; the
  importable function names are unchanged.
- Installs as a `har2disk` console command via `pip install .` instead of being
  run as `python har2disk.py`.
- Tests split into `tests/unit/` and `tests/integration/`.

### Added
- `pyproject.toml` with full metadata, `ruff` (lint/format) and `mypy --strict`
  configuration; `core.py` and `cli.py` are now fully type-annotated.
- `Makefile` (`setup`/`format`/`lint`/`typecheck`/`test`/`build`), release
  workflow (PyPI Trusted Publishing), `CONTRIBUTING.md`, `SECURITY.md`, and this
  changelog. CI matrix is now 3.11–3.13 with a `ruff format --check` gate.

### Removed
- `requirements.txt` / `requirements-dev.txt` — dependencies now live in
  `pyproject.toml` (`[project.optional-dependencies] dev`).

## [0.2.0] and earlier

Pre-dates this changelog. Single-file `har2disk.py`; see the git history for the
extraction-hardening and full-audit fixes.
