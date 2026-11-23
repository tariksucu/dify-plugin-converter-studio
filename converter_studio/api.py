"""Converter Studio's REST API, as described on https://converter.studio/developers.

Every request carries the account's API key (`Authorization: Bearer`) and names this plugin
(`X-Converter-Studio-Client: dify/<version>`). Upload and download links carry tokens of their
own, so the key never goes with them. Errors become `ConverterStudioError` with the API's own
message and what to do next; neither the key nor a link with a token is ever part of one.
"""

from __future__ import annotations

import re
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import unquote, urlsplit

import httpx

from . import __version__

DEFAULT_BASE_URL = "https://converter.studio/api"
CLIENT_HEADER = "X-Converter-Studio-Client"
CLIENT_VALUE = f"dify/{__version__}"

# How many times a request is sent again after a rate limit, a busy server or a lost connection.
MAX_RETRIES = 3
# The longest pause before sending a request again, in seconds.
MAX_RETRY_WAIT = 30.0
# One upload request carries at most this much when the API does not say (its CDN stops at 100 MB).
DEFAULT_PART_BYTES = 95 * 1024 * 1024
# The longest a status request waits on the server (the API allows 60 seconds).
LONG_POLL_SECONDS = 50

_TIMEOUT = httpx.Timeout(60.0, connect=15.0)

# What to do next, for the API's error codes. It follows the API's own message (written for the
# website), so it says only what that message does not: where things are in Dify and on the site.
HINTS: dict[str, str] = {
    "invalidApiKey": (
        "Set a working key in the Converter Studio plugin's authorization in Dify. Keys are made "
        "on https://converter.studio/account#api-keys and start with cvs_live_."
    ),
    "notEnoughCredits": (
        "Plans and credit packs are on https://converter.studio/pricing; free accounts get new "
        "credits every day."
    ),
    "dailyLimit": "Plans on https://converter.studio/pricing have more credits.",
    "monthlyLimit": "Buy a credit pack or choose a larger plan on https://converter.studio/pricing.",
    "fileTooLarge": (
        "Send a smaller file, or choose a plan with a larger file limit on "
        "https://converter.studio/pricing."
    ),
    "durationTooLong": (
        "Send a shorter file, or choose a plan with a longer limit on https://converter.studio/pricing."
    ),
    "unsupportedConversion": "The List Formats tool shows what each format converts to.",
    "tooManyRequests": "Converter Studio takes up to 60 requests a minute for each API key.",
    "notFound": (
        "Check the conversion ID. Conversions are kept for 6 hours, and only the account that "
        "started one can see it."
    ),
    "fileExpired": "Results are kept for 6 hours.",
    "remoteFailed": "Or pass the file itself instead of a link.",
    "invalidRequest": (
        "Check the options: Converter Studio didn't accept a setting name or value. "
        "The plugin's README lists them."
    ),
    "passwordNeeded": 'Here, add it to the options: {"password": "…"}.',
    "wrongPassword": 'Check the "password" in the options.',
    "noPages": 'Here, check the page range ("pageRange" in the options).',
    "noText": 'Here, use the Extract Text tool, or the option {"ocr": true}.',
    "sizeTooSmall": 'Here, raise "maxSize" in the options.',
    "archivePlanRequired": "Plans are on https://converter.studio/pricing.",
}

# Messages for codes that some routes (the download link) send without one.
_FALLBACK_MESSAGES = {
    "fileExpired": "The converted file has already been deleted.",
    "notFound": "Converter Studio couldn't find that conversion.",
    "tooManyRequests": "Converter Studio received too many requests at once.",
    "serverBusy": "Converter Studio is busy right now.",
    "invalidRequest": "Converter Studio didn't accept the request.",
    "invalidApiKey": "Converter Studio didn't accept the API key.",
}


class ConverterStudioError(Exception):
    """Something the user can act on: what went wrong, and what to do about it."""

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        hint: str | None = None,
        status: int | None = None,
        conversion_id: str | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.hint = hint
        self.status = status
        self.conversion_id = conversion_id

    def __str__(self) -> str:
        return f"{self.message} {self.hint}" if self.hint else self.message


def hint_for(code: str | None) -> str | None:
    return HINTS.get(code) if code else None


