"""Small, framework-independent HTTP request helpers."""

from __future__ import annotations

import json
from urllib.parse import parse_qs, urlparse

MAX_JSON_BODY_BYTES = 1 * 1024 * 1024
BODY_READ_CHUNK_BYTES = 64 * 1024


class RequestBodyError(ValueError):
    pass


def request_path(raw_path: str) -> str:
    return urlparse(raw_path).path


def query_params(raw_path: str) -> dict[str, str]:
    return {key: values[-1] for key, values in parse_qs(urlparse(raw_path).query).items() if values}


def read_json_body(request):
    raw_length = request.headers.get("Content-Length")
    if raw_length is None or not raw_length.isdecimal():
        raise RequestBodyError("Некорректный Content-Length")
    length = int(raw_length)
    if length > MAX_JSON_BODY_BYTES:
        raise RequestBodyError("Размер JSON превышает лимит")
    if length == 0:
        return {}
    chunks = []
    remaining = length
    while remaining:
        chunk = request.rfile.read(min(remaining, BODY_READ_CHUNK_BYTES))
        if not chunk:
            raise RequestBodyError("Тело JSON прочитано не полностью")
        chunks.append(chunk)
        remaining -= len(chunk)
    return json.loads(b"".join(chunks).decode("utf-8"))
