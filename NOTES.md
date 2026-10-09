# har2disk — Architecture & Design Notes

Tool-specific architecture and design decisions. User-facing behavior lives in
`README.md`; the roadmap lives in `TODO.md`; shared agent rules live in
`AGENTS.md`.

## What This Is

`har2disk` extracts HTTP responses (and optionally raw requests or curl
commands) from HAR (HTTP Archive) files onto disk, mirroring the URL structure
as a directory tree. Python 3.11+, `click` for the CLI, stdlib otherwise.

## Layout

`src/har2disk/` package:

- `core.py` — pure extraction logic plus the `extract_har_to_disk`
  orchestration function (buckets entries by path, resolves duplicates, writes
  files, returns `(written, failed)`). Diagnostics go through `click.echo`;
  input errors raise `click.ClickException`.
- `cli.py` — the `click` entry point. Declares the options, calls
  `extract_har_to_disk`, and exits 1 when any file could not be written.
- `__init__.py` — exposes `__version__` and re-exports the public functions.

Installed as the `har2disk` console command (`[project.scripts]`), not run as a
script.

## Core functions (`core.py`)

- `filenamify()` — sanitizes URL segments to safe filesystem names
  (Windows-aware; strips invisible Unicode format chars like bidi
  overrides/zero-width/BOM; truncates by UTF-8 bytes to NAME_MAX and re-strips
  the tail)
- `_truncate_utf8()` — byte-based, character-boundary-safe truncation helper
- `humanize_url_py()` — normalizes URL to a human-readable path (no scheme,
  strips www/default ports)
- `_safe_port()` — urlparse port access that treats out-of-range ports as
  absent instead of raising
- `convert_entry_as_file_path_format()` — maps a HAR entry to a relative file
  path; appends a MIME-derived extension for extensionless segments (`.bin`
  fallback, stem pre-fitted so the extension keeps the name ≤255 bytes); adds
  `dir/index.html` for HTML with no extension
- `_response_bytes()` — extracts response body (handles base64 encoding)
- `_response_body_undecodable()` — True when a body exists but decoding failed
  (invalid base64 / unencodable text); drives the `[WARN]` that distinguishes
  corrupt bodies from absent ones
- `_b64decode_lenient()` — padding/whitespace-tolerant base64; returns None on
  genuinely invalid input
- `_sanitize_crlf()` — replaces CR/LF/NUL with spaces in HAR-sourced fields
  (defense against header-line injection in raw request output)
- `_raw_request_bytes()` — serializes a HAR request object to raw HTTP wire
  format (skips HTTP/2 pseudo-headers; sanitizes method/version/path/header/
  cookie fields via `_sanitize_crlf`)
- `_curl_command_bytes()` — serializes a HAR request object to a `curl` shell
  command (decodes base64 postData, reconstructs params-only bodies, keeps
  `-X METHOD` explicit whenever a body is present so GET-with-body is not
  flipped to POST; method, URL, and header names/values are CRLF/NUL-sanitized
  like the raw-request path — `shlex.quote` only covers shell safety, but curl
  splits embedded CR/LF in `-X`/`-H` into extra request lines on the wire)
- `_request_body_from_postdata()` — reconstructs a request body from
  postData.text or postData.params
- `_postdata_body_is_corrupt()` — True when postData should yield a body but
  reconstruction failed; drives the `[WARN]` on `--requests`/`--curl` runs
- `_ts_from_started()` — robust HAR startedDateTime parser (ISO8601 string,
  epoch int/float, datetime); returns `datetime | None` — `None` on unparseable
  input
- `_ts_suffix()` — microsecond-precision suffix for `--timestamp-duplicates`
- `_fit_stem()` — shrinks the last path component (by UTF-8 bytes) so a
  timestamp-suffixed name stays within the 255-byte NAME_MAX
- `_ancestor_is_file()` — read-only walk detecting file/dir collisions (keeps
  `--dry-run` counts honest)
- `_status_matches()` / `_validate_status_patterns()` — HTTP status filter
  (`200`, `2xx`, `200-299`); malformed input is a ClickException at startup
- `_mime_matches()` — fnmatch-based MIME type filter (strips `;params` too)
- `_is_binary_mime()` — True for image/video/audio/font/model prefixes,
  archives, `application/vnd.*` (except texty `+json`/`+xml`/`+yaml`/`+csv`/
  `+text` suffixes and `application/vnd.apple.mpegurl`)
- `_norm_host()` — normalizes `--host`/`--exclude-host` values and entry hosts:
  lowercase, tolerates host:port/URL forms, strips `www.` on both sides
- `_entry_desc()` — best-effort URL label for malformed-entry warnings
- `_load_har()` — reads (BOM-tolerant) and structurally validates the HAR,
  returning `log.entries`
