"""Header parameter naming must be consistent across the three views that a
developer interacts with: the OpenAPI document, the test client and the runtime
extraction from ``request.headers``.

The historical pitfall: an un-aliased ``user_agent`` header was advertised in
OpenAPI with an underscore, while an aliased one used the canonical hyphenated
name -- two different spellings for the same logical header.  These tests pin
the unified rule:

* no alias        -> underscores become hyphens (canonical HTTP header name)
* explicit alias  -> used verbatim (case and dashes preserved)
* convert_underscores=False -> underscores preserved (opt-out)
"""

import pytest

from ninja import Header, NinjaAPI
from ninja.testing import TestClient

api = NinjaAPI()


@api.get("/underscore")
def underscore(request, user_agent: str = Header(...)):
    return user_agent


@api.get("/alias-dash")
def alias_dash(request, ua: str = Header(..., alias="User-Agent")):
    return ua


@api.get("/alias-caps")
def alias_caps(request, key: str = Header(..., alias="X-API-Key")):
    return key


@api.get("/no-convert")
def no_convert(request, x_api_key: str = Header(..., convert_underscores=False)):
    return x_api_key


@api.get("/meta")
def meta(request):
    return {
        "http_x_custom": request.META.get("HTTP_X_CUSTOM"),
        "content_type": request.META.get("CONTENT_TYPE"),
        "content_type_is_unprefixed": "HTTP_CONTENT_TYPE" not in request.META,
    }


client = TestClient(api)


def _header_name(path):
    # OpenAPI keys are mounted under the api root ("/api"); the test client
    # resolves the bare router path.
    params = [
        p
        for p in api.get_openapi_schema()["paths"]["/api" + path]["get"]["parameters"]
        if p["in"] == "header"
    ]
    assert len(params) == 1, params
    return params[0]["name"]


@pytest.mark.parametrize(
    "path,expected_openapi_name",
    [
        ("/underscore", "user-agent"),  # underscores -> hyphens
        ("/alias-dash", "User-Agent"),  # explicit alias verbatim
        ("/alias-caps", "X-API-Key"),  # explicit alias verbatim (case kept)
        ("/no-convert", "x_api_key"),  # opt-out keeps underscores
    ],
)
def test_openapi_header_name(path, expected_openapi_name):
    assert _header_name(path) == expected_openapi_name


@pytest.mark.parametrize(
    "path",
    ["/underscore", "/alias-dash", "/alias-caps", "/no-convert"],
)
def test_advertised_name_roundtrips(path):
    # The exact name shown in the OpenAPI docs must be accepted at runtime.
    name = _header_name(path)
    response = client.get(path, headers={name: "VALUE"})
    assert response.status_code == 200, response.content
    assert response.json() == "VALUE"


@pytest.mark.parametrize(
    "path,sent_name",
    [
        # An un-aliased param accepts the canonical hyphenated header a real
        # client/proxy sends, in any case (HTTP headers are case-insensitive).
        ("/underscore", "User-Agent"),
        ("/underscore", "user-agent"),
        ("/underscore", "USER-AGENT"),
        ("/alias-dash", "user-agent"),
        ("/alias-caps", "x-api-key"),
        ("/no-convert", "x_api_key"),
    ],
)
def test_runtime_case_insensitive(path, sent_name):
    response = client.get(path, headers={sent_name: "V"})
    assert response.status_code == 200, response.content
    assert response.json() == "V"


def test_testclient_meta_matches_real_wsgi():
    # The test client must inject headers into request.META the way a real WSGI
    # server does: HTTP_-prefixed and uppercased, with Content-Type/Content-Length
    # left unprefixed.
    response = client.get(
        "/meta", headers={"X-Custom": "abc", "Content-Type": "text/plain"}
    )
    data = response.json()
    assert data["http_x_custom"] == "abc"
    assert data["content_type"] == "text/plain"
    assert data["content_type_is_unprefixed"] is True
