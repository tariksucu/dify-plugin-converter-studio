"""The plugin's declaration, loaded the way the Dify runtime loads it."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml
from dify_plugin import DifyPluginEnv
from dify_plugin.core.plugin_registration import PluginRegistration

from converter_studio import __version__
from converter_studio.api import CLIENT_VALUE
from converter_studio.formats import FORMATS

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ["convert_file", "extract_text", "compress_pdf", "list_formats", "get_conversion"]
# The tags Dify's plugin daemon accepts (manifest_entities/tags.go); the Marketplace adds more
# that older daemons refuse.
DAEMON_TAGS = {
    *("search", "image", "videos", "weather", "finance", "design", "travel", "social"),
    *("news", "medical", "productivity", "education", "business", "entertainment"),
    *("utilities", "agent", "rag", "other", "trigger"),
}
LOCALES = ("en_US", "zh_Hans", "ja_JP", "pt_BR")


def load(name: str) -> dict:
    return yaml.safe_load((ROOT / name).read_text(encoding="utf-8"))


@pytest.fixture
def registration(monkeypatch):
    monkeypatch.chdir(ROOT)
    return PluginRegistration(DifyPluginEnv())


def test_the_sdk_loads_the_provider_and_every_tool(registration):
    provider, provider_cls, tools = registration.tools_mapping["converter_studio"]
    assert provider_cls.__name__ == "ConverterStudioProvider"
    assert list(tools) == TOOLS
    classes = {name: cls.__name__ for name, (_, cls) in tools.items()}
    assert classes == {
        "convert_file": "ConvertFileTool",
        "extract_text": "ExtractTextTool",
        "compress_pdf": "CompressPdfTool",
        "list_formats": "ListFormatsTool",
        "get_conversion": "GetConversionTool",
    }
    assert registration.configuration.name == "converter-studio"
    assert registration.configuration.author == "converterstudio"


def test_the_version_is_the_same_everywhere():
    assert load("manifest.yaml")["version"] == __version__
    assert f"dify/{__version__}" == CLIENT_VALUE
    assert f"dify/{__version__}" in (ROOT / "PRIVACY.md").read_text(encoding="utf-8")


def test_the_manifest_has_what_the_marketplace_checks():
    manifest = load("manifest.yaml")
    for field in ("author", "name", "version", "icon", "privacy", "repo", "contact", "created_at"):
        assert manifest[field], field
    assert manifest["type"] == "plugin"
    assert "dify" not in manifest["author"] and "langgenius" not in manifest["author"]
    assert manifest["repo"] == "https://github.com/tariksucu/dify-plugin-converter-studio"
    assert (ROOT / manifest["privacy"]).is_file()
    assert (ROOT / "_assets" / manifest["icon"]).is_file()
    assert (ROOT / "_assets" / manifest["icon_dark"]).is_file()
    assert manifest["meta"]["runner"] == {
        "language": "python",
        "version": "3.12",
        "entrypoint": "main",
    }
    assert 1 <= len(manifest["tags"]) <= 3 and set(manifest["tags"]) <= DAEMON_TAGS
    assert set(load("provider/converter_studio.yaml")["identity"]["tags"]) == set(manifest["tags"])
    assert "Converter Studio" in manifest["description"]["en_US"]


def test_every_label_and_description_is_in_english_and_the_other_languages():
    documents = [load("manifest.yaml"), load("provider/converter_studio.yaml")]
    documents += [load(f"tools/{name}.yaml") for name in TOOLS]
    found = 0

    def walk(node):
        nonlocal found
        if isinstance(node, dict):
            if "en_US" in node:
                found += 1
                assert set(LOCALES) <= set(node), node
                assert all(isinstance(node[k], str) and node[k].strip() for k in LOCALES), node
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    for document in documents:
        walk(document)
    assert found > 80


def test_every_tool_tells_the_model_what_it_does_and_names_its_python_source():
    for name in TOOLS:
        tool = load(f"tools/{name}.yaml")
        assert tool["identity"]["name"] == name
        assert tool["extra"]["python"]["source"] == f"tools/{name}.py"
        assert len(tool["description"]["llm"]) > 40
        for parameter in tool["parameters"]:
            if parameter["form"] == "llm":
                assert parameter.get("llm_description"), (name, parameter["name"])


def test_the_converting_tools_share_their_settings_and_outputs():
    shared = ("file", "file_url", "max_credits", "wait_seconds", "fail_on_error")
    first = None
    for name in ("convert_file", "extract_text", "compress_pdf"):
        tool = load(f"tools/{name}.yaml")
        params = {p["name"]: p for p in tool["parameters"]}
        assert set(shared) <= set(params), name
        assert set(tool["output_schema"]["properties"]) == {
            "status",
            "conversion_id",
            "credits",
            "error_code",
            "error_message",
        }
        settings = {k: params[k] for k in shared[2:]}
        first = first or settings
        assert settings == first, name


def test_the_requirements_are_bounded_and_the_sdk_is_recent_enough():
    lines = [
        line.strip()
        for line in (ROOT / "requirements.txt").read_text().splitlines()
        if line.strip() and not line.startswith("#")
    ]
    assert lines == ["dify_plugin>=0.10.0,<0.12.0", "httpx>=0.28.1,<1.0.0"]


def test_the_package_leaves_out_development_and_private_files():
    ignored = (ROOT / ".difyignore").read_text().splitlines()
    for entry in ("tests/", "SUBMISSION.md", "scripts/", "dev/", ".github/", "*.difypkg"):
        assert entry in ignored, entry


def test_the_format_table_has_a_mime_type_for_every_format():
    assert len(FORMATS) == 67
    for fid, (mime, extensions, _) in FORMATS.items():
        assert re.fullmatch(r"[a-z0-9.+-]+/[a-z0-9.+-]+", mime), fid
        assert extensions, fid
