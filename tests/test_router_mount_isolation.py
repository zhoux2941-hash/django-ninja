"""
Regression tests for Router template isolation when mounted multiple times.

These tests verify the fix for the bug where mounting the same Router at
multiple places (via Router.add_router or NinjaAPI.add_router) caused the
second mount's auth/tags/throttle to contaminate the first mount, because
add_router() was mutating the child router template directly.

Key scenarios covered:
1. Same child router nested in different parents with different auth
2. Same child router nested in different parents with different tags
3. Same router double-mounted at API level with different auth/tags
4. url_name_prefix combined with nested routers and auth isolation
5. Deep nesting with shared leaf router
6. Template immutability after add_router()
7. OpenAPI schema stability across mounts
"""

import pytest

from ninja import NinjaAPI, Router
from ninja.constants import NOT_SET
from ninja.security import APIKeyQuery
from ninja.testing import TestClient


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

class Auth(APIKeyQuery):
    """Simple key-based auth for testing."""

    def __init__(self, secret: str):
        self.secret = secret
        super().__init__()

    def authenticate(self, request, key):
        if key == self.secret:
            return key


def _make_endpoint(name: str):
    """Create a named endpoint function (avoids shared references)."""

    def endpoint(request):
        return {"handler": name, "auth": getattr(request, "auth", None)}

    endpoint.__name__ = name
    endpoint.__qualname__ = name
    return endpoint


# ===================================================================
# 1. Nested router reuse with different auth  (THE core bug)
# ===================================================================

class TestNestedRouterAuthIsolation:
    """
    Bug scenario: same child router added to two different parent routers,
    each with a different auth override via parent.add_router(..., auth=...).
    Before the fix, the second add_router() mutated child.auth, so both
    parents ended up using the second auth.
    """

    def test_same_child_different_parents_different_auth(self):
        shared = Router()

        @shared.get("/resource")
        def get_resource(request):
            return {"auth": request.auth}

        parent_a = Router()
        parent_b = Router()

        # Add the SAME child to two parents with DIFFERENT auth
        parent_a.add_router("/items", shared, auth=Auth("alpha-key"))
        parent_b.add_router("/items", shared, auth=Auth("beta-key"))

        api = NinjaAPI(urls_namespace="nested-auth-iso")
        api.add_router("/a", parent_a)
        api.add_router("/b", parent_b)

        client = TestClient(api)

        # /a/items/resource should require "alpha-key"
        assert client.get("/a/items/resource").status_code == 401
        assert client.get("/a/items/resource?key=alpha-key").status_code == 200
        assert client.get("/a/items/resource?key=beta-key").status_code == 401

        # /b/items/resource should require "beta-key"
        assert client.get("/b/items/resource").status_code == 401
        assert client.get("/b/items/resource?key=beta-key").status_code == 200
        assert client.get("/b/items/resource?key=alpha-key").status_code == 401

    def test_same_child_different_parents_one_no_auth(self):
        """One parent provides auth, the other doesn't."""
        shared = Router()

        @shared.get("/info")
        def info(request):
            return {"auth": request.auth}

        parent_open = Router()
        parent_secure = Router()

        parent_open.add_router("/data", shared)  # no auth
        parent_secure.add_router("/data", shared, auth=Auth("secret"))

        api = NinjaAPI(urls_namespace="nested-auth-mixed")
        api.add_router("/open", parent_open)
        api.add_router("/secure", parent_secure)

        client = TestClient(api)

        # Open path: no auth required
        assert client.get("/open/data/info").status_code == 200

        # Secure path: auth required
        assert client.get("/secure/data/info").status_code == 401
        assert client.get("/secure/data/info?key=secret").status_code == 200


# ===================================================================
# 2. Nested router reuse with different tags
# ===================================================================

