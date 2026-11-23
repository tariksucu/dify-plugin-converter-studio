from collections.abc import Generator
from typing import Any

from dify_plugin import Tool
from dify_plugin.entities.tool import ToolInvokeMessage

from converter_studio import runner
from converter_studio.api import ConverterStudioError
from converter_studio.formats import format_id


class ListFormatsTool(Tool):
    """Lists the formats Converter Studio converts, and what each one converts to."""

    def _invoke(self, tool_parameters: dict[str, Any]) -> Generator[ToolInvokeMessage, None, None]:
        def body(client, settings):
            asked = runner.text_of(tool_parameters.get("from_format"))
            source = format_id(asked) if asked else None
            if asked and not source:
                raise ConverterStudioError(
                    f"'{asked}' isn't a format Converter Studio knows.",
                    code="unsupportedConversion",
                    hint="Leave 'From Format' empty to list every format.",
                )
            formats = client.formats(source)
            targets = {
                item.get("id"): ", ".join(map(str, item.get("to") or [])) for item in formats
            }
            if source and not targets.get(source):
                yield self.create_text_message(
                    f"Converter Studio doesn't convert {source.upper()} files right now."
                )
            elif source:
                yield self.create_text_message(
                    f"{source.upper()} converts to: {targets[source]}. Each one is a target_format "
                    "for Convert File."
                )
            else:
                lines = [
                    f"{item.get('id')} ({item.get('name')}, {item.get('category')}): "
                    f"{targets[item.get('id')]}"
                    for item in formats
                ]
                heading = "Converter Studio formats, and what each one converts to:"
                yield self.create_text_message("\n".join([heading, *lines]))
            yield self.create_json_message({"formats": formats})

        yield from runner.run(self, tool_parameters, body)
