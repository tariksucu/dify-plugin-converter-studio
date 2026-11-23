from collections.abc import Generator, Mapping
from functools import partial
from typing import Any

from dify_plugin import Tool
from dify_plugin.entities.tool import ToolInvokeMessage

from converter_studio import runner

LEVELS = ("light", "balanced", "strong")


def describe(view: Mapping[str, Any], level: str = "balanced") -> str:
    before, after = view.get("inputSize"), view.get("outputSize")
    name = view.get("inputName") or "the PDF"
    credits = runner.credits_text(view.get("credits"))
    if isinstance(before, int) and isinstance(after, int) and before > 0:
        if after < before:
            saved = round((before - after) * 100 / before)
            return (
                f"Compressed {name} from {runner.size_text(before)} to "
                f"{runner.size_text(after)} ({saved}% smaller) with Converter Studio{credits}."
            )
        advice = (
            "Try the strong level, or keep the original."
            if level != "strong"
            else "It is already compact: keep the original."
        )
        return (
            f"Compressed {name} with Converter Studio{credits}, but the result "
            f"({runner.size_text(after)}) is not smaller than the original "
            f"({runner.size_text(before)}). {advice}"
        )
    return f"Compressed {name} with Converter Studio{credits}."


class CompressPdfTool(Tool):
    """Makes a PDF smaller and returns it as a Dify file."""

    def _invoke(self, tool_parameters: dict[str, Any]) -> Generator[ToolInvokeMessage, None, None]:
        def body(client, settings):
            source = runner.source_of(tool_parameters)
            found = source.format_hint
            if found and found != "pdf":
                raise runner.input_error(
                    f"Compress PDF takes a PDF, and {source.name} is a {found.upper()} file.",
                    "Make a PDF of it first with the Convert File tool.",
                )
            level = runner.text_of(tool_parameters.get("level")).lower() or "balanced"
            if level not in LEVELS:
                raise runner.input_error(
                    f"'{level}' isn't a compression level.", "Use light, balanced or strong."
                )
            view = runner.start_conversion(client, source, "pdf", {"compression": level}, settings)
            view = runner.wait_for(client, view, settings.wait_seconds)
            yield from runner.outcome(
                self,
                client,
                view,
                settings,
                waited=settings.wait_seconds,
                describe=partial(describe, level=level),
            )

        yield from runner.run(self, tool_parameters, body)