class TestNestedRouterTagsIsolation:
    """
    Same child router added to two parents with different mount-level tags.
    Each parent's mount should produce the correct tags in OpenAPI.
    """

    def test_same_child_different_parents_different_tags(self):
        shared = Router()

        @shared.get("/list")
        def list_items(request):
            return []

        parent_admin = Router()
        parent_public = Router()

        parent_admin.add_router("/items", shared, tags=["admin"])
        parent_public.add_router("/items", shared, tags=["public"])

        api = NinjaAPI(urls_namespace="nested-tags-iso")
        api.add_router("/admin", parent_admin)
        api.add_router("/public", parent_public)

        schema = api.get_openapi_schema(path_prefix="")

        admin_tags = schema["paths"]["/admin/items/list"]["get"].get("tags", [])
        public_tags = schema["paths"]["/public/items/list"]["get"].get("tags", [])

        assert admin_tags == ["admin"], f"Expected ['admin'], got {admin_tags}"
        assert public_tags == ["public"], f"Expected ['public'], got {public_tags}"

    def test_tags_accumulation_with_shared_child(self):
        """
        Parent has own Router(tags=...), shared child has own Router(tags=...).
        Tags should accumulate (parent + child) for each mount independently.
        """
        shared = Router(tags=["shared-tag"])

        @shared.get("/op")
        def op(request):
            return {}

        parent_x = Router(tags=["x-tag"])
        parent_y = Router(tags=["y-tag"])

        parent_x.add_router("/sub", shared)
        parent_y.add_router("/sub", shared)

        api = NinjaAPI(urls_namespace="tags-accum")
        api.add_router("/x", parent_x)
        api.add_router("/y", parent_y)

        schema = api.get_openapi_schema(path_prefix="")

        x_tags = schema["paths"]["/x/sub/op"]["get"].get("tags", [])
        y_tags = schema["paths"]["/y/sub/op"]["get"].get("tags", [])

        # Both should have their parent's tag + the shared child's tag
        assert "x-tag" in x_tags and "shared-tag" in x_tags
        assert "y-tag" in y_tags and "shared-tag" in y_tags
        # Cross-contamination check
        assert "y-tag" not in x_tags
        assert "x-tag" not in y_tags


# ===================================================================
# 3. API-level double mount with different auth/tags
# ===================================================================

class TestAPILevelDoubleMount:
    """
    Same router mounted twice via NinjaAPI.add_router() with different
    auth and tags, using url_name_prefix to disambiguate.
    """

    def test_double_mount_auth_isolation(self):
        shared = Router()

        @shared.get("/data")
        def get_data(request):
            return {"data": True}

        api = NinjaAPI(urls_namespace="double-mount-auth")
        api.add_router("/internal", shared, auth=Auth("internal-key"), url_name_prefix="internal")
        api.add_router("/external", shared, auth=Auth("external-key"), url_name_prefix="external")

        client = TestClient(api)

        # Internal requires internal-key
        assert client.get("/internal/data").status_code == 401
        assert client.get("/internal/data?key=internal-key").status_code == 200
        assert client.get("/internal/data?key=external-key").status_code == 401

        # External requires external-key
        assert client.get("/external/data").status_code == 401
        assert client.get("/external/data?key=external-key").status_code == 200
        assert client.get("/external/data?key=internal-key").status_code == 401

    def test_double_mount_tags_isolation(self):
        shared = Router()

        @shared.get("/items")
        def items(request):
            return []

        api = NinjaAPI(urls_namespace="double-mount-tags")
        api.add_router("/v1", shared, tags=["v1"], url_name_prefix="v1")
        api.add_router("/v2", shared, tags=["v2"], url_name_prefix="v2")

        schema = api.get_openapi_schema(path_prefix="")

        v1_tags = schema["paths"]["/v1/items"]["get"].get("tags", [])
        v2_tags = schema["paths"]["/v2/items"]["get"].get("tags", [])

        assert v1_tags == ["v1"]
        assert v2_tags == ["v2"]

    def test_double_mount_combined_auth_and_tags(self):
        shared = Router()

        @shared.get("/resource")
        def resource(request):
            return {"ok": True}

        api = NinjaAPI(urls_namespace="double-combined")
        api.add_router(
            "/admin",
            shared,
            auth=Auth("admin-secret"),
            tags=["admin"],
            url_name_prefix="admin",
        )
        api.add_router(
            "/public",
            shared,
            tags=["public"],
            url_name_prefix="public",
        )

        client = TestClient(api)
        schema = api.get_openapi_schema(path_prefix="")

        # Admin: auth + tags
        assert client.get("/admin/resource").status_code == 401
        assert client.get("/admin/resource?key=admin-secret").status_code == 200
        assert schema["paths"]["/admin/resource"]["get"].get("tags") == ["admin"]

        # Public: no auth + different tags
        assert client.get("/public/resource").status_code == 200
        assert schema["paths"]["/public/resource"]["get"].get("tags") == ["public"]


