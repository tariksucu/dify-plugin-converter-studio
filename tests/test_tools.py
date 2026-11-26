"""The tools, run through the SDK's own Tool objects against the local stand-in API."""

from __future__ import annotations

import fake_api
import pytest
from conftest import dify_file
from dify_plugin.entities.tool import ToolInvokeMessage
from dify_plugin.errors.tool import ToolProviderCredentialValidationError

from converter_studio import __version__
from converter_studio.api import ConverterStudioError
from provider.converter_studio import ConverterStudioProvider
from tools.compress_pdf import CompressPdfTool
from tools.convert_file import ConvertFileTool
from tools.extract_text import ExtractTextTool
from tools.get_conversion import GetConversionTool
from tools.list_formats import ListFormatsTool

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
Type = ToolInvokeMessage.MessageType


def run(tool_cls, credentials, **params):
    tool = tool_cls.from_credentials(credentials)
    return list(tool.invoke(params))


def of_type(messages, kind):
    return [m for m in messages if m.type == kind]


def text(messages) -> str:
    return "".join(m.message.text for m in of_type(messages, Type.TEXT))


def json_of(messages) -> dict:
    found = of_type(messages, Type.JSON)
    assert len(found) == 1
    return found[0].message.json_object


def variables(messages) -> dict:
    return {
        m.message.variable_name: m.message.variable_value for m in of_type(messages, Type.VARIABLE)
    }


def blob(messages):
    found = of_type(messages, Type.BLOB)
    assert len(found) == 1
    return found[0]


# --- Convert File --------------------------------------------------------------------------------


def test_convert_file_uploads_the_dify_file_and_returns_the_result_as_a_dify_file(api, credentials):
    file = dify_file(api, "report.docx", b"PK\x03\x04 docx bytes", mime=DOCX_MIME)
    messages = run(ConvertFileTool, credentials, file=file, target_format="PDF")

    out = blob(messages)
    assert out.message.blob == fake_api.PDF
    assert out.meta == {"mime_type": "application/pdf", "filename": "report.pdf"}
    assert "Converted report.docx to report.pdf" in text(messages)
    assert "for 1 credit" in text(messages)
    summary = json_of(messages)
    assert summary["status"] == "done"
    assert summary["conversion_id"] == "conv_12345678"
    assert summary["output_name"] == "report.pdf"
    assert variables(messages)["status"] == "done"
    assert variables(messages)["error_code"] is None

    # The file went up as an upload, with its name and size, and the conversion took it.
    upload = api.calls("POST /api/v1/uploads")[0].json()
    assert upload == {"fileName": "report.docx", "size": len(b"PK\x03\x04 docx bytes")}
    put = api.calls("PUT /api/v1/uploads/upl_00000001")[0]
    assert put.body == b"PK\x03\x04 docx bytes"
    conversion = api.calls("POST /api/v1/conversions")[0]
    assert conversion.json() == {"to": "pdf", "maxCredits": 20, "uploadId": "upl_00000001"}
    assert conversion.headers["idempotency-key"].startswith("dify-")


def test_every_api_request_names_the_plugin_and_only_api_requests_carry_the_key(api, credentials):
    file = dify_file(api, "report.docx", b"docx", mime=DOCX_MIME)
    run(ConvertFileTool, credentials, file=file, target_format="pdf")

    for request in api.requests:
        is_api = request.path.startswith("/api/v1/") and request.method != "PUT"
        if request.path.startswith("/dify/"):
            # Dify's own file link gets neither the key nor the plugin's name.
            assert "authorization" not in request.headers
            assert "x-converter-studio-client" not in request.headers
            continue
        assert request.headers["x-converter-studio-client"] == f"dify/{__version__}"
        if is_api:
            assert request.headers["authorization"] == f"Bearer {fake_api.GOOD_KEY}"
        else:  # The upload and download links carry their own tokens.
            assert "authorization" not in request.headers


