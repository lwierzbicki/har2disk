from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from har2disk import cli


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def make_entry(
    url="https://example.com/page.html",
    status=200,
    mime="text/html",
    body="<html>hello</html>",
    method="GET",
    started="2024-01-15T00:00:00.000Z",
    headers=None,
    cookies=None,
):
    return {
        "startedDateTime": started,
        "request": {
            "method": method,
            "url": url,
            "httpVersion": "HTTP/1.1",
            "headers": headers or [],
            "cookies": cookies or [],
        },
        "response": {
            "status": status,
            "content": {"mimeType": mime, "text": body},
        },
    }


def make_har(entries):
    return {"log": {"entries": entries}}


def run_cli(tmp_path, har_data, *extra_args):
    runner = CliRunner()
    har_file = tmp_path / "test.har"
    har_file.write_text(json.dumps(har_data), encoding="utf-8")
    out = tmp_path / "out"
    result = runner.invoke(cli, ["-i", str(har_file), "-o", str(out)] + list(extra_args))
    return result, out


# ---------------------------------------------------------------------------
# Basic extract
# ---------------------------------------------------------------------------

class TestBasicExtract:
    def test_single_entry_writes_correct_path(self, tmp_path):
        har = make_har([make_entry("https://example.com/style.css", mime="text/css", body="body {}")])
        result, out = run_cli(tmp_path, har)
        assert result.exit_code == 0
        assert (out / "example.com" / "style.css").read_text(encoding="utf-8") == "body {}"

    def test_wrote_count_in_output(self, tmp_path):
        har = make_har([make_entry("https://example.com/style.css", mime="text/css", body="x")])
        result, out = run_cli(tmp_path, har)
        assert "Wrote 1 file" in result.output


# ---------------------------------------------------------------------------
# Duplicate handling
# ---------------------------------------------------------------------------

class TestDuplicateHandling:
    def test_last_write_wins(self, tmp_path):
        har = make_har([
            make_entry("https://example.com/style.css", mime="text/css", body="first"),
            make_entry("https://example.com/style.css", mime="text/css", body="second"),
        ])
        result, out = run_cli(tmp_path, har)
        assert result.exit_code == 0
        assert (out / "example.com" / "style.css").read_text(encoding="utf-8") == "second"

    def test_timestamp_duplicates_both_written(self, tmp_path):
        har = make_har([
            make_entry("https://example.com/style.css", mime="text/css", body="first",
                       started="2024-01-15T10:00:00.000Z"),
            make_entry("https://example.com/style.css", mime="text/css", body="second",
                       started="2024-01-15T11:00:00.000Z"),
        ])
        result, out = run_cli(tmp_path, har, "--timestamp-duplicates")
        assert result.exit_code == 0
        files = list((out / "example.com").glob("style_*.css"))
        assert len(files) == 2

    def test_same_millisecond_counter_suffix(self, tmp_path):
        ts = "2024-01-15T10:00:00.000Z"
        har = make_har([
            make_entry("https://example.com/style.css", mime="text/css", body="a", started=ts),
            make_entry("https://example.com/style.css", mime="text/css", body="b", started=ts),
        ])
        result, out = run_cli(tmp_path, har, "--timestamp-duplicates")
        assert result.exit_code == 0
        files = list((out / "example.com").glob("style_*.css"))
        assert len(files) == 2
        names = {f.name for f in files}
        assert any("_1.css" in n for n in names)


# ---------------------------------------------------------------------------
# --remove-query-string
# ---------------------------------------------------------------------------

class TestRemoveQueryString:
    def test_query_absent_from_output_path(self, tmp_path):
        har = make_har([make_entry("https://example.com/search.html?q=test", mime="text/html", body="ok")])
        result, out = run_cli(tmp_path, har, "-r")
        assert result.exit_code == 0
        assert (out / "example.com" / "search.html").exists()

    def test_no_query_in_any_filename(self, tmp_path):
        har = make_har([make_entry("https://example.com/search.html?q=test", mime="text/html", body="ok")])
        result, out = run_cli(tmp_path, har, "-r")
        assert result.exit_code == 0
        assert not list(out.rglob("*q=test*"))