# ===================================================================
# 4. url_name_prefix with nested routers
# ===================================================================

class TestUrlNamePrefixWithNestedRouters:
    """
    When the same router (with child routers) is mounted twice via
    url_name_prefix, both the parent and all nested routes should
    get correct URL names and auth/tags.
    """

    def test_url_name_prefix_nested(self):
        child = Router()

        @child.get("/list")
        def list_items(request):
            return []

        parent = Router()
        parent.add_router("/items", child)

        api = NinjaAPI(urls_namespace="url-prefix-nested")
        api.add_router("/alpha", parent, url_name_prefix="alpha")
        api.add_router("/beta", parent, url_name_prefix="beta")

        # Collect URL names
        url_patterns = api.urls[0]
        url_names = {p.name for p in url_patterns if hasattr(p, "name") and p.name}

        assert "alpha_list_items" in url_names or "alpha_list" in url_names
        assert "beta_list_items" in url_names or "beta_list" in url_names

        client = TestClient(api)
        assert client.get("/alpha/items/list").status_code == 200
        assert client.get("/beta/items/list").status_code == 200

    def test_url_name_prefix_nested_with_auth(self):
        child = Router()

        @child.get("/data")
        def get_data(request):
            return {"data": True}

        parent = Router()
        parent.add_router("/sub", child)

        api = NinjaAPI(urls_namespace="url-prefix-nested-auth")
        api.add_router(
            "/secure",
            parent,
            auth=Auth("secure-key"),
            url_name_prefix="secure",
        )
        api.add_router(
            "/open",
            parent,
            url_name_prefix="open",
        )

        client = TestClient(api)

        # Secure path requires auth
        assert client.get("/secure/sub/data").status_code == 401
        assert client.get("/secure/sub/data?key=secure-key").status_code == 200

        # Open path does not require auth
        assert client.get("/open/sub/data").status_code == 200


# ===================================================================
# 5. Deep nesting with shared leaf router
# ===================================================================

class TestDeepNestingSharedLeaf:
    """
    api → r1 → r2 → shared (auth=A)
    api → r3 → r4 → shared (auth=B)
    The shared leaf should maintain separate auth at each mount.
    """

    def test_deep_nesting_shared_leaf(self):
        shared = Router()

        @shared.get("/endpoint")
        def endpoint(request):
            return {"ok": True}

        # First chain: r1 → r2 → shared
        r2 = Router()
        r2.add_router("/leaf", shared, auth=Auth("chain-1"))

        r1 = Router()
        r1.add_router("/mid", r2)

        # Second chain: r3 → r4 → shared
        r4 = Router()
        r4.add_router("/leaf", shared, auth=Auth("chain-2"))

        r3 = Router()
        r3.add_router("/mid", r4)

        api = NinjaAPI(urls_namespace="deep-nesting")
        api.add_router("/first", r1)
        api.add_router("/second", r3)

        client = TestClient(api)

        # First chain requires chain-1
        assert client.get("/first/mid/leaf/endpoint").status_code == 401
        assert client.get("/first/mid/leaf/endpoint?key=chain-1").status_code == 200
        assert client.get("/first/mid/leaf/endpoint?key=chain-2").status_code == 401

        # Second chain requires chain-2
        assert client.get("/second/mid/leaf/endpoint").status_code == 401
        assert client.get("/second/mid/leaf/endpoint?key=chain-2").status_code == 200
        assert client.get("/second/mid/leaf/endpoint?key=chain-1").status_code == 401


# ===================================================================
# 6. Template immutability
# ===================================================================

