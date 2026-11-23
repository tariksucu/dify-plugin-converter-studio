import sys
from pathlib import Path

# The plugin's root, as the Dify runtime runs it (`python -m main` in this folder).
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

# The SDK patches the standard library with gevent when it is imported, as in the runtime; import
# it before the fake server starts its thread.
import dify_plugin  # noqa: E402,F401
import fake_api  # noqa: E402
import pytest  # noqa: E402

from converter_studio import api as api_module  # noqa: E402


@pytest.fixture
def api():
    fake, server = fake_api.start()
    yield fake
    server.shutdown()
    server.server_close()


@pytest.fixture
def credentials(api):
    return {"api_key": fake_api.GOOD_KEY, "base_url": f"{api.base}/api"}


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    """Retries and back-offs without waiting."""
    pauses: list[float] = []
    monkeypatch.setattr(api_module, "pause", pauses.append)
    return pauses


def dify_file(api, name: str, content: bytes, *, mime: str, kind: str = "document") -> dict:
    """A file parameter as Dify hands it to a plugin tool."""
    api.dify_files[name] = content
    dot = name.rfind(".")
    return {
        "dify_model_identity": "__dify__file__",
        "url": f"{api.base}/dify/{name}",
        "mime_type": mime,
        "filename": name,
        "extension": name[dot:] if dot > 0 else None,
        "size": len(content),
        "type": kind,
    }
