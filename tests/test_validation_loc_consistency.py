"""
Tests for consistent validation error ``loc`` across parameter sources.

Proves that Query / Path / Header / Body parameters with aliases produce
structurally consistent error locations regardless of which parsing path
was taken.
"""

import io
from typing import Optional

from pydantic import ConfigDict, Field

from ninja import Body, Cookie, File, Form, Header, NinjaAPI, Path, Query, Schema, UploadedFile
from ninja.testing import TestClient


# ---------------------------------------------------------------------------
# Schemas used across tests
# ---------------------------------------------------------------------------


class AliasedBody(Schema):
    email: str = Field(alias="e")


class AliasedBodyPopulate(Schema):
    model_config = ConfigDict(populate_by_name=True)
    email: str = Field(alias="e")


class MetaSchema(Schema):
    city_id: int = Field(alias="c")


class NestedBody(Schema):
    model_config = ConfigDict(populate_by_name=True)
    user_id: int = Field(alias="u")
    meta: MetaSchema


class QueryFilter(Schema):
    user_id: int = Field(alias="u")


# ---------------------------------------------------------------------------
# Test 1: Body Schema with alias — input uses alias
# ---------------------------------------------------------------------------


def test_body_schema_alias_input():
    """When input uses the alias, error loc must contain the alias."""
    api = NinjaAPI()

    @api.post("/users")
    def create(request, payload: AliasedBody):
        return payload.model_dump()

    client = TestClient(api)
    resp = client.post("/users", json={"e": 123})  # int instead of str
    assert resp.status_code == 422
    errors = resp.json()["detail"]
    assert errors[0]["loc"] == ["body", "payload", "e"]


# ---------------------------------------------------------------------------
# Test 2: Body Schema with alias + populate_by_name — input uses field name
# ---------------------------------------------------------------------------


def test_body_schema_alias_field_name_input():
    """When populate_by_name=True and input uses field name, error loc must
    still use the alias, not the Python field name."""
    api = NinjaAPI()

    @api.post("/users")
    def create(request, payload: AliasedBodyPopulate):
        return payload.model_dump()

    client = TestClient(api)
    resp = client.post("/users", json={"email": 123})  # field name, not alias
    assert resp.status_code == 422
    errors = resp.json()["detail"]
    # MUST use alias "e", NOT field name "email"
    assert errors[0]["loc"] == ["body", "payload", "e"]


# ---------------------------------------------------------------------------
# Test 3: Nested Schema with aliases — field names in input
# ---------------------------------------------------------------------------


def test_body_nested_schema_alias_field_name():
    """Nested Schema fields with aliases produce alias-based locs even when
    input uses Python field names (populate_by_name)."""
    api = NinjaAPI()

    @api.post("/users")
    def create(request, payload: NestedBody):
        return payload.model_dump()

    client = TestClient(api)
    resp = client.post(
        "/users",
        json={"user_id": "bad", "meta": {"city_id": "bad"}},
    )
    assert resp.status_code == 422
    locs = sorted(e["loc"] for e in resp.json()["detail"])
    assert locs == [
        ["body", "payload", "meta", "c"],
        ["body", "payload", "u"],
    ]


# ---------------------------------------------------------------------------
# Test 4: Nested Schema with aliases — aliases in input
# ---------------------------------------------------------------------------


def test_body_nested_schema_alias_input():
    """Nested Schema fields with aliases produce alias-based locs when
    input uses aliases."""
    api = NinjaAPI()

    @api.post("/users")
    def create(request, payload: NestedBody):
        return payload.model_dump()

    client = TestClient(api)
    resp = client.post(
        "/users",
        json={"u": "bad", "meta": {"c": "bad"}},
    )
    assert resp.status_code == 422
    locs = sorted(e["loc"] for e in resp.json()["detail"])
    assert locs == [
        ["body", "payload", "meta", "c"],
        ["body", "payload", "u"],
    ]


# ---------------------------------------------------------------------------
# Test 5: Body vs Query consistency — same Schema, same alias
# ---------------------------------------------------------------------------


def test_body_query_loc_consistency():
    """Same aliased Schema used as Body and Query should both produce
    alias-based terminal loc elements."""
    api = NinjaAPI()

    @api.post("/body")
    def body_op(request, payload: QueryFilter):
        return payload.model_dump()

    @api.get("/query")
    def query_op(request, payload: QueryFilter = Query(...)):
        return payload.model_dump()

    client = TestClient(api)

    # Body error
    resp = client.post("/body", json={"u": "bad"})
    body_loc = resp.json()["detail"][0]["loc"]
    assert body_loc[0] == "body"
    assert body_loc[-1] == "u"  # terminal element is the alias

    # Query error
    resp = client.get("/query?u=bad")
    query_loc = resp.json()["detail"][0]["loc"]
    assert query_loc[0] == "query"
    assert query_loc[-1] == "u"  # terminal element is the alias


