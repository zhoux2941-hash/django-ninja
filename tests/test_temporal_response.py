"""Regression tests for temporal-response path consistency.

Covers the four return paths that ``_result_to_response`` handles and ensures
headers, cookies, status code, and content-type are uniform:

  1. Raw ``HttpResponse`` returned from the view
  2. Empty / 204 response (``response_model is None``)
  3. ``NOT_SET`` response (no schema declared)
  4. Schema-validated response

Also exercises the exception-handler path with and without the optional
``temporal_response`` argument.
"""

import pytest
from django.http import HttpResponse

from ninja import NinjaAPI, Router, Schema, Status
from ninja.constants import NOT_SET
from ninja.errors import HttpError
from ninja.testing import TestAsyncClient, TestClient


# ── helpers ──────────────────────────────────────────────────────────────────


def _has_header(resp, name: str) -> bool:
    """Check whether a NinjaResponse carries *name* (case-insensitive)."""
    return resp._response.has_header(name)


class ItemOut(Schema):
    id: int
    name: str


class ErrorOut(Schema):
    detail: str


# ── 1. raw HttpResponse + temporal headers/cookies ───────────────────────────


def _build_raw_http_api():
    api = NinjaAPI()

    @api.get("/raw-with-headers", response=ItemOut)
    def raw_with_headers(request, response: HttpResponse):
        # Set headers / cookies on the *temporal* response …
        response["X-Temporal"] = "yes"
        response["X-Request-Id"] = "abc"
        response.set_cookie("session", "s1")
        # … then return a *different* raw HttpResponse.
        resp = HttpResponse('{"custom": true}', content_type="application/json")
        resp.status_code = 200
        return resp

    @api.get("/raw-conflict", response=ItemOut)
    def raw_conflict(request, response: HttpResponse):
        # Temporal sets X-Shared; raw HttpResponse also sets X-Shared.
        # The raw response's value must win (no overwrite).
        response["X-Shared"] = "temporal"
        response["X-Only-Temporal"] = "kept"
        resp = HttpResponse(b"{}")
        resp["X-Shared"] = "raw"
        return resp

    @api.get("/raw-no-temporal")
    def raw_no_temporal(request):
        # View does not take ``response`` param — temporal response is pristine.
        return HttpResponse(b"plain", content_type="text/plain")

    return api


def test_raw_httpresponse_merges_temporal_headers():
    client = TestClient(_build_raw_http_api())
    resp = client.get("/raw-with-headers")
    assert resp.status_code == 200
    assert resp["X-Temporal"] == "yes"
    assert resp["X-Request-Id"] == "abc"
    assert resp.cookies["session"].value == "s1"
    # Body is still the raw HttpResponse body.
    assert b'"custom"' in resp.content


def test_raw_httpresponse_no_overwrite_conflicting_header():
    client = TestClient(_build_raw_http_api())
    resp = client.get("/raw-conflict")
    # The raw HttpResponse's own header value wins.
    assert resp["X-Shared"] == "raw"
    # But non-conflicting temporal headers are still merged.
    assert resp["X-Only-Temporal"] == "kept"


def test_raw_httpresponse_without_temporal_usage():
    client = TestClient(_build_raw_http_api())
    resp = client.get("/raw-no-temporal")
    assert resp.status_code == 200
    assert resp.content == b"plain"
    assert resp["Content-Type"] == "text/plain"


# ── 2. empty / 204 response ─────────────────────────────────────────────────


def _build_empty_api():
    api = NinjaAPI()

    @api.get("/empty-204", response={204: None})
    def empty_204(request):
        return Status(204, None)

    @api.get("/empty-204-implicit", response={204: None})
    def empty_204_implicit(request):
        # Returning None when the only response model is 204: None.
        return None

    @api.get("/empty-204-with-headers", response={204: None})
    def empty_204_with_headers(request, response: HttpResponse):
        response["X-Trace"] = "trace-123"
        response.set_cookie("tok", "t1")
        return Status(204, None)

    @api.get("/empty-202", response={202: None})
    def empty_202(request):
        return Status(202, None)

    return api


def test_empty_204_no_content_type():
    client = TestClient(_build_empty_api())
    resp = client.get("/empty-204")
    assert resp.status_code == 204
    assert resp.content == b""
    # 204 must not advertise a JSON body via Content-Type.
    assert not _has_header(resp, "Content-Type")


