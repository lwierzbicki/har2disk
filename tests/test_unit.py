from __future__ import annotations

import base64
from datetime import datetime, timezone

import pytest

from har2disk import (
    _curl_command_bytes,
    _is_binary_mime,
    _mime_matches,
    _raw_request_bytes,
    _request_body_from_postdata,
    _response_bytes,
    _status_matches,
    _ts_from_started,
    convert_entry_as_file_path_format,
    filenamify,
    humanize_url_py,
)


# ---------------------------------------------------------------------------
# filenamify
# ---------------------------------------------------------------------------

class TestFilenamify:
    def test_illegal_chars_replaced(self):
        result = filenamify('<foo>:"bar"')
        assert "<" not in result
        assert ">" not in result
        assert ":" not in result
        assert '"' not in result

    def test_percent_replaced(self):
        assert filenamify("foo%20bar") == "foo_20bar"

    def test_control_chars_replaced(self):
        result = filenamify("foo\x00bar\x1f")
        assert "\x00" not in result
        assert "\x1f" not in result

    def test_leading_trailing_spaces_stripped(self):
        assert filenamify("  foo  ") == "foo"

    def test_leading_trailing_dots_stripped(self):
        assert filenamify("..foo..") == "foo"

    def test_windows_reserved_con(self):
        assert filenamify("con") == "_con_"

    def test_windows_reserved_nul(self):
        assert filenamify("nul") == "_nul_"

    def test_windows_reserved_com1(self):
        assert filenamify("com1") == "_com1_"

    def test_windows_reserved_lpt9(self):
        assert filenamify("lpt9") == "_lpt9_"

    def test_empty_input(self):
        assert filenamify("") == "_"

    def test_truncated_at_255(self):
        result = filenamify("a" * 300)
        assert len(result) == 255

    def test_normal_ascii_unchanged(self):
        assert filenamify("hello-world_123") == "hello-world_123"

    def test_slash_replaced(self):
        assert filenamify("foo/bar") == "foo_bar"


# ---------------------------------------------------------------------------
# humanize_url_py
# ---------------------------------------------------------------------------

class TestHumanizeUrlPy:
    def test_strips_www(self):
        result = humanize_url_py("https://www.example.com/path", remove_query=False)
        assert result.startswith("example.com")
        assert "www." not in result

    def test_drops_scheme(self):
        result = humanize_url_py("https://example.com/path", remove_query=False)
        assert not result.startswith("https")
        assert "://" not in result

    def test_omits_default_http_port(self):
        result = humanize_url_py("http://example.com:80/path", remove_query=False)
        assert ":80" not in result

    def test_omits_default_https_port(self):
        result = humanize_url_py("https://example.com:443/path", remove_query=False)
        assert ":443" not in result

    def test_preserves_non_default_port(self):
        result = humanize_url_py("https://example.com:8443/path", remove_query=False)
        assert ":8443" in result

    def test_decodes_percent_encoding(self):
        result = humanize_url_py("https://example.com/hello%20world", remove_query=False)
        assert "hello world" in result

    def test_collapses_duplicate_slashes(self):
        result = humanize_url_py("https://example.com//a//b", remove_query=False)
        assert "//" not in result

    def test_removes_trailing_slash(self):
        result = humanize_url_py("https://example.com/path/", remove_query=False)
        assert not result.endswith("/")

    def test_keeps_root_slash(self):
        result = humanize_url_py("https://example.com/", remove_query=False)
        assert result == "example.com/"

    def test_query_kept_when_remove_false(self):
        result = humanize_url_py("https://example.com/path?foo=bar", remove_query=False)
        assert "foo=bar" in result

    def test_query_dropped_when_remove_true(self):
        result = humanize_url_py("https://example.com/path?foo=bar", remove_query=True)
        assert "foo" not in result

    def test_no_host_uses_unknown(self):
        result = humanize_url_py("file:///local/path", remove_query=False)
        assert result.startswith("unknown-host")


# ---------------------------------------------------------------------------
# _ts_from_started
# ---------------------------------------------------------------------------

