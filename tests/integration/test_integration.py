from __future__ import annotations

import json
import os
import shlex
from pathlib import Path

import pytest
from click.testing import CliRunner

from har2disk import cli

pytestmark = pytest.mark.integration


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
    result = runner.invoke(cli, ["-i", str(har_file), "-o", str(out), *list(extra_args)])
    return result, out


# ---------------------------------------------------------------------------
# Basic extract
# ---------------------------------------------------------------------------


class TestBasicExtract:
    def test_single_entry_writes_correct_path(self, tmp_path):
        har = make_har(
            [make_entry("https://example.com/style.css", mime="text/css", body="body {}")]
        )
        result, out = run_cli(tmp_path, har)
        assert result.exit_code == 0
        assert (out / "example.com" / "style.css").read_text(encoding="utf-8") == "body {}"

    def test_wrote_count_in_output(self, tmp_path):
        har = make_har([make_entry("https://example.com/style.css", mime="text/css", body="x")])
        result, _out = run_cli(tmp_path, har)
        assert "Wrote 1 file" in result.output


# ---------------------------------------------------------------------------
# Duplicate handling
# ---------------------------------------------------------------------------


class TestDuplicateHandling:
    def test_last_write_wins(self, tmp_path):
        har = make_har(
            [
                make_entry("https://example.com/style.css", mime="text/css", body="first"),
                make_entry("https://example.com/style.css", mime="text/css", body="second"),
            ]
        )
        result, out = run_cli(tmp_path, har)
        assert result.exit_code == 0
        assert (out / "example.com" / "style.css").read_text(encoding="utf-8") == "second"

    def test_timestamp_duplicates_both_written(self, tmp_path):
        har = make_har(
            [
                make_entry(
                    "https://example.com/style.css",
                    mime="text/css",
                    body="first",
                    started="2024-01-15T10:00:00.000Z",
                ),
                make_entry(
                    "https://example.com/style.css",
                    mime="text/css",
                    body="second",
                    started="2024-01-15T11:00:00.000Z",
                ),
            ]
        )
        result, out = run_cli(tmp_path, har, "--timestamp-duplicates")
        assert result.exit_code == 0
        files = list((out / "example.com").glob("style_*.css"))
        assert len(files) == 2

    def test_same_millisecond_counter_suffix(self, tmp_path):
        ts = "2024-01-15T10:00:00.000Z"
        har = make_har(
            [
                make_entry("https://example.com/style.css", mime="text/css", body="a", started=ts),
                make_entry("https://example.com/style.css", mime="text/css", body="b", started=ts),
            ]
        )
        result, out = run_cli(tmp_path, har, "--timestamp-duplicates")
        assert result.exit_code == 0
        files = list((out / "example.com").glob("style_*.css"))
        assert len(files) == 2
        names = {f.name for f in files}
        assert any("_1.css" in n for n in names)

    def test_unparseable_started_warns_and_uses_wallclock(self, tmp_path):
        entry = make_entry(
            "https://example.com/page.html",
            started="not-a-date",
        )
        result, out = run_cli(tmp_path, make_har([entry]), "--timestamp-duplicates")
        assert result.exit_code == 0
        assert "[WARN]" in result.output
        assert "Unparseable startedDateTime" in result.output
        # wall-clock fallback still produces a valid microsecond suffix
        files = list((out / "example.com").glob("page_*.html"))
        assert len(files) == 1

    def test_dotfile_leading_dot_stripped_when_timestamped(self, tmp_path):
        # filenamify strips the leading dot (Windows-hostile), so ".env"
        # becomes "env" and then gains ".txt" from the MIME map; the suffix
        # is inserted before the extension
        entry = make_entry("https://example.com/.env", mime="text/plain", body="X=1")
        result, out = run_cli(tmp_path, make_har([entry]), "--timestamp-duplicates")
        assert result.exit_code == 0
        files = list((out / "example.com").glob("env_*.txt"))
        assert len(files) == 1


# ---------------------------------------------------------------------------
# --remove-query-string
# ---------------------------------------------------------------------------


