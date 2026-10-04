#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 lwierzbicki
"""
har2disk.py — HAR -> directory extractor

- Path mapping mirrors the provided TS convertEntryAsFilePathFormat
- Default keeps only the last duplicate; --timestamp-duplicates keeps all with timestamp suffix
- -r/--remove-query-string affects path generation only (not the request line)
- --requests writes RAW HTTP requests (request line + headers [+ body]) to {output}_requests
"""

from __future__ import annotations

import base64
import fnmatch
import json
import re
import shlex
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import urlparse, unquote, urlencode

import click

__version__ = "0.2.0"

# ---------- utils: filenamify & humanize ----------

ILLEGAL_CHARS = r'%<>:"\\|?*\x00-\x1F'
_illegal_re = re.compile(r'[%<>:"\\|?*\x00-\x1f]')

# Invisible Unicode format characters (ZWSP/ZWNJ/ZWJ, LRM/RLM, bidi
# embedding/override/isolate, word joiner, BOM): stripped rather than replaced —
# they carry no filename semantics and enable visually-spoofed directory names.
_format_chars_re = re.compile(
    "[\u200b\u200c\u200d\u200e\u200f"
    "\u202a\u202b\u202c\u202d\u202e"
    "\u2060\u2066\u2067\u2068\u2069\u206a\u206b\u206c\u206d\u206e\u206f"
    "\ufeff]"
)

WINDOWS_RESERVED = {
    "con","prn","aux","nul",
    *(f"com{i}" for i in range(1,10)),
    *(f"lpt{i}" for i in range(1,10)),
}

def _truncate_utf8(seg: str, max_bytes: int) -> str:
    """Truncate seg to at most max_bytes UTF-8 bytes, never splitting a character."""
    raw = seg.encode("utf-8")
    if len(raw) <= max_bytes:
        return seg
    # errors="ignore" drops the trailing partial multi-byte sequence
    return raw[:max_bytes].decode("utf-8", errors="ignore")

def filenamify(seg: str, max_length: int = 255) -> str:
    seg = seg.strip()
    seg = _format_chars_re.sub("", seg)
    seg = _illegal_re.sub("_", seg)
    seg = seg.replace("/", "_")
    seg = seg.strip(" .")
    if seg.lower() in WINDOWS_RESERVED:
        seg = f"_{seg}_"
    if not seg:
        seg = "_"
    if len(seg.encode("utf-8")) > max_length:
        # NAME_MAX is bytes on common filesystems (ext4/NTFS/APFS), so truncate
        # by UTF-8 bytes; re-strip so the cut cannot leave a Windows-hostile
        # trailing dot/space
        seg = _truncate_utf8(seg, max_length).rstrip(" .") or "_"
    return seg

def _safe_port(p) -> Optional[int]:
    """urlparse().port raises ValueError on out-of-range ports; treat those as absent."""
    try:
        return p.port
    except ValueError:
        return None

def humanize_url_py(url: str, remove_query: bool) -> str:
    """
    Approximate humanize-url behavior for path mapping:
      - drop scheme, keep host (lowercased), strip leading 'www.'
      - drop default ports (80 for http, 443 for https)
      - decode path, collapse duplicate slashes
      - remove trailing slash unless root
      - keep query unless remove_query=True
    """
    p = urlparse(url)
    host = (p.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]

    port = _safe_port(p)
    if port and not ((p.scheme == "http" and port == 80) or (p.scheme == "https" and port == 443)):
        host = f"{host}:{port}"

    path = unquote(p.path or "/")
    path = re.sub(r"//+", "/", path)
    if path != "/" and path.endswith("/"):
        path = path[:-1]

    q = "" if remove_query or not p.query else f"?{p.query}"
    if not host:
        host = "unknown-host"
    return f"{host}{path}{q}"