def normalize_base_url(value: object) -> str:
    """The API's base address from the credentials: no trailing slash and no `/v1`."""
    raw = value.strip() if isinstance(value, str) else ""
    base = re.sub(r"/v1$", "", (raw or DEFAULT_BASE_URL).rstrip("/"), flags=re.IGNORECASE)
    parts = urlsplit(base)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.query or parts.fragment:
        raise ConverterStudioError(
            "The Base URL in the Converter Studio plugin's authorization isn't a web address.",
            code="invalidBaseUrl",
            hint=f"Use {DEFAULT_BASE_URL}, or leave it empty.",
        )
    if parts.username or parts.password:
        raise ConverterStudioError(
            "The Base URL in the Converter Studio plugin's authorization must not hold a user "
            "name or password.",
            code="invalidBaseUrl",
            hint=f"Use {DEFAULT_BASE_URL}, or leave it empty.",
        )
    return base


def _host(url: str) -> str:
    try:
        return urlsplit(url).hostname or "the server"
    except ValueError:
        return "the server"


def network_error(
    url: str, error: Exception, what: str = "Converter Studio"
) -> ConverterStudioError:
    """An error for a request that got no answer. It names the host only, never the link."""
    reasons = {
        httpx.ConnectTimeout: "the connection timed out",
        httpx.ReadTimeout: "it didn't answer in time",
        httpx.WriteTimeout: "sending took too long",
        httpx.PoolTimeout: "no connection was free",
        httpx.ConnectError: "the connection failed",
        httpx.RemoteProtocolError: "the connection broke off",
        httpx.ReadError: "the connection broke off",
        httpx.WriteError: "the connection broke off",
    }
    reason = next(
        (text for kind, text in reasons.items() if isinstance(error, kind)),
        error.__class__.__name__,
    )
    return ConverterStudioError(
        f"Couldn't reach {what} at {_host(url)}: {reason}.",
        code="network",
        hint="Try again. If it keeps failing, check that this Dify server can reach the internet.",
    )


def _json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return None


def error_of(body: Any) -> tuple[str | None, str | None, Mapping[str, Any]]:
    """The API's error code, message and parameters (`{ error: { code, message, params } }`)."""
    if not isinstance(body, Mapping):
        return None, None, {}
    error = body.get("error")
    if isinstance(error, str):
        return error, None, {}
    if not isinstance(error, Mapping):
        return None, None, {}
    code = error.get("code") if isinstance(error.get("code"), str) else None
    message = error.get("message") if isinstance(error.get("message"), str) else None
    params = error.get("params") if isinstance(error.get("params"), Mapping) else {}
    return code, message, params


def api_error(response: httpx.Response) -> ConverterStudioError:
    """An error for an answer of the API that is not a success, in the API's own words."""
    code, message, _ = error_of(_json(response))
    if code is None and response.status_code == 401:
        code = "invalidApiKey"
    text = (
        message
        or (_FALLBACK_MESSAGES.get(code) if code else None)
        or f"Converter Studio answered with HTTP status {response.status_code}."
    )
    return ConverterStudioError(text, code=code, hint=hint_for(code), status=response.status_code)


def retry_delay(response: httpx.Response | None, attempt: int) -> float:
    """How long to wait before trying again: `Retry-After`, the rate limit's reset, or a
    back-off."""
    backoff = min(MAX_RETRY_WAIT, 2.0 * 2**attempt)
    if response is None:
        return backoff
    seconds: float | None = None
    retry_after = response.headers.get("retry-after")
    reset = response.headers.get("x-ratelimit-reset")
    if retry_after:
        try:
            seconds = float(retry_after)
        except ValueError:
            try:
                seconds = parsedate_to_datetime(retry_after).timestamp() - time.time()
            except (TypeError, ValueError):
                seconds = None
    elif reset:
        try:
            seconds = float(reset)
        except ValueError:
            seconds = None
    if seconds is None:
        return backoff
    return min(MAX_RETRY_WAIT, max(1.0, seconds))


def pause(seconds: float) -> None:
    """Waits before a request is sent again (gevent's sleep in the plugin runtime)."""
    time.sleep(seconds)


# The rate limit and a busy server are always waited out; these only for requests that change
# nothing when they arrive twice.
_RETRY_ALWAYS = {429, 503}
_RETRY_IDEMPOTENT = {500, 502, 504}