class TestRemoveQueryString:
    def test_query_absent_from_output_path(self, tmp_path):
        har = make_har(
            [make_entry("https://example.com/search.html?q=test", mime="text/html", body="ok")]
        )
        result, out = run_cli(tmp_path, har, "-r")
        assert result.exit_code == 0
        assert (out / "example.com" / "search.html").exists()

    def test_no_query_in_any_filename(self, tmp_path):
        har = make_har(
            [make_entry("https://example.com/search.html?q=test", mime="text/html", body="ok")]
        )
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
        _result, out = run_cli(tmp_path, har, "--requests")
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
        _result, out = run_cli(tmp_path, har, "--curl")
        curl_dir = out.with_name(out.name + "_curl")
        curl_file = next(f for f in curl_dir.rglob("*") if f.is_file())
        content = curl_file.read_bytes().decode("utf-8")
        assert content.startswith("curl")


# ---------------------------------------------------------------------------
# Filters
# ---------------------------------------------------------------------------


class TestFilters:
    def test_status_filter_excludes_404(self, tmp_path):
        har = make_har(
            [
                make_entry("https://example.com/ok.txt", status=200, mime="text/plain", body="ok"),
                make_entry(
                    "https://example.com/notfound.txt", status=404, mime="text/plain", body="nope"
                ),
            ]
        )
        result, out = run_cli(tmp_path, har, "--status", "200")
        assert result.exit_code == 0
        assert (out / "example.com" / "ok.txt").exists()
        assert not (out / "example.com" / "notfound.txt").exists()

    def test_mime_filter_excludes_non_matching(self, tmp_path):
        har = make_har(
            [
                make_entry(
                    "https://example.com/data.json",
                    status=200,
                    mime="application/json",
                    body='{"a":1}',
                ),
                make_entry(
                    "https://example.com/page.html", status=200, mime="text/html", body="<html/>"
                ),
            ]
        )
        result, out = run_cli(tmp_path, har, "--mime", "application/json")
        assert result.exit_code == 0
        assert (out / "example.com" / "data.json").exists()
        assert not (out / "example.com" / "page.html").exists()

    def test_host_filter_excludes_other_host(self, tmp_path):
        har = make_har(
            [
                make_entry("https://example.com/style.css", mime="text/css", body="keep"),
                make_entry("https://other.com/style.css", mime="text/css", body="drop"),
            ]
        )
        result, out = run_cli(tmp_path, har, "--host", "example.com")
        assert result.exit_code == 0
        assert (out / "example.com" / "style.css").exists()
        assert not (out / "other.com").exists()

    def test_exclude_host(self, tmp_path):
        har = make_har(
            [
                make_entry("https://example.com/style.css", mime="text/css", body="keep"),
                make_entry("https://tracker.com/pixel.css", mime="text/css", body="drop"),
            ]
        )
        result, out = run_cli(tmp_path, har, "--exclude-host", "tracker.com")
        assert result.exit_code == 0
        assert (out / "example.com").exists()
        assert not (out / "tracker.com").exists()

    def test_url_pattern_excludes_non_matching(self, tmp_path):
        har = make_har(
            [
                make_entry(
                    "https://example.com/api/v1/data.json", mime="application/json", body="{}"
                ),
                make_entry("https://example.com/static/style.css", mime="text/css", body="css"),
            ]
        )
        result, out = run_cli(tmp_path, har, "--url-pattern", r"/api/")
        assert result.exit_code == 0
        assert (out / "example.com" / "api" / "v1" / "data.json").exists()
        assert not (out / "example.com" / "static").exists()

    def test_no_binary_excludes_images(self, tmp_path):
        har = make_har(
            [
                make_entry("https://example.com/style.css", mime="text/css", body="css"),
                make_entry("https://example.com/logo.png", mime="image/png", body="fakepng"),
            ]
        )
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
        result, _out = run_cli(tmp_path, har, "--dry-run")
        assert "Planned" in result.output


# ---------------------------------------------------------------------------
# --verbose
# ---------------------------------------------------------------------------