def _ts_from_started(raw) -> Optional[datetime]:
    """
    Robust timestamp parser for HAR startedDateTime:
    - ISO8601 string with or without 'Z'
    - epoch seconds or milliseconds (int/float)
    - datetime instance
    - anything else -> returns None (caller decides fallback)
    """
    # datetime already
    if isinstance(raw, datetime):
        dt = raw

    # numeric: epoch seconds / ms
    elif isinstance(raw, (int, float)):
        # heuristic: big numbers are probably milliseconds
        value = float(raw)
        if value > 1e11:  # ~ 1973-03-03 in ms; safe enough heuristic
            value /= 1000.0
        try:
            dt = datetime.fromtimestamp(value, tz=timezone.utc)
        except (OSError, OverflowError, ValueError):
            return None

    # string: ISO8601-ish
    elif isinstance(raw, str):
        dt_str = raw.strip()
        if not dt_str:
            return None

        s = dt_str.rstrip("Z")
        if dt_str.endswith("Z"):
            s += "+00:00"

        try:
            dt = datetime.fromisoformat(s)
        except ValueError:
            # Fallback: drop subseconds, force +00:00
            s2 = s.split(".")[0]
            if not (s2.endswith("+00:00") or s2.endswith("-00:00")):
                s2 += "+00:00"
            try:
                dt = datetime.fromisoformat(s2)
            except Exception:
                return None

        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)

    # anything else: bail out gracefully
    else:
        return None

    return dt.astimezone(timezone.utc)

def _ts_suffix(dt: datetime) -> str:
    return dt.strftime("%Y%m%d%H%M%S%f")

def _ancestor_is_file(final_path: Path, base_dir: Path) -> bool:
    """True if any directory component between base_dir and final_path exists as a file."""
    try:
        rel = final_path.relative_to(base_dir)
    except ValueError:
        return False
    cur = base_dir
    for part in rel.parts[:-1]:
        cur = cur / part
        if cur.exists() and not cur.is_dir():
            return True
    return False

def _fit_stem(stem: str, reserve: int, max_len: int = 255) -> str:
    """Truncate the last path component of stem (by UTF-8 bytes) so appending
    `reserve` bytes keeps it within max_len bytes (NAME_MAX)."""
    parts = stem.split("/")
    limit = max(max_len - reserve, 1)
    parts[-1] = _truncate_utf8(parts[-1], limit).rstrip(" .") or "_"
    return "/".join(parts)

# ---------- path mapping (Python port of your TS) ----------

# MIME type → file extension for extensionless path segments
_MIME_TO_EXT: Dict[str, str] = {
    "text/html":                "html",
    "text/css":                 "css",
    "text/plain":               "txt",
    "text/javascript":          "js",
    "text/xml":                 "xml",
    "application/javascript":   "js",
    "application/json":         "json",
    "application/xml":          "xml",
    "application/wasm":         "wasm",
    "application/pdf":          "pdf",
    "image/png":                "png",
    "image/jpeg":               "jpg",
    "image/gif":                "gif",
    "image/webp":               "webp",
    "image/svg+xml":            "svg",
    "image/x-icon":             "ico",
    "image/vnd.microsoft.icon": "ico",
    "font/woff":                "woff",
    "font/woff2":               "woff2",
    "video/mp4":                "mp4",
    "audio/mpeg":               "mp3",
    "application/xhtml+xml":    "xhtml",
    "application/x-javascript": "js",
    "application/ecmascript":   "js",
    "application/manifest+json": "json",
    "application/yaml":         "yaml",
    "application/gzip":         "gz",
    "text/csv":                 "csv",
    "text/markdown":            "md",
    "text/x-markdown":          "md",
    "image/bmp":                "bmp",
    "image/tiff":               "tiff",
    "image/avif":               "avif",
    "image/heic":               "heic",
    "image/heif":               "heif",
    "font/ttf":                 "ttf",
    "font/otf":                 "otf",
}

_BINARY_MIME_PREFIXES = ("image/", "video/", "audio/", "font/", "model/")
_BINARY_MIME_EXACT = {
    "application/octet-stream", "application/pdf", "application/wasm",
    "application/zip", "application/x-tar", "application/x-7z-compressed",
    "application/x-rar-compressed",
    "application/gzip", "application/x-gzip", "application/x-compressed",
    "application/x-bzip2", "application/x-xz",
    "application/msword",
    "application/x-shockwave-flash",
    "application/java-archive",
    "application/x-msdownload", "application/x-elf",
    "application/x-executable", "application/x-sharedlib",
    "application/epub+zip",
}
_TEXTY_MIME_SUFFIXES = ("+json", "+xml", "+yaml", "+csv", "+text")
_TEXTY_MIME_EXACT = {"application/vnd.apple.mpegurl"}  # HLS playlist is text

