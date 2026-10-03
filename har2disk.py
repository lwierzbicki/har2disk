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

# ---------- utils: filenamify & humanize ----------

ILLEGAL_CHARS = r'%<>:"\\|?*\x00-\x1F'
_illegal_re = re.compile(r'[%<>:"\\|?*\x00-\x1f]')

WINDOWS_RESERVED = {
    "con","prn","aux","nul",
    *(f"com{i}" for i in range(1,10)),
    *(f"lpt{i}" for i in range(1,10)),
}

def filenamify(seg: str, max_length: int = 255) -> str:
    seg = seg.strip()
    seg = _illegal_re.sub("_", seg)
    seg = seg.replace("/", "_")
    seg = seg.strip(" .")
    if seg.lower() in WINDOWS_RESERVED:
        seg = f"_{seg}_"
    if not seg:
        seg = "_"
    if len(seg) > max_length:
        seg = seg[:max_length]
    return seg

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

    port = p.port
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
}

_BINARY_MIME_PREFIXES = ("image/", "video/", "audio/", "font/")
_BINARY_MIME_EXACT = {
    "application/octet-stream", "application/pdf", "application/wasm",
    "application/zip", "application/x-tar", "application/x-7z-compressed",
    "application/x-rar-compressed",
}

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
        dirnames[-1] = f"{file_name}.{ext}"

    return "/".join(dirnames)

# ---------- response body extraction ----------

def _response_bytes(entry: dict) -> Optional[bytes]:
    content = ((entry.get("response") or {}).get("content") or {})
    text = content.get("text")
    if text is None:
        return None
    enc = (content.get("encoding") or "").lower()
    if enc == "base64":
        try:
            return base64.b64decode(text)
        except Exception:
            return None
    try:
        return text.encode("utf-8")
    except Exception:
        return None

# ---------- request serialization (raw HTTP message) ----------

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
            try:
                return base64.b64decode(text)
            except Exception:
                return None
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

    method = (req.get("method") or "GET").upper()
    version = (req.get("httpVersion") or "HTTP/1.1")
    # Use raw path + query as in the actual request (do NOT apply -r flag here)
    path = p.path or "/"
    if p.query:
        path = f"{path}?{p.query}"

    # Start with headers from HAR (preserve order)
    headers = req.get("headers") or []
    header_lines: List[str] = []
    seen = { (h.get("name") or "").lower() for h in headers }

    for h in headers:
        name = (h.get("name") or "").strip()
        value = "" if h.get("value") is None else str(h.get("value"))
        if not name:
            continue
        header_lines.append(f"{name}: {value}")

    # Ensure Host header
    if "host" not in seen:
        hostval = _format_host(p.hostname, p.scheme, p.port)
        header_lines.append(f"Host: {hostval}")

    # Ensure Cookie header (if cookies present and not already included)
    if "cookie" not in seen:
        cookies = req.get("cookies") or []
        if cookies:
            cookie_str = "; ".join(
                f"{c.get('name','')}={'' if c.get('value') is None else c.get('value')}"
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

def _mime_matches(mime: str, patterns: Tuple[str, ...]) -> bool:
    m = mime.lower()
    return any(fnmatch.fnmatch(m, p.lower()) for p in patterns)

def _is_binary_mime(mime: str) -> bool:
    m = mime.lower()
    return any(m.startswith(p) for p in _BINARY_MIME_PREFIXES) or m in _BINARY_MIME_EXACT

def _curl_command_bytes(entry: dict) -> Optional[bytes]:
    req = entry.get("request") or {}
    url = (req.get("url") or "").strip()
    if not url:
        return None
    method = (req.get("method") or "GET").upper()
    parts = ["curl"]
    if method != "GET":
        parts += ["-X", shlex.quote(method)]
    parts.append(shlex.quote(url))
    for h in (req.get("headers") or []):
        name = (h.get("name") or "").strip()
        if not name or name.startswith(":"):
            continue
        value = "" if h.get("value") is None else str(h["value"])
        parts += ["-H", shlex.quote(f"{name}: {value}")]
    pd = req.get("postData")
    if isinstance(pd, dict) and pd.get("text"):
        parts += ["--data-raw", shlex.quote(pd["text"])]
    return (" \\\n  ".join(parts) + "\n").encode("utf-8")

# ---------- CLI ----------

@click.command(context_settings=dict(help_option_names=["-h", "--help"]))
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
              help="Only extract entries with this HTTP status (200, 2xx, 200-299). Repeatable.")
@click.option("--mime", "mime_filter", multiple=True, metavar="PATTERN",
              help="Only extract entries whose MIME type matches (fnmatch, e.g. 'application/*'). Repeatable.")
@click.option("--host", "host_filter", multiple=True, metavar="HOSTNAME",
              help="Only extract entries from this host. Repeatable.")