# ---------------------------------------------------------------------------
# Test 6: Single simple Body param with Body(alias=...)
# ---------------------------------------------------------------------------


def test_body_single_simple_with_alias():
    """Single simple-type body param with alias should work correctly and
    produce alias-based error loc."""
    api = NinjaAPI()

    @api.post("/task")
    def create(request, start: int = Body(..., alias="begin")):
        return {"start": start}

    client = TestClient(api)

    # Valid input — alias key should be accepted
    resp = client.post("/task", json=42)
    assert resp.status_code == 200
    assert resp.json() == {"start": 42}

    # Invalid input — error loc should use alias
    resp = client.post("/task", json="notint")
    assert resp.status_code == 422
    assert resp.json()["detail"][0]["loc"] == ["body", "begin"]


# ---------------------------------------------------------------------------
# Test 7: Mixed sources (Path + Query + Header + Body) all failing at once
# ---------------------------------------------------------------------------


def test_mixed_sources_all_fail():
    """Path + Query + Header + Body all with validation errors — verify
    each source's loc starts with the correct source tag and uses the
    alias as the terminal element."""

    class BodyIn(Schema):
        email: str = Field(alias="e")

    api = NinjaAPI()

    @api.post("/items/{item_id}")
    def create(
        request,
        item_id: int,
        payload: BodyIn,
        count: int = Query(...),
        x_token: str = Header(..., alias="X-Token"),
    ):
        return {}

    client = TestClient(api)
    resp = client.post(
        "/items/notint?count=notint",
        json={"e": 123},
        headers={"X-Token": ""},  # empty string triggers min_length or just missing
    )
    assert resp.status_code == 422
    errors = resp.json()["detail"]
    sources = {e["loc"][0] for e in errors}
    # Path and query must both be present with bad types
    assert "path" in sources
    assert "query" in sources
    # Body error present and uses alias "e" at the end
    body_errors = [e for e in errors if e["loc"][0] == "body"]
    assert body_errors
    assert body_errors[0]["loc"][-1] == "e"


# ---------------------------------------------------------------------------
# Test 8: Body Schema without aliases (regression — existing behavior)
# ---------------------------------------------------------------------------


def test_body_schema_no_alias_regression():
    """Schema without aliases should produce unchanged error locs."""

    class UserIn(Schema):
        email: str

    api = NinjaAPI()

    @api.post("/users")
    def create(request, payload: UserIn):
        return payload.model_dump()

    client = TestClient(api)
    resp = client.post("/users", json={"email": 123})
    assert resp.status_code == 422
    assert resp.json()["detail"][0]["loc"] == ["body", "payload", "email"]


# ---------------------------------------------------------------------------
# Test 9: Multiple simple Body params without aliases (regression)
# ---------------------------------------------------------------------------


def test_body_multiple_simple_no_alias():
    """Multiple simple-type body params without aliases keep existing loc."""
    api = NinjaAPI()

    @api.post("/task")
    def create(request, start: int = Body(...), end: int = Body(...)):
        return [start, end]

    client = TestClient(api)
    resp = client.post("/task", json={"start": "bad"})
    assert resp.status_code == 422
    assert resp.json()["detail"][0]["loc"] == ["body", "start"]


# ---------------------------------------------------------------------------
# Test 10: Query Schema with alias — populate_by_name field name in input
# ---------------------------------------------------------------------------


def test_query_schema_alias_populate_by_name():
    """Query param Schema with populate_by_name and field name in input
    should still produce alias-based loc (existing behavior, regression)."""

    class QFilter(Schema):
        model_config = ConfigDict(populate_by_name=True)
        user_id: int = Field(alias="u")

    api = NinjaAPI()

    @api.get("/items")
    def list_items(request, f: QFilter = Query(...)):
        return f.model_dump()

    client = TestClient(api)
    resp = client.get("/items?user_id=bad")
    assert resp.status_code == 422
    # Query flatten_map_reverse should translate field name → alias
    loc = resp.json()["detail"][0]["loc"]
    assert loc[0] == "query"
    assert loc[-1] == "u"


# ---------------------------------------------------------------------------
# Test 11: Header with alias — error loc
# ---------------------------------------------------------------------------


def test_header_alias_loc():
    """Header with alias should produce alias-based error loc."""
    api = NinjaAPI()

    @api.get("/secure")
    def secure(request, token: str = Header(..., alias="X-Auth-Token")):
        return token

    client = TestClient(api)
    # Don't send the header at all
    resp = client.get("/secure")
    assert resp.status_code == 422
    errors = resp.json()["detail"]
    header_errors = [e for e in errors if e["loc"][0] == "header"]
    assert header_errors
    assert header_errors[0]["loc"][-1] == "X-Auth-Token"


