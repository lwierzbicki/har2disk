from __future__ import annotations

import base64
import shlex
from datetime import UTC, datetime
from pathlib import Path

import pytest

from har2disk import (
    _ancestor_is_file,
    _curl_command_bytes,
    _fit_stem,
    _is_binary_mime,
    _mime_matches,
    _norm_host,
    _raw_request_bytes,
    _request_body_from_postdata,
    _response_bytes,
    _status_matches,
    _ts_from_started,
    convert_entry_as_file_path_format,
    filenamify,
    humanize_url_py,
)
from har2disk.core import _entry_desc, _postdata_body_is_corrupt, _response_body_undecodable

pytestmark = pytest.mark.unit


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

    def test_bidi_override_char_stripped(self):
        assert filenamify("x\u202e") == "x"

    def test_zero_width_space_stripped(self):
        assert filenamify("a\u200bb") == "ab"

    def test_only_format_chars_becomes_underscore(self):
        assert filenamify("\u200b") == "_"

    def test_bom_char_stripped(self):
        assert filenamify("\ufeffx") == "x"

    def test_truncated_by_bytes_not_chars(self):
        # 200 CJK chars = 600 UTF-8 bytes; NAME_MAX is 255 *bytes*
        result = filenamify("例" * 200)
        assert len(result.encode("utf-8")) <= 255
        assert result == "例" * 85

    def test_truncation_never_splits_multibyte_char(self):
        result = filenamify("例" * 200 + "a")
        assert result.encode("utf-8")  # must not raise on re-encode
        assert result == "例" * 85

    def test_truncation_strips_windows_hostile_tail(self):
        # 'a'*254 + '.xyz' is 258 bytes; the 255-byte cut lands on the '.'
        result = filenamify("a" * 254 + ".xyz")
        assert len(result.encode("utf-8")) <= 255
        assert not result.endswith(".")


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

    def test_out_of_range_port_dropped_not_crash(self):
        result = humanize_url_py("https://example.com:99999/path", remove_query=False)
        assert result == "example.com/path"


# ---------------------------------------------------------------------------
# _ts_from_started
# ---------------------------------------------------------------------------


