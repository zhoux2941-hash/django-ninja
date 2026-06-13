"""
Regression tests proving the TestClient now produces real Django request
semantics instead of Mock-based false positives.

Each test targets a specific discrepancy that used to pass in TestClient
but would fail against a real Django request layer.
"""

import json
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import HttpRequest

from ninja import File, Form, NinjaAPI, Router, UploadedFile
from ninja.testing import TestClient, TestAsyncClient

router = Router()


@router.post("/echo-body")
def echo_body(request):
    return {
        "body": request.body.decode(),
        "is_bytes": isinstance(request.body, bytes),
    }


@router.api_operation(["GET", "POST"], "/echo-content-type")
def echo_content_type(request):
    return {"content_type": request.content_type}


@router.get("/echo-meta")
def echo_meta(request):
    # Return only the META keys we care about (skip wsgi.input which isn't serializable)
    return {
        k: v
        for k, v in request.META.items()
        if not k.startswith("wsgi.") or k == "wsgi.url_scheme"
    }


@router.get("/echo-headers")
def echo_headers(request):
    return dict(request.headers)


@router.post("/echo-meta-keys")
def echo_meta_keys(request):
    return {"keys": sorted(request.META.keys())}


@router.get("/is-real-request")
def is_real_request(request):
    return {
        "is_http_request": isinstance(request, HttpRequest),
        "has_real_GET": hasattr(request, "GET"),
        "has_real_POST": hasattr(request, "POST"),
    }


@router.post("/echo-form-content-type")
def echo_form_content_type(request):
    return {"content_type": request.content_type}


@router.post("/echo-file-content-type")
def echo_file_content_type(request, file: UploadedFile = File(...)):
    return {"content_type": request.content_type, "name": file.name}


@router.get("/qs-check")
def qs_check(request):
    return {"a": request.GET.get("a"), "b": request.GET.get("b")}


client = TestClient(router)


# ── 1. Request object is a real HttpRequest ──────────────────────────────────


def test_request_is_real_http_request():
    """Previously TestClient used Mock(spec=HttpRequest), so isinstance()
    returned False.  Any view that did `isinstance(request, HttpRequest)`
    or relied on real WSGIRequest internals would silently misbehave."""
    r = client.get("/is-real-request")
    data = r.json()
    assert data["is_http_request"] is True
    assert data["has_real_GET"] is True
    assert data["has_real_POST"] is True


# ── 2. Headers are uppercased in META ────────────────────────────────────────


def test_headers_uppercased_in_meta():
    """Previously headers={"x-custom": "v"} produced META["HTTP_x_custom"].
    Django always uppercases header keys in META, so any code that read
    META directly (e.g. middleware) would get different results."""
    with patch.object(client, "_call") as mock_call:
        client.get("/echo-headers", headers={"x-custom": "v", "authorization": "Bearer tok"})
        request = mock_call.call_args[0][1]
        # META must have the Django-standard uppercased form
        assert "HTTP_X_CUSTOM" in request.META
        assert "HTTP_AUTHORIZATION" in request.META
        # The old broken form must NOT be present
        assert "HTTP_x_custom" not in request.META
        assert "HTTP_authorization" not in request.META


def test_headers_accessible_case_insensitively():
    """Django's HttpHeaders normalizes case.  With the old Mock the
    normalization was also broken because keys weren't uppercased."""
    r = client.get("/echo-headers", headers={"X-Custom": "hello"})
    data = r.json()
    assert data.get("X-Custom") == "hello"


# ── 3. Content-Type is set for JSON body ─────────────────────────────────────


def test_content_type_set_for_json():
    """Previously post('/', json=...) did NOT set META['CONTENT_TYPE'],
    so request.content_type returned '' instead of 'application/json'.
    Middleware and views that branched on content_type would misbehave."""
    r = client.post("/echo-content-type", json={"key": "value"})
    assert r.json()["content_type"] == "application/json"


def test_content_type_not_set_for_empty_get():
    """GET with no body should not have a content type."""
    r = client.get("/echo-content-type")
    assert r.json()["content_type"] == ""


# ── 4. Content-Length is set for JSON body ───────────────────────────────────


def test_content_length_set_for_json():
    """Previously CONTENT_LENGTH was never set in META."""
    with patch.object(client, "_call") as mock_call:
        client.post("/echo-body", json={"key": "value"})
        request = mock_call.call_args[0][1]
        expected_len = len(json.dumps({"key": "value"}))
        assert request.META.get("CONTENT_LENGTH") == str(expected_len)


def test_content_length_not_set_for_empty_body():
    """Empty body should not have CONTENT_LENGTH."""
    with patch.object(client, "_call") as mock_call:
        client.get("/echo-meta")
        request = mock_call.call_args[0][1]
        assert "CONTENT_LENGTH" not in request.META