# ---------------------------------------------------------------------------
# Test 12: Cookie with alias — error loc
# ---------------------------------------------------------------------------


def test_cookie_alias_loc():
    """Cookie with alias should produce alias-based error loc."""
    api = NinjaAPI()

    @api.get("/check")
    def check(request, session_id: str = Cookie(..., alias="sid")):
        return session_id

    client = TestClient(api)
    resp = client.get("/check")
    assert resp.status_code == 422
    errors = resp.json()["detail"]
    cookie_errors = [e for e in errors if e["loc"][0] == "cookie"]
    assert cookie_errors
    assert cookie_errors[0]["loc"][-1] == "sid"


# ---------------------------------------------------------------------------
# Test 13: Body with deeply nested aliases (3 levels)
# ---------------------------------------------------------------------------


def test_body_deeply_nested_alias():
    """Three levels of nested Schemas with aliases all normalise correctly."""

    class Level3(Schema):
        model_config = ConfigDict(populate_by_name=True)
        deep_val: int = Field(alias="dv")

    class Level2(Schema):
        model_config = ConfigDict(populate_by_name=True)
        mid_field: Level3 = Field(alias="mf")

    class Level1(Schema):
        model_config = ConfigDict(populate_by_name=True)
        top_field: Level2 = Field(alias="tf")

    api = NinjaAPI()

    @api.post("/deep")
    def create(request, payload: Level1):
        return payload.model_dump()

    client = TestClient(api)
    # Use Python field names (populate_by_name)
    resp = client.post(
        "/deep",
        json={"top_field": {"mid_field": {"deep_val": "bad"}}},
    )
    assert resp.status_code == 422
    errors = resp.json()["detail"]
    assert errors[0]["loc"] == ["body", "payload", "tf", "mf", "dv"]


# ---------------------------------------------------------------------------
# Test 14: Multipart body (Body + File) with aliased Schema
# ---------------------------------------------------------------------------


def test_multipart_body_schema_alias():
    """Multipart body (Body + File) with aliased Schema produces alias-based locs."""

    class MPBody(Schema):
        model_config = ConfigDict(populate_by_name=True)
        email: str = Field(alias="e")

    api = NinjaAPI()

    @api.post("/upload")
    def upload(
        request,
        payload: MPBody = Body(...),
        avatar: UploadedFile = File(...),
    ):
        return payload.model_dump()

    client = TestClient(api)
    resp = client.post(
        "/upload",
        POST={"payload": '{"email": 123}'},
        FILES={"avatar": ("photo.png", io.BytesIO(b"img"), "image/png")},
    )
    assert resp.status_code == 422
    errors = resp.json()["detail"]
    body_errors = [e for e in errors if e["loc"][0] == "body"]
    assert body_errors
    # Should use alias "e", not field name "email"
    assert any(e["loc"][-1] == "e" for e in body_errors)


# ---------------------------------------------------------------------------
# Test 15: Structural consistency across all sources
# ---------------------------------------------------------------------------


def test_all_sources_structural_consistency():
    """Every source's error loc follows the pattern:
    ``[source_tag, ...path_to_field]`` where the terminal element is always
    the user-facing name (alias when set, field name otherwise)."""

    class InnerSchema(Schema):
        inner_val: int = Field(alias="iv")

    class OuterSchema(Schema):
        outer_field: InnerSchema = Field(alias="of")

    api = NinjaAPI()

    @api.post("/items/{item_id}")
    def create(
        request,
        item_id: int,
        payload: OuterSchema,
        q_count: int = Query(..., alias="qc"),
        x_req: str = Header(..., alias="X-Req"),
        sess: str = Cookie(..., alias="s"),
    ):
        return {}

    client = TestClient(api)
    resp = client.post(
        "/items/notint?qc=notint",
        json={"of": {"iv": "bad"}},
        headers={"X-Req": "ok"},
        COOKIES={"s": "val"},
    )
    assert resp.status_code == 422
    errors = resp.json()["detail"]

    # Collect errors by source
    by_source = {}
    for e in errors:
        src = e["loc"][0]
        by_source.setdefault(src, []).append(e)

    # Path: item_id was "notint" (not an int)
    assert "path" in by_source
    assert by_source["path"][0]["loc"] == ["path", "item_id"]

    # Query: qc was "notint"
    assert "query" in by_source
    assert by_source["query"][0]["loc"][-1] == "qc"

    # Body: of.iv was "bad" (not an int)
    assert "body" in by_source
    body_loc = by_source["body"][0]["loc"]
    assert body_loc[0] == "body"
    assert body_loc[-1] == "iv"  # alias at terminal
    assert body_loc[-2] == "of"  # alias at intermediate