def test_convert_file_from_a_link_sends_the_link_and_uploads_nothing(api, credentials):
    messages = run(
        ConvertFileTool,
        credentials,
        file_url="https://example.com/files/report.docx",
        target_format="pdf",
        options='{"pageRange": "1-2"}',
        max_credits=5,
    )
    assert blob(messages).message.blob == fake_api.PDF
    assert api.calls("POST /api/v1/uploads") == []
    body = api.calls("POST /api/v1/conversions")[0].json()
    assert body == {
        "to": "pdf",
        "maxCredits": 5,
        "options": {"pageRange": "1-2"},
        "url": "https://example.com/files/report.docx",
    }


@pytest.mark.parametrize(
    ("asked", "sent"), [("jpeg", "jpg"), (".TIF", "tiff"), ("tar.gz", "tgz"), ("Markdown", "md")]
)
def test_a_target_can_be_named_by_any_of_its_extensions(api, credentials, asked, sent):
    run(ConvertFileTool, credentials, file_url="https://example.com/a.png", target_format=asked)
    assert api.calls("POST /api/v1/conversions")[0].json()["to"] == sent


def test_an_unknown_target_is_refused_before_any_request(api, credentials):
    messages = run(
        ConvertFileTool, credentials, file_url="https://example.com/a", target_format="xyz"
    )
    assert "'xyz' isn't a format Converter Studio knows" in text(messages)
    assert "List Formats" in text(messages)
    assert json_of(messages)["status"] == "failed"
    assert variables(messages)["error_code"] == "unsupportedConversion"
    assert api.requests == []


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({}, "No file to convert."),
        (
            {"file_url": "https://example.com/a.docx", "file": "PLACEHOLDER"},
            "Give either a file or a file URL, not both.",
        ),
        ({"file_url": "ftp://example.com/a.docx"}, "The file URL isn't a web address."),
        ({"file_url": "https://example.com/a", "options": "{bad"}, "The options aren't valid JSON"),
        ({"file_url": "https://example.com/a", "options": "[1]"}, "must be a JSON object"),
    ],
)
def test_wrong_inputs_say_what_to_fix(api, credentials, params, expected):
    if params.get("file") == "PLACEHOLDER":
        params["file"] = dify_file(api, "a.docx", b"x", mime=DOCX_MIME)
    messages = run(ConvertFileTool, credentials, target_format="pdf", **params)
    assert expected in text(messages)
    assert variables(messages)["status"] == "failed"
    assert api.calls("POST /api/v1/conversions") == []


def test_a_wrong_api_key_comes_back_as_the_api_message(api, credentials):
    credentials["api_key"] = "cvs_live_wrong"
    messages = run(
        ConvertFileTool, credentials, file_url="https://example.com/a", target_format="pdf"
    )
    assert text(messages).startswith("Converter Studio: This API key does not work.")
    assert "https://converter.studio/account#api-keys" in text(messages)
    assert "cvs_live_wrong" not in text(messages)
    assert json_of(messages)["error"]["code"] == "invalidApiKey"
    assert variables(messages)["error_code"] == "invalidApiKey"


def test_a_failed_conversion_comes_back_with_its_reason(api, credentials):
    api.statuses = ["processing", "failed"]
    messages = run(
        ConvertFileTool, credentials, file_url="https://example.com/a", target_format="pdf"
    )
    assert "Something went wrong while converting this file" in text(messages)
    assert of_type(messages, Type.BLOB) == []
    assert json_of(messages) == {
        "status": "failed",
        "conversion_id": "conv_12345678",
        "error": {
            "code": "conversionFailed",
            "message": (
                "Something went wrong while converting this file. Your credits were given back."
            ),
            "hint": None,
        },
    }


def test_fail_on_error_raises_the_same_message(api, credentials):
    api.statuses = ["failed"]
    with pytest.raises(ConverterStudioError, match="Something went wrong while converting"):
        run(
            ConvertFileTool,
            credentials,
            file_url="https://example.com/a",
            target_format="pdf",
            fail_on_error=True,
        )


def test_a_conversion_above_max_credits_waits_for_a_go_ahead(api, credentials):
    api.statuses = ["quoted"]
    api.view_overrides = {"credits": 30}
    messages = run(
        ConvertFileTool, credentials, file_url="https://example.com/a.mov", target_format="mp4"
    )
    assert "costs 30 credits, more than 'Max Credits' (20)" in text(messages)
    assert "Get Conversion" in text(messages) and "conv_12345678" in text(messages)
    assert variables(messages)["status"] == "quoted"
    assert of_type(messages, Type.BLOB) == []