def convert_entry_as_file_path_format(entry: dict, remove_query_string: bool = False) -> str:
    request_url = ((entry.get("request") or {}).get("url") or "").strip()
    mime = (((entry.get("response") or {}).get("content") or {}).get("mimeType") or "")

    # humanize URL (optionally removing query)
    base_url_for_humanize = request_url.split("?")[0] if remove_query_string else request_url
    strip_schema_url = humanize_url_py(base_url_for_humanize, remove_query=False)

    dirnames = [filenamify(p) for p in strip_schema_url.split("/")]
    file_name = dirnames[-1] if dirnames else ""

    # Only act on extensionless filenames
    if file_name and not Path(file_name).suffix:
        mime_base = mime.split(";")[0].strip().lower() if mime else ""
        if mime_base == "text/html":
            # Keep web-mirror convention: dir/index.html
            return "/".join(dirnames) + "/index.html"
        ext = _MIME_TO_EXT.get(mime_base, "bin")  # fallback: always assign an extension
        ext_part = f".{ext}"
        # fit the stem so the appended extension keeps the name within 255 bytes
        budget = 255 - len(ext_part.encode("utf-8"))
        stem = _truncate_utf8(file_name, budget).rstrip(" .") or "_"
        dirnames[-1] = f"{stem}{ext_part}"

    return "/".join(dirnames)

# ---------- response body extraction ----------

def _b64decode_lenient(text: str) -> Optional[bytes]:
    """Base64 decode tolerant of missing padding and embedded whitespace.
    Returns None on genuinely invalid input (never raises)."""
    t = re.sub(r"\s+", "", str(text))
    if not t:
        return None
    if len(t) % 4 == 1:
        return None  # impossible base64 length even with padding
    pad = (-len(t)) % 4
    try:
        return base64.b64decode(t + "=" * pad, validate=True)
    except Exception:
        return None

def _response_bytes(entry: dict) -> Optional[bytes]:
    content = ((entry.get("response") or {}).get("content") or {})
    text = content.get("text")
    if text is None:
        return None
    enc = (content.get("encoding") or "").lower()
    if enc == "base64":
        return _b64decode_lenient(text)
    try:
        return text.encode("utf-8")
    except Exception:
        return None

def _response_body_undecodable(entry: dict) -> bool:
    """True when a response body exists but could not be decoded (invalid
    base64 or unencodable text) — distinct from an absent body."""
    content = ((entry.get("response") or {}).get("content") or {})
    if not isinstance(content, dict) or content.get("text") is None:
        return False
    return _response_bytes(entry) is None

def _postdata_body_is_corrupt(entry: dict) -> bool:
    """True when postData should yield a request body but reconstruction
    failed (invalid base64 text or unencodable text)."""
    req = entry.get("request") or {}
    if not isinstance(req, dict):
        return False
    pd = req.get("postData")
    if not isinstance(pd, dict):
        return False
    if pd.get("text") is None and not pd.get("params"):
        return False
    return _request_body_from_postdata(pd) is None

# ---------- request serialization (raw HTTP message) ----------

_CRLF_NUL_RE = re.compile(r"[\r\n\x00]")

def _sanitize_crlf(value) -> str:
    """Replace CR/LF/NUL with spaces so untrusted HAR fields cannot inject
    extra header lines when the raw request is replayed."""
    return _CRLF_NUL_RE.sub(" ", str(value))

def _format_host(hostname: Optional[str], scheme: str, port: Optional[int]) -> str:
    if not hostname:
        return "unknown-host"
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        return f"{hostname}:{port}"
    return hostname

def _request_body_from_postdata(pd: dict) -> Optional[bytes]:
    # Prefer explicit text
    if "text" in pd and pd["text"] is not None:
        text = pd["text"]
        enc = (pd.get("encoding") or "").lower()
        if enc == "base64":
            return _b64decode_lenient(text)
        try:
            return str(text).encode("utf-8")
        except Exception:
            return None
    # Reconstruct from params
    params = pd.get("params")
    if isinstance(params, list) and params:
        kv = []
        for item in params:
            name = item.get("name", "")
            value = item.get("value", "")
            kv.append((name, "" if value is None else str(value)))
        try:
            return urlencode(kv).encode("utf-8")
        except Exception:
            return None
    return None