class TestTsFromStarted:
    def test_iso8601_z_suffix(self):
        dt = _ts_from_started("2024-01-15T12:30:00Z")
        assert dt is not None
        assert dt.year == 2024
        assert dt.tzinfo == UTC

    def test_iso8601_utc_offset(self):
        dt = _ts_from_started("2024-01-15T12:30:00+00:00")
        assert dt is not None
        assert dt.year == 2024

    def test_iso8601_no_timezone_treated_as_utc(self):
        dt = _ts_from_started("2024-01-15T12:30:00")
        assert dt is not None
        assert dt.tzinfo == UTC

    def test_iso8601_subsecond(self):
        dt = _ts_from_started("2024-01-15T12:30:00.123456Z")
        assert dt is not None
        assert dt.microsecond == 123456

    def test_iso8601_non_utc_offset_normalized(self):
        dt = _ts_from_started("2024-01-15T14:30:00+02:00")
        assert dt is not None
        assert dt.hour == 12
        assert dt.tzinfo == UTC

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
        original = datetime(2024, 1, 15, 12, 0, 0, tzinfo=UTC)
        dt = _ts_from_started(original)
        assert dt == original

    def test_none_input(self):
        assert _ts_from_started(None) is None

    def test_garbage_string(self):
        assert _ts_from_started("not-a-date") is None

    def test_empty_string(self):
        assert _ts_from_started("") is None

    def test_numeric_overflow_returns_none(self):
        # epoch far outside the datetime range -> OSError/OverflowError/ValueError
        assert _ts_from_started(1e30) is None
        assert _ts_from_started(-1e30) is None

    def test_numeric_nan_returns_none(self):
        assert _ts_from_started(float("nan")) is None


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
        result = convert_entry_as_file_path_format(
            _path_entry("https://example.com/about", "text/html")
        )
        assert result.endswith("/index.html")

    def test_json_no_ext_gets_json(self):
        result = convert_entry_as_file_path_format(
            _path_entry("https://example.com/api/data", "application/json")
        )
        assert result.endswith(".json")

    def test_js_no_ext_gets_js(self):
        result = convert_entry_as_file_path_format(
            _path_entry("https://example.com/bundle", "text/javascript")
        )
        assert result.endswith(".js")

    def test_unknown_mime_gets_bin(self):
        result = convert_entry_as_file_path_format(
            _path_entry("https://example.com/data", "application/x-custom")
        )
        assert result.endswith(".bin")

    def test_xhtml_gets_xhtml(self):
        result = convert_entry_as_file_path_format(
            _path_entry("https://example.com/p", "application/xhtml+xml")
        )
        assert result.endswith(".xhtml")

    def test_gzip_gets_gz(self):
        result = convert_entry_as_file_path_format(
            _path_entry("https://example.com/dl", "application/gzip")
        )
        assert result.endswith(".gz")

    def test_csv_gets_csv(self):
        result = convert_entry_as_file_path_format(
            _path_entry("https://example.com/export", "text/csv")
        )
        assert result.endswith(".csv")

    def test_markdown_gets_md(self):
        result = convert_entry_as_file_path_format(
            _path_entry("https://example.com/readme", "text/markdown")
        )
        assert result.endswith(".md")

    def test_x_javascript_gets_js(self):
        result = convert_entry_as_file_path_format(
            _path_entry("https://example.com/bundle", "application/x-javascript")
        )
        assert result.endswith(".js")

    def test_long_multibyte_name_with_ext_fits_255_bytes(self):
        # filenamify caps the segment at 255 bytes; the appended '.json'
        # must not push it past NAME_MAX
        url = "https://example.com/" + "例" * 200
        result = convert_entry_as_file_path_format(_path_entry(url, "application/json"))
        last = result.split("/")[-1]
        assert len(last.encode("utf-8")) <= 255
        assert last.endswith(".json")

    def test_bmp_gets_bmp(self):
        result = convert_entry_as_file_path_format(
            _path_entry("https://example.com/img", "image/bmp")
        )
        assert result.endswith(".bmp")

    def test_existing_extension_not_modified(self):
        result = convert_entry_as_file_path_format(
            _path_entry("https://example.com/style.css", "text/css")
        )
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
        result = convert_entry_as_file_path_format(
            _path_entry("https://www.example.com/path.js", "text/javascript")
        )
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
        entry = {
            "response": {"content": {"text": base64.b64encode(data).decode(), "encoding": "base64"}}
        }
        assert _response_bytes(entry) == data

    def test_missing_text_returns_none(self):
        entry = {"response": {"content": {}}}
        assert _response_bytes(entry) is None

    def test_invalid_base64_returns_none(self):
        entry = {"response": {"content": {"text": "!!!notbase64!!!", "encoding": "base64"}}}
        assert _response_bytes(entry) is None

    def test_unpadded_base64_decoded(self):
        entry = {"response": {"content": {"text": "aGVsbG8", "encoding": "base64"}}}
        assert _response_bytes(entry) == b"hello"

    def test_base64_with_embedded_whitespace_decoded(self):
        entry = {"response": {"content": {"text": "aGVs\nbG8=", "encoding": "base64"}}}
        assert _response_bytes(entry) == b"hello"

    def test_empty_base64_text_returns_none(self):
        # base64 of an empty body decodes to nothing — treated as absent
        entry = {"response": {"content": {"text": "", "encoding": "base64"}}}
        assert _response_bytes(entry) is None

    def test_impossible_base64_length_returns_none(self):
        # len % 4 == 1 can never be valid base64, even with padding
        entry = {"response": {"content": {"text": "a", "encoding": "base64"}}}
        assert _response_bytes(entry) is None

    def test_non_dict_content_undecodable_false(self):
        # defensive: a non-dict content must read as "not undecodable",
        # never raise
        assert _response_body_undecodable({"response": {"content": "x"}}) is False
        assert _response_body_undecodable({"response": {}}) is False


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

    def test_text_base64_unpadded(self):
        pd = {"text": "aGVsbG8", "encoding": "base64"}
        assert _request_body_from_postdata(pd) == b"hello"

    def test_params_list(self):
        pd = {"params": [{"name": "a", "value": "1"}, {"name": "b", "value": "2"}]}
        assert _request_body_from_postdata(pd) == b"a=1&b=2"

    def test_empty_params_returns_none(self):
        assert _request_body_from_postdata({"params": []}) is None

    def test_neither_text_nor_params(self):
        assert _request_body_from_postdata({}) is None

    def test_lone_surrogate_text_returns_none(self):
        # JSON can carry lone surrogates; they cannot be encoded as UTF-8
        assert _request_body_from_postdata({"text": "a\ud800b"}) is None

    def test_lone_surrogate_param_returns_none(self):
        pd = {"params": [{"name": "a\ud800", "value": "1"}]}
        assert _request_body_from_postdata(pd) is None

    def test_postdata_corruption_detection_type_tolerant(self):
        # defensive: non-dict request/postData must read as "not corrupt",
        # never raise
        assert _postdata_body_is_corrupt({"request": "not-a-dict"}) is False
        assert _postdata_body_is_corrupt({"request": {"postData": "not-a-dict"}}) is False
        # postData present but yielding no body at all is absent, not corrupt
        assert _postdata_body_is_corrupt({"request": {"postData": {}}}) is False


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

    def test_schemeless_url_gets_unknown_host(self):
        # no scheme -> empty netloc -> hostname is None
        text = self._text(_raw_entry("example.com/path"))
        assert "Host: unknown-host\r\n" in text

    def test_missing_url_returns_none(self):
        entry = {"request": {"method": "GET", "url": "", "headers": [], "cookies": []}}
        assert _raw_request_bytes(entry) is None

    def test_pseudo_headers_skipped(self):
        entry = _raw_entry(
            "https://example.com/path",
            headers=[
                {"name": ":method", "value": "GET"},
                {"name": ":authority", "value": "example.com"},
                {"name": "user-agent", "value": "UA"},
            ],
        )
        text = self._text(entry)
        assert ":authority" not in text
        assert ":method" not in text
        assert "Host: example.com\r\n" in text

    def test_out_of_range_port_omitted_from_host(self):
        text = self._text(_raw_entry("https://example.com:99999/path"))
        assert "Host: example.com\r\n" in text
        assert "99999" not in text

    def test_crlf_in_header_value_neutralized(self):
        # a hostile HAR must not smuggle extra header lines into raw output
        entry = _raw_entry(
            "https://example.com/path",
            headers=[{"name": "X-Evil", "value": "y\r\nInjected: 1"}],
        )
        text = self._text(entry)
        assert "\r\nInjected" not in text
        assert "X-Evil: y  Injected: 1" in text

    def test_crlf_in_cookie_value_neutralized(self):
        entry = _raw_entry(
            "https://example.com/path",
            cookies=[{"name": "session", "value": "abc\r\nSmuggled: 2"}],
        )
        text = self._text(entry)
        assert "\r\nSmuggled" not in text
        assert "Smuggled: 2" in text

    def test_crlf_in_url_path_neutralized(self):
        # urlsplit already drops raw \r/\n from URLs; the request line must
        # stay single-line regardless of which layer got there first
        text = self._text(_raw_entry("https://example.com/a\r\nSmuggled: 3"))
        assert text.split("\r\n", 1)[0] == "GET /aSmuggled: 3 HTTP/1.1"
        assert "\r\nSmuggled" not in text

    def test_nul_in_header_value_neutralized(self):
        entry = _raw_entry(
            "https://example.com/path",
            headers=[{"name": "X", "value": "a\x00b"}],
        )
        assert "\x00" not in self._text(entry)

    def test_crlf_in_method_and_version_neutralized(self):
        entry = {
            "request": {
                "method": "GET\r\nX-Smuggled: 4",
                "url": "https://example.com/path",
                "httpVersion": "HTTP/1.1\r\nX-Smuggled: 5",
                "headers": [],
            }
        }
        text = self._text(entry)
        assert "\r\nX-Smuggled" not in text
        assert "\r\nX-SMUGGLED" not in text
        # method goes through .upper(), version does not
        assert "X-SMUGGLED: 4" in text
        assert "X-Smuggled: 5" in text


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

    def _argv(self, entry):
        # flatten shell line continuations (removed by a real shell, kept by
        # shlex), then split — this is the argv curl would receive
        return shlex.split(self._cmd(entry).replace(" \\\n  ", " "))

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

    def test_base64_postdata_decoded(self):
        entry = _curl_entry(
            "https://example.com/submit",
            method="POST",
            postdata={"text": base64.b64encode(b"foo=bar").decode(), "encoding": "base64"},
        )
        cmd = self._cmd(entry)
        assert "foo=bar" in cmd
        assert "Zm9vPWJhcg==" not in cmd

    def test_params_postdata_included(self):
        entry = _curl_entry(
            "https://example.com/submit",
            method="POST",
            postdata={"params": [{"name": "a", "value": "1"}]},
        )
        cmd = self._cmd(entry)
        assert "--data-raw" in cmd
        assert "a=1" in cmd

    def test_get_with_body_keeps_get_explicit(self):
        # --data-raw alone flips curl's default method to POST;
        # a GET-with-body request must keep its method
        entry = _curl_entry("https://example.com/x", method="GET", postdata={"text": "a=b"})
        cmd = self._cmd(entry).replace(" \\\n  ", " ")  # flatten line continuations
        assert "-X GET" in cmd
        assert "--data-raw" in cmd

    def test_missing_url_returns_none(self):
        entry = {"request": {"method": "GET", "url": "", "headers": []}}
        assert _curl_command_bytes(entry) is None

    def test_crlf_in_header_value_not_smuggled(self):
        # shlex.quote makes the command shell-safe, but curl splits embedded
        # CRLF in -H values into real header lines on the wire; every argv
        # token the shell would pass to curl must therefore be CRLF-free.
        entry = _curl_entry(
            "https://example.com/",
            headers=[{"name": "X-Evil", "value": "y\r\nInjected: 1"}],
        )
        argv = self._argv(entry)
        assert all("\r" not in tok and "\n" not in tok for tok in argv)
        # the header survives, with the line break neutralized
        assert "X-Evil: y  Injected: 1" in argv

    def test_crlf_in_header_name_not_smuggled(self):
        entry = _curl_entry(
            "https://example.com/",
            headers=[{"name": "X-Base\r\nEvil: 1", "value": "y"}],
        )
        argv = self._argv(entry)
        assert all("\r" not in tok and "\n" not in tok for tok in argv)

    def test_crlf_in_method_not_smuggled(self):
        # curl passes -X verbatim into the request line
        entry = _curl_entry("https://example.com/", method="GE\r\nEvil: x")
        argv = self._argv(entry)
        assert all("\r" not in tok and "\n" not in tok for tok in argv)
        assert "GE  EVIL: X" in argv

    def test_crlf_in_url_not_smuggled(self):
        entry = _curl_entry("https://example.com/a\r\nEvil: 1")
        argv = self._argv(entry)
        assert all("\r" not in tok and "\n" not in tok for tok in argv)

    def test_nul_in_header_value_not_smuggled(self):
        entry = _curl_entry(
            "https://example.com/",
            headers=[{"name": "X-Evil", "value": "y\x00z"}],
        )
        argv = self._argv(entry)
        assert all("\x00" not in tok for tok in argv)
        assert "X-Evil: y z" in argv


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

    def test_pattern_with_params_matches_base(self):
        assert _mime_matches("text/html", ("text/html; charset=utf-8",))