def test_a_conversion_still_running_says_how_to_get_it_later(api, credentials):
    api.statuses = ["processing"]
    messages = run(
        ConvertFileTool,
        credentials,
        file_url="https://example.com/a.mov",
        target_format="mp4",
        wait_seconds=0,
    )
    assert "has started at Converter Studio (status 'processing')" in text(messages)
    assert "Get Conversion tool and the conversion ID conv_12345678" in text(messages)
    assert variables(messages) == {
        "status": "processing",
        "conversion_id": "conv_12345678",
        "credits": None,
        "error_code": None,
        "error_message": None,
    }


def test_the_tool_waits_until_the_conversion_is_done(api, credentials):
    api.statuses = ["queued", "processing", "processing", "done"]
    messages = run(
        ConvertFileTool, credentials, file_url="https://example.com/a", target_format="pdf"
    )
    assert blob(messages).message.blob == fake_api.PDF
    waits = [
        r.query.get("wait") for r in api.requests if r.path == "/api/v1/conversions/conv_12345678"
    ]
    assert len(waits) == 3 and all(w and 1 <= int(w[0]) <= 50 for w in waits)


def test_losing_track_of_a_conversion_still_gives_its_id(api, credentials):
    api.statuses = ["processing"]
    busy = fake_api.api_error(503, "serverBusy", "Our servers are busy right now.")
    api.queued["GET /api/v1/conversions/conv_12345678"] = [busy] * 4
    messages = run(
        ConvertFileTool, credentials, file_url="https://example.com/a", target_format="pdf"
    )
    assert "Our servers are busy right now." in text(messages)
    assert "Get Conversion tool and the conversion ID conv_12345678" in text(messages)
    assert variables(messages)["conversion_id"] == "conv_12345678"


def test_a_result_that_cannot_be_downloaded_says_so_with_the_id(api, credentials):
    gone = fake_api.api_error(410, "fileExpired", "This file has already been deleted.")
    api.queued["GET /api/jobs/conv_12345678/download"] = [gone]
    messages = run(
        ConvertFileTool, credentials, file_url="https://example.com/a", target_format="pdf"
    )
    assert text(messages) == (
        "Converter Studio: This file has already been deleted. Results are kept for 6 hours."
    )
    assert json_of(messages)["conversion_id"] == "conv_12345678"
    assert of_type(messages, Type.BLOB) == []


def test_an_empty_file_input_counts_as_no_file(api, credentials):
    run(
        ConvertFileTool, credentials, file="", file_url="https://example.com/a", target_format="pdf"
    )
    assert api.calls("POST /api/v1/conversions")[0].json()["url"] == "https://example.com/a"


def test_a_link_written_where_the_file_goes_is_used_as_the_link(api, credentials):
    # Dify keeps file inputs away from models; one may still put a link (or a name) there.
    run(ConvertFileTool, credentials, file="https://example.com/b.png", target_format="jpg")
    assert api.calls("POST /api/v1/conversions")[0].json()["url"] == "https://example.com/b.png"
    messages = run(ConvertFileTool, credentials, file="photo.png", target_format="jpg")
    assert "The 'File' input isn't a Dify file." in text(messages)


def test_a_result_too_large_for_dify_comes_back_as_a_link(api, credentials, monkeypatch):
    api.view_overrides = {"outputSize": 80 * 1024 * 1024}
    messages = run(
        ConvertFileTool, credentials, file_url="https://example.com/a", target_format="pdf"
    )
    assert "larger than the 50 MB that Dify takes from a plugin" in text(messages)
    links = of_type(messages, Type.LINK)
    assert len(links) == 1 and links[0].message.text.endswith("token=dl_secret")
    assert of_type(messages, Type.BLOB) == []
    assert api.calls("GET /api/jobs/conv_12345678/download") == []