# ---------------------------------------------------------------------------
# --requests and --curl
# ---------------------------------------------------------------------------

class TestRequestsAndCurl:
    def test_requests_dir_created(self, tmp_path):
        har = make_har([make_entry("https://example.com/style.css", mime="text/css", body="css")])
        result, out = run_cli(tmp_path, har, "--requests")
        assert result.exit_code == 0
        req_dir = out.with_name(out.name + "_requests")
        assert req_dir.is_dir()
        assert any(f.is_file() for f in req_dir.rglob("*"))

    def test_requests_file_is_raw_http(self, tmp_path):
        har = make_har([make_entry("https://example.com/style.css", mime="text/css", body="css")])
        result, out = run_cli(tmp_path, har, "--requests")
        req_dir = out.with_name(out.name + "_requests")
        req_file = next(f for f in req_dir.rglob("*") if f.is_file())
        content = req_file.read_bytes().decode("utf-8", errors="replace")
        assert content.startswith("GET")
        assert "HTTP/1.1" in content

    def test_curl_dir_created(self, tmp_path):
        har = make_har([make_entry("https://example.com/style.css", mime="text/css", body="css")])
        result, out = run_cli(tmp_path, har, "--curl")
        assert result.exit_code == 0
        curl_dir = out.with_name(out.name + "_curl")
        assert curl_dir.is_dir()
        assert any(f.is_file() for f in curl_dir.rglob("*"))

    def test_curl_file_starts_with_curl(self, tmp_path):
        har = make_har([make_entry("https://example.com/style.css", mime="text/css", body="css")])
        result, out = run_cli(tmp_path, har, "--curl")
        curl_dir = out.with_name(out.name + "_curl")
        curl_file = next(f for f in curl_dir.rglob("*") if f.is_file())
        content = curl_file.read_bytes().decode("utf-8")
        assert content.startswith("curl")


# ---------------------------------------------------------------------------
# Filters
# ---------------------------------------------------------------------------

class TestFilters:
    def test_status_filter_excludes_404(self, tmp_path):
        har = make_har([
            make_entry("https://example.com/ok.txt", status=200, mime="text/plain", body="ok"),
            make_entry("https://example.com/notfound.txt", status=404, mime="text/plain", body="nope"),
        ])
        result, out = run_cli(tmp_path, har, "--status", "200")
        assert result.exit_code == 0
        assert (out / "example.com" / "ok.txt").exists()
        assert not (out / "example.com" / "notfound.txt").exists()

    def test_mime_filter_excludes_non_matching(self, tmp_path):
        har = make_har([
            make_entry("https://example.com/data.json", status=200, mime="application/json", body='{"a":1}'),
            make_entry("https://example.com/page.html", status=200, mime="text/html", body="<html/>"),
        ])
        result, out = run_cli(tmp_path, har, "--mime", "application/json")
        assert result.exit_code == 0
        assert (out / "example.com" / "data.json").exists()
        assert not (out / "example.com" / "page.html").exists()

    def test_host_filter_excludes_other_host(self, tmp_path):
        har = make_har([
            make_entry("https://example.com/style.css", mime="text/css", body="keep"),
            make_entry("https://other.com/style.css", mime="text/css", body="drop"),
        ])
        result, out = run_cli(tmp_path, har, "--host", "example.com")
        assert result.exit_code == 0
        assert (out / "example.com" / "style.css").exists()
        assert not (out / "other.com").exists()

    def test_exclude_host(self, tmp_path):
        har = make_har([
            make_entry("https://example.com/style.css", mime="text/css", body="keep"),
            make_entry("https://tracker.com/pixel.css", mime="text/css", body="drop"),
        ])
        result, out = run_cli(tmp_path, har, "--exclude-host", "tracker.com")
        assert result.exit_code == 0
        assert (out / "example.com").exists()
        assert not (out / "tracker.com").exists()

    def test_url_pattern_excludes_non_matching(self, tmp_path):
        har = make_har([
            make_entry("https://example.com/api/v1/data.json", mime="application/json", body="{}"),
            make_entry("https://example.com/static/style.css", mime="text/css", body="css"),
        ])
        result, out = run_cli(tmp_path, har, "--url-pattern", r"/api/")
        assert result.exit_code == 0
        assert (out / "example.com" / "api" / "v1" / "data.json").exists()
        assert not (out / "example.com" / "static").exists()

    def test_no_binary_excludes_images(self, tmp_path):
        har = make_har([
            make_entry("https://example.com/style.css", mime="text/css", body="css"),
            make_entry("https://example.com/logo.png", mime="image/png", body="fakepng"),
        ])
        result, out = run_cli(tmp_path, har, "--no-binary")
        assert result.exit_code == 0
        assert (out / "example.com" / "style.css").exists()
        assert not (out / "example.com" / "logo.png").exists()