class TestTsFromStarted:
    def test_iso8601_z_suffix(self):
        dt = _ts_from_started("2024-01-15T12:30:00Z")
        assert dt is not None
        assert dt.year == 2024
        assert dt.tzinfo == timezone.utc

    def test_iso8601_utc_offset(self):
        dt = _ts_from_started("2024-01-15T12:30:00+00:00")
        assert dt is not None
        assert dt.year == 2024

    def test_iso8601_no_timezone_treated_as_utc(self):
        dt = _ts_from_started("2024-01-15T12:30:00")
        assert dt is not None
        assert dt.tzinfo == timezone.utc

    def test_iso8601_subsecond(self):
        dt = _ts_from_started("2024-01-15T12:30:00.123456Z")
        assert dt is not None
        assert dt.microsecond == 123456

    def test_iso8601_non_utc_offset_normalized(self):
        dt = _ts_from_started("2024-01-15T14:30:00+02:00")
        assert dt is not None
        assert dt.hour == 12
        assert dt.tzinfo == timezone.utc

    def test_large_epoch_int_milliseconds(self):
        # 2024-01-15T00:00:00Z = 1705276800000 ms
        dt = _ts_from_started(1705276800000)
        assert dt is not None
        assert dt.year == 2024
        assert dt.month == 1
        assert dt.day == 15

    def test_small_epoch_int_seconds(self):
        # 2024-01-15T00:00:00Z = 1705276800 s
        dt = _ts_from_started(1705276800)
        assert dt is not None
        assert dt.year == 2024

    def test_datetime_instance_passthrough(self):
        original = datetime(2024, 1, 15, 12, 0, 0, tzinfo=timezone.utc)
        dt = _ts_from_started(original)
        assert dt == original

    def test_none_input(self):
        assert _ts_from_started(None) is None

    def test_garbage_string(self):
        assert _ts_from_started("not-a-date") is None

    def test_empty_string(self):
        assert _ts_from_started("") is None


# ---------------------------------------------------------------------------
# convert_entry_as_file_path_format
# ---------------------------------------------------------------------------

def _path_entry(url: str, mime: str) -> dict:
    return {
        "request": {"url": url},
        "response": {"content": {"mimeType": mime}},
    }


class TestConvertEntryAsFilePathFormat:
    def test_html_no_ext_gets_index(self):
        result = convert_entry_as_file_path_format(_path_entry("https://example.com/about", "text/html"))
        assert result.endswith("/index.html")

    def test_json_no_ext_gets_json(self):
        result = convert_entry_as_file_path_format(_path_entry("https://example.com/api/data", "application/json"))
        assert result.endswith(".json")

    def test_js_no_ext_gets_js(self):
        result = convert_entry_as_file_path_format(_path_entry("https://example.com/bundle", "text/javascript"))
        assert result.endswith(".js")

    def test_unknown_mime_gets_bin(self):
        result = convert_entry_as_file_path_format(_path_entry("https://example.com/data", "application/x-custom"))
        assert result.endswith(".bin")

    def test_existing_extension_not_modified(self):
        result = convert_entry_as_file_path_format(_path_entry("https://example.com/style.css", "text/css"))
        assert result.endswith("style.css")
        assert "style.css.css" not in result

    def test_query_included_when_not_removed(self):
        result = convert_entry_as_file_path_format(
            _path_entry("https://example.com/search?q=test", "text/html"),
            remove_query_string=False,
        )
        assert "q=test" in result

    def test_query_stripped_when_removed(self):
        result = convert_entry_as_file_path_format(
            _path_entry("https://example.com/search?q=test", "text/html"),
            remove_query_string=True,
        )
        assert "q=test" not in result

    def test_www_stripped_from_host(self):
        result = convert_entry_as_file_path_format(_path_entry("https://www.example.com/path.js", "text/javascript"))
        assert not result.startswith("www.")
        assert "example.com" in result


# ---------------------------------------------------------------------------
# _response_bytes
# ---------------------------------------------------------------------------