# ---------------------------------------------------------------------------
# _norm_host
# ---------------------------------------------------------------------------


class TestNormHost:
    def test_plain_host(self):
        assert _norm_host("example.com") == "example.com"

    def test_www_stripped(self):
        assert _norm_host("www.example.com") == "example.com"

    def test_uppercase_lowered(self):
        assert _norm_host("Example.COM") == "example.com"

    def test_host_port_form(self):
        assert _norm_host("example.com:8443") == "example.com"

    def test_full_url(self):
        assert _norm_host("https://www.example.com/x") == "example.com"

    def test_empty(self):
        assert _norm_host("") == ""

    def test_invalid_ipv6_bracket_falls_back_to_raw(self):
        # urlparse raises ValueError on a malformed bracket — the value is
        # kept verbatim (it will simply never match a sane host)
        assert _norm_host("http://[") == "http://["

    def test_scheme_without_host_falls_back_to_raw(self):
        assert _norm_host(":///x") == ":///x"

    def test_entry_desc_type_tolerant(self):
        assert _entry_desc("not-a-dict") == ""
        assert _entry_desc({"request": {"url": "http://x"}}) == " [http://x]"

        class _Boom(dict):
            def get(self, *args, **kwargs):
                raise RuntimeError("boom")

        # a dict-like whose .get raises must not break the warning path
        assert _entry_desc(_Boom()) == ""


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

    def test_docx_binary(self):
        assert _is_binary_mime(
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        )

    def test_xls_binary(self):
        assert _is_binary_mime("application/vnd.ms-excel")

    def test_gzip_binary(self):
        assert _is_binary_mime("application/gzip")

    def test_bzip2_binary(self):
        assert _is_binary_mime("application/x-bzip2")

    def test_msword_binary(self):
        assert _is_binary_mime("application/msword")

    def test_jar_binary(self):
        assert _is_binary_mime("application/java-archive")

    def test_epub_binary(self):
        assert _is_binary_mime("application/epub+zip")

    def test_model_prefix_binary(self):
        assert _is_binary_mime("model/gltf-binary")

    def test_vnd_json_suffix_not_binary(self):
        assert not _is_binary_mime("application/vnd.api+json")

    def test_vnd_xml_suffix_not_binary(self):
        assert not _is_binary_mime("application/vnd.atom+xml")

    def test_hls_playlist_not_binary(self):
        assert not _is_binary_mime("application/vnd.apple.mpegurl")

    def test_params_stripped_before_binary_check(self):
        assert _is_binary_mime("image/png; charset=binary")


