"""Verify that header parameter aliases are consistent across:
- OpenAPI schema generation
- Runtime request extraction
- TestClient header injection
- Validation error messages
"""

from typing_extensions import Annotated

from ninja import Header, NinjaAPI, Router
from ninja.testing import TestClient

router = Router()


@router.get("/auto-alias")
def auto_alias(request, user_agent: str = Header(...)):
    """Python name ``user_agent`` should become ``User-Agent`` on the wire."""
    return user_agent


@router.get("/auto-alias-multi")
def auto_alias_multi(request, x_request_id: str = Header(...)):
    """``x_request_id`` → ``X-Request-Id``."""
    return x_request_id


@router.get("/explicit-alias")
def explicit_alias(request, ua: str = Header(..., alias="X-Custom-Header")):
    """Explicit alias must be preserved verbatim."""
    return ua


@router.get("/explicit-alias-mixed-case")
def explicit_alias_mixed(request, cl: int = Header(..., alias="Content-length")):
    """Explicit mixed-case alias is kept as-is (not normalised)."""
    return cl


@router.get("/annotated")
def annotated_header(request, tok: Annotated[str, Header()] = "default"):
    """Annotated syntax without explicit alias."""
    return tok


@router.get("/single-word")
def single_word(request, authorization: str = Header(...)):
    return authorization


api = NinjaAPI()
api.add_router("", router)
client = TestClient(api)


# ── OpenAPI schema ──────────────────────────────────────────────


def test_openapi_auto_alias():
    schema = api.get_openapi_schema()["paths"]
    params = schema["/api/auto-alias"]["get"]["parameters"]
    assert len(params) == 1
    assert params[0]["name"] == "User-Agent"
    assert params[0]["in"] == "header"


def test_openapi_auto_alias_multi_word():
    schema = api.get_openapi_schema()["paths"]
    params = schema["/api/auto-alias-multi"]["get"]["parameters"]
    assert params[0]["name"] == "X-Request-Id"


def test_openapi_explicit_alias():
    schema = api.get_openapi_schema()["paths"]
    params = schema["/api/explicit-alias"]["get"]["parameters"]
    assert params[0]["name"] == "X-Custom-Header"


def test_openapi_explicit_alias_mixed_case_preserved():
    """User wrote ``Content-length`` – keep it, don't normalise."""
    schema = api.get_openapi_schema()["paths"]
    params = schema["/api/explicit-alias-mixed-case"]["get"]["parameters"]
    assert params[0]["name"] == "Content-length"


def test_openapi_annotated_auto_alias():
    schema = api.get_openapi_schema()["paths"]
    params = schema["/api/annotated"]["get"]["parameters"]
    assert params[0]["name"] == "Tok"


def test_openapi_single_word():
    schema = api.get_openapi_schema()["paths"]
    params = schema["/api/single-word"]["get"]["parameters"]
    assert params[0]["name"] == "Authorization"


# ── Runtime ─────────────────────────────────────────────────────


def test_runtime_auto_alias():
    """Send the HTTP-style header name; runtime should resolve it."""
    resp = client.get("/auto-alias", headers={"User-Agent": "TestBot"})
    assert resp.status_code == 200
    assert resp.json() == "TestBot"


def test_runtime_auto_alias_case_insensitive():
    """Django HttpHeaders is case-insensitive, so lowercase also works."""
    resp = client.get("/auto-alias", headers={"user-agent": "lower"})
    assert resp.status_code == 200
    assert resp.json() == "lower"


def test_runtime_auto_alias_underscore():
    """Underscores in place of hyphens also work (Django HttpHeaders)."""
    resp = client.get("/auto-alias", headers={"user_agent": "under"})
    assert resp.status_code == 200
    assert resp.json() == "under"


def test_runtime_explicit_alias():
    resp = client.get("/explicit-alias", headers={"X-Custom-Header": "val"})
    assert resp.status_code == 200
    assert resp.json() == "val"


def test_runtime_explicit_alias_mixed_case():
    resp = client.get("/explicit-alias-mixed-case", headers={"Content-Length": "42"})
    assert resp.status_code == 200
    assert resp.json() == 42


def test_runtime_annotated():
    resp = client.get("/annotated", headers={"Tok": "abc"})
    assert resp.status_code == 200
    assert resp.json() == "abc"


def test_runtime_single_word():
    resp = client.get("/single-word", headers={"Authorization": "Bearer xyz"})
    assert resp.status_code == 200
    assert resp.json() == "Bearer xyz"


# ── Validation errors ───────────────────────────────────────────


def test_validation_error_uses_http_name():
    """Missing header should report the HTTP-style name in loc."""
    resp = client.get("/auto-alias")
    assert resp.status_code == 422
    detail = resp.json()["detail"][0]
    assert detail["loc"] == ["header", "User-Agent"]
    assert detail["type"] == "missing"


def test_validation_error_explicit_alias():
    resp = client.get("/explicit-alias")
    assert resp.status_code == 422
    detail = resp.json()["detail"][0]
    assert detail["loc"] == ["header", "X-Custom-Header"]


def test_validation_error_single_word():
    resp = client.get("/single-word")
    assert resp.status_code == 422
    detail = resp.json()["detail"][0]
    assert detail["loc"] == ["header", "Authorization"]


# ── TestClient header injection ─────────────────────────────────


def test_client_header_normalisation():
    """TestClient should produce standard WSGI META keys regardless of
    how the caller formats the header name."""
    for header_name in ["User-Agent", "user-agent", "USER_AGENT", "user_agent"]:
        resp = client.get("/auto-alias", headers={header_name: "ok"})
        assert resp.status_code == 200, f"Failed for header_name={header_name}"
        assert resp.json() == "ok"