class TestResponseBytes:
    def test_plain_text(self):
        entry = {"response": {"content": {"text": "hello world"}}}
        assert _response_bytes(entry) == b"hello world"

    def test_base64_encoded(self):
        data = b"\x00\x01\x02\x03"
        entry = {"response": {"content": {"text": base64.b64encode(data).decode(), "encoding": "base64"}}}
        assert _response_bytes(entry) == data

    def test_missing_text_returns_none(self):
        entry = {"response": {"content": {}}}
        assert _response_bytes(entry) is None

    def test_invalid_base64_returns_none(self):
        entry = {"response": {"content": {"text": "!!!notbase64!!!", "encoding": "base64"}}}
        assert _response_bytes(entry) is None


# ---------------------------------------------------------------------------
# _request_body_from_postdata
# ---------------------------------------------------------------------------

class TestRequestBodyFromPostdata:
    def test_text_field(self):
        assert _request_body_from_postdata({"text": "foo=bar"}) == b"foo=bar"

    def test_text_base64(self):
        data = b"binary\x00data"
        pd = {"text": base64.b64encode(data).decode(), "encoding": "base64"}
        assert _request_body_from_postdata(pd) == data

    def test_params_list(self):
        pd = {"params": [{"name": "a", "value": "1"}, {"name": "b", "value": "2"}]}
        assert _request_body_from_postdata(pd) == b"a=1&b=2"

    def test_empty_params_returns_none(self):
        assert _request_body_from_postdata({"params": []}) is None

    def test_neither_text_nor_params(self):
        assert _request_body_from_postdata({}) is None


# ---------------------------------------------------------------------------
# _raw_request_bytes
# ---------------------------------------------------------------------------

def _raw_entry(url, method="GET", headers=None, cookies=None, postdata=None):
    entry = {
        "request": {
            "method": method,
            "url": url,
            "httpVersion": "HTTP/1.1",
            "headers": headers or [],
            "cookies": cookies or [],
        }
    }
    if postdata is not None:
        entry["request"]["postData"] = postdata
    return entry


class TestRawRequestBytes:
    def _text(self, entry):
        raw = _raw_request_bytes(entry)
        assert raw is not None
        return raw.decode("utf-8", errors="replace")

    def test_get_request_line(self):
        text = self._text(_raw_entry("https://example.com/path?q=1"))
        assert text.startswith("GET /path?q=1 HTTP/1.1\r\n")

    def test_get_no_body(self):
        text = self._text(_raw_entry("https://example.com/path"))
        assert text.endswith("\r\n\r\n")

    def test_post_with_body(self):
        raw = _raw_request_bytes(
            _raw_entry("https://example.com/submit", method="POST", postdata={"text": "foo=bar"})
        )
        assert raw is not None
        assert raw.endswith(b"foo=bar")

    def test_missing_host_injected(self):
        text = self._text(_raw_entry("https://example.com/path"))
        assert "Host: example.com\r\n" in text

    def test_existing_host_not_duplicated(self):
        entry = _raw_entry(
            "https://example.com/path",
            headers=[{"name": "Host", "value": "example.com"}],
        )
        text = self._text(entry)
        assert text.count("Host:") == 1

    def test_cookies_injected_when_missing(self):
        entry = _raw_entry(
            "https://example.com/path",
            cookies=[{"name": "session", "value": "abc"}],
        )
        text = self._text(entry)
        assert "Cookie: session=abc\r\n" in text

    def test_cookie_header_not_duplicated_when_present(self):
        entry = _raw_entry(
            "https://example.com/path",
            headers=[{"name": "Cookie", "value": "session=abc"}],
            cookies=[{"name": "session", "value": "abc"}],
        )
        text = self._text(entry)
        assert text.count("Cookie:") == 1

    def test_non_default_port_in_host(self):
        text = self._text(_raw_entry("https://example.com:8443/path"))
        assert "Host: example.com:8443\r\n" in text

    def test_missing_url_returns_none(self):
        entry = {"request": {"method": "GET", "url": "", "headers": [], "cookies": []}}
        assert _raw_request_bytes(entry) is None


# ---------------------------------------------------------------------------
# _curl_command_bytes
# ---------------------------------------------------------------------------

def _curl_entry(url, method="GET", headers=None, postdata=None):
    entry = {"request": {"method": method, "url": url, "headers": headers or []}}
    if postdata is not None:
        entry["request"]["postData"] = postdata
    return entry