def _raw_request_bytes(entry: dict) -> Optional[bytes]:
    req = entry.get("request") or {}
    url = (req.get("url") or "").strip()
    if not url:
        return None
    p = urlparse(url)

    method = _sanitize_crlf(req.get("method") or "GET").upper()
    version = _sanitize_crlf(req.get("httpVersion") or "HTTP/1.1")
    # Use raw path + query as in the actual request (do NOT apply -r flag here)
    path = p.path or "/"
    if p.query:
        path = f"{path}?{p.query}"
    path = _sanitize_crlf(path)

    # Start with headers from HAR (preserve order)
    headers = req.get("headers") or []
    header_lines: List[str] = []
    seen = { (h.get("name") or "").lower() for h in headers }

    for h in headers:
        name = _sanitize_crlf(h.get("name") or "").strip()
        value = _sanitize_crlf("" if h.get("value") is None else h.get("value"))
        if not name or name.startswith(":"):
            # skip empty names and HTTP/2 pseudo-headers (invalid in HTTP/1.1)
            continue
        header_lines.append(f"{name}: {value}")

    # Ensure Host header
    if "host" not in seen:
        hostval = _format_host(p.hostname, p.scheme, _safe_port(p))
        header_lines.append(f"Host: {_sanitize_crlf(hostval)}")

    # Ensure Cookie header (if cookies present and not already included)
    if "cookie" not in seen:
        cookies = req.get("cookies") or []
        if cookies:
            cookie_str = "; ".join(
                f"{_sanitize_crlf(c.get('name',''))}="
                f"{_sanitize_crlf('' if c.get('value') is None else c.get('value'))}"
                for c in cookies if c.get("name")
            )
            if cookie_str:
                header_lines.append(f"Cookie: {cookie_str}")

    # Body (if any)
    body_bytes: Optional[bytes] = None
    pd = req.get("postData")
    if isinstance(pd, dict):
        body_bytes = _request_body_from_postdata(pd)

    # Compose raw request
    request_line = f"{method} {path} {version}\r\n"
    headers_blob = "".join(f"{ln}\r\n" for ln in header_lines)
    end_headers = "\r\n"
    if body_bytes is None:
        return (request_line + headers_blob + end_headers).encode("utf-8", errors="replace")
    else:
        return (request_line + headers_blob + end_headers).encode("utf-8", errors="replace") + body_bytes

# ---------- filters ----------

def _status_matches(status: int, patterns: Tuple[str, ...]) -> bool:
    for pat in patterns:
        pat = pat.strip()
        if re.fullmatch(r'\d{3}', pat):
            if status == int(pat):
                return True
        elif re.fullmatch(r'[1-5]xx', pat, re.I):
            if int(pat[0]) * 100 <= status < int(pat[0]) * 100 + 100:
                return True
        elif re.fullmatch(r'\d{3}-\d{3}', pat):
            lo, hi = pat.split("-")
            if int(lo) <= status <= int(hi):
                return True
    return False

def _validate_status_patterns(patterns: Tuple[str, ...]) -> None:
    """Raise ClickException on malformed --status patterns instead of silently matching nothing."""
    for pat in patterns:
        p = pat.strip()
        if re.fullmatch(r"\d{3}", p):
            continue
        if re.fullmatch(r"[1-5]xx", p, re.I):
            continue
        m = re.fullmatch(r"(\d{3})-(\d{3})", p)
        if m:
            lo, hi = int(m.group(1)), int(m.group(2))
            if lo > hi:
                raise click.ClickException(
                    f"Invalid --status range {pat!r}: lower bound exceeds upper bound"
                )
            continue
        raise click.ClickException(
            f"Invalid --status pattern {pat!r}: expected 200, 2xx, or 200-299"
        )

def _mime_matches(mime: str, patterns: Tuple[str, ...]) -> bool:
    m = mime.lower()
    return any(fnmatch.fnmatch(m, p.split(";")[0].strip().lower()) for p in patterns)

def _entry_desc(en) -> str:
    """Best-effort URL label for warning messages about a malformed entry."""
    try:
        if isinstance(en, dict):
            req = en.get("request")
            if isinstance(req, dict):
                url = req.get("url")
                if url:
                    return f" [{url}]"
    except Exception:
        pass
    return ""

def _norm_host(h: str) -> str:
    """Normalize a --host/--exclude-host value (or entry URL) for comparison:
    lowercase, tolerate scheme/host:port/URL forms, strip leading 'www.'
    (consistent with the www-stripping applied to output paths)."""
    h = (h or "").strip().lower()
    if not h:
        return ""
    try:
        if "://" in h:
            host = urlparse(h).hostname or ""
        else:
            host = urlparse("//" + h).hostname or ""
    except ValueError:
        host = ""
    if not host:
        host = h
    if host.startswith("www."):
        host = host[4:]
    return host

