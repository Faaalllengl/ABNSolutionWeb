"""Small, framework-independent HTTP request helpers."""

from __future__ import annotations

import json
from urllib.parse import parse_qs, urlparse


def request_path(raw_path: str) -> str:
    return urlparse(raw_path).path


def query_params(raw_path: str) -> dict[str, str]:
    return {key: values[-1] for key, values in parse_qs(urlparse(raw_path).query).items() if values}


def read_json_body(request):
    length = int(request.headers.get("Content-Length", 0) or 0)
    if length <= 0:
        return {}
    return json.loads(request.rfile.read(length).decode("utf-8"))
