"""What the tools share: their settings, the file they get, the conversion and its messages.

A tool turns everything that goes wrong into a short message that says what to do (a text
message, a JSON message with `status: "failed"`, and the `status`, `error_code` and
`error_message` variables), so an agent can tell the user and a workflow can branch on
`status`. With "Fail on Error" on, the tool raises the same message instead, so the workflow
node fails and Dify's retry and error handling apply.
"""

from __future__ import annotations

import json
import logging
import re
import time
import uuid
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx

from .api import Client, ConverterStudioError, hint_for, network_error
from .formats import extension_of, format_id, format_of_mime, mime_type

logger = logging.getLogger(__name__)

# The most bytes of a Dify file the plugin reads into memory to send on.
MAX_INPUT_BYTES = 200 * 1024 * 1024
# The largest result handed to Dify as a file: Dify's own default limit for files made by a
# plugin (PLUGIN_MAX_FILE_SIZE, 50 MB). Larger results come back as a download link.
MAX_RESULT_BYTES = 50 * 1024 * 1024
# A text result up to this size is also returned as the tool's text.
MAX_TEXT_BYTES = 1024 * 1024
DEFAULT_WAIT_SECONDS = 240
# Dify stops a plugin's tool call after 10 minutes by default (PLUGIN_MAX_EXECUTION_TIMEOUT).
MAX_WAIT_SECONDS = 540
DEFAULT_MAX_CREDITS = 20
# Conversion IDs are also upload IDs: 8 to 64 letters, digits, `-` and `_`.
CONVERSION_ID = re.compile(r"^[A-Za-z0-9_-]{8,64}$")

# Statuses a conversion stays in until someone acts (or never leaves).
SETTLED = {"done", "failed", "expired", "canceled", "quoted"}
# Statuses of a conversion that ended without a result.
ENDED = ("failed", "expired", "canceled")

Message = Any  # dify_plugin's ToolInvokeMessage


@dataclass(frozen=True)
class Settings:
    """The settings every converting tool has (set in the node or the agent's tool settings)."""

    max_credits: int = DEFAULT_MAX_CREDITS
    wait_seconds: int = DEFAULT_WAIT_SECONDS
    fail_on_error: bool = False

    @classmethod
    def of(cls, params: Mapping[str, Any]) -> Settings:
        return cls(
            max_credits=_integer(params.get("max_credits"), DEFAULT_MAX_CREDITS, 0, 100_000),
            wait_seconds=_integer(
                params.get("wait_seconds"), DEFAULT_WAIT_SECONDS, 0, MAX_WAIT_SECONDS
            ),
            fail_on_error=boolean(params.get("fail_on_error")),
        )