class TestTemplateImmutability:
    """
    Router.add_router() must NOT mutate the child router template.
    """

    def test_add_router_does_not_mutate_child_auth(self):
        child = Router()
        original_auth = child.auth  # Should be NOT_SET

        parent = Router()
        parent.add_router("/child", child, auth=Auth("some-key"))

        # child.auth must NOT have been changed
        assert child.auth is original_auth
        assert child.auth is NOT_SET

    def test_add_router_does_not_mutate_child_throttle(self):
        from ninja.throttling import BaseThrottle

        class TestThrottle(BaseThrottle):
            def allow_request(self, request):
                return True

            def wait(self):
                return None

        child = Router()
        original_throttle = child.throttle  # Should be NOT_SET

        parent = Router()
        parent.add_router("/child", child, throttle=TestThrottle())

        # child.throttle must NOT have been changed
        assert child.throttle is original_throttle
        assert child.throttle is NOT_SET

    def test_add_router_does_not_mutate_child_tags(self):
        child = Router(tags=["original"])

        parent = Router()
        parent.add_router("/child", child, tags=["override"])

        # child.tags must NOT have been changed
        assert child.tags == ["original"]

    def test_multiple_add_router_calls_independent(self):
        """Each add_router() call stores its own overrides."""
        child = Router()

        parent = Router()
        parent.add_router("/a", child, auth=Auth("key-a"), tags=["a"])
        parent.add_router("/b", child, auth=Auth("key-b"), tags=["b"])

        # Verify both entries are stored independently
        assert len(parent._routers) == 2

        _, _, auth_a, _, tags_a = parent._routers[0]
        _, _, auth_b, _, tags_b = parent._routers[1]

        assert auth_a.secret == "key-a"
        assert tags_a == ["a"]
        assert auth_b.secret == "key-b"
        assert tags_b == ["b"]

        # And child template is untouched
        assert child.auth is NOT_SET
        assert child.tags is None


# ===================================================================
# 7. OpenAPI schema stability
# ===================================================================

class TestOpenAPISchemaStability:
    """
    Verify that the OpenAPI schema is correct and stable when the same
    router is mounted multiple times with different configurations.
    """

    def test_schema_double_mount_different_tags(self):
        shared = Router()

        @shared.get("/items")
        def items(request):
            return []

        @shared.post("/items")
        def create_item(request, data: dict):
            return data

        api = NinjaAPI(urls_namespace="schema-double")
        api.add_router("/v1", shared, tags=["version-1"], url_name_prefix="v1")
        api.add_router("/v2", shared, tags=["version-2"], url_name_prefix="v2")

        schema = api.get_openapi_schema(path_prefix="")

        # Both mounts should appear in the schema
        assert "/v1/items" in schema["paths"]
        assert "/v2/items" in schema["paths"]

        # GET tags
        assert schema["paths"]["/v1/items"]["get"]["tags"] == ["version-1"]
        assert schema["paths"]["/v2/items"]["get"]["tags"] == ["version-2"]

        # POST tags
        assert schema["paths"]["/v1/items"]["post"]["tags"] == ["version-1"]
        assert schema["paths"]["/v2/items"]["post"]["tags"] == ["version-2"]

    def test_schema_nested_double_mount(self):
        child = Router()

        @child.get("/detail")
        def detail(request):
            return {}

        parent_a = Router()
        parent_b = Router()
        parent_a.add_router("/sub", child, tags=["group-a"])
        parent_b.add_router("/sub", child, tags=["group-b"])

        api = NinjaAPI(urls_namespace="schema-nested-double")
        api.add_router("/a", parent_a)
        api.add_router("/b", parent_b)

        schema = api.get_openapi_schema(path_prefix="")

        assert schema["paths"]["/a/sub/detail"]["get"]["tags"] == ["group-a"]
        assert schema["paths"]["/b/sub/detail"]["get"]["tags"] == ["group-b"]

    def test_schema_is_stable_across_multiple_accesses(self):
        """Schema should produce identical results on repeated access."""
        shared = Router()

        @shared.get("/ping")
        def ping(request):
            return {"pong": True}

        api = NinjaAPI(urls_namespace="schema-stable")
        api.add_router("/x", shared, tags=["x-tag"], url_name_prefix="x")
        api.add_router("/y", shared, tags=["y-tag"], url_name_prefix="y")

        schema1 = api.get_openapi_schema(path_prefix="")
        schema2 = api.get_openapi_schema(path_prefix="")

        assert (
            schema1["paths"]["/x/ping"]["get"]["tags"]
            == schema2["paths"]["/x/ping"]["get"]["tags"]
            == ["x-tag"]
        )
        assert (
            schema1["paths"]["/y/ping"]["get"]["tags"]
            == schema2["paths"]["/y/ping"]["get"]["tags"]
            == ["y-tag"]
        )


