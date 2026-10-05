"""click entry point for har2disk. Argument parsing only — logic is in core."""

from __future__ import annotations

from pathlib import Path

import click

from .core import __version__, extract_har_to_disk


@click.command(context_settings=dict(help_option_names=["-h", "--help"]))
@click.version_option(version=__version__, prog_name="har2disk")
@click.option(
    "-i",
    "--input",
    "har_file",
    required=True,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Input HAR file.",
)
@click.option(
    "-o",
    "--output",
    "outdir",
    required=True,
    type=click.Path(file_okay=False, path_type=Path),
    help="Output directory for responses.",
)
@click.option(
    "-r",
    "--remove-query-string",
    is_flag=True,
    default=False,
    help="Remove query string from path generation.",
)
@click.option(
    "--timestamp-duplicates",
    is_flag=True,
    default=False,
    help="Keep all duplicates; append _YYYYmmddHHMMSSffffff to filename "
    "(before extension if present).",
)
@click.option(
    "--requests",
    "extract_requests",
    is_flag=True,
    default=False,
    help="Also extract RAW requests to a sibling directory named {output}_requests.",
)
@click.option(
    "--curl",
    "extract_curl",
    is_flag=True,
    default=False,
    help="Also emit curl commands to a sibling directory named {output}_curl.",
)
@click.option(
    "--status",
    "status_filter",
    multiple=True,
    metavar="CODE",
    help="Only extract entries with this HTTP status (200, 2xx, 200-299). "
    "Repeatable; invalid patterns are rejected.",
)
@click.option(
    "--mime",
    "mime_filter",
    multiple=True,
    metavar="PATTERN",
    help="Only extract entries whose MIME type matches (fnmatch, e.g. 'application/*'). "
    "Repeatable.",
)
@click.option(
    "--host",
    "host_filter",
    multiple=True,
    metavar="HOSTNAME",
    help="Only extract entries from this host (www-insensitive; host:port accepted). Repeatable.",
)
@click.option(
    "--exclude-host",
    multiple=True,
    metavar="HOSTNAME",
    help="Exclude entries from this host (www-insensitive; host:port accepted). Repeatable.",
)
@click.option(
    "--url-pattern",
    multiple=True,
    metavar="REGEX",
    help="Only extract entries whose URL matches this regex. Repeatable; invalid regex is rejected.",
)
@click.option(
    "--no-binary",
    is_flag=True,
    default=False,
    help="Skip binary responses (images, video, audio, fonts, archives, "
    "application/vnd.* documents).",
)
@click.option(
    "--dry-run",
    is_flag=True,
    default=False,
    help="Preview without writing files; reports an accurate planned count.",
)
@click.option("--verbose", is_flag=True, default=False, help="Print each generated path.")
def cli(
    har_file: Path,
    outdir: Path,
    remove_query_string: bool,
    timestamp_duplicates: bool,
    extract_requests: bool,
    extract_curl: bool,
    status_filter: tuple[str, ...],
    mime_filter: tuple[str, ...],
    host_filter: tuple[str, ...],
    exclude_host: tuple[str, ...],
    url_pattern: tuple[str, ...],
    no_binary: bool,
    dry_run: bool,
    verbose: bool,
) -> None:
    """Extract responses and (optionally) raw HTTP requests from HAR following the given path rules."""
    _written, failed = extract_har_to_disk(
        har_file,
        outdir,
        remove_query_string=remove_query_string,
        timestamp_duplicates=timestamp_duplicates,
        extract_requests=extract_requests,
        extract_curl=extract_curl,
        status_filter=status_filter,
        mime_filter=mime_filter,
        host_filter=host_filter,
        exclude_host=exclude_host,
        url_pattern=url_pattern,
        no_binary=no_binary,
        dry_run=dry_run,
        verbose=verbose,
    )
    if failed:
        # any unwritable file (collision or filesystem error) fails the run
        raise SystemExit(1)


if __name__ == "__main__":
    cli()
