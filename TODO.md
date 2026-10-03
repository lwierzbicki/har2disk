# har2disk — Improvements & Roadmap

## Current State

Single-script HAR extractor. Solid core: URL-to-path mapping, response/request extraction, duplicate handling, Windows-safe filenames. No filtering beyond what the caller selects post-extraction.

---

## Proposed Improvements

### High Value / Low Effort

- [x] **`--status` filter** — only extract entries matching given HTTP status codes or ranges (e.g. `--status 200 --status 2xx`). Currently all responses with a body are extracted regardless of status.

- [x] **`--mime` filter** — include or exclude by MIME type pattern (e.g. `--mime text/html --mime application/json`). Useful for targeted JS/API extraction runs.

- [x] **`--host` filter** — restrict extraction to one or more hostnames (e.g. `--host example.com`). Ignores third-party CDN/analytics noise.

- [x] **`--exclude-host`** — inverse of above; drop known tracker/CDN domains.

- [x] **`--url-pattern`** — regex filter on the full URL; include only matching entries.

### Medium Value

- [x] **curl export (`--curl`)** — instead of raw HTTP format, emit `curl` command-line equivalents to `{outdir}_curl/`. More portable than raw HTTP for replay.

- [x] **`--no-binary` flag** — skip entries where the response body is binary (non-text MIME types). Keeps output directory clean for text-focused analysis.

- [ ] **Stats summary** — print a run summary at the end (entries processed, written, filtered, skipped).

- [ ] **Manifest output** — write a JSON manifest mapping entries to output paths, enabling scripted downstream use.

- [ ] **Content dedup by hash** — skip writing entries whose body duplicates an already-written body. Correctness improvement for duplicate handling.

### Larger / Structural

- [ ] **Streaming HAR parse (ijson)** — HAR files from long sessions can exceed 1 GB. Replace `json.loads(file.read_text())` with `ijson` streaming over `log.entries` to avoid loading the full file into memory. Opt-in via `--stream` or automatic above a size threshold.

- [ ] **Progress bar (tqdm)** — show entry count progress for large HARs. Gate behind `--progress` flag or auto-enable when stderr is a TTY.

