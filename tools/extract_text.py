from collections.abc import Generator, Mapping
from typing import Any

from dify_plugin import Tool
from dify_plugin.entities.tool import ToolInvokeMessage

from converter_studio import runner

# The languages Converter Studio's text recognition reads ("auto" finds it on the page).
LANGUAGES = {
    "auto",
    *("en", "tr", "de", "fr", "es", "it", "pt", "nl", "pl", "cs", "ru"),
    *("el", "ar", "he", "hi", "zh", "ja", "ko", "vi"),
}


def describe(view: Mapping[str, Any]) -> str:
    return (
        f"Extracted the text of {view.get('inputName') or 'the file'} with Converter Studio into "
        f"{view.get('outputName') or 'a text file'} ({runner.size_text(view.get('outputSize'))})"
        f"{runner.credits_text(view.get('credits'))}."
    )


class ExtractTextTool(Tool):
    """Recognizes the text of a scanned PDF or a picture (OCR), or takes the text of a document."""

    def _invoke(self, tool_parameters: dict[str, Any]) -> Generator[ToolInvokeMessage, None, None]:
        def body(client, settings):
            source = runner.source_of(tool_parameters)
            language = runner.text_of(tool_parameters.get("language")).lower() or "auto"
            if language not in LANGUAGES:
                raise runner.input_error(
                    f"'{language}' isn't a language Converter Studio's text recognition reads.",
                    "Use auto, or one of: " + ", ".join(sorted(LANGUAGES - {"auto"})) + ".",
                )
            # `ocr` and `pageRange` apply to PDFs; for pictures Converter Studio leaves them out.
            options: dict[str, Any] = {"ocr": True, "ocrLanguage": language}
            page_range = runner.text_of(tool_parameters.get("page_range"))
            if page_range:
                options["pageRange"] = page_range
            view = runner.start_conversion(client, source, "txt", options, settings)
            view = runner.wait_for(client, view, settings.wait_seconds)
            yield from runner.outcome(
                self, client, view, settings, waited=settings.wait_seconds, describe=describe
            )

        yield from runner.run(self, tool_parameters, body)
