# har2disk Project Context

Agent context for this repository. Keep durable tool behavior in `README.md` or
`TODO.md`; use this file for architecture notes and agent-specific routing.

## What This Is

`har2disk.py` is a single-file CLI tool that extracts HTTP responses (and optionally raw requests) from HAR (HTTP Archive) files onto disk, mirroring URL structure as a directory tree. Written in Python 3, using `click` for CLI and stdlib only otherwise.

## Architecture

Single script, no package structure. All logic in `har2disk.py`:

- `filenamify()` — sanitizes URL segments to safe filesystem names (Windows-aware)
- `humanize_url_py()` — normalizes URL to a human-readable path (no scheme, strips www/default ports)
- `convert_entry_as_file_path_format()` — maps a HAR entry to a relative file path; appends MIME-derived extension for extensionless segments (`.bin` fallback); adds `dir/index.html` for HTML with no extension
- `_response_bytes()` — extracts response body (handles base64 encoding)
- `_raw_request_bytes()` — serializes HAR request object to raw HTTP wire format
- `_curl_command_bytes()` — serializes HAR request object to a `curl` shell command
- `_request_body_from_postdata()` — reconstructs request body from postData.text or postData.params
- `_ts_from_started()` — robust HAR startedDateTime parser (ISO8601 string, epoch int/float, datetime); returns `Optional[datetime]` — `None` on unparseable input
- `_status_matches()` — checks HTTP status against filter patterns (`200`, `2xx`, `200-299`)
- `_mime_matches()` — fnmatch-based MIME type filter
- `_is_binary_mime()` — returns True for image/video/audio/font/binary MIME types
- `cli()` — click entrypoint; buckets entries by path, resolves duplicates, writes files

## Key Design Decisions

- Duplicate handling: last-write-wins by default; `--timestamp-duplicates` keeps all with `_YYYYmmddHHMMSSffffff` suffix; same-millisecond collisions within a bucket get an additional `_N` counter (`_1`, `_2`, …)
- `-r/--remove-query-string` affects path generation only, not the raw request output
- `--requests` writes raw HTTP to `{outdir}_requests`; `--curl` writes curl commands to `{outdir}_curl`
- Extensionless path segments always get an extension from `_MIME_TO_EXT` (fallback: `.bin`) to prevent file/directory collisions
- File/directory collision detection before writes (parent-is-file and ancestor-is-file cases)
- Filters applied before bucketing: `--status`, `--mime`, `--host`, `--exclude-host`, `--url-pattern`, `--no-binary`
- No external dependencies beyond `click`
- HAR input is validated for `log`/`log.entries` structure before iteration; invalid JSON or missing keys raise a `ClickException`
- `%` is included in `ILLEGAL_CHARS` to sanitize percent-encoded remnants in path segments
- `_illegal_re` is defined as a raw regex literal — do NOT reconstruct it via `re.escape(ILLEGAL_CHARS)`, which corrupts the `\x00-\x1f` range into individually-matched chars (`x`, `0`, `1`, `F`, `-`)

## Coding Conventions

- Python 3.8+ compatible (`from __future__ import annotations`)
- Type hints throughout
- `Optional[bytes]` / `Optional[datetime]` return pattern for extraction/parsing functions — `None` means skip or fallback, not error
- Errors on individual entries are soft-failures (skip + warn) to avoid aborting bulk extracts
- Keep it a single file — no package scaffolding unless explicitly required
- Tests are offline by default; no live network calls

## Running

```bash
python har2disk.py -i <file.har> -o <outdir> [options]
```

Options: `-r`, `--timestamp-duplicates`, `--requests`, `--curl`, `--status CODE`, `--mime PATTERN`, `--host HOSTNAME`, `--exclude-host HOSTNAME`, `--url-pattern REGEX`, `--no-binary`, `--dry-run`, `--verbose`

## Tests

```bash
pip install -r requirements-dev.txt
pytest tests/
```

- `tests/test_unit.py` — 96 unit tests covering all pure functions directly
- `tests/test_integration.py` — 26 integration tests via `click.testing.CliRunner`
- `tests/conftest.py` — adds project root to `sys.path`

No extra test dependencies beyond `pytest`. CI (`.github/workflows/ci.yml`) runs the suite on Python 3.9–3.13 on every push and pull request.
