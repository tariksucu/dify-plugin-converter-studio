"""Extract Text: the cheapest way Converter Studio makes text of a file, and when to use OCR.

Each format takes the route its conversions allow (`GET /v1/formats` says which, no key needed):

- Word, OpenDocument, RTF and HTML documents: Markdown (Pandoc keeps headings, lists and
  tables), or plain text;
- PDFs: their own text layer first; text recognition (OCR) only when it is missing or nearly
  empty ("auto"), always ("always") or never ("never");
- pictures: OCR (JPG, PNG, HEIC, WebP, TIFF, BMP), or a PDF first (camera RAW, GIF, AVIF);
- e-books: plain text;
- spreadsheets: the first sheet as CSV;
- presentations and vector drawings: a PDF first, then its text;
- formats that are text already (TXT, Markdown, CSV, JSON, XML, YAML, subtitles): a Dify file
  is read as it is, without credits.

A format with no route (audio, video, archives, fonts) is refused before anything is sent.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator, Mapping
from typing import Any

from . import runner
from .api import Client, ConverterStudioError
from .formats import FORMATS, mime_type

logger = logging.getLogger(__name__)

OCR_MODES = ("auto", "always", "never")
TEXT_FORMATS = ("markdown", "text")
# Formats that are text already.
LOCAL_TEXT = frozenset({"txt", "md", "csv", "json", "xml", "yaml", "srt", "vtt", "ass"})
# Text recognition reads at most this many pages of a PDF.
OCR_MAX_PAGES = 50
# A PDF page whose text layer holds fewer letters and digits than this has no usable text
# (a scan with a page number, a date or a scanner's stamp in its text layer).
MIN_CHARACTERS_PER_PAGE = 16

Message = runner.Message


def choice(value: Any, allowed: tuple[str, ...], default: str, label: str) -> str:
    text = runner.text_of(value).lower() or default
    if text not in allowed:
        raise runner.input_error(
            f"'{text}' isn't a choice for '{label}'.",
            "Use " + ", ".join(allowed[:-1]) + f" or {allowed[-1]}.",
        )
    return text


def usable(text: str) -> bool:
    """Whether a PDF's text layer has text to use: at least half of its pages (each ends with a
    form feed) hold some words, not only a page number or a stamp."""
    pages = text.split("\f")
    if len(pages) > 1 and not pages[-1].strip():
        pages.pop()  # the form feed after the last page
    sparse = sum(1 for page in pages if sum(c.isalnum() for c in page) < MIN_CHARACTERS_PER_PAGE)
    return sparse * 2 <= len(pages)


def route(view: Mapping[str, Any], *, markdown: bool, ocr: str) -> tuple[str, ...]:
    """The conversions that make text of a format (from the API's format list), or an error that
    says why there is none."""
    name = str(view.get("name") or view.get("id"))
    targets = view.get("to") if isinstance(view.get("to"), list) else []
    if view.get("category") == "image" and ocr == "never":
        raise runner.input_error(
            f"Text in {name} pictures can only be read with text recognition (OCR), and OCR is "
            "set to never.",
            "Set OCR to auto.",
        )
    if markdown and "md" in targets:
        return ("md",)
    if "txt" in targets:
        return ("txt",)
    if "csv" in targets:
        return ("csv",)
    if "pdf" in targets:
        return ("pdf", "txt")
    raise ConverterStudioError(
        f"Converter Studio can't make text of {name} files.",
        code="unsupportedConversion",
        hint=(
            "Extract Text reads PDFs, pictures, documents, e-books, spreadsheets and "
            "presentations. Convert File converts other files."
        ),
    )


def _failed_with(view: Mapping[str, Any], code: str) -> bool:
    error = view.get("error")
    return (
        view.get("status") == "failed" and isinstance(error, Mapping) and error.get("code") == code
    )


def _found_format(view: Mapping[str, Any]) -> str | None:
    """The format Converter Studio found in a file it could not convert this way."""
    error = view.get("error")
    params = error.get("params") if isinstance(error, Mapping) else None
    found = params.get("from") if isinstance(params, Mapping) else None
    return found if isinstance(found, str) and found in FORMATS else None


class Extraction:
    """One run of Extract Text: its settings, its time limit and what it has spent."""

    def __init__(
        self,
        client: Client,
        settings: runner.Settings,
        *,
        language: str,
        ocr: str,
        markdown: bool,
        page_range: str,
    ) -> None:
        self.client = client
        self.settings = settings
        self.language = language
        self.ocr = ocr
        self.markdown = markdown
        self.page_range = page_range
        self.deadline = time.monotonic() + settings.wait_seconds
        # Credits of the finished conversions, and whether OCR read the text.
        self.spent = 0
        self.used_ocr = False
        self._formats: dict[str, Mapping[str, Any] | None] = {}

    # --- What a file is -------------------------------------------------------------------------

    def format_view(self, fid: str) -> Mapping[str, Any] | None:
        """A format as the API lists it now (with what it converts to), or None."""
        if fid not in self._formats:
            found = [f for f in self.client.formats(fid) if f.get("id") == fid]
            self._formats[fid] = found[0] if found else None
        return self._formats[fid]

    def route_of(self, fid: str) -> tuple[str, ...]:
        view = self.format_view(fid)
        if view is None:
            raise ConverterStudioError(
                f"Converter Studio doesn't read {fid.upper()} files.",
                code="unsupportedConversion",
                hint="The List Formats tool lists the formats Converter Studio reads.",
            )
        return route(view, markdown=self.markdown, ocr=self.ocr)

    # --- The run --------------------------------------------------------------------------------

    def run(self, tool: Any, source: runner.Source) -> Iterator[Message]:
        hint = source.format_hint
        if hint in LOCAL_TEXT:
            yield from self.text_already(tool, source, hint)
            return
        if hint is not None:
            self.route_of(hint)  # Refuses what has no text before anything is read or sent.
        payload = runner.payload_of(self.client, source)
        upload_id = None
        fid = hint
        if payload.content is not None:
            # The upload says what the file really is (its bytes, not its name).
            upload_id, found = runner.upload(self.client, payload)
            if found in LOCAL_TEXT:
                yield from self.text_already(tool, source, found, payload.content)
                return
            fid = found or hint
        view, content = self.convert(payload, fid, upload_id)
        found = _found_format(view)
        if found not in (None, fid) and _failed_with(view, "unsupportedConversion"):
            # A link whose name did not say the format (or said another): go by what Converter
            # Studio found in the file. That first try cost nothing.
            if found in LOCAL_TEXT:
                raise self.text_link(found)
            view, content = self.convert(payload, found, None)
        yield from self.deliver(tool, view, content)

    def convert(
        self, payload: runner.Payload, fid: str | None, upload_id: str | None
    ) -> tuple[dict[str, Any], bytes | None]:
        """Runs a format's route: the last conversion and, when downloaded already, its result.
        A link of unknown format is tried as the text asked for; when Converter Studio cannot
        make that of it, the run goes on by the format it found."""
        steps = self.route_of(fid) if fid else (("md",) if self.markdown else ("txt",))
        current = fid
        for index, to in enumerate(steps):
            options = self.options(first=index == 0, to=to)
            if to == "txt" and current in ("pdf", None):
                view, content = self.pdf_text(payload, options, upload_id)
            else:
                view, content = self.step(payload, to, options, upload_id), None
            upload_id = None
            if index == len(steps) - 1:
                return view, content
            payload = self.intermediate(view, payload, to)
            current = to
        raise AssertionError("unreachable")  # pragma: no cover

    def options(self, *, first: bool, to: str) -> dict[str, Any]:
        """A step's settings: the page range picks pages in the first step only (slides made into
        a PDF of the pages picked; that PDF is then read whole). The language is for OCR; the
        API leaves out what a conversion does not use."""
        options: dict[str, Any] = {}
        if to == "txt":
            options["ocrLanguage"] = self.language
        if first and self.page_range:
            options["pageRange"] = self.page_range
        return options

    def step(
        self,
        payload: runner.Payload,
        to: str,
        options: Mapping[str, Any],
        upload_id: str | None,
    ) -> dict[str, Any]:
        view = runner.create_conversion(
            self.client, payload, to, options, self.settings, upload_id=upload_id
        )
        left = max(0, int(self.deadline - time.monotonic()))
        view = runner.wait_for(self.client, view, left)
        if view.get("status") == "done":
            if isinstance(view.get("credits"), int):
                self.spent += view["credits"]
            source = FORMATS.get(str(view.get("from")))
            if to == "txt" and source is not None and source[2] == "image":
                self.used_ocr = True  # pictures are read with OCR only
        return view

    def pdf_text(
        self, payload: runner.Payload, options: Mapping[str, Any], upload_id: str | None
    ) -> tuple[dict[str, Any], bytes | None]:
        """A PDF's text (or a file's, when its format is not known yet), with OCR as `ocr` says."""
        if self.ocr == "always":
            return self.recognise(payload, options, upload_id), None
        view = self.step(payload, "txt", options, upload_id)
        if view.get("from") not in ("pdf", None):
            return view, None  # a link that was not a PDF after all
        if self.ocr == "never":
            if _failed_with(view, "noText"):
                raise runner.ended_error(
                    view, hint="Set OCR to auto to read a scan with text recognition."
                )
            return view, None
        if _failed_with(view, "noText"):
            logger.info("No text layer in the PDF; reading it with OCR.")
            return self.recognise(payload, options, None), None
        if view.get("status") != "done":
            return view, None
        content = self.download(view)
        if usable(runner.decode_text(content)):
            return view, content
        logger.info("The PDF's text layer is nearly empty; reading it with OCR.")
        return self.recognise(payload, options, None), None

    def recognise(
        self, payload: runner.Payload, options: Mapping[str, Any], upload_id: str | None
    ) -> dict[str, Any]:
        view = self.step(payload, "txt", {**options, "ocr": True}, upload_id)
        if view.get("from") == "pdf":  # (a link that was a document after all is read as one)
            self.used_ocr = True
        return view

    def intermediate(
        self, view: Mapping[str, Any], payload: runner.Payload, to: str
    ) -> runner.Payload:
        """The result of a step on the way (the PDF of a presentation), to convert further."""
        status = view.get("status")
        what = f"Converter Studio first makes {payload.name} into a {to.upper()}"
        if status == "quoted":
            credits = view.get("credits")
            raise ConverterStudioError(
                f"{what}, and that costs {credits} credits, more than 'Max Credits' "
                f"({view.get('maxCredits') or 0}) lets it spend on its own.",
                code="quoted",
                hint="Raise 'Max Credits' and run the tool again.",
            )
        if status in runner.ENDED:
            raise runner.ended_error(view)
        if status != "done":
            raise ConverterStudioError(
                f"{what}, and that wasn't finished after {self.settings.wait_seconds} seconds.",
                code="timeout",
                hint="Raise 'Wait (Seconds)' and run the tool again.",
            )
        content = self.download(view)
        stem = payload.name.rsplit(".", 1)[0] if "." in payload.name else payload.name
        return runner.Payload(name=f"{stem or 'document'}.{to}", content=content)

    def download(self, view: Mapping[str, Any]) -> bytes:
        try:
            return self.client.download(str(view["downloadUrl"]), runner.MAX_INPUT_BYTES).content
        except ConverterStudioError as error:
            raise runner.still_there(error, view) from None

    # --- What the tool returns ------------------------------------------------------------------

    def deliver(
        self, tool: Any, view: Mapping[str, Any], content: bytes | None
    ) -> Iterator[Message]:
        if view.get("status") == "done":
            # Every finished conversion of the route counts (a failed one costs nothing).
            view = {**view, "credits": self.spent}
        extra = {"ocr": self.used_ocr, "text_format": view.get("to")}
        yield from runner.outcome(
            tool,
            self.client,
            view,
            self.settings,
            waited=self.settings.wait_seconds,
            describe=describe,
            content=content,
            as_text=True,
            extra=extra,
        )

    def text_already(
        self, tool: Any, source: runner.Source, fid: str, content: bytes | None = None
    ) -> Iterator[Message]:
        """A file that is text already: a Dify file is returned as it is, at no cost."""
        if source.file is None:
            raise self.text_link(fid)
        if content is None:
            content = runner.read_dify_file(self.client, source.file)
        name = source.name
        text = runner.decode_text(content)
        if len(content) <= runner.MAX_TEXT_BYTES:
            yield tool.create_text_message(text)
        else:
            yield tool.create_text_message(
                f"{name} is text already ({runner.size_text(len(content))})."
            )
        yield tool.create_json_message(
            {
                "status": "done",
                "conversion_id": None,
                "from": fid,
                "to": fid,
                "input_name": name,
                "input_size": len(content),
                "output_name": name,
                "output_size": len(content),
                "credits": 0,
                "expires_at": None,
                "error": None,
                "ocr": False,
                "text_format": fid,
            }
        )
        yield from runner.variables(tool, status="done", credits=0)
        yield tool.create_blob_message(
            blob=content, meta={"mime_type": mime_type(fid, name), "filename": name}
        )

    @staticmethod
    def text_link(fid: str) -> ConverterStudioError:
        return runner.input_error(
            f"The link is to a {fid.upper()} file, which is text already: nothing to extract.",
            "Read it with an HTTP Request node, or pass it as a file (that costs no credits).",
        )


def describe(view: Mapping[str, Any]) -> str:
    return (
        f"Extracted the text of {view.get('inputName') or 'the file'} with Converter Studio into "
        f"{view.get('outputName') or 'a text file'} ({runner.size_text(view.get('outputSize'))})"
        f"{runner.credits_text(view.get('credits'))}."
    )