def test_a_text_result_is_also_the_tools_text(api, credentials):
    api.result = "\ufeffHello from page one.\n".encode()
    api.result_type = "text/plain; charset=utf-8"
    api.view_overrides = {"outputName": "report.txt"}
    messages = run(
        ConvertFileTool, credentials, file_url="https://example.com/a", target_format="txt"
    )
    assert text(messages) == "Hello from page one.\n"
    assert blob(messages).meta == {"mime_type": "text/plain", "filename": "report.txt"}


def test_a_dify_file_link_without_a_server_points_at_files_url(api, credentials):
    file = dify_file(api, "a.docx", b"x", mime=DOCX_MIME)
    file["url"] = "/files/tools/abc.docx?timestamp=1&sign=x"
    messages = run(ConvertFileTool, credentials, file=file, target_format="pdf")
    assert "Dify gave the plugin a link to the file that it can't open" in text(messages)
    assert "FILES_URL" in text(messages)


def test_a_dify_file_link_that_no_longer_works_says_so(api, credentials):
    file = dify_file(api, "a.docx", b"x", mime=DOCX_MIME)
    file["url"] = f"{api.base}/dify/expired.docx"
    messages = run(ConvertFileTool, credentials, file=file, target_format="pdf")
    assert "Dify didn't hand over the file (HTTP status 403)" in text(messages)
    assert api.calls("POST /api/v1/uploads") == []


def test_a_large_file_goes_up_in_parts(api, credentials):
    api.part_bytes = 4
    file = dify_file(api, "report.docx", b"0123456789", mime=DOCX_MIME)
    run(ConvertFileTool, credentials, file=file, target_format="pdf")
    puts = api.calls("PUT /api/v1/uploads/upl_00000001")
    assert [p.headers.get("upload-offset") for p in puts] == ["0", "4", "8"]
    assert b"".join(p.body for p in puts) == b"0123456789"


def test_an_unexpected_error_is_named_without_details(api, credentials, monkeypatch):
    from converter_studio import runner

    def broken(*args, **kwargs):
        raise KeyError("https://example.com/secret?token=abc")

    monkeypatch.setattr(runner, "start_conversion", broken)
    messages = run(
        ConvertFileTool, credentials, file_url="https://example.com/a", target_format="pdf"
    )
    assert "unexpected error (KeyError)" in text(messages)
    assert "token=abc" not in text(messages)


# --- Extract Text --------------------------------------------------------------------------------


PDF_TEXT = b"INVOICE 2026-114\nTotal: 42 EUR, due on 1 December 2026\n\x0c"
SCAN_TEXT = b"Text read by OCR from the scanned page\n"
MARKDOWN = b"# Minutes\n\n| Item | Owner |\n|------|-------|\n| Budget | Ada |\n"
NO_TEXT = {"code": "noText", "message": "We couldn't find any text in this file."}


def extract(api, credentials, **params):
    api.formats = fake_api.CATALOG
    return run(ExtractTextTool, credentials, **params)


def sent(api) -> list[dict]:
    return [call.json() for call in api.calls("POST /api/v1/conversions")]


def test_extract_text_reads_a_pdfs_own_text_without_ocr(api, credentials):
    api.plan = [{"from": "pdf", "result": PDF_TEXT}]
    file = dify_file(api, "invoice.pdf", b"%PDF-1.4 text", mime="application/pdf")
    messages = extract(api, credentials, file=file, language="de", page_range="1-2", max_credits=3)
    assert text(messages) == PDF_TEXT.decode()
    assert blob(messages).meta == {"mime_type": "text/plain", "filename": "invoice.txt"}
    [body] = sent(api)
    assert body["to"] == "txt"
    assert body["maxCredits"] == 3
    # No "ocr": the text layer costs 1 credit per 50 pages, OCR 1 per 10.
    assert body["options"] == {"ocrLanguage": "de", "pageRange": "1-2"}
    summary = json_of(messages)
    assert (summary["credits"], summary["ocr"], summary["text_format"]) == (1, False, "txt")


