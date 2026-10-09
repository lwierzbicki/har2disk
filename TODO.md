# har2disk — Improvements & Roadmap

## Current State

`src/har2disk/` package (`core.py` + `cli.py`) on the shared pentest-tools baseline, Python 3.11+. Solid core: URL-to-path mapping, response/request extraction, duplicate handling, Windows-safe filenames, filtering (`--status`/`--mime`/`--host`/`--exclude-host`/`--url-pattern`/`--no-binary`), raw-request and curl export.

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
- [x] `--dry-run` always reported "Planned 0 file(s)." — count now incremented in dry-run mode and honors collision pre-checks.
- [x] Invalid `--url-pattern` regex crashed with a traceback — now a clean ClickException at startup.
- [x] Invalid `--status` patterns silently matched nothing — now validated at startup (`200`, `2xx`, `200-299`, ordered ranges).
- [x] `-o .` / `-o /` with `--requests`/`--curl` crashed (`Path.with_name` ValueError) — now a clean error asking for a named output directory.
- [x] Out-of-range ports (e.g. `:99999`) aborted the whole run — ports are validated safely and dropped when malformed.
- [x] HTTP/2 pseudo-headers (`:authority`, `:method`) leaked into raw request output — skipped like in the curl writer.
- [x] Malformed entries (non-dict entry/request/headers) crashed the run — blanket per-entry soft-fail with `[WARN]` to stderr.
- [x] `--timestamp-duplicates` silently dropped long-filename entries (suffix pushed name past 255 bytes) — stems now pre-shrunk to fit.
- [x] Skip/write warnings were gated behind `--verbose` — warnings now always go to stderr.
- [x] Unpadded base64 bodies were silently dropped — lenient decoder handles missing padding and embedded whitespace.
- [x] `--no-binary` missed `application/vnd.*` documents (docx/xlsx), gzip/bzip2/xz, jars, epub — extended heuristics with texty-suffix (`+json`/`+xml`/…) exceptions.
- [x] `--host example.com` did not match `www.example.com`, and `--host host:port` never matched — filters are now www-stripped on both sides and accept host:port/URL forms.
- [x] BOM-prefixed HAR files were rejected — read with `utf-8-sig`.
- [x] `--mime 'text/html; charset=utf-8'` never matched — parameters are stripped from filter patterns too.
- [x] HAR `status` given as string `"200"` failed `--status 200` — coerced with `int()`.
- [x] curl export passed base64-encoded postData through undecoded, ignored params-only postData — now decoded/reconstructed.
- [x] Invisible Unicode format chars (bidi overrides, zero-width spaces) survived into filenames — stripped in `filenamify`.
- [x] No `--version` flag — added (`0.1.0`).
- [x] `_MIME_TO_EXT` gaps (xhtml, gzip, csv, markdown, x-javascript, bmp/tiff/avif/heic, ttf/otf) — filled.
- [x] Write-path errors raised uncaught tracebacks (unwritable outdir → `PermissionError`, broken symlink ancestor → `FileExistsError`, path over `PATH_MAX` → `OSError`) — mkdir/write handlers now catch all `OSError` and soft-fail per file.
- [x] `--curl` dropped `-X GET` for GET-with-body requests, so `--data-raw` flipped the replay to POST — method is explicit whenever a body is present.
- [x] NAME_MAX was enforced per character, not per byte — multibyte (CJK etc.) names >255 bytes hit `ENAMETOOLONG` and were lost in both default and `--timestamp-duplicates` modes — truncation is now byte-based (`_truncate_utf8`), including extension-appending and `_fit_stem`.
- [x] `filenamify` truncation could leave a Windows-hostile trailing dot/space — tail is re-stripped after the byte cut.
- [x] CRLF/NUL injection into `--requests` raw output from hostile HAR header/cookie values (request smuggling on replay) — `_sanitize_crlf` neutralizes CR/LF/NUL in method, version, path, header names/values, cookie names/values.
- [x] CRLF injection into `--curl` output from hostile HAR header values/method (verified: curl 8.21 splits embedded CR/LF in `-X`/`-H` into real request lines on the wire; `shlex.quote` only made the command shell-safe) — `_curl_command_bytes` now runs `_sanitize_crlf` over method, URL, and header names/values (2026-10-09 audit).
- [x] Undecodable bodies (invalid base64, lone surrogates) were skipped silently — now a `[WARN]` distinguishes them from absent bodies (responses always; request bodies when `--requests`/`--curl` active).
- [x] Exit code was 0 even when every write failed — any write-path failure now exits 1 with a stderr summary (`--dry-run` likewise when a planned file would collide).

### Open items (2026-10 audit, not yet fixed)