class TestVerbose:
    def test_verbose_prints_path(self, tmp_path):
        har = make_har([make_entry("https://example.com/style.css", mime="text/css", body="css")])
        result, _out = run_cli(tmp_path, har, "--verbose")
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
        result, _out = run_cli(tmp_path, make_har([]))
        assert result.exit_code == 0

    def test_empty_entries_message(self, tmp_path):
        result, _out = run_cli(tmp_path, make_har([]))
        assert "No entries" in result.output

    def test_log_not_dict_clean_error(self, tmp_path):
        runner = CliRunner()
        har_file = tmp_path / "bad.har"
        har_file.write_text(json.dumps({"log": 5}), encoding="utf-8")
        out = tmp_path / "out"
        result = runner.invoke(cli, ["-i", str(har_file), "-o", str(out)])
        assert result.exit_code != 0
        assert "log.entries" in result.output

    def test_entries_not_list_clean_error(self, tmp_path):
        runner = CliRunner()
        har_file = tmp_path / "bad.har"
        har_file.write_text(json.dumps({"log": {"entries": 5}}), encoding="utf-8")
        out = tmp_path / "out"
        result = runner.invoke(cli, ["-i", str(har_file), "-o", str(out)])
        assert result.exit_code != 0
        assert "log.entries" in result.output

    def test_undecodable_har_bytes_clean_error(self, tmp_path):
        # not valid UTF-8 -> read failure must be a clean ClickException
        runner = CliRunner()
        har_file = tmp_path / "bad.har"
        har_file.write_bytes(b"\xff\xfe\x00broken")
        out = tmp_path / "out"
        result = runner.invoke(cli, ["-i", str(har_file), "-o", str(out)])
        assert result.exit_code != 0
        assert "Failed to read HAR" in result.output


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
        har = make_har(
            [
                make_entry("https://example.com/api.json", mime="application/json", body='{"v":1}'),
                make_entry(
                    "https://example.com/api.json/sub", mime="application/json", body='{"v":2}'
                ),
            ]
        )
        result, out = run_cli(tmp_path, har, "--verbose")
        assert result.exit_code == 1
        assert (out / "example.com" / "api.json").is_file()
        assert not (out / "example.com" / "api.json" / "sub.json").exists()


# ---------------------------------------------------------------------------
# Dry-run accuracy
# ---------------------------------------------------------------------------


class TestDryRunAccuracy:
    def test_dry_run_reports_accurate_count(self, tmp_path):
        har = make_har(
            [
                make_entry("https://example.com/a.css", mime="text/css", body="a"),
                make_entry("https://other.com/b.css", mime="text/css", body="b"),
            ]
        )
        result, _out = run_cli(tmp_path, har, "--dry-run")
        assert result.exit_code == 0
        assert "Planned 2 file" in result.output

    def test_dry_run_count_excludes_parent_file_collision(self, tmp_path):
        out = tmp_path / "out"
        (out / "example.com").mkdir(parents=True)
        (out / "example.com" / "api.json").write_text("x", encoding="utf-8")
        har = make_har(
            [
                make_entry("https://example.com/ok.css", mime="text/css", body="ok"),
                make_entry("https://example.com/api.json/sub", mime="application/json", body="{}"),
            ]
        )
        result, out = run_cli(tmp_path, har, "--dry-run")
        assert result.exit_code == 1
        assert "Planned 1 file" in result.output

    def test_dry_run_count_excludes_target_dir_collision(self, tmp_path):
        out = tmp_path / "out"
        (out / "example.com" / "page.css").mkdir(parents=True)
        har = make_har([make_entry("https://example.com/page.css", mime="text/css", body="ok")])
        result, out = run_cli(tmp_path, har, "--dry-run")
        assert result.exit_code == 1
        assert "Planned 0 file" in result.output


# ---------------------------------------------------------------------------
# Warnings go to stderr regardless of --verbose
# ---------------------------------------------------------------------------


class TestWarningVisibility:
    def test_collision_warns_without_verbose(self, tmp_path):
        out = tmp_path / "out"
        (out / "example.com").mkdir(parents=True)
        (out / "example.com" / "api.json").write_text("x", encoding="utf-8")
        har = make_har(
            [make_entry("https://example.com/api.json/sub", mime="application/json", body="{}")]
        )
        result, out = run_cli(tmp_path, har)
        assert result.exit_code == 1
        assert "Wrote 0 file" in result.output
        assert "[WARN]" in result.output


# ---------------------------------------------------------------------------
# Undecodable bodies warn instead of vanishing silently
# ---------------------------------------------------------------------------


