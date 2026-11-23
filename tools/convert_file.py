from collections.abc import Generator
from typing import Any

from dify_plugin import Tool
from dify_plugin.entities.tool import ToolInvokeMessage

from converter_studio import runner


class ConvertFileTool(Tool):
    """Converts a file (a Dify file or a link) to another format and returns it as a Dify file."""

    def _invoke(self, tool_parameters: dict[str, Any]) -> Generator[ToolInvokeMessage, None, None]:
        def body(client, settings):
            source = runner.source_of(tool_parameters)
            target = runner.target_of(tool_parameters.get("target_format"))
            options = runner.options_of(tool_parameters.get("options"))
            view = runner.start_conversion(client, source, target, options, settings)
            view = runner.wait_for(client, view, settings.wait_seconds)
            yield from runner.outcome(self, client, view, settings, waited=settings.wait_seconds)

        yield from runner.run(self, tool_parameters, body)
