import inspect
from datetime import datetime
from http import HTTPStatus
from unittest import mock

import pytest
from django.test import RequestFactory
from django.utils import timezone

from ninja import NinjaAPI, Router
from ninja.schema import Schema
from ninja.testing import TestAsyncClient, TestClient

router = Router()


@router.get("/request/build_absolute_uri")
def request_build_absolute_uri(request):
    return request.build_absolute_uri()


@router.get("/request/build_absolute_uri/location")
def request_build_absolute_uri_location(request):
    return request.build_absolute_uri("location")


@router.get("/test")
def simple_get(request):
    return "test"


@router.get("/test-headers")
def get_headers(request):
    return dict(request.headers)


@router.get("/test-cookies")
def get_cookies(request):
    return dict(request.COOKIES)


@router.post("/check-body-type")
def check_body_type(request):
    return {"is_bytes": isinstance(request.body, bytes)}


@router.get("/check-session")
def check_session(request):
    return {"has_session": isinstance(request.session, dict)}


@router.get("/check-resolver-match/{item_id}")
def check_resolver_match(request, item_id: int):
    return {
        "has_resolver_match": request.resolver_match is not None,
        "item_id": item_id,
    }


client = TestClient(router)


@pytest.mark.parametrize(
    "path,expected_status,expected_response",
    [
        ("/request/build_absolute_uri", HTTPStatus.OK, "http://testlocation/"),
        (
            "/request/build_absolute_uri/location",
            HTTPStatus.OK,
            "http://testlocation/location",
        ),
    ],
)
def test_sync_build_absolute_uri(path, expected_status, expected_response):
    response = client.get(path)

    assert response.status_code == expected_status
    assert response.json() == expected_response


class ClientTestSchema(Schema):
    time: datetime


def test_schema_as_data():
    schema_instance = ClientTestSchema(time=timezone.now().replace(microsecond=0))

    with mock.patch.object(client, "_call") as call:
        client.post("/test", json=schema_instance)
        request = call.call_args[0][1]
        assert (
            ClientTestSchema.model_validate_json(request.body).model_dump_json()
            == schema_instance.model_dump_json()
        )


def test_json_as_body():
    schema_instance = ClientTestSchema(time=timezone.now().replace(microsecond=0))

    with mock.patch.object(client, "_call") as call:
        client.post(
            "/test",
            data=schema_instance.model_dump_json(),
            content_type="application/json",
        )
        request = call.call_args[0][1]
        assert (
            ClientTestSchema.model_validate_json(request.body).model_dump_json()
            == schema_instance.model_dump_json()
        )


headered_client = TestClient(router, headers={"A": "a", "B": "b"})


def test_client_request_only_header():
    r = client.get("/test-headers", headers={"A": "na"})
    assert r.json() == {"A": "na"}


def test_headered_client_request_with_default_headers():
    r = headered_client.get("/test-headers")
    assert r.json() == {"A": "a", "B": "b"}


def test_headered_client_request_with_overwritten_and_additional_headers():
    r = headered_client.get("/test-headers", headers={"A": "na", "C": "nc"})
    assert r.json() == {"A": "na", "B": "b", "C": "nc"}


cookied_client = TestClient(router, COOKIES={"A": "a", "B": "b"})


def test_client_request_only_cookies():
    r = client.get("/test-cookies", COOKIES={"A": "na"})
    assert r.json() == {"A": "na"}


def test_headered_client_request_with_default_cookies():
    r = cookied_client.get("/test-cookies")
    assert r.json() == {"A": "a", "B": "b"}


def test_headered_client_request_with_overwritten_and_additional_cookies():
    r = cookied_client.get("/test-cookies", COOKIES={"A": "na", "C": "nc"})
    assert r.json() == {"A": "na", "B": "b", "C": "nc"}


def test_body_is_bytes_with_json():
    response = client.post("/check-body-type", json={"key": "value"})
    assert response.json() == {"is_bytes": True}


def test_body_is_bytes_empty():
    response = client.post("/check-body-type")
    assert response.json() == {"is_bytes": True}


def test_session_exists():
    response = client.get("/check-session")
    assert response.json() == {"has_session": True}


@pytest.mark.asyncio
async def test_auser():
    api = NinjaAPI()

    @api.get("/check-auser")
    async def check_auser(request):
        user = await request.auser()
        return {"has_user": user is not None}

    async_client = TestAsyncClient(api)
    response = await async_client.get("/check-auser")
    assert response.status_code == 200
    assert response.json() == {"has_user": True}


@pytest.mark.asyncio
async def test_async_client_patch_and_delete():
    api = NinjaAPI()

    @api.patch("/item")
    async def patch_item(request):
        return {"method": "PATCH"}

    @api.delete("/item")
    async def delete_item(request):
        return {"method": "DELETE"}

    async_client = TestAsyncClient(api)

    response = await async_client.patch("/item")
    assert response.json() == {"method": "PATCH"}

    response = await async_client.delete("/item")
    assert response.json() == {"method": "DELETE"}