class TestUndecodableBodies:
    def test_invalid_base64_body_warns(self, tmp_path):
        entry = make_entry("https://example.com/x.json", mime="application/json")
        entry["response"]["content"] = {
            "mimeType": "application/json",
            "text": "!!!!not-base64!!!!",
            "encoding": "base64",
        }
        result, _out = run_cli(tmp_path, make_har([entry]))
        assert result.exit_code == 0
        assert "Wrote 0 file" in result.output
        assert "[WARN]" in result.output

    def test_absent_body_still_silent(self, tmp_path):
        # only *undecodable* bodies warn; an absent body stays silent
        entry = make_entry("https://example.com/style.css", mime="text/css")
        del entry["response"]["content"]["text"]
        result, _out = run_cli(tmp_path, make_har([entry]))
        assert result.exit_code == 0
        assert "[WARN]" not in result.output

    def test_lone_surrogate_body_warns(self, tmp_path):
        entry = make_entry("https://example.com/x.json", mime="application/json")
        entry["response"]["content"] = {"mimeType": "application/json", "text": "ok\ud800"}
        result, _out = run_cli(tmp_path, make_har([entry]))
        assert result.exit_code == 0
        assert "[WARN]" in result.output

    def test_invalid_base64_postdata_warns_with_requests(self, tmp_path):
        entry = make_entry("https://example.com/x", method="POST")
        entry["request"]["postData"] = {"text": "!!!!not-base64!!!!", "encoding": "base64"}
        result, _out = run_cli(tmp_path, make_har([entry]), "--requests")
        assert result.exit_code == 0
        assert "[WARN]" in result.output
        # the raw request is still written, just without the body
        assert (tmp_path / "out_requests" / "example.com" / "x" / "index.html").is_file()


# ---------------------------------------------------------------------------
# Exit codes: write failures are detectable by scripts
# ---------------------------------------------------------------------------


class TestExitCodes:
    def test_clean_run_exits_zero(self, tmp_path):
        result, _out = run_cli(tmp_path, make_har([make_entry()]))
        assert result.exit_code == 0

    def test_all_writes_failed_exits_nonzero(self, tmp_path):
        out = tmp_path / "out"
        out.mkdir()
        (out / "example.com").write_text("blocker", encoding="utf-8")
        har = make_har([make_entry("https://example.com/a/b.html")])
        result, out = run_cli(tmp_path, har)
        assert result.exit_code == 1
        assert "Wrote 0 file" in result.output
        assert "[WARN]" in result.output

    def test_partial_failure_exits_nonzero_but_writes_rest(self, tmp_path):
        out = tmp_path / "out"
        (out / "example.com").mkdir(parents=True)
        (out / "example.com" / "api.json").write_text("x", encoding="utf-8")
        har = make_har(
            [
                make_entry("https://example.com/ok.css", mime="text/css", body="ok"),
                make_entry("https://example.com/api.json/sub", mime="application/json", body="{}"),
            ]
        )
        result, out = run_cli(tmp_path, har)
        assert result.exit_code == 1
        assert "Wrote 1 file" in result.output
        assert (out / "example.com" / "ok.css").is_file()


# ---------------------------------------------------------------------------
# Filesystem robustness: no tracebacks, soft-fail per file
# ---------------------------------------------------------------------------


class TestFilesystemRobustness:
    def test_broken_symlink_ancestor_soft_fails(self, tmp_path):
        out = tmp_path / "out"
        out.mkdir()
        (out / "example.com").symlink_to(tmp_path / "missing-target")
        result, out = run_cli(tmp_path, make_har([make_entry()]))
        assert result.exit_code == 1
        assert isinstance(result.exception, SystemExit)
        assert "[WARN]" in result.output

    def test_deep_path_over_pathmax_soft_fails(self, tmp_path):
        url = "https://example.com/" + "/".join(["a" * 200] * 40)
        result, _out = run_cli(
            tmp_path, make_har([make_entry(url, mime="application/json", body="{}")])
        )
        assert result.exit_code == 1
        assert isinstance(result.exception, SystemExit)
        assert "[WARN]" in result.output

    def test_precheck_oserror_soft_fails(self, tmp_path, monkeypatch):
        # Before Python 3.14, Path.exists() raises ENAMETOOLONG for a path over
        # PATH_MAX instead of returning False; simulate that on every version.
        def boom(self, *args, **kwargs):
            raise OSError(36, "File name too long")

        monkeypatch.setattr(Path, "exists", boom)
        har_file = tmp_path / "t.har"
        har_file.write_text(json.dumps(make_har([make_entry()])), encoding="utf-8")
        result = CliRunner().invoke(cli, ["-i", str(har_file), "-o", str(tmp_path / "out")])
        assert result.exit_code == 1
        assert isinstance(result.exception, SystemExit)
        assert "[WARN] Failed to inspect target path" in result.output

    @pytest.mark.skipif(
        getattr(os, "geteuid", lambda: -1)() == 0,
        reason="root ignores directory write permissions",
    )
    def test_unwritable_outdir_soft_fails(self, tmp_path):
        ro = tmp_path / "ro"
        ro.mkdir()
        ro.chmod(0o555)
        har_file = tmp_path / "t.har"
        har_file.write_text(json.dumps(make_har([make_entry()])), encoding="utf-8")
        runner = CliRunner()
        result = runner.invoke(cli, ["-i", str(har_file), "-o", str(ro / "out")])
        assert result.exit_code == 1
        assert isinstance(result.exception, SystemExit)
        assert "[WARN]" in result.output


