"""The API client: addresses, retries, errors, uploads and downloads."""

from __future__ import annotations

import fake_api
import httpx
import pytest

from converter_studio.api import (
    DEFAULT_BASE_URL,
    Client,
    ConverterStudioError,
    disposition_name,
    normalize_base_url,
    retry_delay,
    upload_name,
)


@pytest.fixture
def client(api):
    client = Client.from_credentials({"api_key": fake_api.GOOD_KEY, "base_url": f"{api.base}/api"})
    yield client
    client.close()


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, DEFAULT_BASE_URL),
        ("", DEFAULT_BASE_URL),
        ("  https://converter.studio/api/  ", "https://converter.studio/api"),
        ("https://converter.studio/api/v1", "https://converter.studio/api"),
        ("http://localhost:8080/api", "http://localhost:8080/api"),
    ],
)
def test_the_base_url_is_normalized(value, expected):
    assert normalize_base_url(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "converter.studio",
        "ftp://converter.studio",
        "https://user:pw@converter.studio/api",
        "https://x/?a=1",
    ],
)
def test_a_base_url_that_is_not_a_plain_web_address_is_refused(value):
    with pytest.raises(ConverterStudioError) as error:
        normalize_base_url(value)
    assert error.value.code == "invalidBaseUrl"


def test_a_missing_key_is_refused_before_any_request():
    with pytest.raises(ConverterStudioError, match="has no API key"):
        Client.from_credentials({"api_key": "   "})


def test_a_rate_limit_is_waited_out_with_retry_after(api, client, no_sleep):
    limited = {"error": {"code": "tooManyRequests", "message": "Slow down."}}
    api.queued["GET /api/v1/account"] = [fake_api.reply(429, limited, {"Retry-After": "7"})]
    assert client.account()["plan"] == "free"
    assert no_sleep == [7.0]
    assert len(api.calls("GET /api/v1/account")) == 2


def test_a_busy_server_is_tried_again_a_few_times_then_reported(api, client, no_sleep):
    busy = fake_api.api_error(503, "serverBusy", "Our servers are busy right now.")
    api.queued["GET /api/v1/account"] = [busy] * 4
    with pytest.raises(ConverterStudioError) as error:
        client.account()
    assert error.value.code == "serverBusy"
    assert str(error.value) == "Our servers are busy right now."
    assert no_sleep == [2.0, 4.0, 8.0]


def test_a_new_conversion_is_sent_again_with_the_same_idempotency_key(api, client):
    api.queued["POST /api/v1/conversions"] = [fake_api.reply(502, b"bad gateway")]
    view = client.create_conversion({"to": "pdf", "url": "https://example.com/a"}, "dify-abc")
    assert view["status"] == "done"
    keys = [r.headers["idempotency-key"] for r in api.calls("POST /api/v1/conversions")]
    assert keys == ["dify-abc", "dify-abc"]


def test_an_upload_slot_is_not_asked_for_twice_after_a_server_error(api, client):
    api.queued["POST /api/v1/uploads"] = [fake_api.reply(500, b"oops")]
    with pytest.raises(ConverterStudioError, match="HTTP status 500"):
        client.upload("a.docx", b"data")
    assert len(api.calls("POST /api/v1/uploads")) == 1


def test_an_error_without_a_message_still_says_what_happened(api, client):
    api.queued["GET /api/v1/account"] = [fake_api.reply(401, b"<html>nope</html>")]
    with pytest.raises(ConverterStudioError) as error:
        client.account()
    assert error.value.code == "invalidApiKey"
    assert error.value.message == "Converter Studio didn't accept the API key."


def test_an_unreachable_server_is_named_by_host_only():
    client = Client(api_key="cvs_live_x", base_url="http://127.0.0.1:9/api")
    with pytest.raises(ConverterStudioError) as error:
        client.download("http://127.0.0.1:9/api/jobs/x/download?token=secret", 10)
    assert "127.0.0.1" in str(error.value)
    assert "secret" not in str(error.value) and "/jobs" not in str(error.value)
    assert error.value.code == "network"


def test_a_lost_connection_on_a_status_check_is_tried_again(client, monkeypatch, no_sleep):
    original = client.http.request
    calls = []

    def flaky(method, url, **kwargs):
        calls.append(url)
        if len(calls) == 1:
            raise httpx.ReadError("reset")
        return original(method, url, **kwargs)

    monkeypatch.setattr(client.http, "request", flaky)
    assert client.account()["email"] == "test@example.com"
    assert len(calls) == 2 and no_sleep == [2.0]


def test_a_part_the_api_did_not_get_whole_is_sent_again_from_where_it_stopped(api, client):
    api.part_bytes = 4
    real = api.receive_upload
    state = {"first": True}

    def lose_the_second_part(request):
        if request.headers.get("upload-offset") == "4" and state["first"]:
            state["first"] = False
            upload = api._uploads[request.path.rsplit("/", 1)[-1]]
            upload["data"] = upload["data"][:2]  # Only half of the first part arrived.
            return fake_api.api_error(409, "invalidRequest", "Wrong offset.", {"received": 2})
        return real(request)

    api.receive_upload = lose_the_second_part
    uploaded = client.upload("a.docx", b"0123456789")
    assert uploaded["id"] == "upl_00000001"
    offsets = [
        r.headers.get("upload-offset") for r in api.calls("PUT /api/v1/uploads/upl_00000001")
    ]
    assert offsets == ["0", "4", "2", "6"]
    assert api._uploads["upl_00000001"]["data"] == b"0123456789"


def test_a_download_larger_than_allowed_stops(api, client):
    api.result = b"x" * 100
    with pytest.raises(ConverterStudioError) as error:
        client.download(f"{api.base}/api/jobs/conv_12345678/download?token=dl_secret", 50)
    assert error.value.code == "resultTooLarge"


def test_retry_delay_reads_retry_after_and_caps_it():
    def response(headers):
        return httpx.Response(429, headers=headers)

    assert retry_delay(response({"retry-after": "3"}), 0) == 3.0
    assert retry_delay(response({"retry-after": "3600"}), 0) == 30.0
    assert retry_delay(response({"x-ratelimit-reset": "12"}), 0) == 12.0
    assert retry_delay(response({}), 2) == 8.0
    assert retry_delay(None, 10) == 30.0


def test_file_names_from_headers_and_for_uploads():
    assert disposition_name('attachment; filename="a b.pdf"') == "a b.pdf"
    assert disposition_name("attachment; filename*=UTF-8''r%C3%A9sum%C3%A9.pdf") == "résumé.pdf"
    assert disposition_name(None) is None
    long = "n" * 300 + ".docx"
    assert len(upload_name(long)) == 255 and upload_name(long).endswith(".docx")
    assert upload_name("   ") == "file"