- [ ] **`--curl` drops cookies recorded only in `request.cookies`** — `--requests` synthesizes a `Cookie:` header when cookies are present and none is in `headers`, but the curl writer emits nothing, so HARs that separate cookies from headers replay unauthenticated (2026-10-09 audit). Consider `--cookie`/`-H 'Cookie: …'` synthesis mirroring the raw-request path.
- [ ] **Binary request bodies are byte-mangled in `--curl` output** — `--data-raw` embeds the body via `body.decode("utf-8", errors="replace")`; base64-decoded binary uploads become U+FFFD garbage in the emitted command with no `[WARN]` (`_postdata_body_is_corrupt` only flags decode *failures*). Documented in README as a limitation; use `--requests` for byte-faithful binary bodies. Consider a `[WARN]` when the body is not valid UTF-8.
- [ ] **Symlinked directories inside the output tree are followed** — a pre-seeded `out/host -> /elsewhere` symlink redirects writes outside `outdir`. Relevant when extracting an untrusted HAR into an existing directory. Consider `lstat`-based refusal or a `--no-symlinks` mode; at minimum keep in the threat-model docs.
- [ ] **`--host host:port` ignores the port when matching** — `_norm_host` strips it, so `--host example.com:8080` also matches `example.com:9090`. Decide: honor the port when supplied, or drop the "host:port accepted" wording entirely.
- [ ] **Root URL maps to `<host>/_/index.html`** (and `_.json` etc.) via the `filenamify("") → "_"` empty-segment placeholder. Web-mirror convention would use `<host>/index.html`. May be TS-mirror-inherited — decide and document.
- [ ] **No `Content-Length` synthesized for raw requests** when the HAR lacks it and a body is present — replay of such requests can hang/misparse. Synthesize when body present and CL/TE headers absent.
- [ ] **No `--no-clobber` / overwrite warning** — re-running into an existing output tree silently overwrites previous files.
- [ ] **Windows reserved names with extensions survive** (`con.html`) — the reserved-name check fires only on the bare segment before the extension is appended.
- [ ] **`datetime.fromisoformat` version skew** — 3.11+ parses formats (basic ISO, long fractions) that 3.8–3.10 reject, so the same HAR can produce different timestamp-suffix fallbacks across Python versions. Normalize with a fixed parser if reproducibility matters.
- [ ] **`--mime ''`** matches only entries with an empty mimeType (fnmatch quirk); `--status 600` is accepted but can never match.
- [ ] **Same-microsecond collision counter ≥100** (`_100` suffix) exceeds the 255-byte reserve by one byte — pathological (needs 100+ identical timestamps in one bucket), degrades to a WARN + exit 1 rather than data corruption.

---

## Tests

The test suite lives in `tests/`. All testable logic is in pure functions (no I/O side effects), making unit coverage straightforward. Integration tests use Click's `CliRunner` with a tmp directory — no subprocess needed.

### Unit tests (`tests/unit/test_unit.py`) — 173 tests, all passing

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
- [x] Out-of-range epoch (±1e30) and NaN → returns `None` (never raises)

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
- [x] Empty base64 text → `None` (absent body, not undecodable)
- [x] Impossible base64 length (len % 4 == 1) → `None`
- [x] Non-dict `content` reads as "not undecodable" (`_response_body_undecodable` never raises)

#### `_request_body_from_postdata()`
- [x] `text` field present → returns UTF-8 bytes
- [x] `text` field with base64 encoding → decoded bytes
- [x] `params` list → reconstructed as `application/x-www-form-urlencoded`
- [x] Empty `params` list → `None`
- [x] Neither `text` nor `params` → `None`
- [x] Lone surrogate in `text`/param name → `None` (JSON-safe, never raises)
- [x] Non-dict request/postData and bodyless postData read as "not corrupt" (`_postdata_body_is_corrupt` never raises)

#### `_raw_request_bytes()`
- [x] GET request → correct request line, headers, no body
- [x] POST with body → body appended after `\r\n\r\n`
- [x] Missing `Host` header → injected from URL
- [x] Existing `Host` header → not duplicated
- [x] Cookies present and no `Cookie` header → injected
- [x] `Cookie` header already in headers → not duplicated
- [x] Non-default port preserved in injected `Host`
- [x] Schemeless URL → `Host: unknown-host`
- [x] Missing URL → `None`

#### `_curl_command_bytes()`
- [x] GET → no `-X` flag
- [x] POST → `-X POST` included
- [x] Headers included as `-H` args
- [x] Pseudo-headers (`:authority`, `:method`) skipped
- [x] `postData.text` present → `--data-raw` included
- [x] Missing URL → `None`
- [x] CR/LF in header names/values, method, URL, and NUL in values neutralized — every `shlex` argv token the shell would pass to curl is CRLF-free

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