# ---------------------------------------------------------------------------
# Write-path race conditions (mkdir/write failing after the read-only pre-checks)
# ---------------------------------------------------------------------------


class TestWritePathRaces:
    """Simulate failures that only strike between the collision pre-checks and
    the actual mkdir/write — the handlers must soft-fail, never abort the run."""

    def test_mkdir_notadir_race_soft_fails(self, tmp_path, monkeypatch):
        real_mkdir = Path.mkdir

        def boom(self, *args, **kwargs):
            if "example.com" in self.parts:
                raise NotADirectoryError("ancestor became a file")
            return real_mkdir(self, *args, **kwargs)

        monkeypatch.setattr(Path, "mkdir", boom)
        result, _out = run_cli(tmp_path, make_har([make_entry()]))
        assert result.exit_code == 1
        assert "is a file" in result.output
        assert "Wrote 0 file" in result.output

    def test_write_oserror_soft_fails(self, tmp_path, monkeypatch):
        real_write = Path.write_bytes

        def boom(self, data):
            if "example.com" in self.parts:
                raise OSError("disk full")
            return real_write(self, data)

        monkeypatch.setattr(Path, "write_bytes", boom)
        result, _out = run_cli(tmp_path, make_har([make_entry()]))
        assert result.exit_code == 1
        assert "Failed to write" in result.output
        assert "Wrote 0 file" in result.output

    def test_write_isadir_soft_fails(self, tmp_path, monkeypatch):
        real_write = Path.write_bytes

        def boom(self, data):
            if "example.com" in self.parts:
                raise IsADirectoryError("target became a directory")
            return real_write(self, data)

        monkeypatch.setattr(Path, "write_bytes", boom)
        result, _out = run_cli(tmp_path, make_har([make_entry()]))
        assert result.exit_code == 1
        assert "tried to write to directory" in result.output


# ---------------------------------------------------------------------------
# Multibyte (non-ASCII) long names fit NAME_MAX in bytes
# ---------------------------------------------------------------------------


class TestMultibyteNames:
    def test_long_cjk_name_written(self, tmp_path):
        url = "https://example.com/" + "例" * 200
        result, out = run_cli(
            tmp_path, make_har([make_entry(url, mime="application/json", body="{}")])
        )
        assert result.exit_code == 0
        assert "Wrote 1 file" in result.output
        files = [p for p in (out / "example.com").iterdir() if p.is_file()]
        assert len(files) == 1
        assert len(files[0].name.encode("utf-8")) <= 255

    def test_long_cjk_name_timestamped(self, tmp_path):
        url = "https://example.com/" + "例" * 200
        result, out = run_cli(
            tmp_path,
            make_har([make_entry(url, mime="application/json", body="{}")]),
            "--timestamp-duplicates",
        )
        assert result.exit_code == 0
        assert "Wrote 1 file" in result.output
        files = [p for p in (out / "example.com").iterdir() if p.is_file()]
        assert len(files) == 1
        assert len(files[0].name.encode("utf-8")) <= 255


# ---------------------------------------------------------------------------
# Replay fidelity: curl method + CRLF sanitization
# ---------------------------------------------------------------------------