def test_extract_text_reads_a_scan_with_ocr_after_a_free_first_try(api, credentials):
    api.plan = [
        {"from": "pdf", "status": "failed", "error": NO_TEXT},
        {"from": "pdf", "result": SCAN_TEXT},
    ]
    file = dify_file(api, "scan.pdf", b"%PDF-1.4 scan", mime="application/pdf")
    messages = extract(api, credentials, file=file)
    assert text(messages) == SCAN_TEXT.decode()
    assert [body["options"] for body in sent(api)] == [
        {"ocrLanguage": "auto"},
        {"ocrLanguage": "auto", "ocr": True},
    ]
    # Read from Dify once, uploaded for each conversion.
    assert len(api.calls("GET /dify/scan.pdf")) == 1
    assert len(api.calls("POST /api/v1/uploads")) == 2
    summary = json_of(messages)
    assert (summary["status"], summary["credits"], summary["ocr"]) == ("done", 1, True)
    assert variables(messages)["credits"] == 1


def test_extract_text_reads_a_nearly_empty_text_layer_with_ocr(api, credentials):
    # A scan whose text layer only holds the page numbers.
    api.plan = [
        {"from": "pdf", "result": b"1\n\x0c2\n\x0c3\n\x0c"},
        {"from": "pdf", "result": SCAN_TEXT},
    ]
    messages = extract(api, credentials, file_url="https://example.com/scan.pdf")
    assert text(messages) == SCAN_TEXT.decode()
    assert [body["options"].get("ocr") for body in sent(api)] == [None, True]
    assert json_of(messages)["credits"] == 2  # both conversions finished


def test_extract_text_keeps_a_short_text_that_has_words(api, credentials):
    api.plan = [{"from": "pdf", "result": b"Signed by Ada Lovelace\n\x0c\x0c"}]
    messages = extract(api, credentials, file_url="https://example.com/signed.pdf")
    assert text(messages) == "Signed by Ada Lovelace\n\x0c\x0c"
    assert len(sent(api)) == 1


def test_extract_text_ocr_always_goes_straight_to_ocr(api, credentials):
    api.plan = [{"from": "pdf", "result": SCAN_TEXT}]
    messages = extract(api, credentials, file_url="https://example.com/scan.pdf", ocr="always")
    assert [body["options"] for body in sent(api)] == [{"ocrLanguage": "auto", "ocr": True}]
    assert json_of(messages)["ocr"] is True


def test_extract_text_ocr_never_says_how_to_read_a_scan(api, credentials):
    api.plan = [{"from": "pdf", "status": "failed", "error": NO_TEXT}]
    messages = extract(api, credentials, file_url="https://example.com/scan.pdf", ocr="never")
    assert "couldn't find any text" in text(messages)
    assert "Set OCR to auto" in text(messages)
    assert len(sent(api)) == 1
    assert variables(messages)["status"] == "failed"


def test_extract_text_ocr_never_refuses_a_picture_before_converting(api, credentials):
    messages = extract(api, credentials, file_url="https://example.com/photo.jpg", ocr="never")
    assert "can only be read with text recognition (OCR)" in text(messages)
    assert sent(api) == []


def test_extract_text_reads_a_picture_with_ocr_and_detects_the_language(api, credentials):
    api.plan = [{"from": "jpg", "result": b"Text in a picture\n"}]
    messages = extract(api, credentials, file_url="https://example.com/photo.jpg")
    assert text(messages) == "Text in a picture\n"
    # The picture's text recognition needs no switch, only the language.
    assert [body["options"] for body in sent(api)] == [{"ocrLanguage": "auto"}]
    assert json_of(messages)["ocr"] is True


def test_extract_text_gives_a_word_document_as_markdown(api, credentials):
    api.plan = [{"from": "docx", "result": MARKDOWN}]
    file = dify_file(api, "minutes.docx", b"PK docx", mime=DOCX_MIME)
    messages = extract(api, credentials, file=file)
    assert text(messages) == MARKDOWN.decode()
    assert blob(messages).meta == {"mime_type": "text/markdown", "filename": "minutes.md"}
    assert [body["to"] for body in sent(api)] == ["md"]
    assert json_of(messages)["text_format"] == "md"


def test_extract_text_gives_plain_text_when_asked(api, credentials):
    api.plan = [{"from": "docx", "result": b"Minutes\n"}]
    file = dify_file(api, "minutes.docx", b"PK docx", mime=DOCX_MIME)
    extract(api, credentials, file=file, text_format="text")
    assert [body["to"] for body in sent(api)] == ["txt"]