#### New helper coverage (post-audit)
- [x] `_ancestor_is_file()` — direct/deep ancestor, no-collision, no-mutation, relative base, path outside base dir
- [x] `_fit_stem()` — truncation with reserve, last-component-only, never-empty
- [x] `_b64decode_lenient()` — padded/unpadded/whitespace/invalid/empty (via `_response_bytes` + `_request_body_from_postdata`)
- [x] `_norm_host()` — plain/www/uppercase/host:port/URL/empty; malformed IPv6 bracket and scheme-without-host fall back to the raw value (never raise)
- [x] `_safe_port()` — out-of-range port dropped (via `humanize_url_py` + `_raw_request_bytes`)
- [x] `filenamify()` — bidi/zero-width/BOM format chars stripped
- [x] `_mime_matches()` — pattern parameters stripped before matching
- [x] `_MIME_TO_EXT` — xhtml, gzip, csv, markdown, x-javascript, bmp
- [x] `_raw_request_bytes()` — HTTP/2 pseudo-headers skipped
- [x] `_curl_command_bytes()` — base64 postData decoded, params postData reconstructed
- [x] `filenamify()` — byte-based truncation (CJK ≤255 bytes, no mid-character splits, Windows-hostile trailing dot/space stripped after the cut)
- [x] `_fit_stem()` — byte-based truncation with byte reserve
- [x] `convert_entry_as_file_path_format()` — appended extension keeps the final name ≤255 bytes
- [x] `_raw_request_bytes()` — CRLF/NUL sanitized in header values, cookie values, method, and httpVersion; URL path CRLF pinned (urlsplit already strips it)
- [x] `_curl_command_bytes()` — GET-with-body keeps `-X GET` explicit next to `--data-raw`

### Integration tests (`tests/integration/test_integration.py`) — 79 tests, all passing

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
- [x] **`--host` filter** — off-host entry excluded; www variants and `host:port` forms match
- [x] **`--exclude-host`** — on-host entry excluded (www-aware)
- [x] **`--url-pattern`** — regex non-match excluded; invalid regex → clean error
- [x] **`--no-binary`** — `image/png`, docx, gzip excluded; HLS playlist kept
- [x] **`--dry-run`** — accurate planned count, writes nothing, collision-aware
- [x] **`--verbose`** — paths printed to stdout
- [x] **Invalid HAR (no `log` key)** — exits with error message
- [x] **Empty `entries` list** — prints "No entries found" and exits 0
- [x] **Entry with no response body** — skipped silently
- [x] **File/directory collision** — ancestor already a file → entry skipped with warning (stderr, no `--verbose` needed)
- [x] **Filter validation** — invalid `--status`/`--url-pattern` exit 1 with an error message
- [x] **Sibling-dir guard** — `-o .`/`-o /` with `--requests`/`--curl` → clean error
- [x] **BOM-prefixed HAR** — accepted
- [x] **`--version`** — prints version, exit 0
- [x] **Malformed entries** — non-dict entry/request/headers skipped with `[WARN]`, rest extracted
- [x] **Out-of-range port** — entry extracted, port dropped
- [x] **String status** — `"200"` matches `--status 200`
- [x] **Non-numeric status** — `"abc"` coerces to 0; without `--status` the entry is still written
- [x] **Unpadded base64 body** — decoded and written
- [x] **HAR structure** — `{"log": 5}` and non-list `entries` exit 1 with a clean `log.entries` message; undecodable (non-UTF-8) HAR bytes exit 1 with "Failed to read HAR"
- [x] **Unparseable `startedDateTime` + `--timestamp-duplicates`** — `[WARN]` on stderr, wall-clock suffix used
- [x] **Dotfile URL + `--timestamp-duplicates`** — leading dot stripped by `filenamify`, suffix inserted before the MIME-derived extension
- [x] **Write-path races** — `NotADirectoryError` from `mkdir`, `OSError`/`IsADirectoryError` from `write_bytes` (post-pre-check) all soft-fail with `[WARN]` and exit 1
- [x] **Long names + `--timestamp-duplicates`** — all files written, names ≤ 255 chars
- [x] **Undecodable bodies warn** — invalid base64 and lone-surrogate bodies emit `[WARN]`; absent bodies stay silent
- [x] **Corrupt postData warns with `--requests`** — raw request still written (without body)
- [x] **Exit codes** — all-writes-failed and partial-failure runs exit 1; dry-run exits 1 when a planned file would collide; clean runs stay 0
- [x] **Crash-path regressions** — broken symlink ancestor, over-`PATH_MAX` deep path, unwritable outdir (skipped as root) all soft-fail with `[WARN]`, no traceback
- [x] **Multibyte long names** — 200-char CJK segment written (≤255 bytes) in default and `--timestamp-duplicates` modes
- [x] **Replay fidelity** — curl GET-with-body keeps its method end-to-end; raw requests carry no smuggled CRLF

---

## Priority Order

1. Stats summary — low-hanging output quality improvement
2. Manifest output — enables scripted downstream use
3. Content dedup by hash — correctness improvement for duplicate handling
4. Streaming parse — needed once tool is used on browser-recorded full sessions