class TestReplayFidelity:
    def test_curl_get_with_body_keeps_get(self, tmp_path):
        entry = make_entry("https://example.com/x", method="GET")
        entry["request"]["postData"] = {"text": "a=b"}
        result, _out = run_cli(tmp_path, make_har([entry]), "--curl")
        assert result.exit_code == 0
        cmd = (tmp_path / "out_curl" / "example.com" / "x" / "index.html").read_text(
            encoding="utf-8"
        )
        cmd = cmd.replace(" \\\n  ", " ")  # flatten line continuations
        assert "-X GET" in cmd
        assert "--data-raw" in cmd

    def test_requests_crlf_not_smuggled(self, tmp_path):
        entry = make_entry(
            "https://example.com/x",
            headers=[{"name": "X-Evil", "value": "y\r\nInjected: 1"}],
        )
        result, _out = run_cli(tmp_path, make_har([entry]), "--requests")
        assert result.exit_code == 0
        raw = (tmp_path / "out_requests" / "example.com" / "x" / "index.html").read_bytes()
        assert b"\r\nInjected: 1" not in raw

    def test_curl_crlf_not_smuggled(self, tmp_path):
        # Executing the emitted curl command passes -H values verbatim; curl
        # splits embedded CRLF into real header lines on the wire, so the
        # command must not carry hostile line breaks into any argv token.
        entry = make_entry(
            "https://example.com/x",
            headers=[{"name": "X-Evil", "value": "y\r\nInjected: 1"}],
        )
        result, _out = run_cli(tmp_path, make_har([entry]), "--curl")
        assert result.exit_code == 0
        cmd_file = tmp_path / "out_curl" / "example.com" / "x" / "index.html"
        cmd = cmd_file.read_text(encoding="utf-8")
        argv = shlex.split(cmd.replace(" \\\n  ", " "))
        assert all("\r" not in tok and "\n" not in tok for tok in argv)
        assert "X-Evil: y  Injected: 1" in argv


# ---------------------------------------------------------------------------
# --timestamp-duplicates with long filenames
# ---------------------------------------------------------------------------


class TestTimestampDuplicatesLongNames:
    def test_all_entries_written_and_names_fit_255(self, tmp_path):
        # Both URLs truncate to the same 255-char filename component, then the
        # timestamp suffix must not push the final name past the 255-byte limit.
        name = "a" * 250 + ".json"
        har = make_har(
            [
                make_entry(
                    f"https://example.com/{name}",
                    mime="application/json",
                    body="{}",
                    started="2024-01-15T10:00:00.000Z",
                ),
                make_entry(
                    f"https://example.com/{name}x",
                    mime="application/json",
                    body="{}",
                    started="2024-01-15T11:00:00.000Z",
                ),
            ]
        )
        result, out = run_cli(tmp_path, har, "--timestamp-duplicates")
        assert result.exit_code == 0
        assert "Wrote 2 file" in result.output
        files = [p for p in (out / "example.com").iterdir() if p.is_file()]
        assert len(files) == 2
        assert all(len(p.name) <= 255 for p in files)
        assert "[WARN]" not in result.output


# ---------------------------------------------------------------------------
# Filter pattern validation
# ---------------------------------------------------------------------------


class TestUrlPatternValidation:
    def test_invalid_regex_clean_error(self, tmp_path):
        result, _out = run_cli(tmp_path, make_har([make_entry()]), "--url-pattern", "(")
        assert result.exit_code == 1
        assert isinstance(result.exception, SystemExit)
        assert "url-pattern" in result.output
        assert "Error" in result.output

    def test_valid_regex_still_filters(self, tmp_path):
        har = make_har(
            [
                make_entry("https://example.com/api/x.json", mime="application/json", body="{}"),
                make_entry("https://example.com/static/y.css", mime="text/css", body="css"),
            ]
        )
        result, out = run_cli(tmp_path, har, "--url-pattern", r"/api/")
        assert result.exit_code == 0
        assert (out / "example.com" / "api" / "x.json").exists()
        assert not (out / "example.com" / "static").exists()


class TestStatusFilterValidation:
    def test_non_numeric_rejected(self, tmp_path):
        result, _out = run_cli(tmp_path, make_har([make_entry()]), "--status", "abc")
        assert result.exit_code == 1
        assert isinstance(result.exception, SystemExit)
        assert "status" in result.output.lower()

    def test_two_digit_rejected(self, tmp_path):
        result, _out = run_cli(tmp_path, make_har([make_entry()]), "--status", "20")
        assert result.exit_code == 1

    def test_reversed_range_rejected(self, tmp_path):
        result, _out = run_cli(tmp_path, make_har([make_entry()]), "--status", "500-400")
        assert result.exit_code == 1
        assert "500-400" in result.output

    def test_valid_forms_accepted(self, tmp_path):
        result, _out = run_cli(
            tmp_path,
            make_har([make_entry()]),
            "--status",
            "200",
            "--status",
            "2xx",
            "--status",
            "300-399",
        )
        assert result.exit_code == 0
        assert "Wrote 1 file" in result.output


# ---------------------------------------------------------------------------
# Sibling directory guard for --requests / --curl
# ---------------------------------------------------------------------------