- `extract_har_to_disk()` — orchestration: validates options, buckets entries
  by path, resolves duplicates, writes files; returns `(written, failed)`

## Key Design Decisions

- Fail fast on bad options: `--url-pattern` regexes are compiled at startup,
  `--status` patterns validated, and `-o .`/`-o /` rejected with
  `--requests`/`--curl` (no sibling name derivable) — all before the HAR is read
- Per-entry blanket soft-fail: any exception while processing one entry (wrong
  types, unparseable URL, bad port) skips that entry with a `[WARN]` to stderr
  instead of aborting the bulk extract
- NAME_MAX is enforced in UTF-8 bytes (255 on ext4/NTFS/APFS), never
  characters: `filenamify`, `_fit_stem`, and extension-appending in
  `convert_entry_as_file_path_format` all truncate via `_truncate_utf8` (never
  mid-character) and re-strip ` ./` tails afterward
- Raw request output is CRLF/NUL-sanitized (`_sanitize_crlf`) in every
  HAR-sourced field — a hostile capture cannot inject extra header lines; the
  curl path applies the same sanitization (shell safety via `shlex.quote`,
  POSIX shells only, wire safety via `_sanitize_crlf`)
- Undecodable bodies warn: a response body that exists but fails to decode
  (invalid base64, lone surrogates) emits `[WARN] ... Undecodable response
  body` and is skipped; the same applies to corrupt postData when
  `--requests`/`--curl` are active (the file is written without the body).
  Absent bodies stay silent
- Exit codes: write-path failures (collisions, `OSError` on mkdir/write) count
  as `failed`; any failure exits 1 with a stderr summary — filters rejecting
  everything, empty HARs, and malformed-entry soft-fails stay exit 0
- All skip/write-failure warnings go to stderr unconditionally; `--verbose`
  only adds the stdout path listing
- Duplicate handling: last-write-wins by default; `--timestamp-duplicates`
  keeps all with `_YYYYmmddHHMMSSffffff` (microsecond) suffix; same-microsecond
  collisions within a bucket get an additional `_N` counter; stems are
  pre-shrunk by bytes so suffixed names stay ≤ 255 bytes
- `--dry-run` counts what would be written, running the same read-only
  collision pre-checks as a real run (and exits 1 if any planned file would
  collide)
- `-r/--remove-query-string` affects path generation only, not the raw request
  output
- `--requests` writes raw HTTP to `{outdir}_requests`; `--curl` writes curl
  commands to `{outdir}_curl`
- Extensionless path segments always get an extension from `_MIME_TO_EXT`
  (fallback: `.bin`) to prevent file/directory collisions
- File/directory collision detection before writes (`_ancestor_is_file` walk +
  target-is-dir check), with `NotADirectoryError` race fallback and a blanket
  `OSError` handler on mkdir/write — permission errors, broken symlinks, and
  over-`PATH_MAX` paths never abort the run
- Filters applied before bucketing: `--status`, `--mime`,
  `--host`/`--exclude-host` (www-aware, host:port-tolerant), `--url-pattern`,
  `--no-binary`
- HAR input read as `utf-8-sig` (BOM-tolerant); validated for `log`/
  `log.entries` structure; entry status coerced with `int()` so string `"200"`
  still filters
- No external dependencies beyond `click`
- `%` is included in `ILLEGAL_CHARS` to sanitize percent-encoded remnants in
  path segments
- `_illegal_re` is defined as a raw regex literal — do NOT reconstruct it via
  `re.escape(ILLEGAL_CHARS)`, which corrupts the `\x00-\x1f` range into
  individually-matched chars (`x`, `0`, `1`, `F`, `-`)

## Coding Conventions

- Python 3.11+ (`from __future__ import annotations`); type hints throughout,
  `mypy --strict` clean
- `bytes | None` / `datetime | None` return pattern for extraction/parsing
  functions — `None` means skip or fallback, not error
- Errors on individual entries are soft-failures (skip + warn) to avoid
  aborting bulk extracts
- Byte-level correctness for raw HTTP bodies, encodings, timestamps, and
  headers is a hard invariant (see `AGENTS.md`); the 0.2.0 → 0.3.0 migration was
  verified to produce byte-identical output
- Tests are offline by default; no live network calls

## Tests

```bash
make test       # or: pytest
```

- `tests/unit/test_unit.py` — 155 unit tests covering the pure functions
- `tests/integration/test_integration.py` — 69 integration tests via
  `click.testing.CliRunner`

CI (`.github/workflows/ci.yml`) runs `ruff format --check`, `ruff check`,
`mypy --strict`, and the suite on Python 3.11–3.13 on every push and pull
request.