def test_extract_text_reads_a_presentation_through_a_pdf(api, credentials):
    slides = b"Quarterly results for the board\n\x0cRevenue grew in every region\n\x0c"
    api.plan = [
        {"from": "pptx", "result": b"%PDF-1.7 slides"},
        {"from": "pdf", "result": slides},
    ]
    file = dify_file(api, "deck.pptx", b"PK pptx", mime="application/octet-stream")
    messages = extract(api, credentials, file=file, page_range="2-3")
    assert text(messages) == slides.decode()
    bodies = sent(api)
    assert [body["to"] for body in bodies] == ["pdf", "txt"]
    # The slides picked become the PDF, which is then read whole.
    assert bodies[0]["options"] == {"pageRange": "2-3"}
    assert bodies[1]["options"] == {"ocrLanguage": "auto"}
    second = api.calls("PUT /api/v1/uploads/upl_00000002")
    assert second[0].body == b"%PDF-1.7 slides"
    assert api.calls("POST /api/v1/uploads")[1].json()["fileName"] == "deck.pdf"
    assert json_of(messages)["credits"] == 2


def test_extract_text_reads_the_first_sheet_of_a_spreadsheet_as_csv(api, credentials):
    api.plan = [{"from": "xlsx", "result": b"name,age\nAda,36\n"}]
    messages = extract(api, credentials, file_url="https://example.com/people.xlsx")
    assert text(messages) == "name,age\nAda,36\n"
    assert [body["to"] for body in sent(api)] == ["csv"]
    assert blob(messages).meta == {"mime_type": "text/csv", "filename": "people.csv"}


def test_extract_text_returns_a_text_file_as_it_is(api, credentials):
    file = dify_file(api, "notes.md", "# Notes\n\nDéjà vu\n".encode(), mime="text/markdown")
    messages = extract(api, credentials, file=file)
    assert text(messages) == "# Notes\n\nDéjà vu\n"
    assert api.calls("POST /api/v1/uploads") == [] and sent(api) == []
    assert variables(messages)["credits"] == 0
    assert blob(messages).meta == {"mime_type": "text/markdown", "filename": "notes.md"}


def test_extract_text_refuses_a_link_to_a_text_file(api, credentials):
    messages = extract(api, credentials, file_url="https://example.com/data.csv")
    assert "text already" in text(messages)
    assert sent(api) == []


def test_extract_text_refuses_audio_before_reading_or_sending_it(api, credentials):
    file = dify_file(api, "song.mp3", b"ID3", mime="audio/mpeg")
    messages = extract(api, credentials, file=file)
    assert "can't make text of MP3 files" in text(messages)
    assert api.calls("GET /dify/song.mp3") == []
    assert api.calls("POST /api/v1/uploads") == []


def test_extract_text_routes_a_link_of_unknown_format_by_what_is_found(api, credentials):
    unsupported = {
        "code": "unsupportedConversion",
        "message": "We can't convert PDF to MD yet.",
        "params": {"from": "pdf", "to": "md"},
    }
    api.plan = [
        {"status": "failed", "error": unsupported},
        {"from": "pdf", "result": PDF_TEXT},
    ]
    messages = extract(api, credentials, file_url="https://drive.example.com/share/abc")
    assert text(messages) == PDF_TEXT.decode()
    assert [body["to"] for body in sent(api)] == ["md", "txt"]


def test_extract_text_routes_a_link_whose_name_says_another_format(api, credentials):
    unsupported = {
        "code": "unsupportedConversion",
        "message": "We can't convert PPTX to TXT yet.",
        "params": {"from": "pptx", "to": "txt"},
    }
    slides = b"Quarterly results for the board\n\x0c"
    api.plan = [
        {"status": "failed", "error": unsupported},
        {"from": "pptx", "result": b"%PDF-1.7 slides"},
        {"from": "pdf", "result": slides},
    ]
    messages = extract(api, credentials, file_url="https://example.com/report.pdf")
    assert text(messages) == slides.decode()
    assert [body["to"] for body in sent(api)] == ["txt", "pdf", "txt"]