# ── 5. META has standard WSGI keys ───────────────────────────────────────────


def test_meta_has_standard_wsgi_keys():
    """Previously META only had {REMOTE_ADDR}.  Real Django requires
    SERVER_NAME, SERVER_PORT, REQUEST_METHOD, PATH_INFO, etc."""
    with patch.object(client, "_call") as mock_call:
        client.get("/echo-meta")
        request = mock_call.call_args[0][1]

        assert request.META["SERVER_NAME"] == "testlocation"
        assert request.META["SERVER_PORT"] == "80"
        assert request.META["REQUEST_METHOD"] == "GET"
        assert request.META["PATH_INFO"] == "/echo-meta"
        assert "wsgi.input" in request.META
        assert request.META["wsgi.url_scheme"] == "http"


def test_meta_has_remote_addr_by_default():
    with patch.object(client, "_call") as mock_call:
        client.get("/echo-meta")
        request = mock_call.call_args[0][1]
        assert request.META.get("REMOTE_ADDR") == "127.0.0.1"


def test_meta_request_method_matches_http_method():
    for method in ("GET", "POST", "PATCH", "PUT", "DELETE"):
        with patch.object(client, "_call") as mock_call:
            getattr(client, method.lower())("/echo-meta" if method == "GET" else "/echo-body")
            request = mock_call.call_args[0][1]
            assert request.META["REQUEST_METHOD"] == method


# ── 6. Content-Type header goes to CONTENT_TYPE, not HTTP_CONTENT_TYPE ──────


def test_content_type_header_routing():
    """In CGI/WSGI, Content-Type goes to META['CONTENT_TYPE'] without
    the HTTP_ prefix.  Previously ALL headers got HTTP_ prefix, so
    passing headers={'Content-Type': 'text/xml'} would create
    HTTP_CONTENT_TYPE instead of CONTENT_TYPE."""
    with patch.object(client, "_call") as mock_call:
        client.post("/echo-body", headers={"Content-Type": "text/xml"}, data=b"<x/>")
        request = mock_call.call_args[0][1]
        assert request.META.get("CONTENT_TYPE") == "text/xml"
        assert "HTTP_CONTENT_TYPE" not in request.META


def test_content_length_header_routing():
    """Same as Content-Type — Content-Length goes without HTTP_ prefix."""
    with patch.object(client, "_call") as mock_call:
        client.post("/echo-body", headers={"Content-Length": "42"}, data=b"x" * 42)
        request = mock_call.call_args[0][1]
        assert request.META.get("CONTENT_LENGTH") == "42"
        assert "HTTP_CONTENT_LENGTH" not in request.META


# ── 7. Body is always bytes ──────────────────────────────────────────────────


def test_body_is_always_bytes():
    """request.body must be bytes.  The Mock-based client sometimes
    produced str bodies when data= was a string."""
    r = client.post("/echo-body", data="raw string data")
    assert r.json()["is_bytes"] is True


def test_body_is_bytes_for_json():
    r = client.post("/echo-body", json={"key": "val"})
    assert r.json()["is_bytes"] is True
    assert json.loads(r.json()["body"]) == {"key": "val"}


# ── 8. Form data gets proper content type ────────────────────────────────────


def test_form_data_content_type():
    """Sending form data should set Content-Type to
    application/x-www-form-urlencoded, matching real Django."""
    r = client.post("/echo-form-content-type", data={"field": "value"})
    assert r.json()["content_type"] == "application/x-www-form-urlencoded"


# ── 9. File upload gets multipart content type ───────────────────────────────


def test_file_upload_content_type():
    """Uploading a file should set Content-Type to multipart/form-data."""
    f = SimpleUploadedFile("test.txt", b"data123")
    r = client.post("/echo-file-content-type", FILES={"file": f})
    assert r.status_code == 200
    assert "multipart/form-data" in r.json()["content_type"]


# ── 10. GET query string parsed correctly ────────────────────────────────────


def test_query_string_from_path():
    """Query string in the URL path should be parsed into request.GET,
    matching real Django behavior (via QUERY_STRING in WSGI environ)."""
    r = client.get("/qs-check?a=1&b=hello")
    assert r.json() == {"a": "1", "b": "hello"}


# ── 11. Async client also uses real WSGIRequest ──────────────────────────────


def test_async_client_uses_real_request():
    """TestAsyncClient should also produce real HttpRequest objects."""
    import asyncio

    api = NinjaAPI()

    @api.post("/async-check")
    async def async_check(request):
        return {
            "is_http_request": isinstance(request, HttpRequest),
            "content_type": request.content_type,
        }

    async_client = TestAsyncClient(api)
    r = asyncio.run(async_client.post("/async-check", json={"x": 1}))
    assert r.status_code == 200
    data = r.json()
    assert data["is_http_request"] is True
    assert data["content_type"] == "application/json"
