# har2disk

[![CI](https://github.com/lwierzbicki/har2disk/actions/workflows/ci.yml/badge.svg)](https://github.com/lwierzbicki/har2disk/actions/workflows/ci.yml)

Extract HTTP responses (and optionally raw requests) from HAR files onto disk, mirroring the URL structure as a directory tree.

Pull a HAR capture from Chrome DevTools, Burp Suite, Caido, or any other proxy and get a browsable on-disk copy of every response — ready for offline review, diffing, content analysis, or wordlist building.

## Requirements

- Python 3.11+
- `click>=8.1` (the only runtime dependency)

## Installation

From PyPI (puts a `har2disk` command on your PATH):

```bash
pipx install har2disk   # or: pip install har2disk
```

From a checkout:

```bash
pip install .
```

For development (editable install with test/lint/type tooling):

```bash
pip install -e ".[dev]"   # or: make setup
```

## Usage

```
har2disk -i <file.har> -o <outdir> [options]
```

### Options

| Flag | Description |
|---|---|
| `-i / --input` | HAR file to parse (required) |
| `-o / --output` | Output directory for responses (required) |
| `-r / --remove-query-string` | Exclude query string from path generation |
| `--timestamp-duplicates` | Keep all duplicates; suffix filenames with `_YYYYmmddHHMMSSffffff` |
| `--requests` | Also write raw HTTP requests to `{outdir}_requests/` |
| `--curl` | Also write curl commands to `{outdir}_curl/` |
| `--status CODE` | Only extract entries matching this HTTP status (`200`, `2xx`, `200-299`). Repeatable. Invalid patterns exit with an error. |
| `--mime PATTERN` | Only extract entries whose MIME type matches (fnmatch). Repeatable. |
| `--host HOSTNAME` | Only extract entries from this host. `www.` is stripped from both sides (matching the output paths), and `host:port` or full-URL forms are accepted (matching is by hostname — the port is tolerated in the value but not used to filter). Repeatable. |
| `--exclude-host HOSTNAME` | Exclude entries from this host (same normalization as `--host`). Repeatable. |
| `--url-pattern REGEX` | Only extract entries whose URL matches this regex. Invalid regexes exit with an error. Repeatable. |
| `--no-binary` | Skip binary responses (images, video, audio, fonts, `application/vnd.*` documents, archives, executables) |
| `--dry-run` | Preview file paths and an accurate planned-file count without writing anything |
| `--verbose` | Print each generated path to stdout |
| `--version` | Print version and exit |

## Examples

Extract all responses:
```bash
har2disk -i session.har -o out/
```

Extract only successful JSON API responses, skipping third-party CDN noise:
```bash
har2disk -i session.har -o out/ \
  --status 2xx \
  --mime 'application/json' \
  --exclude-host cdn.example.com \
  --exclude-host analytics.google.com
```

Extract JS and HTML for a specific host, keep all versions of duplicate paths:
```bash
har2disk -i session.har -o out/ \
  --host app.example.com \
  --mime 'text/javascript' \
  --mime 'text/html' \
  --timestamp-duplicates
```

Extract responses and matching curl commands for URLs containing `/api/`:
```bash
har2disk -i session.har -o out/ \
  --url-pattern '/api/' \
  --curl
```

Preview what would be written without touching disk:
```bash
har2disk -i session.har -o out/ --dry-run --verbose
```

## Output structure

Responses are written under `<outdir>/` mirroring the URL path:

```
out/
  example.com/
    api/
      users.json
    static/
      app.js
      style.css
    index.html
```

- Extensionless path segments get an extension derived from the response MIME type (`.bin` fallback)
- HTML responses with no extension become `<segment>/index.html`
- `www.` prefix and default ports (80/443) are stripped from the host directory name
- Characters illegal on Windows filesystems (including `%`) are replaced with `_`
- Invisible Unicode format characters (bidi overrides, zero-width spaces, BOM) are stripped to prevent visually-spoofed names
- Query strings are folded into the filename: `search?q=1` becomes `search_q=1` (use `-r` to drop them entirely)
- A literal `/` inside a query string creates additional directory levels (the humanized URL is split on `/`), e.g. `search?next=/admin` becomes `search_next=/admin/index.html`

With `--requests`: raw HTTP request files are written to `<outdir>_requests/` at the same relative paths.

- Header names/values, cookie names/values, method, HTTP version, and request path are CRLF/NUL-sanitized so a hostile HAR cannot smuggle extra request lines into the raw output
- HTTP/2 entries are rendered as HTTP/1.1-style text (pseudo-headers like `:authority` are dropped); the body is appended but `Content-Length` is only present if the HAR recorded it

With `--curl`: curl command files are written to `<outdir>_curl/` at the same relative paths. Emitted commands are quoted for POSIX shells (`sh`/`bash`/`zsh`) — do not paste them into `cmd.exe` or PowerShell unmodified. Method, URL, and header names/values are CRLF/NUL-sanitized like the raw-request output, so a hostile HAR cannot smuggle extra headers or request-line content when the command is replayed. Request bodies are embedded as text via `--data-raw`; binary (base64) bodies are byte-mangled in the command — use `--requests` for byte-faithful replay of binary bodies.

Note: `--requests`/`--curl` need a named output directory (`-o .` or `-o /` cannot derive a sibling name and exit with an error).

## Duplicate handling

By default, when multiple entries map to the same path, the last one wins (last-write-wins).

With `--timestamp-duplicates`, all entries are kept. Each filename gets a `_YYYYmmddHHMMSSffffff` (microsecond) suffix inserted before the extension. If two entries share the same microsecond timestamp, an additional `_N` counter disambiguates them. Filenames are shortened as needed — by UTF-8 bytes, never splitting a multi-byte character — so the suffixed name stays within the 255-byte filesystem limit.

## Robustness

- HAR files with a UTF-8 BOM are accepted
- A single malformed entry (wrong types, unparseable URL, bad port) is skipped with a `[WARN]` on stderr — the rest of the HAR is still extracted
- A response body that exists but cannot be decoded (invalid base64, unencodable text) is skipped with a `[WARN]`; an absent body is skipped silently
- Write-path failures (path collisions, permission errors, broken symlinks, paths over `PATH_MAX`) never abort the run — remaining files are still written
- The run exits non-zero if any file could not be written (`--dry-run` likewise if any planned file would collide); filter-rejected or empty HARs still exit 0
- `Wrote`/`Planned N` counts files across the response, `_requests`, and `_curl` trees combined
- Skip and write-failure warnings always go to stderr (`--verbose` only adds the path listing)
- `--dry-run` counts reflect what would actually be written, including collision skips
- base64 response/request bodies are decoded leniently (missing padding and embedded whitespace tolerated)

## Development

Source lives under `src/har2disk/` — `core.py` (pure extraction logic) and
`cli.py` (the `click` entry point). Common tasks run through the `Makefile`:

```bash
make setup      # venv + editable install with dev extras
make format     # ruff format + ruff check --fix
make lint       # ruff check
make typecheck  # mypy --strict
make test       # pytest with coverage
make build      # sdist + wheel
```

## Tests

```bash
make test       # or: pytest
```

253 tests (173 unit, 80 integration), coverage ≥ 80% enforced on core logic (currently 99%).

## Development notes

- Architecture and design decisions: see `NOTES.md`
- Roadmap and known limitations: see `TODO.md`
- CI runs the suite on Python 3.11–3.13 via GitHub Actions

## Philosophy

har2disk is an opinionated, open-source (not open-contribution) project, so external pull requests and suggested code patches or implementations are not needed or accepted (pull requests are restricted to the maintainer). What genuinely helps is opening an [Issue](https://github.com/lwierzbicki/har2disk/issues) with clear bug reports and reproduction steps, test cases, real-world diagnostics (including `har2disk --version`, the tool that produced the HAR, and a redacted HAR that reproduces the problem), or feature and design directions. Security problems go through [SECURITY.md](SECURITY.md) instead.

## License

[MIT](LICENSE) © 2026 Lukasz Wierzbicki