def test_empty_204_implicit_none():
    client = TestClient(_build_empty_api())
    resp = client.get("/empty-204-implicit")
    assert resp.status_code == 204
    assert resp.content == b""
    assert not _has_header(resp, "Content-Type")


def test_empty_204_preserves_temporal_headers():
    client = TestClient(_build_empty_api())
    resp = client.get("/empty-204-with-headers")
    assert resp.status_code == 204
    assert resp.content == b""
    assert not _has_header(resp, "Content-Type")
    # Custom headers set on temporal_response still reach the client.
    assert resp["X-Trace"] == "trace-123"
    assert resp.cookies["tok"].value == "t1"


def test_empty_non_204_keeps_content_type():
    """A non-204 empty response should keep the content-type (not stripped)."""
    client = TestClient(_build_empty_api())
    resp = client.get("/empty-202")
    assert resp.status_code == 202
    # 202 is not 204, so Content-Type is preserved.
    assert "application/json" in resp["Content-Type"]


# ── 3. NOT_SET / schema response status + header consistency ─────────────────


def _build_mixed_api():
    api = NinjaAPI()

    @api.get("/multi", response={200: ItemOut, 201: ItemOut, 204: None})
    def multi(request, code: int):
        if code == 204:
            return Status(204, None)
        return Status(code, {"id": 1, "name": "widget"})

    @api.get("/schema-with-header", response=ItemOut)
    def schema_with_header(request, response: HttpResponse):
        response["X-Cache"] = "miss"
        return {"id": 2, "name": "gadget"}

    # NOT_SET path: no response schema declared at all.
    @api.get("/notset")
    def notset(request):
        return {"raw": True}

    @api.get("/notset-with-header")
    def notset_with_header(request, response: HttpResponse):
        response["X-Custom"] = "val"
        return {"raw": True}

    return api


def test_mixed_status_codes_content_type():
    client = TestClient(_build_mixed_api())

    resp = client.get("/multi?code=200")
    assert resp.status_code == 200
    assert "application/json" in resp["Content-Type"]
    assert resp.json() == {"id": 1, "name": "widget"}

    resp = client.get("/multi?code=201")
    assert resp.status_code == 201
    assert "application/json" in resp["Content-Type"]
    assert resp.json() == {"id": 1, "name": "widget"}

    resp = client.get("/multi?code=204")
    assert resp.status_code == 204
    assert resp.content == b""
    assert not _has_header(resp, "Content-Type")


def test_schema_response_preserves_temporal_header():
    client = TestClient(_build_mixed_api())
    resp = client.get("/schema-with-header")
    assert resp.status_code == 200
    assert resp["X-Cache"] == "miss"
    assert resp.json() == {"id": 2, "name": "gadget"}


def test_notset_response_basic():
    client = TestClient(_build_mixed_api())
    resp = client.get("/notset")
    assert resp.status_code == 200
    assert resp.json() == {"raw": True}


def test_notset_response_with_header():
    client = TestClient(_build_mixed_api())
    resp = client.get("/notset-with-header")
    assert resp.status_code == 200
    assert resp["X-Custom"] == "val"
    assert resp.json() == {"raw": True}


# ── 4. create_response explicit status with temporal_response ────────────────


def test_create_response_explicit_status_overrides_temporal():
    """
    When create_response is called with both an explicit ``status`` and a
    ``temporal_response``, the explicit status must win (not the temporal's
    default 200).
    """
    import json as _json

    api = NinjaAPI()
    from django.test import RequestFactory

    rf = RequestFactory()
    request = rf.get("/")
    temporal = api.create_temporal_response(request)
    assert temporal.status_code == 200  # default

    resp = api.create_response(
        request, {"ok": True}, status=404, temporal_response=temporal
    )
    assert resp.status_code == 404
    assert _json.loads(resp.content) == {"ok": True}


def test_create_response_temporal_status_when_no_explicit():
    """Without explicit status, temporal_response.status_code is used."""
    import json as _json

    api = NinjaAPI()
    from django.test import RequestFactory

    rf = RequestFactory()
    request = rf.get("/")
    temporal = api.create_temporal_response(request)
    temporal.status_code = 201

    resp = api.create_response(request, {"id": 1}, temporal_response=temporal)
    assert resp.status_code == 201
    assert _json.loads(resp.content) == {"id": 1}


# ── 5. exception handler + temporal_response ─────────────────────────────────