@click.option("--exclude-host", multiple=True, metavar="HOSTNAME",
              help="Exclude entries from this host. Repeatable.")
@click.option("--url-pattern", multiple=True, metavar="REGEX",
              help="Only extract entries whose URL matches this regex. Repeatable.")
@click.option("--no-binary", is_flag=True, default=False,
              help="Skip binary responses (images, video, audio, fonts, etc.).")
@click.option("--dry-run", is_flag=True, default=False, help="Preview without writing files.")
@click.option("--verbose", is_flag=True, default=False, help="Print each generated path.")
def cli(har_file: Path, outdir: Path, remove_query_string: bool,
        timestamp_duplicates: bool, extract_requests: bool, extract_curl: bool,
        status_filter: Tuple[str, ...], mime_filter: Tuple[str, ...],
        host_filter: Tuple[str, ...], exclude_host: Tuple[str, ...],
        url_pattern: Tuple[str, ...], no_binary: bool,
        dry_run: bool, verbose: bool):
    """Extract responses and (optionally) raw HTTP requests from HAR following the given path rules."""
    try:
        data = json.loads(har_file.read_text(encoding="utf-8"))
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

    _host_filter_set = {h.lower() for h in host_filter}
    _excl_host_set = {h.lower() for h in exclude_host}

    for en in entries:
        # -- filters --
        url = ((en.get("request") or {}).get("url") or "")
        host = (urlparse(url).hostname or "").lower()
        status = ((en.get("response") or {}).get("status") or 0)
        mime_raw = (((en.get("response") or {}).get("content") or {}).get("mimeType") or "")
        mime_base = mime_raw.split(";")[0].strip().lower()

        if status_filter and not _status_matches(status, status_filter):
            continue
        if _host_filter_set and host not in _host_filter_set:
            continue
        if _excl_host_set and host in _excl_host_set:
            continue
        if url_pattern and not any(re.search(p, url) for p in url_pattern):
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

    def _write_bucket(buckets, base_dir: Path) -> int:
        written = 0
        for rel_str, items in buckets.items():
            # --- choose which items to write (last / timestamp) ---
            if not timestamp_duplicates:
                # keep only last
                rel, body, _dt = items[-1]
                targets = [(rel, body)]
            else:
                # keep all with timestamp suffix; disambiguate same-millisecond collisions
                targets = []
                stamp_count: Dict[str, int] = {}
                for rel, body, dt in items:
                    stamp = _ts_suffix(dt)
                    name = rel.split("/")[-1]
                    if "." in name and not name.startswith("."):
                        stem, ext = rel.rsplit(".", 1)
                        base_ts = f"{stem}_{stamp}"
                        ext_part = f".{ext}"
                    else:
                        base_ts = f"{rel}_{stamp}"
                        ext_part = ""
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

                if dry_run:
                    continue

                parent = final_path.parent

                # --- 1) parent exists and is a *file* → we cannot turn it into a dir ---
                if parent.exists() and not parent.is_dir():
                    if verbose:
                        click.echo(
                            f"[WARN] Skipping {rel_path_str}: parent path '{parent}' is a file",
                            err=True,
                        )
                    continue

                # ensure parent directory exists
                try:
                    parent.mkdir(parents=True, exist_ok=True)
                except NotADirectoryError:
                    if verbose:
                        click.echo(
                            f"[WARN] Skipping {rel_path_str}: an ancestor of '{parent}' is a file",
                            err=True,
                        )
                    continue

                # --- 2) target path is already a directory (file-vs-dir collision other way) ---
                if final_path.exists() and final_path.is_dir():
                    if verbose:
                        click.echo(
                            f"[WARN] Skipping {rel_path_str}: target path '{final_path}' is a directory",
                            err=True,
                        )
                    continue

                try:
                    final_path.write_bytes(body)
                    written += 1
                except IsADirectoryError:
                    # Just in case the dir/file race happens anyway
                    if verbose:
                        click.echo(
                            f"[WARN] Skipping {rel_path_str}: tried to write to directory '{final_path}'",
                            err=True,
                        )
                    continue
                except OSError as e:
                    if verbose:
                        click.echo(
                            f"[WARN] Failed to write {rel_path_str}: {e}",
                            err=True,
                        )
                    continue

        return written


    total_written = 0
    # responses → outdir
    total_written += _write_bucket(resp_buckets, outdir)

    # requests → sibling dir with "_requests" suffix
    if extract_requests:
        req_outdir = outdir.with_name(outdir.name + "_requests")
        total_written += _write_bucket(req_buckets, req_outdir)

    # curl commands → sibling dir with "_curl" suffix
    if extract_curl:
        curl_outdir = outdir.with_name(outdir.name + "_curl")
        total_written += _write_bucket(curl_buckets, curl_outdir)

    click.echo(f"{'Planned' if dry_run else 'Wrote'} {total_written} file(s).")

if __name__ == "__main__":
    cli()