def disposition_name(value: str | None) -> str | None:
    """The file name a `Content-Disposition` header gives, if any."""
    if not value:
        return None
    encoded = re.search(r"filename\*\s*=\s*(?:UTF-8|utf-8)''([^;]+)", value)
    if encoded:
        return unquote(encoded.group(1).strip())
    plain = re.search(r'filename\s*=\s*"?([^";]+)"?', value)
    return plain.group(1).strip() if plain else None


@dataclass
class Download:
    content: bytes
    content_type: str | None
    file_name: str | None


@dataclass
class Client:
    """One account's access to the API, from the plugin's credentials."""

    api_key: str
    base_url: str = DEFAULT_BASE_URL
    http: httpx.Client = field(default_factory=lambda: httpx.Client(timeout=_TIMEOUT))

    @classmethod
    def from_credentials(cls, credentials: Mapping[str, Any]) -> Client:
        key = credentials.get("api_key")
        key = key.strip() if isinstance(key, str) else ""
        if not key:
            raise ConverterStudioError(
                "The Converter Studio plugin has no API key.",
                code="invalidApiKey",
                hint=hint_for("invalidApiKey"),
            )
        return cls(api_key=key, base_url=normalize_base_url(credentials.get("base_url")))

    def close(self) -> None:
        self.http.close()

    def _send(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str],
        idempotent: bool,
        timeout: httpx.Timeout | float | None = None,
        **kwargs: Any,
    ) -> httpx.Response:
        for attempt in range(MAX_RETRIES + 1):
            try:
                response = self.http.request(
                    method, url, headers=dict(headers), timeout=timeout or _TIMEOUT, **kwargs
                )
            except httpx.TransportError as error:
                if idempotent and attempt < MAX_RETRIES:
                    pause(retry_delay(None, attempt))
                    continue
                raise network_error(url, error) from None
            status = response.status_code
            again = status in _RETRY_ALWAYS or (idempotent and status in _RETRY_IDEMPOTENT)
            if again and attempt < MAX_RETRIES:
                pause(retry_delay(response, attempt))
                continue
            return response
        raise AssertionError("unreachable")  # pragma: no cover

    def request(
        self,
        method: str,
        path: str,
        *,
        json: Mapping[str, Any] | None = None,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
        idempotent: bool = False,
    ) -> Any:
        """One call of the REST API (the path after `/v1`) with the account's key."""
        response = self._send(
            method,
            f"{self.base_url}/v1{path}",
            headers={
                "Authorization": f"Bearer {self.api_key}",
                CLIENT_HEADER: CLIENT_VALUE,
                "Accept": "application/json",
                **(headers or {}),
            },
            idempotent=idempotent,
            timeout=timeout,
            json=json,
            params=params,
        )
        if 200 <= response.status_code < 300:
            return _json(response)
        raise api_error(response)

    # --- The API's operations ------------------------------------------------------------------

    def account(self) -> dict[str, Any]:
        return self.request("GET", "/account", idempotent=True)

    def formats(self, source: str | None = None) -> list[dict[str, Any]]:
        body = self.request(
            "GET", "/formats", params={"from": source} if source else None, idempotent=True
        )
        formats = body.get("formats") if isinstance(body, Mapping) else None
        return formats if isinstance(formats, list) else []

    def create_conversion(self, body: Mapping[str, Any], idempotency_key: str) -> dict[str, Any]:
        # With the key, the API makes one conversion however often the request arrives.
        return self.request(
            "POST",
            "/conversions",
            json=body,
            headers={"Idempotency-Key": idempotency_key},
            idempotent=True,
        )

    def get_conversion(self, conversion_id: str, wait: int = 0) -> dict[str, Any]:
        return self.request(
            "GET",
            f"/conversions/{conversion_id}",
            params={"wait": wait} if wait > 0 else None,
            timeout=wait + 30.0,
            idempotent=True,
        )

    def confirm_conversion(self, conversion_id: str) -> dict[str, Any]:
        # Confirming a conversion that already goes ahead changes nothing.
        return self.request("POST", f"/conversions/{conversion_id}/confirm", idempotent=True)

    # --- Uploads -------------------------------------------------------------------------------

    def upload(self, file_name: str, content: bytes) -> dict[str, Any]:
        """Uploads a file: a slot (checks the plan's size limit first), then its bytes."""
        slot = self.request(
            "POST", "/uploads", json={"fileName": upload_name(file_name), "size": len(content)}
        )
        upload_url = slot.get("uploadUrl") if isinstance(slot, Mapping) else None
        if not isinstance(upload_url, str):
            raise ConverterStudioError("Converter Studio didn't give an upload address.")
        part = slot.get("partBytes")
        part_bytes = part if isinstance(part, int) and part > 0 else DEFAULT_PART_BYTES
        if len(content) <= part_bytes:
            receipt = self._put(upload_url, content, None)
        else:
            receipt = self._put_parts(upload_url, content, part_bytes)
        if not isinstance(receipt, Mapping) or receipt.get("status") != "ready":
            raise ConverterStudioError(
                "The upload of the file did not finish.",
                code="uploadFailed",
                hint="Converter Studio received fewer bytes than the file has. Try again.",
            )
        return {"id": slot.get("id"), **(receipt.get("file") or {})}

    def _put(self, upload_url: str, part: bytes, offset: int | None) -> Any:
        headers = {"Content-Type": "application/octet-stream", CLIENT_HEADER: CLIENT_VALUE}
        if offset is not None:
            headers["Upload-Offset"] = str(offset)
        # The API overwrites what arrived of a part before, so a part can be sent again.
        response = self._send(
            "PUT",
            upload_url,
            headers=headers,
            idempotent=True,
            timeout=httpx.Timeout(120.0 + len(part) / 500_000, connect=15.0),
            content=part,
        )
        if 200 <= response.status_code < 300:
            return _json(response)
        if response.status_code == 409 and offset is not None:
            _, _, params = error_of(_json(response))
            received = params.get("received")
            if isinstance(received, int) and received >= 0:
                return {"status": "gap", "received": received}
        raise api_error(response)

    def _put_parts(self, upload_url: str, content: bytes, part_bytes: int) -> Any:
        offset = 0
        resumes = 0
        while offset < len(content):
            part = content[offset : offset + part_bytes]
            receipt = self._put(upload_url, part, offset)
            status = receipt.get("status") if isinstance(receipt, Mapping) else None
            if status == "ready":
                return receipt
            if status == "gap":
                # The API has less than was sent: go on from there, a few times at most.
                resumes += 1
                if resumes > MAX_RETRIES or receipt["received"] >= offset:
                    break
                offset = receipt["received"]
            elif status == "partial" and receipt.get("received") == offset + len(part):
                offset += len(part)
            else:
                break
        return None

    # --- Downloads -----------------------------------------------------------------------------

    def download(self, url: str, max_bytes: int) -> Download:
        """Downloads a result. Its link carries its own token, so the key does not go with it."""
        try:
            with self.http.stream(
                "GET",
                url,
                headers={CLIENT_HEADER: CLIENT_VALUE},
                timeout=httpx.Timeout(300.0, connect=15.0),
                follow_redirects=True,
            ) as response:
                if response.status_code < 200 or response.status_code >= 300:
                    response.read()
                    raise api_error(response)
                chunks: list[bytes] = []
                size = 0
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > max_bytes:
                        raise ConverterStudioError(
                            "The result is larger than this plugin hands to Dify.",
                            code="resultTooLarge",
                        )
                    chunks.append(chunk)
                return Download(
                    content=b"".join(chunks),
                    content_type=(response.headers.get("content-type") or "").split(";")[0].strip()
                    or None,
                    file_name=disposition_name(response.headers.get("content-disposition")),
                )
        except httpx.TransportError as error:
            raise network_error(url, error) from None


# The longest file name the API takes.
_MAX_NAME_LENGTH = 255


def upload_name(name: str) -> str:
    """A file name the API takes: at most 255 characters, keeping its extension."""
    trimmed = name.strip() or "file"
    if len(trimmed) <= _MAX_NAME_LENGTH:
        return trimmed
    dot = trimmed.rfind(".")
    extension = trimmed[dot:] if dot > 0 and len(trimmed) - dot <= 16 else ""
    return trimmed[: _MAX_NAME_LENGTH - len(extension)] + extension