# ===================================================================
# 8. Combined: url_name_prefix + multiple add_router + nested
# ===================================================================

class TestCombinedScenarios:
    """
    Complex integration scenarios combining url_name_prefix, multiple
    add_router calls, and nested routers.
    """

    def test_full_combo(self):
        """
        shared_router has its own child.
        Mount shared_router twice at API level with different:
          - url_name_prefix
          - auth
          - tags
        Verify everything is isolated.
        """
        grandchild = Router()

        @grandchild.get("/deep")
        def deep_endpoint(request):
            return {"deep": True}

        shared_router = Router(tags=["shared"])
        shared_router.add_router("/nested", grandchild)

        @shared_router.get("/top")
        def top_endpoint(request):
            return {"top": True}

        api = NinjaAPI(urls_namespace="full-combo")

        api.add_router(
            "/alpha",
            shared_router,
            auth=Auth("alpha-key"),
            tags=["alpha"],
            url_name_prefix="alpha",
        )
        api.add_router(
            "/beta",
            shared_router,
            auth=Auth("beta-key"),
            tags=["beta"],
            url_name_prefix="beta",
        )

        client = TestClient(api)

        # --- Auth isolation ---
        # Alpha paths need alpha-key
        assert client.get("/alpha/top").status_code == 401
        assert client.get("/alpha/top?key=alpha-key").status_code == 200
        assert client.get("/alpha/top?key=beta-key").status_code == 401

        assert client.get("/alpha/nested/deep").status_code == 401
        assert client.get("/alpha/nested/deep?key=alpha-key").status_code == 200

        # Beta paths need beta-key
        assert client.get("/beta/top").status_code == 401
        assert client.get("/beta/top?key=beta-key").status_code == 200
        assert client.get("/beta/top?key=alpha-key").status_code == 401

        assert client.get("/beta/nested/deep").status_code == 401
        assert client.get("/beta/nested/deep?key=beta-key").status_code == 200

        # --- Tags isolation in OpenAPI ---
        schema = api.get_openapi_schema(path_prefix="")

        # Alpha mount: tags should be ["alpha"] (mount override for this specific mount)
        assert schema["paths"]["/alpha/top"]["get"]["tags"] == ["alpha"]
        # Nested under alpha: the grandchild inherits from shared_router's
        # template tags (["shared"]), since mount-level tag overrides from
        # api.add_router() apply only to the direct mount, not descendants.
        alpha_nested_tags = schema["paths"]["/alpha/nested/deep"]["get"]["tags"]
        assert alpha_nested_tags == ["shared"]

        # Beta mount: tags should be ["beta"]
        assert schema["paths"]["/beta/top"]["get"]["tags"] == ["beta"]
        beta_nested_tags = schema["paths"]["/beta/nested/deep"]["get"]["tags"]
        assert beta_nested_tags == ["shared"]

    def test_same_router_in_three_places(self):
        """Same router mounted 3 times with 3 different auth configs."""
        shared = Router()

        @shared.get("/check")
        def check(request):
            return {"ok": True}

        api = NinjaAPI(urls_namespace="triple-mount")
        api.add_router("/one", shared, auth=Auth("k1"), url_name_prefix="one")
        api.add_router("/two", shared, auth=Auth("k2"), url_name_prefix="two")
        api.add_router("/three", shared, auth=Auth("k3"), url_name_prefix="three")

        client = TestClient(api)

        for prefix, key in [("/one", "k1"), ("/two", "k2"), ("/three", "k3")]:
            assert client.get(f"{prefix}/check").status_code == 401
            assert client.get(f"{prefix}/check?key={key}").status_code == 200
            # Other keys should fail
            for other_key in ["k1", "k2", "k3"]:
                if other_key != key:
                    assert (
                        client.get(f"{prefix}/check?key={other_key}").status_code == 401
                    )