def _build_exception_api(handler_accepts_temporal: bool):
    api = NinjaAPI()

    if handler_accepts_temporal:

        @api.exception_handler(HttpError)
        def on_http_error(request, exc, temporal_response):
            # Handler can inspect/modify the temporal response.
            temporal_response["X-Error-Handler"] = "yes"
            return api.create_response(
                request,
                {"detail": str(exc)},
                status=exc.status_code,
                temporal_response=temporal_response,
            )

    else:

        @api.exception_handler(HttpError)
        def on_http_error(request, exc):
            # Classic 2-arg handler — temporal_response not available.
            return api.create_response(
                request, {"detail": str(exc)}, status=exc.status_code
            )

    @api.get("/raise-before-header", response=ItemOut)
    def raise_before_header(request):
        raise HttpError(400, "bad")

    @api.get("/raise-after-header", response=ItemOut)
    def raise_after_header(request, response: HttpResponse):
        response["X-Before-Error"] = "kept"
        raise HttpError(400, "bad")

    return api


def test_exception_handler_2arg_backward_compat():
    """Classic 2-arg handlers still work (no temporal_response)."""
    client = TestClient(_build_exception_api(handler_accepts_temporal=False))
    resp = client.get("/raise-before-header")
    assert resp.status_code == 400
    assert resp.json() == {"detail": "bad"}


def test_exception_handler_2arg_loses_temporal_header():
    """
    A 2-arg handler cannot see the temporal response, so headers set by the
    view before the exception are lost.  This documents the existing behaviour.
    """
    client = TestClient(_build_exception_api(handler_accepts_temporal=False))
    resp = client.get("/raise-after-header")
    assert resp.status_code == 400
    assert not _has_header(resp, "X-Before-Error")


def test_exception_handler_3arg_receives_temporal():
    """A 3-arg handler receives the temporal response and can merge headers."""
    client = TestClient(_build_exception_api(handler_accepts_temporal=True))
    resp = client.get("/raise-after-header")
    assert resp.status_code == 400
    assert resp.json() == {"detail": "bad"}
    # The handler chose to merge the temporal response via create_response.
    assert resp["X-Before-Error"] == "kept"
    assert resp["X-Error-Handler"] == "yes"


def test_exception_handler_3arg_no_temporal_usage():
    """3-arg handler works even when view didn't use temporal_response."""
    client = TestClient(_build_exception_api(handler_accepts_temporal=True))
    resp = client.get("/raise-before-header")
    assert resp.status_code == 400
    assert resp.json() == {"detail": "bad"}
    assert resp["X-Error-Handler"] == "yes"


# ── 6. async variants ────────────────────────────────────────────────────────


def _build_async_api():
    api = NinjaAPI()

    @api.get("/async-raw", response=ItemOut)
    async def async_raw(request, response: HttpResponse):
        response["X-Async"] = "header"
        response.set_cookie("async_cookie", "c1")
        return HttpResponse(
            b'{"id": 1, "name": "async"}', content_type="application/json"
        )

    @api.get("/async-204", response={204: None})
    async def async_204(request, response: HttpResponse):
        response["X-Async-Empty"] = "yes"
        return Status(204, None)

    @api.get("/async-schema", response=ItemOut)
    async def async_schema(request, response: HttpResponse):
        response["X-Async-Schema"] = "ok"
        return {"id": 3, "name": "async-schema"}

    return api


@pytest.mark.asyncio
async def test_async_raw_merges_temporal():
    client = TestAsyncClient(_build_async_api())
    resp = await client.get("/async-raw")
    assert resp.status_code == 200
    assert resp["X-Async"] == "header"
    assert resp.cookies["async_cookie"].value == "c1"


@pytest.mark.asyncio
async def test_async_204_no_content_type():
    client = TestAsyncClient(_build_async_api())
    resp = await client.get("/async-204")
    assert resp.status_code == 204
    assert resp.content == b""
    assert not _has_header(resp, "Content-Type")
    # But custom headers are still there.
    assert resp["X-Async-Empty"] == "yes"


@pytest.mark.asyncio
async def test_async_schema_preserves_temporal_header():
    client = TestAsyncClient(_build_async_api())
    resp = await client.get("/async-schema")
    assert resp.status_code == 200
    assert resp["X-Async-Schema"] == "ok"
    assert resp.json() == {"id": 3, "name": "async-schema"}