def _is_binary_mime(mime: str) -> bool:
    m = mime.lower()
    base = m.split(";")[0].strip()
    if base.endswith(_TEXTY_MIME_SUFFIXES) or base in _TEXTY_MIME_EXACT:
        return False
    if base.startswith(_BINARY_MIME_PREFIXES):
        return True
    if base.startswith("application/vnd."):
        # vendor tree is overwhelmingly binary (docx/xlsx/pptx, fonts, media)
        return True
    return base in _BINARY_MIME_EXACT

def _curl_command_bytes(entry: dict) -> Optional[bytes]:
    req = entry.get("request") or {}
    url = (req.get("url") or "").strip()
    if not url:
        return None
    method = (req.get("method") or "GET").upper()
    body: Optional[bytes] = None
    pd = req.get("postData")
    if isinstance(pd, dict) and (pd.get("text") or pd.get("params")):
        body = _request_body_from_postdata(pd)
    parts = ["curl"]
    # --data-raw flips curl's default method to POST, so the original method
    # must be explicit whenever a body is present (including GET)
    if method != "GET" or body is not None:
        parts += ["-X", shlex.quote(method)]
    parts.append(shlex.quote(url))
    for h in (req.get("headers") or []):
        name = (h.get("name") or "").strip()
        if not name or name.startswith(":"):
            continue
        value = "" if h.get("value") is None else str(h["value"])
        parts += ["-H", shlex.quote(f"{name}: {value}")]
    if body is not None:
        parts += ["--data-raw", shlex.quote(body.decode("utf-8", errors="replace"))]
    return (" \\\n  ".join(parts) + "\n").encode("utf-8")

# ---------- CLI ----------

@click.command(context_settings=dict(help_option_names=["-h", "--help"]))
@click.version_option(version=__version__, prog_name="har2disk")
@click.option("-i", "--input", "har_file", required=True,
              type=click.Path(exists=True, dir_okay=False, path_type=Path),
              help="Input HAR file.")
@click.option("-o", "--output", "outdir", required=True, type=click.Path(file_okay=False, path_type=Path),
              help="Output directory for responses.")
@click.option("-r", "--remove-query-string", is_flag=True, default=False,
              help="Remove query string from path generation.")
@click.option("--timestamp-duplicates", is_flag=True, default=False,
              help="Keep all duplicates; append _YYYYmmddHHMMSSffffff to filename (before extension if present).")
@click.option("--requests", "extract_requests", is_flag=True, default=False,
              help="Also extract RAW requests to a sibling directory named {output}_requests.")
@click.option("--curl", "extract_curl", is_flag=True, default=False,
              help="Also emit curl commands to a sibling directory named {output}_curl.")
@click.option("--status", "status_filter", multiple=True, metavar="CODE",
              help="Only extract entries with this HTTP status (200, 2xx, 200-299). Repeatable; invalid patterns are rejected.")
@click.option("--mime", "mime_filter", multiple=True, metavar="PATTERN",
              help="Only extract entries whose MIME type matches (fnmatch, e.g. 'application/*'). Repeatable.")
@click.option("--host", "host_filter", multiple=True, metavar="HOSTNAME",
              help="Only extract entries from this host (www-insensitive; host:port accepted). Repeatable.")
@click.option("--exclude-host", multiple=True, metavar="HOSTNAME",
              help="Exclude entries from this host (www-insensitive; host:port accepted). Repeatable.")
@click.option("--url-pattern", multiple=True, metavar="REGEX",
              help="Only extract entries whose URL matches this regex. Repeatable; invalid regex is rejected.")
@click.option("--no-binary", is_flag=True, default=False,
              help="Skip binary responses (images, video, audio, fonts, archives, application/vnd.* documents).")
@click.option("--dry-run", is_flag=True, default=False,
              help="Preview without writing files; reports an accurate planned count.")