def test_resolver_match():
    response = client.get("/check-resolver-match/42")
    assert response.json() == {"has_resolver_match": True, "item_id": 42}


def test_async_client_methods_are_coroutines():
    api = NinjaAPI()

    @api.get("/dummy")
    async def dummy(request):
        return "ok"

    async_client = TestAsyncClient(api)
    assert inspect.iscoroutinefunction(async_client.get)
    assert inspect.iscoroutinefunction(async_client.post)
    assert inspect.iscoroutinefunction(async_client.put)
    assert inspect.iscoroutinefunction(async_client.patch)
    assert inspect.iscoroutinefunction(async_client.delete)
    assert inspect.iscoroutinefunction(async_client.request)


# ---------------------------------------------------------------------------
# Regression tests: the test client must assemble the request the same way the
# real Django request layer does. Each test below previously PASSED with a wrong
# value (false positive) because the request was a ``Mock(spec=HttpRequest)``
# with hand-assembled META/headers. They now assert parity with a genuine
# ``RequestFactory`` request (the real WSGIRequest construction path).
# ---------------------------------------------------------------------------


def test_content_type_matches_real_request():
    # Content-Type sent as a header must land in META["CONTENT_TYPE"] (Django
    # special-cases it) and populate request.content_type -- NOT HTTP_CONTENT_TYPE.
    # Previously content_type was an unset (truthy) Mock / AttributeError.
    real = RequestFactory().post(
        "/x", data='{"k":"v"}', content_type="application/json"
    )
    req = client._build_request(
        "POST",
        "/x",
        {},
        {"body": '{"k":"v"}', "headers": {"Content-Type": "application/json"}},
    )
    assert req.content_type == real.content_type == "application/json"
    assert (
        req.META.get("CONTENT_TYPE")
        == real.META.get("CONTENT_TYPE")
        == "application/json"
    )
    assert "HTTP_CONTENT_TYPE" not in req.META


def test_encoding_is_none_not_mock():
    # A real request has request.encoding == None; the Mock returned a truthy
    # Mock object, so ``if request.encoding:`` was a false positive.
    req = client._build_request("GET", "/x", {}, {})
    assert req.encoding is None


def test_header_casing_matches_real_request():
    # Headers must be normalised to upper-cased HTTP_* META keys exactly like
    # Django. Previously "X-Forwarded-For" became META["HTTP_X-Forwarded-For"]
    # (dash kept, not upper-cased), so META.get("HTTP_X_FORWARDED_FOR") missed.
    headers = {"X-Forwarded-For": "1.2.3.4", "x-custom": "hi"}
    real = RequestFactory().get("/x", headers=headers)
    req = client._build_request("GET", "/x", {}, {"headers": dict(headers)})
    assert (
        req.META.get("HTTP_X_FORWARDED_FOR")
        == real.META.get("HTTP_X_FORWARDED_FOR")
        == "1.2.3.4"
    )
    assert req.META.get("HTTP_X_CUSTOM") == real.META.get("HTTP_X_CUSTOM") == "hi"
    assert req.headers["X-Custom"] == "hi"


def test_form_post_populates_body_and_post():
    # A real form POST has both a non-empty (multipart) body AND a parsed POST.
    # Previously request.body stayed b"" while POST was stuffed directly, so any
    # code reading request.body for a form post saw an empty body.
    req = client._build_request("POST", "/x", {"a": "1", "b": "2"}, {})
    assert req.body  # non-empty multipart bytes (was b"")
    assert req.content_type == "multipart/form-data"
    assert req.POST.dict() == {"a": "1", "b": "2"}


def test_throttle_reads_x_forwarded_for_from_header():
    # End-to-end proof: ninja throttling keys on request.META["HTTP_X_FORWARDED_FOR"]
    # (throttling.py get_ident). Sending the IP via a real header must therefore
    # give each client IP its own rate-limit bucket. On the old client the header
    # never reached that META key, so every IP collapsed onto REMOTE_ADDR and the
    # third request (a different IP) was wrongly throttled.
    from django.core.cache import cache

    from ninja.throttling import AnonRateThrottle

    cache.clear()
    th = AnonRateThrottle("1/s")
    th.timer = lambda: 0  # freeze time so the 1/s window never resets

    api = NinjaAPI(throttle=[th])

    @api.get("/t")
    def t(request):
        return "ok"

    c = TestClient(api)
    assert c.get("/t", headers={"X-Forwarded-For": "10.0.0.1"}).status_code == 200
    assert c.get("/t", headers={"X-Forwarded-For": "10.0.0.1"}).status_code == 429
    # Different client IP -> independent bucket -> allowed.
    assert c.get("/t", headers={"X-Forwarded-For": "10.0.0.2"}).status_code == 200
