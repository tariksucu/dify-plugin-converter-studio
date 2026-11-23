"""A local stand-in for the Converter Studio API and for Dify's file links, on 127.0.0.1.

It answers like the real API (https://converter.studio/developers) and records every request,
so the tests run the plugin's real HTTP code without a network or an API key.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

GOOD_KEY = "cvs_live_test_key_1234567890"
PDF = b"%PDF-1.4\n% converted\n%%EOF\n"


@dataclass
class Recorded:
    method: str
    path: str
    query: dict[str, list[str]]
    headers: dict[str, str]
    body: bytes

    def json(self) -> Any:
        return json.loads(self.body or b"null")


Reply = tuple[int, dict[str, str], bytes]
Handler = Callable[["Recorded"], "Reply | None"]


def reply(status: int, body: Any = None, headers: dict[str, str] | None = None) -> Reply:
    if isinstance(body, bytes):
        return status, headers or {}, body
    data = json.dumps(body).encode() if body is not None else b""
    return status, {"Content-Type": "application/json", **(headers or {})}, data


def api_error(status: int, code: str, message: str, params: dict | None = None) -> Reply:
    error: dict[str, Any] = {"code": code, "message": message}
    if params:
        error["params"] = params
    return reply(status, {"error": error})


@dataclass
class FakeApi:
    """The API's state: the conversion it makes, how it goes, and what came in."""

    base: str = ""
    requests: list[Recorded] = field(default_factory=list)
    # The statuses a conversion goes through, one for each status request (the last one stays).
    statuses: list[str] = field(default_factory=lambda: ["done"])
    view_overrides: dict[str, Any] = field(default_factory=dict)
    result: bytes = PDF
    result_type: str = "application/pdf"
    part_bytes: int = 95 * 1024 * 1024
    dify_files: dict[str, bytes] = field(default_factory=dict)
    # Answers to return first for a route ("POST /v1/conversions"), one per request.
    queued: dict[str, list[Reply]] = field(default_factory=dict)
    formats: list[dict[str, Any]] = field(
        default_factory=lambda: [
            {
                "id": "docx",
                "name": "Word",
                "category": "document",
                "extensions": ["docx"],
                "to": ["pdf", "txt", "odt"],
            },
            {
                "id": "pdf",
                "name": "PDF",
                "category": "document",
                "extensions": ["pdf"],
                "to": ["docx", "txt", "jpg", "pdf"],
            },
        ]
    )
    _status_index: int = 0
    _conversion: dict[str, Any] | None = None
    _uploads: dict[str, dict[str, Any]] = field(default_factory=dict)

    # --- Helpers for the tests ---

    def calls(self, route: str) -> list[Recorded]:
        method, path = route.split(" ", 1)
        return [r for r in self.requests if r.method == method and r.path == path]

    def view(self, status: str | None = None) -> dict[str, Any]:
        conversion = self._conversion or {}
        status = status or conversion.get("status", "queued")
        done = status == "done"
        view = {
            "id": conversion.get("id", "conv_12345678"),
            "status": status,
            "from": conversion.get("from", "docx"),
            "to": conversion.get("to", "pdf"),
            "inputName": conversion.get("inputName", "report.docx"),
            "inputSize": conversion.get("inputSize", 2048),
            "credits": 1,
            "maxCredits": conversion.get("maxCredits", 20),
            "progress": 1 if done else None,
            "outputName": conversion.get("outputName", "report.pdf") if done else None,
            "outputSize": len(self.result) if done else None,
            "downloadUrl": f"{self.base}/api/jobs/conv_12345678/download?token=dl_secret"
            if done
            else None,
            "expiresAt": "2026-11-23T08:00:00.000Z",
            "error": None,
            "next": "…",
        }
        if status == "failed":
            view["error"] = {
                "code": "conversionFailed",
                "message": "Something went wrong while converting this file. "
                "Your credits were given back.",
            }
        view.update(self.view_overrides)
        if status != "done":
            for key in ("outputName", "outputSize", "downloadUrl"):
                if key not in self.view_overrides:
                    view[key] = None
        return view

    def next_status(self) -> str:
        status = self.statuses[min(self._status_index, len(self.statuses) - 1)]
        self._status_index += 1
        return status

    # --- The routes ---

    def handle(self, request: Recorded) -> Reply:
        route = f"{request.method} {request.path}"
        queue = self.queued.get(route)
        if queue:
            return queue.pop(0)
        path = request.path
        if path.startswith("/dify/"):
            name = path.removeprefix("/dify/")
            if name not in self.dify_files:
                return reply(403, b"forbidden", {"Content-Type": "text/plain"})
            return reply(200, self.dify_files[name], {"Content-Type": "application/octet-stream"})
        if path.startswith("/api/jobs/") and path.endswith("/download"):
            if request.query.get("token") != ["dl_secret"]:
                return reply(404, {"error": "notFound"})
            disposition = 'attachment; filename="report.pdf"'
            return reply(
                200,
                self.result,
                {"Content-Type": self.result_type, "Content-Disposition": disposition},
            )
        if path.startswith("/api/v1/uploads/") and request.method == "PUT":
            return self.receive_upload(request)
        if not path.startswith("/api/v1/"):
            return reply(404, {"error": "notFound"})
        if path == "/api/v1/formats":
            source = request.query.get("from", [None])[0]
            formats = [f for f in self.formats if source is None or f["id"] == source]
            return reply(200, {"formats": formats})
        if request.headers.get("authorization") != f"Bearer {GOOD_KEY}":
            return api_error(
                401,
                "invalidApiKey",
                "This API key does not work. Create one on your account page at converter.studio.",
            )
        if route == "GET /api/v1/account":
            return reply(200, {"email": "test@example.com", "plan": "free", "credits": 13})
        if route == "POST /api/v1/uploads":
            body = request.json()
            upload_id = f"upl_{len(self._uploads) + 1:08d}"
            self._uploads[upload_id] = {
                "name": body["fileName"],
                "size": body.get("size"),
                "data": b"",
            }
            return reply(
                201,
                {
                    "id": upload_id,
                    "uploadUrl": f"{self.base}/api/v1/uploads/{upload_id}?token=up_secret",
                    "method": "PUT",
                    "maxBytes": 100_000_000,
                    "partBytes": self.part_bytes,
                    "expiresAt": "2026-11-23T03:00:00.000Z",
                },
            )
        if route == "POST /api/v1/conversions":
            body = request.json()
            upload = self._uploads.get(body.get("uploadId", ""), {})
            self._conversion = {
                "id": "conv_12345678",
                "to": body["to"],
                "inputName": upload.get("name", "report.docx"),
                "inputSize": upload.get("size", 2048),
                "maxCredits": body.get("maxCredits"),
                "status": self.next_status(),
            }
            return reply(201, self.view())
        if path.startswith("/api/v1/conversions/"):
            rest = path.removeprefix("/api/v1/conversions/")
            if self._conversion is None or not rest.startswith(self._conversion["id"]):
                return api_error(404, "notFound", "We couldn't find that conversion.")
            if rest.endswith("/confirm"):
                self._conversion["status"] = "queued"
                return reply(200, self.view("queued"))
            self._conversion["status"] = self.next_status()
            return reply(200, self.view())
        return reply(404, {"error": "notFound"})

    def receive_upload(self, request: Recorded) -> Reply:
        upload_id = request.path.rsplit("/", 1)[-1]
        upload = self._uploads.get(upload_id)
        if upload is None or request.query.get("token") != ["up_secret"]:
            return api_error(401, "invalidApiKey", "This upload link does not work.")
        offset = request.headers.get("upload-offset")
        if offset is None:
            upload["data"] = request.body
        else:
            if int(offset) != len(upload["data"]):
                return api_error(
                    409, "invalidRequest", "Wrong offset.", {"received": len(upload["data"])}
                )
            upload["data"] += request.body
        size = upload["size"] or len(upload["data"])
        if len(upload["data"]) < size:
            return reply(
                200, {"id": upload_id, "status": "partial", "received": len(upload["data"])}
            )
        return reply(
            200,
            {
                "id": upload_id,
                "status": "ready",
                "file": {"name": upload["name"], "size": len(upload["data"]), "format": "docx"},
            },
        )


class _Handler(BaseHTTPRequestHandler):
    api: FakeApi

    def log_message(self, *args: Any) -> None:  # Quiet.
        pass

    def _serve(self) -> None:
        parts = urlsplit(self.path)
        length = int(self.headers.get("content-length") or 0)
        body = self.rfile.read(length) if length else b""
        request = Recorded(
            method=self.command,
            path=parts.path,
            query=parse_qs(parts.query),
            headers={k.lower(): v for k, v in self.headers.items()},
            body=body,
        )
        self.api.requests.append(request)
        status, headers, data = self.api.handle(request)
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = do_PUT = _serve


def start() -> tuple[FakeApi, ThreadingHTTPServer]:
    api = FakeApi()
    handler = type("Handler", (_Handler,), {"api": api})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    api.base = f"http://127.0.0.1:{server.server_address[1]}"
    threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
    ).start()
    return api, server