@click.option("--verbose", is_flag=True, default=False, help="Print each generated path.")
def cli(har_file: Path, outdir: Path, remove_query_string: bool,
        timestamp_duplicates: bool, extract_requests: bool, extract_curl: bool,
        status_filter: Tuple[str, ...], mime_filter: Tuple[str, ...],
        host_filter: Tuple[str, ...], exclude_host: Tuple[str, ...],
        url_pattern: Tuple[str, ...], no_binary: bool,
        dry_run: bool, verbose: bool):
    """Extract responses and (optionally) raw HTTP requests from HAR following the given path rules."""
    # --- fail fast on invalid options (before reading the HAR) ---
    if (extract_requests or extract_curl) and outdir.name in ("", ".."):
        raise click.ClickException(
            f"Cannot derive a sibling directory for --requests/--curl from output {outdir!s}: "
            "use a named output directory (e.g. -o out)."
        )
    _validate_status_patterns(status_filter)
    url_regexes = []
    for pat in url_pattern:
        try:
            url_regexes.append(re.compile(pat))
        except re.error as e:
            raise click.ClickException(f"Invalid --url-pattern {pat!r}: {e}")

    try:
        data = json.loads(har_file.read_text(encoding="utf-8-sig"))
    except Exception as e:
        raise click.ClickException(f"Failed to read HAR: {e}")

    if not isinstance(data, dict) or "log" not in data:
        raise click.ClickException("Not a valid HAR file: missing top-level 'log' key.")
    log = data["log"]
    if not isinstance(log, dict) or not isinstance(log.get("entries"), list):
        raise click.ClickException("Not a valid HAR file: 'log.entries' is missing or not an array.")

    entries = log["entries"]
    if not entries:
        click.echo("No entries found in HAR.")
        return

    # buckets: path -> list[(rel_path_str, bytes, dt)]
    resp_buckets: Dict[str, List[Tuple[str, bytes, datetime]]] = {}
    req_buckets: Dict[str, List[Tuple[str, bytes, datetime]]] = {}
    curl_buckets: Dict[str, List[Tuple[str, bytes, datetime]]] = {}

    _host_filter_set = {_norm_host(h) for h in host_filter}
    _excl_host_set = {_norm_host(h) for h in exclude_host}

    for en in entries:
        try:
            # -- filters --
            url = ((en.get("request") or {}).get("url") or "")
            host = _norm_host(url)
            raw_status = ((en.get("response") or {}).get("status"))
            try:
                status = int(raw_status)
            except (TypeError, ValueError):
                status = 0
            mime_raw = (((en.get("response") or {}).get("content") or {}).get("mimeType") or "")
            mime_base = mime_raw.split(";")[0].strip().lower()

            if status_filter and not _status_matches(status, status_filter):
                continue
            if _host_filter_set and host not in _host_filter_set:
                continue
            if _excl_host_set and host in _excl_host_set:
                continue
            if url_regexes and not any(rx.search(url) for rx in url_regexes):
                continue
            if mime_filter and not _mime_matches(mime_base, mime_filter):
                continue
            if no_binary and _is_binary_mime(mime_base):
                continue

            dt_parsed = _ts_from_started(en.get("startedDateTime"))
            if dt_parsed is None:
                if timestamp_duplicates:
                    click.echo(
                        f"[WARN] Unparseable startedDateTime for {url!r}; "
                        "using wall-clock time as timestamp suffix — ordering may be unreliable",
                        err=True,
                    )
                dt = datetime.now(timezone.utc)
            else:
                dt = dt_parsed
            rel_str = convert_entry_as_file_path_format(en, remove_query_string).strip("/")
            if not rel_str:
                continue

            # responses
            rb = _response_bytes(en)
            if rb is not None:
                resp_buckets.setdefault(rel_str, []).append((rel_str, rb, dt))
            elif _response_body_undecodable(en):
                click.echo(
                    f"[WARN] Undecodable response body for {url!r}; response skipped",
                    err=True,
                )

            # requests (optional)
            if extract_requests:
                rq = _raw_request_bytes(en)
                if rq is not None:
                    req_buckets.setdefault(rel_str, []).append((rel_str, rq, dt))

            # curl commands (optional)
            if extract_curl:
                cc = _curl_command_bytes(en)
                if cc is not None:
                    curl_buckets.setdefault(rel_str, []).append((rel_str, cc, dt))

            if (extract_requests or extract_curl) and url and _postdata_body_is_corrupt(en):
                click.echo(
                    f"[WARN] Undecodable request body for {url!r}; written without body",
                    err=True,
                )
        except Exception as e:
            # soft-fail: a single malformed entry must never abort a bulk extract
            click.echo(
                f"[WARN] Skipping malformed entry{_entry_desc(en)} ({type(e).__name__}: {e})",
                err=True,
            )

    def _write_bucket(buckets, base_dir: Path) -> Tuple[int, int]:
        written = 0
        failed = 0
        for rel_str, items in buckets.items():
            # --- choose which items to write (last / timestamp) ---
            if not timestamp_duplicates:
                # keep only last
                rel, body, _dt = items[-1]
                targets = [(rel, body)]
            else:
                # keep all with timestamp suffix; disambiguate same-microsecond collisions
                targets = []
                stamp_count: Dict[str, int] = {}
                for rel, body, dt in items:
                    stamp = _ts_suffix(dt)
                    name = rel.split("/")[-1]
                    if "." in name and not name.startswith("."):
                        stem, ext = rel.rsplit(".", 1)
                        ext_part = f".{ext}"
                    else:
                        stem, ext = rel, None
                        ext_part = ""
                    # shrink the stem so the suffixed name stays within NAME_MAX
                    # (255 bytes); filenamify's truncation ran before the suffix
                    # was known. Reserve: separator + stamp + _N counter + ext.
                    stem = _fit_stem(stem, reserve=len(ext_part.encode("utf-8")) + len(stamp) + 4)
                    base_ts = f"{stem}_{stamp}"
                    count = stamp_count.get(base_ts, 0)
                    stamp_count[base_ts] = count + 1
                    if count == 0:
                        rel_ts = f"{base_ts}{ext_part}"
                    else:
                        rel_ts = f"{base_ts}_{count}{ext_part}"
                    targets.append((rel_ts, body))

            for rel_path_str, body in targets:
                final_path = base_dir / rel_path_str

                if verbose:
                    # show paths relative to base_dir, like Node tool
                    click.echo(str(final_path.relative_to(base_dir)).replace("\\", "/"))

                # --- collision pre-checks (read-only; keep --dry-run counts honest) ---
                if _ancestor_is_file(final_path, base_dir):
                    click.echo(
                        f"[WARN] Skipping {rel_path_str}: an ancestor of '{final_path.parent}' is a file",
                        err=True,
                    )
                    failed += 1
                    continue
                if final_path.exists() and final_path.is_dir():
                    click.echo(
                        f"[WARN] Skipping {rel_path_str}: target path '{final_path}' is a directory",
                        err=True,
                    )
                    failed += 1
                    continue

                if dry_run:
                    written += 1
                    continue

                try:
                    final_path.parent.mkdir(parents=True, exist_ok=True)
                except NotADirectoryError:
                    # race: an ancestor appeared as a file after the pre-check
                    click.echo(
                        f"[WARN] Skipping {rel_path_str}: an ancestor of '{final_path.parent}' is a file",
                        err=True,
                    )
                    failed += 1
                    continue
                except OSError as e:
                    # permission denied, broken symlink ancestor, path over
                    # PATH_MAX, unwritable filesystem, ... — never abort the run
                    click.echo(
                        f"[WARN] Failed to create directory for {rel_path_str}: {e}",
                        err=True,
                    )
                    failed += 1
                    continue

                try:
                    final_path.write_bytes(body)
                    written += 1
                except IsADirectoryError:
                    click.echo(
                        f"[WARN] Skipping {rel_path_str}: tried to write to directory '{final_path}'",
                        err=True,
                    )
                    failed += 1
                except OSError as e:
                    click.echo(
                        f"[WARN] Failed to write {rel_path_str}: {e}",
                        err=True,
                    )
                    failed += 1

        return written, failed


    total_written = 0
    total_failed = 0
    # responses → outdir
    w, f = _write_bucket(resp_buckets, outdir)
    total_written += w
    total_failed += f

    # requests → sibling dir with "_requests" suffix
    if extract_requests:
        w, f = _write_bucket(req_buckets, outdir.with_name(outdir.name + "_requests"))
        total_written += w
        total_failed += f

    # curl commands → sibling dir with "_curl" suffix
    if extract_curl:
        w, f = _write_bucket(curl_buckets, outdir.with_name(outdir.name + "_curl"))
        total_written += w
        total_failed += f

    click.echo(f"{'Planned' if dry_run else 'Wrote'} {total_written} file(s).")
    if total_failed:
        click.echo(
            f"[WARN] {total_failed} file(s) "
            f"{'would not be writable' if dry_run else 'could not be written'} "
            "(path collisions or filesystem errors).",
            err=True,
        )
        raise SystemExit(1)

if __name__ == "__main__":
    cli()
