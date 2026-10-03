# har2disk

[![CI](https://github.com/lwierzbicki/har2disk/actions/workflows/ci.yml/badge.svg)](https://github.com/lwierzbicki/har2disk/actions/workflows/ci.yml)

Extract HTTP responses (and optionally raw requests) from HAR files onto disk, mirroring the URL structure as a directory tree.

Pull a HAR capture from Chrome DevTools, Burp Suite, Caido, or any other proxy and get a browsable on-disk copy of every response — ready for offline review, diffing, content analysis, or wordlist building.

## Requirements

- Python 3.8+
- `click` (`pip install click`)
- `pytest` for tests (`pip install pytest`)

## Installation

```bash
git clone https://github.com/lwierzbicki/har2disk.git
cd har2disk
pip install click
python har2disk.py --help
```

Or install dependencies from the requirements file:

```bash
pip install -r requirements.txt
```

## Usage

```
python har2disk.py -i <file.har> -o <outdir> [options]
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
| `--status CODE` | Only extract entries matching this HTTP status (`200`, `2xx`, `200-299`). Repeatable. |
| `--mime PATTERN` | Only extract entries whose MIME type matches (fnmatch). Repeatable. |
| `--host HOSTNAME` | Only extract entries from this host. Repeatable. |
| `--exclude-host HOSTNAME` | Exclude entries from this host. Repeatable. |
| `--url-pattern REGEX` | Only extract entries whose URL matches this regex. Repeatable. |
| `--no-binary` | Skip binary responses (images, video, audio, fonts, etc.) |
| `--dry-run` | Preview file paths without writing anything |
| `--verbose` | Print each generated path to stdout |

## Examples

Extract all responses:
```bash
python har2disk.py -i session.har -o out/
```

Extract only successful JSON API responses, skipping third-party CDN noise:
```bash
python har2disk.py -i session.har -o out/ \
  --status 2xx \
  --mime 'application/json' \
  --exclude-host cdn.example.com \
  --exclude-host analytics.google.com
```

Extract JS and HTML for a specific host, keep all versions of duplicate paths:
```bash
python har2disk.py -i session.har -o out/ \
  --host app.example.com \
  --mime 'text/javascript' \
  --mime 'text/html' \
  --timestamp-duplicates
```

Extract responses and matching curl commands for URLs containing `/api/`:
```bash
python har2disk.py -i session.har -o out/ \
  --url-pattern '/api/' \
  --curl
```

Preview what would be written without touching disk:
```bash
python har2disk.py -i session.har -o out/ --dry-run --verbose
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

With `--requests`: raw HTTP request files are written to `<outdir>_requests/` at the same relative paths.

With `--curl`: curl command files are written to `<outdir>_curl/` at the same relative paths.

## Duplicate handling

By default, when multiple entries map to the same path, the last one wins (last-write-wins).

With `--timestamp-duplicates`, all entries are kept. Each filename gets a `_YYYYmmddHHMMSSffffff` suffix inserted before the extension. If two entries share the same millisecond timestamp, an additional `_N` counter disambiguates them.

## Tests

```bash
pip install -r requirements-dev.txt
pytest tests/
```

122 tests (96 unit, 26 integration). No extra dependencies beyond `pytest`.

## License

MIT — see [LICENSE](LICENSE).

## Development notes

- Architecture and design decisions: see `CLAUDE.md`
- Roadmap and known limitations: see `TODO.md`
- CI runs the test suite on Python 3.9–3.13 via GitHub Actions