# ---------------------------------------------------------------------------
# --dry-run
# ---------------------------------------------------------------------------

class TestDryRun:
    def test_dry_run_writes_no_files(self, tmp_path):
        har = make_har([make_entry("https://example.com/style.css", mime="text/css", body="css")])
        result, out = run_cli(tmp_path, har, "--dry-run")
        assert result.exit_code == 0
        assert not out.exists()

    def test_dry_run_output_says_planned(self, tmp_path):
        har = make_har([make_entry("https://example.com/style.css", mime="text/css", body="css")])
        result, out = run_cli(tmp_path, har, "--dry-run")
        assert "Planned" in result.output


# ---------------------------------------------------------------------------
# --verbose
# ---------------------------------------------------------------------------

class TestVerbose:
    def test_verbose_prints_path(self, tmp_path):
        har = make_har([make_entry("https://example.com/style.css", mime="text/css", body="css")])
        result, out = run_cli(tmp_path, har, "--verbose")
        assert result.exit_code == 0
        assert "example.com/style.css" in result.output


# ---------------------------------------------------------------------------
# Invalid / edge-case HAR
# ---------------------------------------------------------------------------

class TestInvalidHar:
    def test_missing_log_key_exits_nonzero(self, tmp_path):
        runner = CliRunner()
        har_file = tmp_path / "bad.har"
        har_file.write_text(json.dumps({"notlog": {}}), encoding="utf-8")
        out = tmp_path / "out"
        result = runner.invoke(cli, ["-i", str(har_file), "-o", str(out)])
        assert result.exit_code != 0

    def test_missing_log_key_error_message(self, tmp_path):
        runner = CliRunner()
        har_file = tmp_path / "bad.har"
        har_file.write_text(json.dumps({"notlog": {}}), encoding="utf-8")
        out = tmp_path / "out"
        result = runner.invoke(cli, ["-i", str(har_file), "-o", str(out)])
        assert "log" in result.output.lower() or "Error" in result.output

    def test_empty_entries_exits_zero(self, tmp_path):
        result, out = run_cli(tmp_path, make_har([]))
        assert result.exit_code == 0

    def test_empty_entries_message(self, tmp_path):
        result, out = run_cli(tmp_path, make_har([]))
        assert "No entries" in result.output


# ---------------------------------------------------------------------------
# Entry edge cases
# ---------------------------------------------------------------------------

class TestEdgeCases:
    def test_entry_with_no_body_skipped(self, tmp_path):
        entry = make_entry("https://example.com/style.css", mime="text/css")
        del entry["response"]["content"]["text"]
        result, out = run_cli(tmp_path, make_har([entry]))
        assert result.exit_code == 0
        assert not out.exists()

    def test_file_dir_collision_skipped(self, tmp_path):
        # Entry 1 writes example.com/api.json as a file.
        # Entry 2 maps to example.com/api.json/sub.json — its parent is the file above.
        # The collision guard should skip entry 2.
        har = make_har([
            make_entry("https://example.com/api.json", mime="application/json", body='{"v":1}'),
            make_entry("https://example.com/api.json/sub", mime="application/json", body='{"v":2}'),
        ])
        result, out = run_cli(tmp_path, har, "--verbose")
        assert result.exit_code == 0
        assert (out / "example.com" / "api.json").is_file()
        assert not (out / "example.com" / "api.json" / "sub.json").exists()
