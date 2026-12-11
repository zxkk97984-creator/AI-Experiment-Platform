"""HTTP adaptation for reading objects from StorageService.

This module intentionally owns HTTP-only concerns such as Range parsing,
response headers and streaming response construction.  Storage backends only
provide object metadata and forward-only byte streams.
"""
from __future__ import annotations

import re
from email.utils import format_datetime
from secrets import token_hex
from urllib.parse import quote

from fastapi import Request
from fastapi.responses import PlainTextResponse, Response, StreamingResponse

from app.storage import StorageArea, StorageService, StorageReadStream


_CHUNK_SIZE = 1024 * 1024
_RANGE_PATTERN = re.compile(r"^\s*(\d*)-(\d*)\s*$")


class _MalformedRange(ValueError):
    pass


class _UnsatisfiableRange(ValueError):
    def __init__(self, size: int) -> None:
        self.size = size


def _parse_ranges(value: str | None, size: int) -> list[tuple[int, int]] | None:
    if value is None:
        return None
    try:
        units, raw_ranges = value.split("=", 1)
    except ValueError as exc:
        raise _MalformedRange("Range header is malformed") from exc
    if units.strip().lower() != "bytes":
        raise _MalformedRange("Only byte ranges are supported")

    ranges: list[tuple[int, int]] = []
    for raw_range in raw_ranges.split(","):
        match = _RANGE_PATTERN.fullmatch(raw_range)
        if not match or match.groups() == ("", ""):
            raise _MalformedRange("Range header must contain a byte range")
        start_text, end_text = match.groups()
        try:
            first = int(start_text) if start_text else None
            last = int(end_text) if end_text else None
        except ValueError as exc:
            raise _MalformedRange("Invalid range number") from exc
        if first is None:
            if last and size:
                ranges.append((max(0, size - last), size))
            continue
        if last is not None and last < first:
            raise _MalformedRange("Range start must be before range end")
        if first < size:
            ranges.append((first, size if last is None else min(size, last + 1)))

    if not ranges:
        raise _UnsatisfiableRange(size)

    ranges.sort()
    merged: list[tuple[int, int]] = []
    for start, end in ranges:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _set_header(headers: dict[str, str], name: str, value: str) -> None:
    for existing in list(headers):
        if existing.lower() == name.lower():
            del headers[existing]
    headers[name] = value


def _set_object_headers(headers: dict[str, str], metadata) -> None:
    if metadata.etag:
        _set_header(headers, "ETag", metadata.etag)
    if metadata.last_modified:
        _set_header(
            headers,
            "Last-Modified",
            format_datetime(metadata.last_modified, usegmt=True),
        )


def _content_disposition(
    filename: str,
    disposition_type: str,
) -> str:
    # Historical database values are treated as untrusted header input.
    safe_name = filename.replace("\r", "").replace("\n", "")
    safe_name = safe_name.replace("\\", "/").rsplit("/", 1)[-1] or "download"
    encoded = quote(safe_name, safe="")
    if encoded != safe_name:
        return f"{disposition_type}; filename*=utf-8''{encoded}"
    return f'{disposition_type}; filename="{safe_name}"'


def _iter_stream(stream: StorageReadStream):
    try:
        while True:
            chunk = stream.read(_CHUNK_SIZE)
            if not chunk:
                break
            yield chunk
    finally:
        stream.close()


def _multipart_part_header(boundary, media_type, start, end, size):
    return (
        f"--{boundary}\r\n"
        f"Content-Type: {media_type}\r\n"
        f"Content-Range: bytes {start}-{end - 1}/{size}\r\n\r\n"
    ).encode("latin-1")


def _iter_multipart(
    storage: StorageService,
    area: StorageArea,
    key: str,
    ranges: list[tuple[int, int]],
    part_headers: list[bytes],
    closing_boundary: bytes,
):
    for (start, end), part_header in zip(ranges, part_headers):
        yield part_header
        stream = storage.open_read(area, key, offset=start, length=end - start)
        yield from _iter_stream(stream)
        yield b"\r\n"
    yield closing_boundary


def storage_response(
    request: Request,
    storage: StorageService,
    area: StorageArea,
    key: str,
    *,
    media_type: str,
    filename: str | None = None,
    headers: dict[str, str] | None = None,
    content_disposition_type: str = "inline",
) -> Response:
    """Build an HTTP response while keeping HTTP concerns outside Storage."""
    metadata = storage.head(area, key)
    response_headers = dict(headers or {})
    _set_object_headers(response_headers, metadata)
    _set_header(response_headers, "Accept-Ranges", "bytes")
    if filename is not None:
        _set_header(
            response_headers,
            "Content-Disposition",
            _content_disposition(filename, content_disposition_type),
        )

    range_header = request.headers.get("range")
    if_range = request.headers.get("if-range")
    if if_range:
        last_modified = (
            format_datetime(metadata.last_modified, usegmt=True)
            if metadata.last_modified
            else None
        )
        if if_range.startswith("W/") or if_range not in {metadata.etag, last_modified}:
            range_header = None

    try:
        ranges = _parse_ranges(range_header, metadata.size)
    except _MalformedRange as exc:
        return PlainTextResponse(str(exc), status_code=400, headers=response_headers)
    except _UnsatisfiableRange as exc:
        _set_header(response_headers, "Content-Range", f"bytes */{exc.size}")
        return PlainTextResponse(status_code=416, headers=response_headers)

    if ranges is None:
        status_code = 200
        _set_header(response_headers, "Content-Length", str(metadata.size))
        response_media_type = media_type
    elif len(ranges) == 1:
        start, end = ranges[0]
        status_code = 206
        _set_header(response_headers, "Content-Range", f"bytes {start}-{end - 1}/{metadata.size}")
        _set_header(response_headers, "Content-Length", str(end - start))
        response_media_type = media_type
    else:
        boundary = token_hex(13)
        status_code = 206
        response_media_type = f"multipart/byteranges; boundary={boundary}"
        part_headers = [
            _multipart_part_header(boundary, media_type, start, end, metadata.size)
            for start, end in ranges
        ]
        closing_boundary = f"--{boundary}--\r\n".encode("latin-1")
        multipart_length = sum(
            len(header) + (end - start) + len(b"\r\n")
            for (start, end), header in zip(ranges, part_headers)
        ) + len(closing_boundary)
        _set_header(response_headers, "Content-Length", str(multipart_length))

    if request.method.upper() == "HEAD":
        return Response(
            status_code=status_code,
            headers=response_headers,
            media_type=response_media_type,
        )

    if ranges is None:
        stream = storage.open_read(area, key)
        body = _iter_stream(stream)
    elif len(ranges) == 1:
        start, end = ranges[0]
        stream = storage.open_read(area, key, offset=start, length=end - start)
        body = _iter_stream(stream)
    else:
        body = _iter_multipart(storage, area, key, ranges, part_headers, closing_boundary)
    return StreamingResponse(
        body,
        status_code=status_code,
        headers=response_headers,
        media_type=response_media_type,
    )