- [ ] **`--format burp`** — export requests as Burp Suite XML (same format as Burp's "Save items" feature). Enables direct import into Burp for replay/scanning without re-browsing.

- [ ] **Multi-HAR input** — accept multiple HAR files or a glob pattern; merge entries before extraction. Useful when a session was split across multiple captures.

- [ ] **Python package structure** — split into `har2disk/` package with `__main__.py`, `cli.py`, `extractor.py`, `filters.py` when the file grows past ~600 lines. Not needed yet.

---

## Known Limitations / Bugs

- [x] `--timestamp-duplicates` same-millisecond collision — fixed with per-(path,stamp) counter suffix (`_1`, `_2`, …).
- [x] `_ts_from_started` fallback to wall-clock time — returns `None` now; caller warns to stderr when `--timestamp-duplicates` is active.
- [x] `%` surviving into filenames after decode edge cases — added `%` to `ILLEGAL_CHARS`.
- [x] No HAR structure validation — added explicit `log`/`log.entries` type checks with clear error messages.

---

## Tests

The test suite lives in `tests/`. All testable logic is in pure functions (no I/O side effects), making unit coverage straightforward. Integration tests use Click's `CliRunner` with a tmp directory — no subprocess needed.

### Unit tests (`tests/test_unit.py`) — 96 tests, all passing

#### `filenamify()`
- [x] Illegal chars (`<>:"/\\|?*`) are replaced with `_`
- [x] `%` is replaced with `_` (percent-encoded remnant case)
- [x] Control characters (`\x00`, `\x1f`) are replaced
- [x] Leading/trailing spaces and dots are stripped
- [x] Windows reserved names (`con`, `nul`, `com1`, `lpt9`, …) are wrapped with `_`
- [x] Empty input → `"_"`
- [x] Segment longer than 255 chars is truncated
- [x] Normal ASCII segment is returned unchanged
- [x] `/` in segment is replaced with `_`

#### `humanize_url_py()`
- [x] `www.` prefix is stripped from host
- [x] Scheme is dropped
- [x] Default port 80 (http) and 443 (https) omitted; non-default port preserved
- [x] Path percent-encoding decoded (`%20` → space)
- [x] Duplicate slashes collapsed
- [x] Trailing slash removed (except root `/`)
- [x] Query string kept when `remove_query=False`, dropped when `True`
- [x] URL with no host → `"unknown-host"`

#### `_ts_from_started()`
- [x] ISO8601 string with `Z` suffix
- [x] ISO8601 string with `+00:00` offset
- [x] ISO8601 string with no timezone → treated as UTC
- [x] ISO8601 string with sub-second precision
- [x] ISO8601 string with non-UTC offset (result is UTC-normalized)
- [x] Large epoch int (milliseconds) → correct datetime
- [x] Small epoch int (seconds) → correct datetime
- [x] `datetime` instance passed through
- [x] `None` input → returns `None`
- [x] Garbage string → returns `None`
- [x] Empty string → returns `None`

#### `convert_entry_as_file_path_format()`
- [x] `text/html` + no extension → `dir/index.html`
- [x] `application/json` + no extension → `.json` appended
- [x] `text/javascript` + no extension → `.js` appended
- [x] Unknown MIME + no extension → `.bin` fallback
- [x] URL already has extension → extension not modified
- [x] Query string included in path when `remove_query_string=False`
- [x] Query string stripped when `remove_query_string=True`
- [x] `www.` stripped from host in path

#### `_response_bytes()`
- [x] Plain text body → UTF-8 encoded bytes
- [x] Base64-encoded body → decoded bytes
- [x] Missing `text` field → `None`
- [x] Invalid base64 → `None`

#### `_request_body_from_postdata()`
- [x] `text` field present → returns UTF-8 bytes
- [x] `text` field with base64 encoding → decoded bytes
- [x] `params` list → reconstructed as `application/x-www-form-urlencoded`
- [x] Empty `params` list → `None`
- [x] Neither `text` nor `params` → `None`

#### `_raw_request_bytes()`
- [x] GET request → correct request line, headers, no body
- [x] POST with body → body appended after `\r\n\r\n`
- [x] Missing `Host` header → injected from URL
- [x] Existing `Host` header → not duplicated
- [x] Cookies present and no `Cookie` header → injected
- [x] `Cookie` header already in headers → not duplicated
- [x] Non-default port preserved in injected `Host`
- [x] Missing URL → `None`

#### `_curl_command_bytes()`
- [x] GET → no `-X` flag
- [x] POST → `-X POST` included
- [x] Headers included as `-H` args
- [x] Pseudo-headers (`:authority`, `:method`) skipped
- [x] `postData.text` present → `--data-raw` included
- [x] Missing URL → `None`

#### `_status_matches()`
- [x] Exact 3-digit match (`200` matches `200`)
- [x] Exact 3-digit non-match (`404` does not match `200`)
- [x] `2xx` matches `200`, `299`; does not match `300`
- [x] `5xx` matches `500`, `503`
- [x] Range `200-299` matches `200`, `250`, `299`; not `300`
- [x] Multiple patterns → OR semantics (any match → True)
- [x] Empty pattern list → always False

#### `_mime_matches()`
- [x] Exact match `application/json`
- [x] Wildcard `application/*` matches `application/json`
- [x] Case-insensitive (`Application/JSON` vs `application/json`)
- [x] Non-matching pattern → False

#### `_is_binary_mime()`
- [x] `image/png`, `image/jpeg` → True
- [x] `video/mp4`, `audio/mpeg` → True
- [x] `font/woff2` → True
- [x] `application/octet-stream`, `application/pdf`, `application/wasm` → True
- [x] `text/html`, `text/javascript`, `application/json` → False

### Integration tests (`tests/test_integration.py`) — 26 tests, all passing

Uses `click.testing.CliRunner` + `tmp_path` fixture. Each test builds a minimal in-memory HAR dict and writes it to a temp file.

- [x] **Basic extract** — single entry with text body writes to correct path
- [x] **Duplicate last-write-wins** — two entries same URL, only last body on disk
- [x] **`--timestamp-duplicates`** — both entries written with timestamp suffix
- [x] **Same-millisecond collision** — two entries, same timestamp → `_1` counter suffix on second
- [x] **`-r` / `--remove-query-string`** — query absent from output path
- [x] **`--requests`** — sibling `_requests` dir written with raw HTTP
- [x] **`--curl`** — sibling `_curl` dir written with curl commands
- [x] **`--status` filter** — 404 entry excluded when `--status 200`
- [x] **`--mime` filter** — non-matching MIME entry excluded
- [x] **`--host` filter** — off-host entry excluded
- [x] **`--exclude-host`** — on-host entry excluded
- [x] **`--url-pattern`** — regex non-match excluded
- [x] **`--no-binary`** — `image/png` entry excluded
- [x] **`--dry-run`** — reports count, writes nothing to disk
- [x] **`--verbose`** — paths printed to stdout
- [x] **Invalid HAR (no `log` key)** — exits with error message
- [x] **Empty `entries` list** — prints "No entries found" and exits 0
- [x] **Entry with no response body** — skipped silently
- [x] **File/directory collision** — ancestor already a file → entry skipped with warning

---

## Priority Order

1. Stats summary — low-hanging output quality improvement
2. Manifest output — enables scripted downstream use
3. Content dedup by hash — correctness improvement for duplicate handling
4. Streaming parse — needed once tool is used on browser-recorded full sessions