@pytest.mark.parametrize(
    ("layer", "usable"),
    [
        ("Invoice 2026-114, total 42 EUR\n\f", True),
        ("Signed by Ada Lovelace\n\f\f", True),  # one page of two has words
        ("1\n\f2\n\f3\n\f", False),  # page numbers only
        ("Scanned by a copier\n\f\f\f", False),  # a stamp on one page of three
        ("", False),
        ("Text without page breaks, from a PDF reader that writes none", True),
    ],
)
def test_when_a_text_layer_counts_as_text(layer, usable):
    from converter_studio.text import usable as has_text

    assert has_text(layer) is usable


def test_extract_text_goes_by_the_format_the_upload_finds(api, credentials):
    api.upload_format = "pdf"
    api.plan = [{"from": "pdf", "result": PDF_TEXT}]
    file = dify_file(api, "scan", b"%PDF-1.4", mime="application/octet-stream")
    extract(api, credentials, file=file)
    assert [body["to"] for body in sent(api)] == ["txt"]
    assert len(api.calls("POST /api/v1/uploads")) == 1


def test_extract_text_says_when_the_pdf_of_slides_costs_too_much(api, credentials):
    api.plan = [{"from": "pptx", "status": "quoted", "credits": 30}]
    messages = extract(api, credentials, file_url="https://example.com/deck.pptx", max_credits=5)
    assert "first makes deck.pptx into a PDF, and that costs 30 credits" in text(messages)
    assert "Raise 'Max Credits'" in text(messages)
    assert len(sent(api)) == 1


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"ocr": "sometimes"}, "'sometimes' isn't a choice for 'OCR'"),
        ({"text_format": "html"}, "'html' isn't a choice for 'Text Format'"),
    ],
)
def test_extract_text_refuses_unknown_settings(api, credentials, params, expected):
    messages = extract(api, credentials, file_url="https://example.com/a.pdf", **params)
    assert expected in text(messages)
    assert api.requests == []


def test_extract_text_refuses_an_unknown_language(api, credentials):
    messages = run(
        ExtractTextTool, credentials, file_url="https://example.com/a.png", language="xx"
    )
    assert "'xx' isn't a language" in text(messages)
    assert api.requests == []


# --- Compress PDF --------------------------------------------------------------------------------


def test_compress_pdf_sends_the_level_and_reports_the_sizes(api, credentials):
    api.view_overrides = {"inputName": "big.pdf", "inputSize": 1_000_000, "outputSize": 400_000}
    file = dify_file(api, "big.pdf", b"%PDF-1.4 big", mime="application/pdf")
    messages = run(CompressPdfTool, credentials, file=file, level="strong")
    assert "Compressed big.pdf from 1.0 MB to 400 KB (60% smaller)" in text(messages)
    body = api.calls("POST /api/v1/conversions")[0].json()
    assert body["to"] == "pdf" and body["options"] == {"compression": "strong"}


def test_compress_pdf_says_when_the_result_is_not_smaller(api, credentials):
    api.view_overrides = {"inputName": "small.pdf", "inputSize": 1000, "outputSize": 1200}
    messages = run(CompressPdfTool, credentials, file_url="https://example.com/small.pdf")
    assert "is not smaller than the original" in text(messages)
    assert "Try the strong level" in text(messages)
    strong = run(
        CompressPdfTool, credentials, file_url="https://example.com/small.pdf", level="strong"
    )
    assert "Try the strong level" not in text(strong) and "keep the original" in text(strong)


def test_compress_pdf_refuses_a_file_that_is_not_a_pdf(api, credentials):
    file = dify_file(api, "notes.docx", b"PK", mime=DOCX_MIME)
    messages = run(CompressPdfTool, credentials, file=file)
    assert "Compress PDF takes a PDF, and notes.docx is a DOCX file" in text(messages)
    assert api.requests == []


# --- List Formats --------------------------------------------------------------------------------