class TestSiblingDirGuard:
    def test_dot_outdir_with_requests_clean_error(self, tmp_path):
        runner = CliRunner()
        har_file = tmp_path / "t.har"
        har_file.write_text(json.dumps(make_har([make_entry()])), encoding="utf-8")
        result = runner.invoke(cli, ["-i", str(har_file), "-o", ".", "--requests"])
        assert result.exit_code == 1
        assert isinstance(result.exception, SystemExit)
        assert "Error" in result.output

    def test_dot_outdir_with_curl_clean_error(self, tmp_path):
        runner = CliRunner()
        har_file = tmp_path / "t.har"
        har_file.write_text(json.dumps(make_har([make_entry()])), encoding="utf-8")
        result = runner.invoke(cli, ["-i", str(har_file), "-o", ".", "--curl"])
        assert result.exit_code == 1
        assert isinstance(result.exception, SystemExit)

    def test_root_outdir_with_requests_clean_error(self, tmp_path):
        runner = CliRunner()
        har_file = tmp_path / "t.har"
        har_file.write_text(json.dumps(make_har([make_entry()])), encoding="utf-8")
        result = runner.invoke(cli, ["-i", str(har_file), "-o", "/", "--requests"])
        assert result.exit_code == 1
        assert isinstance(result.exception, SystemExit)

    def test_dot_outdir_alone_still_works(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        runner = CliRunner()
        har_file = tmp_path / "t.har"
        har_file.write_text(json.dumps(make_har([make_entry()])), encoding="utf-8")
        result = runner.invoke(cli, ["-i", str(har_file), "-o", "."])
        assert result.exit_code == 0
        assert (tmp_path / "example.com" / "page.html").exists()


# ---------------------------------------------------------------------------
# BOM-prefixed HAR input
# ---------------------------------------------------------------------------


class TestBomHar:
    def test_bom_har_accepted(self, tmp_path):
        runner = CliRunner()
        har_file = tmp_path / "bom.har"
        har_file.write_bytes(b"\xef\xbb\xbf" + json.dumps(make_har([make_entry()])).encode("utf-8"))
        out = tmp_path / "out"
        result = runner.invoke(cli, ["-i", str(har_file), "-o", str(out)])
        assert result.exit_code == 0
        assert (out / "example.com" / "page.html").exists()


# ---------------------------------------------------------------------------
# --version
# ---------------------------------------------------------------------------


class TestVersionFlag:
    def test_version_flag_exits_zero(self, tmp_path):
        result, _out = run_cli(tmp_path, make_har([]), "--version")
        assert result.exit_code == 0
        assert "har2disk" in result.output


# ---------------------------------------------------------------------------
# Malformed entries soft-fail instead of crashing
# ---------------------------------------------------------------------------


class TestMalformedEntries:
    def test_string_entry_skipped_with_warning(self, tmp_path):
        har = make_har(
            [
                "not-a-dict",
                make_entry("https://example.com/ok.css", mime="text/css", body="ok"),
            ]
        )
        result, out = run_cli(tmp_path, har)
        assert result.exit_code == 0
        assert "Wrote 1 file" in result.output
        assert "[WARN]" in result.output
        assert (out / "example.com" / "ok.css").exists()

    def test_request_not_dict_skipped_with_warning(self, tmp_path):
        bad = make_entry("https://example.com/bad.css", mime="text/css", body="bad")
        bad["request"] = "oops"
        har = make_har(
            [
                bad,
                make_entry("https://example.com/ok.css", mime="text/css", body="ok"),
            ]
        )
        result, out = run_cli(tmp_path, har)
        assert result.exit_code == 0
        assert "Wrote 1 file" in result.output
        assert "[WARN]" in result.output
        assert not (out / "example.com" / "bad.css").exists()

    def test_headers_as_dict_request_skipped_response_written(self, tmp_path):
        entry = make_entry("https://example.com/style.css", mime="text/css", body="css")
        entry["request"]["headers"] = {"User-Agent": "x"}
        result, out = run_cli(tmp_path, make_har([entry]), "--requests")
        assert result.exit_code == 0
        assert (out / "example.com" / "style.css").is_file()
        assert "[WARN]" in result.output
        req_dir = out.with_name(out.name + "_requests")
        assert not req_dir.exists() or not any(f.is_file() for f in req_dir.rglob("*"))


# ---------------------------------------------------------------------------
# Malformed ports
# ---------------------------------------------------------------------------


class TestPortRobustness:
    def test_out_of_range_port_entry_extracted(self, tmp_path):
        har = make_har(
            [make_entry("https://example.com:99999/page", mime="text/html", body="<html>")]
        )
        result, out = run_cli(tmp_path, har)
        assert result.exit_code == 0
        assert (out / "example.com" / "page" / "index.html").exists()


# ---------------------------------------------------------------------------
# Lenient status parsing
# ---------------------------------------------------------------------------


class TestStatusCoercion:
    def test_string_status_matches_filter(self, tmp_path):
        entry = make_entry("https://example.com/ok.css", mime="text/css", body="ok")
        entry["response"]["status"] = "200"
        result, out = run_cli(tmp_path, make_har([entry]), "--status", "200")
        assert result.exit_code == 0
        assert (out / "example.com" / "ok.css").exists()

    def test_non_numeric_status_still_written(self, tmp_path):
        # status "abc" coerces to 0; with no --status filter the entry is kept
        entry = make_entry("https://example.com/ok.css", mime="text/css", body="ok")
        entry["response"]["status"] = "abc"
        result, out = run_cli(tmp_path, make_har([entry]))
        assert result.exit_code == 0
        assert (out / "example.com" / "ok.css").exists()


# ---------------------------------------------------------------------------
# Lenient base64 response bodies
# ---------------------------------------------------------------------------


class TestUnpaddedBase64Body:
    def test_unpadded_base64_body_written(self, tmp_path):
        entry = make_entry(
            "https://example.com/data.bin", mime="application/octet-stream", body="filler"
        )
        entry["response"]["content"]["text"] = "aGVsbG8"  # b"hello", unpadded
        entry["response"]["content"]["encoding"] = "base64"
        result, out = run_cli(tmp_path, make_har([entry]))
        assert result.exit_code == 0
        assert (out / "example.com" / "data.bin").read_bytes() == b"hello"


# ---------------------------------------------------------------------------
# www-aware / host:port host filters
# ---------------------------------------------------------------------------


class TestHostFilterWww:
    def test_host_filter_matches_www(self, tmp_path):
        har = make_har(
            [make_entry("https://www.example.com/style.css", mime="text/css", body="css")]
        )
        result, out = run_cli(tmp_path, har, "--host", "example.com")
        assert result.exit_code == 0
        assert (out / "example.com" / "style.css").exists()

    def test_host_filter_accepts_port_form(self, tmp_path):
        har = make_har(
            [make_entry("https://example.com:8443/style.css", mime="text/css", body="css")]
        )
        result, out = run_cli(tmp_path, har, "--host", "example.com:8443")
        assert result.exit_code == 0
        assert (out / "example.com_8443" / "style.css").exists()

    def test_exclude_host_matches_www(self, tmp_path):
        har = make_har([make_entry("https://www.example.com/pixel.css", mime="text/css", body="x")])
        result, out = run_cli(tmp_path, har, "--exclude-host", "example.com")
        assert result.exit_code == 0
        assert not (out / "example.com").exists()


# ---------------------------------------------------------------------------
# --no-binary with extended binary MIME heuristics
# ---------------------------------------------------------------------------


class TestNoBinaryExtended:
    def test_no_binary_skips_docx(self, tmp_path):
        har = make_har(
            [
                make_entry("https://example.com/doc", mime="text/plain", body="text"),
                make_entry(
                    "https://example.com/file",
                    mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    body="PK",
                ),
            ]
        )
        result, out = run_cli(tmp_path, har, "--no-binary")
        assert result.exit_code == 0
        assert (out / "example.com" / "doc.txt").exists()
        assert not list((out / "example.com").glob("file.*"))

    def test_no_binary_skips_gzip(self, tmp_path):
        har = make_har(
            [make_entry("https://example.com/bundle", mime="application/gzip", body="\x1f\x8b")]
        )
        result, out = run_cli(tmp_path, har, "--no-binary")
        assert result.exit_code == 0
        assert not list((out / "example.com").glob("bundle.*"))

    def test_no_binary_keeps_hls_playlist(self, tmp_path):
        har = make_har(
            [
                make_entry(
                    "https://example.com/playlist",
                    mime="application/vnd.apple.mpegurl",
                    body="#EXTM3U",
                )
            ]
        )
        result, out = run_cli(tmp_path, har, "--no-binary")
        assert result.exit_code == 0
        assert (out / "example.com" / "playlist.bin").exists()