class TestCurlCommandBytes:
    def _cmd(self, entry):
        result = _curl_command_bytes(entry)
        assert result is not None
        return result.decode("utf-8")

    def test_get_no_x_flag(self):
        assert "-X" not in self._cmd(_curl_entry("https://example.com/"))

    def test_post_x_flag(self):
        cmd = self._cmd(_curl_entry("https://example.com/", method="POST"))
        assert "-X" in cmd
        assert "POST" in cmd

    def test_headers_included(self):
        entry = _curl_entry(
            "https://example.com/",
            headers=[{"name": "Authorization", "value": "Bearer tok"}],
        )
        cmd = self._cmd(entry)
        assert "-H" in cmd
        assert "Authorization" in cmd

    def test_pseudo_headers_skipped(self):
        entry = _curl_entry(
            "https://example.com/",
            headers=[
                {"name": ":authority", "value": "example.com"},
                {"name": ":method", "value": "GET"},
            ],
        )
        cmd = self._cmd(entry)
        assert ":authority" not in cmd
        assert ":method" not in cmd

    def test_data_raw_included(self):
        entry = _curl_entry(
            "https://example.com/submit",
            method="POST",
            postdata={"text": "foo=bar"},
        )
        cmd = self._cmd(entry)
        assert "--data-raw" in cmd
        assert "foo=bar" in cmd

    def test_missing_url_returns_none(self):
        entry = {"request": {"method": "GET", "url": "", "headers": []}}
        assert _curl_command_bytes(entry) is None


# ---------------------------------------------------------------------------
# _status_matches
# ---------------------------------------------------------------------------

class TestStatusMatches:
    def test_exact_match(self):
        assert _status_matches(200, ("200",))

    def test_exact_no_match(self):
        assert not _status_matches(404, ("200",))

    def test_2xx_matches_200(self):
        assert _status_matches(200, ("2xx",))

    def test_2xx_matches_299(self):
        assert _status_matches(299, ("2xx",))

    def test_2xx_no_match_300(self):
        assert not _status_matches(300, ("2xx",))

    def test_5xx_matches_500(self):
        assert _status_matches(500, ("5xx",))

    def test_5xx_matches_503(self):
        assert _status_matches(503, ("5xx",))

    def test_range_matches_lo(self):
        assert _status_matches(200, ("200-299",))

    def test_range_matches_mid(self):
        assert _status_matches(250, ("200-299",))

    def test_range_matches_hi(self):
        assert _status_matches(299, ("200-299",))

    def test_range_no_match(self):
        assert not _status_matches(300, ("200-299",))

    def test_multiple_patterns_or(self):
        assert _status_matches(404, ("200", "404"))

    def test_empty_patterns_false(self):
        assert not _status_matches(200, ())


# ---------------------------------------------------------------------------
# _mime_matches
# ---------------------------------------------------------------------------

class TestMimeMatches:
    def test_exact_match(self):
        assert _mime_matches("application/json", ("application/json",))

    def test_wildcard_match(self):
        assert _mime_matches("application/json", ("application/*",))

    def test_case_insensitive(self):
        assert _mime_matches("Application/JSON", ("application/json",))

    def test_no_match(self):
        assert not _mime_matches("text/html", ("application/json",))


# ---------------------------------------------------------------------------
# _is_binary_mime
# ---------------------------------------------------------------------------

class TestIsBinaryMime:
    def test_image_png(self):
        assert _is_binary_mime("image/png")

    def test_image_jpeg(self):
        assert _is_binary_mime("image/jpeg")

    def test_video_mp4(self):
        assert _is_binary_mime("video/mp4")

    def test_audio_mpeg(self):
        assert _is_binary_mime("audio/mpeg")

    def test_font_woff2(self):
        assert _is_binary_mime("font/woff2")

    def test_application_octet_stream(self):
        assert _is_binary_mime("application/octet-stream")

    def test_application_pdf(self):
        assert _is_binary_mime("application/pdf")

    def test_application_wasm(self):
        assert _is_binary_mime("application/wasm")

    def test_text_html_not_binary(self):
        assert not _is_binary_mime("text/html")

    def test_text_javascript_not_binary(self):
        assert not _is_binary_mime("text/javascript")

    def test_application_json_not_binary(self):
        assert not _is_binary_mime("application/json")