def test_list_formats_lists_every_format_and_its_targets(api, credentials):
    messages = run(ListFormatsTool, credentials)
    assert "docx (Word, document): pdf, txt, odt" in text(messages)
    assert "pdf (PDF, document): docx, txt, jpg, pdf" in text(messages)
    assert [f["id"] for f in json_of(messages)["formats"]] == ["docx", "pdf"]


def test_list_formats_for_one_format(api, credentials):
    messages = run(ListFormatsTool, credentials, from_format=".PDF")
    assert text(messages).startswith("PDF converts to: docx, txt, jpg, pdf.")
    assert api.calls("GET /api/v1/formats")[0].query == {"from": ["pdf"]}
    api.formats = []
    none = run(ListFormatsTool, credentials, from_format="heic")
    assert text(none) == "Converter Studio doesn't convert HEIC files right now."


def test_list_formats_refuses_an_unknown_format(api, credentials):
    messages = run(ListFormatsTool, credentials, from_format="nope")
    assert "'nope' isn't a format Converter Studio knows" in text(messages)


# --- Get Conversion ------------------------------------------------------------------------------


def test_get_conversion_returns_the_file_of_a_finished_conversion(api, credentials):
    run(ConvertFileTool, credentials, file_url="https://example.com/a", target_format="pdf")
    api.statuses = ["done"]
    messages = run(GetConversionTool, credentials, conversion_id="conv_12345678")
    assert blob(messages).message.blob == fake_api.PDF


def test_get_conversion_confirms_a_quoted_conversion_when_asked(api, credentials):
    api.statuses = ["quoted"]
    run(ConvertFileTool, credentials, file_url="https://example.com/a.mov", target_format="mp4")
    api.statuses = ["quoted", "processing", "done"]
    api._status_index = 0
    messages = run(GetConversionTool, credentials, conversion_id="conv_12345678", confirm=True)
    assert len(api.calls("POST /api/v1/conversions/conv_12345678/confirm")) == 1
    assert len(of_type(messages, Type.BLOB)) == 1


def test_get_conversion_does_not_confirm_unless_asked(api, credentials):
    api.statuses = ["quoted"]
    run(ConvertFileTool, credentials, file_url="https://example.com/a.mov", target_format="mp4")
    messages = run(GetConversionTool, credentials, conversion_id="conv_12345678")
    assert api.calls("POST /api/v1/conversions/conv_12345678/confirm") == []
    assert variables(messages)["status"] == "quoted"


@pytest.mark.parametrize("value", ["", "short", "../../etc/passwd", "x" * 65])
def test_get_conversion_refuses_what_is_not_a_conversion_id(api, credentials, value):
    messages = run(GetConversionTool, credentials, conversion_id=value)
    assert "isn't a Converter Studio conversion ID" in text(messages)
    assert api.requests == []


def test_get_conversion_of_an_unknown_id(api, credentials):
    messages = run(GetConversionTool, credentials, conversion_id="conv_unknown1")
    assert "We couldn't find that conversion." in text(messages)
    assert "kept for 6 hours" in text(messages)


# --- The provider's credential check -------------------------------------------------------------


def test_the_provider_accepts_a_working_key(api, credentials):
    assert ConverterStudioProvider().validate_credentials(credentials) is None
    assert api.calls("GET /api/v1/account")[0].headers["authorization"] == (
        f"Bearer {fake_api.GOOD_KEY}"
    )


def test_the_provider_refuses_a_wrong_key_with_the_api_message(api, credentials):
    credentials["api_key"] = "cvs_live_nope"
    with pytest.raises(ToolProviderCredentialValidationError, match="This API key does not work"):
        ConverterStudioProvider().validate_credentials(credentials)


def test_the_provider_refuses_a_bad_base_url(credentials):
    credentials["base_url"] = "converter.studio"
    with pytest.raises(ToolProviderCredentialValidationError, match="isn't a web address"):
        ConverterStudioProvider().validate_credentials(credentials)


def test_the_provider_says_when_converter_studio_cannot_be_reached(credentials):
    credentials["base_url"] = "http://127.0.0.1:9/api"
    with pytest.raises(
        ToolProviderCredentialValidationError, match="Couldn't reach Converter Studio"
    ):
        ConverterStudioProvider().validate_credentials(credentials)
