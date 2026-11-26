from collections.abc import Generator
from typing import Any

from dify_plugin import Tool
from dify_plugin.entities.tool import ToolInvokeMessage

from converter_studio import runner, text

# The languages Converter Studio's text recognition reads ("auto" finds it on the page).
LANGUAGES = {
    "auto",
    *("en", "tr", "de", "fr", "es", "it", "pt", "nl", "pl", "cs", "ru"),
    *("el", "ar", "he", "hi", "zh", "ja", "ko", "vi"),
}


class ExtractTextTool(Tool):
    """Takes the text of a document, a PDF, a picture, an e-book, a spreadsheet or a presentation:
    Markdown where the format allows, OCR only where it is needed (see converter_studio.text)."""

    def _invoke(self, tool_parameters: dict[str, Any]) -> Generator[ToolInvokeMessage, None, None]:
        def body(client, settings):
            source = runner.source_of(tool_parameters)
            language = runner.text_of(tool_parameters.get("language")).lower() or "auto"
            if language not in LANGUAGES:
                raise runner.input_error(
                    f"'{language}' isn't a language Converter Studio's text recognition reads.",
                    "Use auto, or one of: " + ", ".join(sorted(LANGUAGES - {"auto"})) + ".",
                )
            ocr = text.choice(tool_parameters.get("ocr"), text.OCR_MODES, "auto", "OCR")
            output = text.choice(
                tool_parameters.get("text_format"), text.TEXT_FORMATS, "markdown", "Text Format"
            )
            extraction = text.Extraction(
                client,
                settings,
                language=language,
                ocr=ocr,
                markdown=output == "markdown",
                page_range=runner.text_of(tool_parameters.get("page_range")),
            )
            yield from extraction.run(self, source)

        yield from runner.run(self, tool_parameters, body)