def _integer(value: Any, default: int, low: int, high: int) -> int:
    if value is None or value == "" or isinstance(value, bool):
        return default
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def boolean(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes", "on")
    return bool(value)


def text_of(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def input_error(message: str, hint: str | None = None) -> ConverterStudioError:
    return ConverterStudioError(message, code="invalidInput", hint=hint)


# --- The file a tool gets ------------------------------------------------------------------------


@dataclass(frozen=True)
class Source:
    """A Dify file, or a link Converter Studio downloads the file from."""

    file: Any = None
    url: str | None = None

    @property
    def name(self) -> str:
        if self.file is not None:
            return dify_file_name(self.file)
        path = urlsplit(self.url or "").path.rstrip("/")
        return path.rsplit("/", 1)[-1] or "the file"

    @property
    def format_hint(self) -> str | None:
        """The format the file's name or MIME type suggests, if any."""
        found = extension_of(self.name)
        if found or self.file is None:
            return found
        return format_of_mime(getattr(self.file, "mime_type", None))


def source_of(params: Mapping[str, Any]) -> Source:
    file = params.get("file")
    if file in ("", [], {}):  # An empty input of a workflow node.
        file = None
    if isinstance(file, list):
        file = file[0] if len(file) == 1 else file
        if isinstance(file, list):
            raise input_error(
                "The tool converts one file at a time, and it got several.",
                "In a workflow, convert a list of files with an Iteration node.",
            )
    url = text_of(params.get("file_url"))
    if isinstance(file, str):
        # Not a Dify file: a model that wrote a link (or a name) where the file goes.
        if not url and file.strip().lower().startswith(("http://", "https://")):
            url = file.strip()
        file = None if url else file
    if file is not None and not hasattr(file, "url"):
        raise input_error(
            "The 'File' input isn't a Dify file.",
            "Pass a file variable there, or a link to the file in 'File URL'.",
        )
    if file is not None and url:
        raise input_error("Give either a file or a file URL, not both.")
    if file is not None:
        return Source(file=file)
    if not url:
        raise input_error(
            "No file to convert.",
            "Pass a Dify file in 'File', or a link to the file in 'File URL'.",
        )
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or len(url) > 4096:
        raise input_error(
            "The file URL isn't a web address.",
            "Use the full link to a single file, starting with https://.",
        )
    return Source(url=url)


def dify_file_name(file: Any) -> str:
    name = text_of(getattr(file, "filename", None))
    extension = text_of(getattr(file, "extension", None))
    if not name:
        name = "file"
    if extension and "." not in name:
        name += extension if extension.startswith(".") else f".{extension}"
    return name


def read_dify_file(client: Client, file: Any) -> bytes:
    """Reads a Dify file from the link Dify gives the plugin (with no Converter Studio key)."""
    url = text_of(getattr(file, "url", None))
    if not url.startswith(("http://", "https://")):
        raise ConverterStudioError(
            "Dify gave the plugin a link to the file that it can't open.",
            code="difyFileUrl",
            hint=(
                "On a self-hosted Dify, set FILES_URL (or INTERNAL_FILES_URL) in Dify's .env to an "
                "address the plugin daemon can reach, for example http://api:5001."
            ),
        )
    size = getattr(file, "size", None)
    if isinstance(size, int) and size > MAX_INPUT_BYTES:
        raise too_large_input()
    try:
        with client.http.stream(
            "GET", url, timeout=httpx.Timeout(120.0, connect=15.0), follow_redirects=True
        ) as response:
            if response.status_code < 200 or response.status_code >= 300:
                raise ConverterStudioError(
                    f"Dify didn't hand over the file (HTTP status {response.status_code}).",
                    code="difyFileUnavailable",
                    hint=(
                        "Dify's link to a file works for a few minutes only "
                        "(FILES_ACCESS_TIMEOUT). Run the step again."
                    ),
                )
            chunks: list[bytes] = []
            total = 0
            for chunk in response.iter_bytes():
                total += len(chunk)
                if total > MAX_INPUT_BYTES:
                    raise too_large_input()
                chunks.append(chunk)
    except httpx.TransportError as error:
        raise network_error(url, error, what="Dify's file storage") from None
    if total == 0:
        raise input_error("The file is empty.")
    return b"".join(chunks)


def too_large_input() -> ConverterStudioError:
    mb = MAX_INPUT_BYTES // (1024 * 1024)
    return ConverterStudioError(
        f"The file is larger than {mb} MB, more than this plugin sends on from Dify.",
        code="fileTooLarge",
        hint="Pass a link to the file in 'File URL' instead: Converter Studio downloads it itself.",
    )


# --- Settings of a conversion --------------------------------------------------------------------


def target_of(value: Any) -> str:
    text = text_of(value)
    if not text:
        raise input_error(
            "No target format.",
            "Name one by its ID or extension, for example pdf, docx, jpg or mp4.",
        )
    fid = format_id(text)
    if not fid:
        raise ConverterStudioError(
            f"'{text}' isn't a format Converter Studio knows.",
            code="unsupportedConversion",
            hint="The List Formats tool lists the formats and what each one converts to.",
        )
    return fid


def options_of(value: Any) -> dict[str, Any] | None:
    """The Converter Studio options from a JSON object (text) or a mapping, or None."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except ValueError as error:
            raise input_error(
                f"The options aren't valid JSON ({error.msg} at character {error.pos + 1}).",
                'Write them as a JSON object, for example {"quality": "small"}.',
            ) from None
    else:
        parsed = value
    if not isinstance(parsed, Mapping):
        raise input_error(
            "The options must be a JSON object.",
            'For example {"pageRange": "1-3"} or {"quality": "small"}.',
        )
    return dict(parsed) or None


def conversion_id_of(value: Any) -> str:
    text = text_of(value)
    if not CONVERSION_ID.match(text):
        raise input_error(
            "That isn't a Converter Studio conversion ID.",
            "Use the conversion_id that a Converter Studio tool returned.",
        )
    return text


# --- A conversion --------------------------------------------------------------------------------


@dataclass(frozen=True)
class Payload:
    """What a conversion starts from: a file's bytes (read once, uploaded for each conversion)
    or a link Converter Studio downloads itself."""

    name: str
    content: bytes | None = None
    url: str | None = None


def payload_of(client: Client, source: Source) -> Payload:
    if source.file is not None:
        return Payload(name=source.name, content=read_dify_file(client, source.file))
    return Payload(name=source.name, url=source.url)


def upload(client: Client, payload: Payload) -> tuple[str, str | None]:
    """Uploads a payload's bytes: the upload's ID, and the format Converter Studio found."""
    uploaded = client.upload(payload.name, payload.content or b"")
    found = uploaded.get("format")
    return str(uploaded["id"]), found if isinstance(found, str) and found else None


def create_conversion(
    client: Client,
    payload: Payload,
    target: str,
    options: Mapping[str, Any] | None,
    settings: Settings,
    *,
    upload_id: str | None = None,
) -> dict[str, Any]:
    """Starts a conversion of a payload (`upload_id`: its bytes, uploaded already)."""
    body: dict[str, Any] = {"to": target, "maxCredits": settings.max_credits}
    if options:
        body["options"] = dict(options)
    if payload.content is not None:
        body["uploadId"] = upload_id or upload(client, payload)[0]
    else:
        body["url"] = payload.url
    # One key for this call: if the request is sent again (a lost connection, a busy server),
    # Converter Studio returns the conversion it already made instead of a second one.
    return client.create_conversion(body, f"dify-{uuid.uuid4().hex}")


def start_conversion(
    client: Client,
    source: Source,
    target: str,
    options: Mapping[str, Any] | None,
    settings: Settings,
) -> dict[str, Any]:
    return create_conversion(client, payload_of(client, source), target, options, settings)


def wait_for(client: Client, view: dict[str, Any], seconds: int) -> dict[str, Any]:
    """Waits until the conversion is settled or `seconds` have passed (each check waits on the
    server until something happens, up to 50 seconds)."""
    deadline = time.monotonic() + seconds
    while view.get("status") not in SETTLED:
        left = deadline - time.monotonic()
        if left < 1:
            break
        try:
            view = client.get_conversion(str(view["id"]), wait=max(1, min(50, int(left))))
        except ConverterStudioError as error:
            raise still_there(error, view) from None
    return view


def still_there(error: ConverterStudioError, view: Mapping[str, Any]) -> ConverterStudioError:
    """An error while following a conversion, which goes on at Converter Studio regardless."""
    conversion_id = str(view.get("id"))
    error.conversion_id = error.conversion_id or conversion_id
    if error.code in ("network", "serverBusy", "tooManyRequests"):
        error.hint = (
            "The conversion goes on at Converter Studio: get it later with the Get Conversion "
            f"tool and the conversion ID {conversion_id}."
        )
    return error


# --- Messages ------------------------------------------------------------------------------------


def size_text(size: Any) -> str:
    if not isinstance(size, (int, float)) or size < 0:
        return "unknown size"
    if size < 1000:
        return f"{int(size)} bytes"
    for unit in ("KB", "MB", "GB"):
        size /= 1000
        if size < 1000 or unit == "GB":
            return f"{size:.1f} {unit}" if size < 100 else f"{size:.0f} {unit}"
    return f"{size} bytes"  # pragma: no cover


def credits_text(credits: Any) -> str:
    if not isinstance(credits, int):
        return ""
    return f", for {credits} credit" if credits == 1 else f", for {credits} credits"


def summary(view: Mapping[str, Any]) -> dict[str, Any]:
    """The conversion's fields a workflow or an agent needs."""
    error = view.get("error") if isinstance(view.get("error"), Mapping) else None
    return {
        "status": view.get("status"),
        "conversion_id": view.get("id"),
        "from": view.get("from"),
        "to": view.get("to"),
        "input_name": view.get("inputName"),
        "input_size": view.get("inputSize"),
        "output_name": view.get("outputName"),
        "output_size": view.get("outputSize"),
        "credits": view.get("credits"),
        "expires_at": view.get("expiresAt"),
        "error": {"code": error.get("code"), "message": error.get("message")} if error else None,
    }


def variables(
    tool: Any,
    *,
    status: str,
    conversion_id: Any = None,
    credits: Any = None,
    error_code: str | None = None,
    error_message: str | None = None,
) -> Iterator[Message]:
    values = {
        "status": status,
        "conversion_id": conversion_id,
        "credits": credits,
        "error_code": error_code,
        "error_message": error_message,
    }
    for name, value in values.items():
        yield tool.create_variable_message(name, value)


Describe = Callable[[Mapping[str, Any]], str]


def describe_conversion(view: Mapping[str, Any]) -> str:
    source = view.get("inputName") or "the file"
    return (
        f"Converted {source} to {view.get('outputName') or view.get('to')} "
        f"({size_text(view.get('outputSize'))}) with Converter Studio"
        f"{credits_text(view.get('credits'))}."
    )


def ended_error(view: Mapping[str, Any], hint: str | None = None) -> ConverterStudioError:
    """The error of a conversion that ended without a result (failed, expired or canceled)."""
    status = str(view.get("status"))
    conversion_id = view.get("id")
    error = view.get("error") if isinstance(view.get("error"), Mapping) else {}
    fallback = {
        "failed": "The conversion did not succeed; it used no credits.",
        "expired": "The result was deleted after its time ran out (6 hours).",
        "canceled": "The conversion was canceled; it used no credits.",
    }.get(status, "The conversion did not succeed; it used no credits.")
    code = error.get("code") if isinstance(error.get("code"), str) else status
    return ConverterStudioError(
        error.get("message") or fallback,
        code=code,
        hint=hint or hint_for(code) or ("Convert the file again." if status == "expired" else None),
        conversion_id=str(conversion_id) if conversion_id else None,
    )


def outcome(
    tool: Any,
    client: Client,
    view: Mapping[str, Any],
    settings: Settings,
    *,
    waited: int,
    describe: Describe = describe_conversion,
    content: bytes | None = None,
    as_text: bool = False,
    extra: Mapping[str, Any] | None = None,
) -> Iterator[Message]:
    """The messages for where a conversion stands: its file, or what to do next.

    `content`: the result, when it has been downloaded already. `as_text`: the result is text
    (TXT, Markdown, CSV) that also comes back as the tool's text. `extra`: more fields for the
    JSON message of a finished conversion."""
    status = str(view.get("status"))
    conversion_id = view.get("id")
    if status == "done":
        yield from delivered(
            tool, client, view, describe, content=content, as_text=as_text, extra=extra
        )
        return
    if status in ENDED:
        raise ended_error(view)
    if status == "quoted":
        credits = view.get("credits")
        price = f"{credits} credit" if credits == 1 else f"{credits} credits"
        message = (
            f"This conversion costs {price}, more than 'Max Credits' "
            f"({view.get('maxCredits') or 0}) lets it spend on its own, so it waits for a go-ahead."
        )
        hint = (
            "Raise 'Max Credits', or start it with the Get Conversion tool, conversion ID "
            f"{conversion_id} and 'Confirm' on."
        )
        if settings.fail_on_error:
            raise ConverterStudioError(
                message, code="quoted", hint=hint, conversion_id=str(conversion_id)
            )
        yield tool.create_text_message(f"{message} {hint}")
        yield tool.create_json_message(summary(view))
        yield from variables(tool, status=status, conversion_id=conversion_id, credits=credits)
        return
    # Still on its way.
    if waited > 0:
        message = (
            f"The conversion wasn't finished after {waited} seconds. It goes on at Converter "
            f"Studio (status '{status}')."
        )
    else:
        message = f"The conversion has started at Converter Studio (status '{status}')."
    hint = (
        f"Get the result with the Get Conversion tool and the conversion ID {conversion_id}; "
        "results are kept for 6 hours."
    )
    if settings.fail_on_error:
        raise ConverterStudioError(
            message, code="timeout", hint=hint, conversion_id=str(conversion_id)
        )
    yield tool.create_text_message(f"{message} {hint}")
    yield tool.create_json_message(summary(view))
    yield from variables(tool, status=status, conversion_id=conversion_id)


def delivered(
    tool: Any,
    client: Client,
    view: Mapping[str, Any],
    describe: Describe,
    *,
    content: bytes | None = None,
    as_text: bool = False,
    extra: Mapping[str, Any] | None = None,
) -> Iterator[Message]:
    """A finished conversion: its file as a Dify file (or a link to a file too large for Dify)."""
    conversion_id = view.get("id")
    credits = view.get("credits")
    download_url = view.get("downloadUrl")
    target = view.get("to") if isinstance(view.get("to"), str) else None
    name = view.get("outputName") or f"converted.{target or 'bin'}"
    size = view.get("outputSize")
    if not isinstance(download_url, str):
        raise ConverterStudioError(
            "The conversion is done, but Converter Studio gave no download link.",
            conversion_id=str(conversion_id),
        )
    if isinstance(size, int) and size > MAX_RESULT_BYTES:
        mb = MAX_RESULT_BYTES // (1024 * 1024)
        yield tool.create_text_message(
            f"{describe(view)} The result is larger than the {mb} MB that Dify takes from a "
            "plugin, so it is not attached: download it from the link before "
            f"{view.get('expiresAt')}."
        )
        yield tool.create_link_message(download_url)
        yield tool.create_json_message(
            {**summary(view), **(extra or {}), "download_url": download_url}
        )
        yield from variables(tool, status="done", conversion_id=conversion_id, credits=credits)
        return
    if content is None:
        try:
            content = client.download(download_url, MAX_RESULT_BYTES).content
        except ConverterStudioError as error:
            raise still_there(error, view) from None
    if (as_text or target == "txt") and len(content) <= MAX_TEXT_BYTES:
        yield tool.create_text_message(decode_text(content))
    else:
        yield tool.create_text_message(describe(view))
    yield tool.create_json_message({**summary(view), **(extra or {})})
    yield from variables(tool, status="done", conversion_id=conversion_id, credits=credits)
    yield tool.create_blob_message(
        blob=content,
        meta={"mime_type": mime_type(target, name), "filename": name},
    )


def decode_text(content: bytes) -> str:
    """A text result as text (UTF-8, without a byte order mark)."""
    return content.decode("utf-8", errors="replace").lstrip("\ufeff")


def failure(tool: Any, error: ConverterStudioError, settings: Settings) -> Iterator[Message]:
    """An error as the tool's messages, or raised again with 'Fail on Error'."""
    if settings.fail_on_error:
        raise error
    yield tool.create_text_message(f"Converter Studio: {error}")
    yield tool.create_json_message(
        {
            "status": "failed",
            "conversion_id": error.conversion_id,
            "error": {"code": error.code, "message": error.message, "hint": error.hint},
        }
    )
    yield from variables(
        tool,
        status="failed",
        conversion_id=error.conversion_id,
        error_code=error.code,
        error_message=str(error),
    )


def run(
    tool: Any,
    params: Mapping[str, Any],
    body: Callable[[Client, Settings], Iterator[Message]],
) -> Iterator[Message]:
    """Runs a tool's body with a client for its credentials, and turns errors into messages."""
    settings = Settings.of(params)
    client: Client | None = None
    try:
        client = Client.from_credentials(tool.runtime.credentials)
        yield from body(client, settings)
    except ConverterStudioError as error:
        yield from failure(tool, error, settings)
    except Exception as error:  # A bug: say so without details that could hold a link or token.
        logger.exception("Converter Studio plugin: unexpected error")
        yield from failure(
            tool,
            ConverterStudioError(
                "The Converter Studio plugin ran into an unexpected error "
                f"({type(error).__name__}).",
                code="pluginError",
                hint="Try again. If it keeps happening, report it on the plugin's GitHub page.",
            ),
            settings,
        )
    finally:
        if client is not None:
            client.close()
