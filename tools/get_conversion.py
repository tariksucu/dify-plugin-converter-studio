from collections.abc import Generator
from typing import Any

from dify_plugin import Tool
from dify_plugin.entities.tool import ToolInvokeMessage

from converter_studio import runner


class GetConversionTool(Tool):
    """Checks a conversion by its ID, starts one that waits for a go-ahead, returns its file."""

    def _invoke(self, tool_parameters: dict[str, Any]) -> Generator[ToolInvokeMessage, None, None]:
        def body(client, settings):
            conversion_id = runner.conversion_id_of(tool_parameters.get("conversion_id"))
            view = client.get_conversion(conversion_id)
            if view.get("status") == "quoted" and runner.boolean(tool_parameters.get("confirm")):
                view = client.confirm_conversion(conversion_id)
            view = runner.wait_for(client, view, settings.wait_seconds)
            yield from runner.outcome(self, client, view, settings, waited=settings.wait_seconds)

        yield from runner.run(self, tool_parameters, body)
