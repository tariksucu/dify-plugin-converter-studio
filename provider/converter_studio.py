from typing import Any

from dify_plugin import ToolProvider
from dify_plugin.errors.tool import ToolProviderCredentialValidationError

from converter_studio.api import Client, ConverterStudioError


class ConverterStudioProvider(ToolProvider):
    """Checks the API key (and base URL) with the account it belongs to: `GET /v1/account`."""

    def _validate_credentials(self, credentials: dict[str, Any]) -> None:
        try:
            client = Client.from_credentials(credentials)
            try:
                client.account()
            finally:
                client.close()
        except ConverterStudioError as error:
            raise ToolProviderCredentialValidationError(str(error)) from None
        except Exception as error:  # Never pass on details that could hold the key.
            raise ToolProviderCredentialValidationError(
                f"Couldn't check the API key ({type(error).__name__}). Try again."
            ) from None