# ---------------------------------------------------------------------------
# _ancestor_is_file
# ---------------------------------------------------------------------------


class TestAncestorIsFile:
    def test_direct_parent_is_file(self, tmp_path):
        base = tmp_path / "out"
        base.mkdir()
        (base / "f.txt").write_text("x", encoding="utf-8")
        assert _ancestor_is_file(base / "f.txt" / "child", base)

    def test_deep_ancestor_is_file(self, tmp_path):
        base = tmp_path / "out"
        base.mkdir()
        (base / "a").mkdir()
        (base / "a" / "blocker.txt").write_text("x", encoding="utf-8")
        assert _ancestor_is_file(base / "a" / "blocker.txt" / "b" / "c.txt", base)

    def test_no_collision_when_dirs(self, tmp_path):
        base = tmp_path / "out"
        (base / "a" / "b").mkdir(parents=True)
        assert not _ancestor_is_file(base / "a" / "b" / "c.txt", base)

    def test_no_collision_when_nothing_exists(self, tmp_path):
        base = tmp_path / "out"
        assert not _ancestor_is_file(base / "a" / "b" / "c.txt", base)

    def test_does_not_create_directories(self, tmp_path):
        base = tmp_path / "out"
        base.mkdir()
        _ancestor_is_file(base / "a" / "b" / "c.txt", base)
        assert list(base.iterdir()) == []

    def test_path_outside_base_dir_returns_false(self, tmp_path):
        base = tmp_path / "out"
        base.mkdir()
        other = tmp_path / "elsewhere"
        other.mkdir()
        # relative_to raises ValueError — treated as "no collision", never a crash
        assert not _ancestor_is_file(other / "a" / "b.txt", base)

    def test_relative_base_dir(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        base = Path("out")
        base.mkdir()
        (base / "f.txt").write_text("x", encoding="utf-8")
        assert _ancestor_is_file(Path("out") / "f.txt" / "child", base)


# ---------------------------------------------------------------------------
# _fit_stem
# ---------------------------------------------------------------------------


class TestFitStem:
    def test_short_stem_unchanged(self):
        assert _fit_stem("a.com/x", reserve=25) == "a.com/x"

    def test_long_component_truncated(self):
        result = _fit_stem("a.com/" + "a" * 300, reserve=25)
        assert result == "a.com/" + "a" * 230

    def test_only_last_component_truncated(self):
        result = _fit_stem("a.com/b" * 2 + "/" + "c" * 300, reserve=25)
        assert result.startswith("a.com/ba.com/b/")
        assert result.endswith("c" * 230)

    def test_never_returns_empty_component(self):
        result = _fit_stem("a.com/" + "." * 300, reserve=25)
        assert result == "a.com/_"

    def test_huge_reserve_clamps(self):
        result = _fit_stem("a.com/" + "a" * 300, reserve=500)
        assert result == "a.com/a"

    def test_truncates_by_bytes(self):
        # 100 CJK chars = 300 UTF-8 bytes; must fit 255 - 24 = 231 bytes
        result = _fit_stem("a.com/" + "例" * 100, reserve=24)
        last = result.split("/")[-1]
        assert len(last.encode("utf-8")) <= 255 - 24
