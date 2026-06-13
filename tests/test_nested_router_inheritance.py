"""
Tests for nested router inheritance (multi-level).

Validates the stable inheritance rule:
    Operation > Mount-level override (add_router param)
    > Router template (Router(auth=...)) > Inherited from parent
    > API-level default > NOT_SET

Covers:
- Deep (3-4 level) nesting for auth, throttle, tags, decorators
- Template reuse across different parents with different overrides
- Mount-level overrides propagating to grandchildren
- Schema vs runtime consistency
- Explicit auth=None disabling auth for a subtree
- Tags accumulation across multiple levels
"""

from functools import wraps

import pytest

from ninja import NinjaAPI, Router
from ninja.constants import NOT_SET
from ninja.security import APIKeyQuery
from ninja.testing import TestClient
from ninja.throttling import BaseThrottle


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


class Auth(APIKeyQuery):
    def __init__(self, secret):
        self.secret = secret
        super().__init__()

    def authenticate(self, request, key):
        if key == self.secret:
            return key


class AlwaysAllowThrottle(BaseThrottle):
    def allow_request(self, request):
        return True

    def wait(self):
        return None


class AlwaysDenyThrottle(BaseThrottle):
    def allow_request(self, request):
        return False

    def wait(self):
        return None


def make_tag_decorator(tag_name):
    """Create a decorator that stamps a tag into the response dict."""

    def decorator(func):
        @wraps(func)
        def wrapper(request, *args, **kwargs):
            result = func(request, *args, **kwargs)
            if isinstance(result, dict):
                result.setdefault("_decorators", []).append(tag_name)
            return result

        return wrapper

    return decorator


# ===================================================================
# 1. Template reuse — same child, different parents, different auth
# ===================================================================


class TestTemplateReuseWithAuth:
    """The same router template mounted under two parents with different auth."""

    def test_same_child_different_parent_auth(self):
        child = Router()

        @child.get("/ping")
        def ping(request):
            return request.auth  # returns the authenticated key or None

        parent_a = Router()
        parent_a.add_router("/child", child)

        parent_b = Router()
        parent_b.add_router("/child", child)

        api = NinjaAPI(auth=Auth("api_auth"), urls_namespace="reuse-auth")
        api.add_router("/a", parent_a, auth=Auth("a_auth"))
        api.add_router("/b", parent_b, auth=Auth("b_auth"))

        client = TestClient(api)

        # /a/child should accept a_auth
        assert client.get("/a/child/ping?key=a_auth").status_code == 200
        assert client.get("/a/child/ping?key=b_auth").status_code == 401

        # /b/child should accept b_auth
        assert client.get("/b/child/ping?key=b_auth").status_code == 200
        assert client.get("/b/child/ping?key=a_auth").status_code == 401

    def test_template_not_mutated_by_add_router(self):
        """Router.add_router() must NOT mutate the child template."""
        child = Router()
        assert child.auth is NOT_SET

        parent = Router()
        parent.add_router("/child", child, auth=Auth("mount_auth"))

        # Template must remain untouched
        assert child.auth is NOT_SET


# ===================================================================
# 2. Deep nesting auth inheritance (4 levels)
# ===================================================================


class TestDeepAuthInheritance:
    """
    api (auth=api_auth)
    └── r1 (auth=r1_auth via api.add_router)
        └── r2 (no auth)  → inherits r1_auth
            └── r3 (no auth)  → inherits r1_auth
                └── r4 (auth=r4_auth via Router)  → uses r4_auth
    """

    def test_four_level_auth_chain(self):
        api = NinjaAPI(auth=Auth("api_auth"), urls_namespace="deep-auth")

        r1 = Router()
        r2 = Router()
        r3 = Router()
        r4 = Router(auth=Auth("r4_auth"))

        @r1.get("/")
        def op1(request):
            return request.auth

        @r2.get("/")
        def op2(request):
            return request.auth

        @r3.get("/")
        def op3(request):
            return request.auth

        @r4.get("/")
        def op4(request):
            return request.auth

        r3.add_router("/r4", r4)
        r2.add_router("/r3", r3)
        r1.add_router("/r2", r2)
        api.add_router("/r1", r1, auth=Auth("r1_auth"))

        client = TestClient(api)

        # r1 uses r1_auth (mount override)
        assert client.get("/r1/?key=r1_auth").status_code == 200
        assert client.get("/r1/?key=api_auth").status_code == 401

        # r2 inherits r1_auth
        assert client.get("/r1/r2/?key=r1_auth").status_code == 200
        assert client.get("/r1/r2/?key=api_auth").status_code == 401

        # r3 inherits r1_auth (through r2)
        assert client.get("/r1/r2/r3/?key=r1_auth").status_code == 200
        assert client.get("/r1/r2/r3/?key=api_auth").status_code == 401

        # r4 uses r4_auth (template override)
        assert client.get("/r1/r2/r3/r4/?key=r4_auth").status_code == 200
        assert client.get("/r1/r2/r3/r4/?key=r1_auth").status_code == 401

    def test_mount_auth_overrides_template_in_deep_chain(self):
        """add_router(auth=X) should override even when child template has auth."""
        api = NinjaAPI(urls_namespace="deep-mount-override")

        r1 = Router()
        r2 = Router(auth=Auth("r2_template_auth"))
        r3 = Router()

        @r1.get("/")
        def op1(request):
            return request.auth

        @r2.get("/")
        def op2(request):
            return request.auth

        @r3.get("/")
        def op3(request):
            return request.auth

        r2.add_router("/r3", r3)
        r1.add_router("/r2", r2, auth=Auth("r2_mount_auth"))
        api.add_router("/r1", r1, auth=Auth("r1_auth"))

        client = TestClient(api)

        # r2 should use mount_auth, not template_auth
        assert client.get("/r1/r2/?key=r2_mount_auth").status_code == 200
        assert client.get("/r1/r2/?key=r2_template_auth").status_code == 401

        # r3 should inherit from r2's effective auth (mount override wins)
        assert client.get("/r1/r2/r3/?key=r2_mount_auth").status_code == 200
        assert client.get("/r1/r2/r3/?key=r2_template_auth").status_code == 401


# ===================================================================
# 3. Mount-level tags propagating to grandchildren
# ===================================================================


class TestMountTagsPropagation:
    """Mount-level tags from add_router(tags=...) must propagate to descendants."""

    def test_mount_tags_flow_to_grandchildren(self):
        r1 = Router()
        r2 = Router()  # no own tags
        r3 = Router()  # no own tags

        @r3.get("/test")
        def op(request):
            return {"ok": True}

        r2.add_router("/r3", r3)
        r1.add_router("/r2", r2, tags=["MountTag"])

        api = NinjaAPI(urls_namespace="mount-tags-gc")
        api.add_router("/r1", r1)

        schema = api.get_openapi_schema(path_prefix="")
        tags = schema["paths"]["/r1/r2/r3/test"]["get"].get("tags", [])
        assert "MountTag" in tags, f"Mount tag missing in: {tags}"

    def test_mount_tags_accumulate_with_child_template_tags(self):
        """Mount tags + child template tags should accumulate."""
        r1 = Router()
        r2 = Router(tags=["ChildTag"])
        r3 = Router(tags=["GrandchildTag"])

        @r3.get("/test")
        def op(request):
            return {"ok": True}

        r2.add_router("/r3", r3)
        r1.add_router("/r2", r2, tags=["MountTag"])

        api = NinjaAPI(urls_namespace="mount-tags-acc")
        api.add_router("/r1", r1)

        schema = api.get_openapi_schema(path_prefix="")

        # r2 should have MountTag + ChildTag
        r2_tags = schema["paths"]["/r1/r2/r3/test"]["get"].get("tags", [])
        assert "MountTag" in r2_tags
        assert "ChildTag" in r2_tags
        assert "GrandchildTag" in r2_tags

    def test_tags_accumulation_four_levels(self):
        """Tags should accumulate correctly across 4 levels."""
        r1 = Router(tags=["A"])
        r2 = Router(tags=["B"])
        r3 = Router(tags=["C"])
        r4 = Router(tags=["D"])

        @r4.get("/test")
        def op(request):
            return {"ok": True}

        r3.add_router("/r4", r4)
        r2.add_router("/r3", r3)
        r1.add_router("/r2", r2)

        api = NinjaAPI(urls_namespace="tags-4-levels")
        api.add_router("/r1", r1)

        schema = api.get_openapi_schema(path_prefix="")
        tags = schema["paths"]["/r1/r2/r3/r4/test"]["get"].get("tags", [])

        for expected in ["A", "B", "C", "D"]:
            assert expected in tags, f"Tag '{expected}' missing. Got: {tags}"


# ===================================================================
# 4. Throttle inheritance in deep nesting
# ===================================================================


class TestDeepThrottleInheritance:
    def test_throttle_inherits_through_empty_middle(self):
        """Throttle set on parent flows through a middle router with no throttle."""
        parent_throttle = AlwaysAllowThrottle()

        r1 = Router(throttle=parent_throttle)
        r2 = Router()  # no throttle
        r3 = Router()  # no throttle

        @r3.get("/test")
        def op(request):
            return {"ok": True}

        r2.add_router("/r3", r3)
        r1.add_router("/r2", r2)

        api = NinjaAPI(urls_namespace="deep-throttle")
        api.add_router("/r1", r1)
        _ = api.urls

        bound_routers = api._get_bound_routers()
        r3_bound = next(b for b in bound_routers if b.template is r3)
        assert r3_bound.throttle is parent_throttle

    def test_mount_throttle_overrides_template_in_chain(self):
        """Mount-level throttle overrides child template throttle."""
        deny_throttle = AlwaysDenyThrottle()

        r1 = Router()
        r2 = Router(throttle=AlwaysAllowThrottle())
        r3 = Router()

        @r2.get("/")
        def op2(request):
            return {"ok": True}

        @r3.get("/")
        def op3(request):
            return {"ok": True}

        r2.add_router("/r3", r3)
        r1.add_router("/r2", r2, throttle=deny_throttle)

        api = NinjaAPI(urls_namespace="mount-throttle")
        api.add_router("/r1", r1)
        _ = api.urls

        bound_routers = api._get_bound_routers()

        r2_bound = next(b for b in bound_routers if b.template is r2)
        assert r2_bound.throttle is deny_throttle

        # r3 should inherit deny_throttle from r2's effective throttle
        r3_bound = next(b for b in bound_routers if b.template is r3)
        assert r3_bound.throttle is deny_throttle


# ===================================================================
# 5. Decorator cascading in deep nesting
# ===================================================================


class TestDeepDecoratorCascading:
    def test_decorators_cascade_four_levels(self):
        """Decorators should accumulate: api → r1 → r2 → r3."""
        api = NinjaAPI(urls_namespace="deep-deco")
        r1 = Router()
        r2 = Router()
        r3 = Router()

        api.add_decorator(make_tag_decorator("api"))
        r1.add_decorator(make_tag_decorator("r1"))
        r2.add_decorator(make_tag_decorator("r2"))
        r3.add_decorator(make_tag_decorator("r3"))

        @r3.get("/test")
        def op(request):
            return {"ok": True}

        r2.add_router("/r3", r3)
        r1.add_router("/r2", r2)
        api.add_router("/r1", r1)

        client = TestClient(api)
        response = client.get("/r1/r2/r3/test")
        assert response.status_code == 200
        data = response.json()
        assert data["_decorators"] == ["api", "r1", "r2", "r3"]

    def test_decorator_isolation_between_mounts(self):
        """Decorators from one mount shouldn't leak to another mount of the same template."""
        child = Router()

        @child.get("/test")
        def op(request):
            return {"ok": True}

        parent_a = Router()
        parent_a.add_decorator(make_tag_decorator("parent_a"))
        parent_a.add_router("/child", child)

        parent_b = Router()
        parent_b.add_decorator(make_tag_decorator("parent_b"))
        parent_b.add_router("/child", child)

        api = NinjaAPI(urls_namespace="deco-isolation")
        api.add_router("/a", parent_a)
        api.add_router("/b", parent_b)

        client = TestClient(api)

        resp_a = client.get("/a/child/test").json()
        assert resp_a["_decorators"] == ["parent_a"]

        resp_b = client.get("/b/child/test").json()
        assert resp_b["_decorators"] == ["parent_b"]


# ===================================================================
# 6. auth=None explicitly disables auth for subtree
# ===================================================================


class TestExplicitNoneAuth:
    def test_auth_none_disables_for_subtree(self):
        """Router(auth=None) should disable auth for itself and descendants."""
        api = NinjaAPI(auth=Auth("api_auth"), urls_namespace="none-auth")

        r1 = Router()
        r2 = Router(auth=None)
        r3 = Router()

        @r1.get("/")
        def op1(request):
            return request.auth

        @r2.get("/")
        def op2(request):
            assert request.auth is None
            return "ok"

        @r3.get("/")
        def op3(request):
            assert request.auth is None
            return "ok"

        r2.add_router("/r3", r3)
        r1.add_router("/r2", r2)
        api.add_router("/r1", r1)

        client = TestClient(api)

        # r1 still requires api_auth
        assert client.get("/r1/").status_code == 401
        assert client.get("/r1/?key=api_auth").status_code == 200

        # r2 has auth=None, so no auth required
        assert client.get("/r1/r2/").status_code == 200

        # r3 inherits auth=None from r2
        assert client.get("/r1/r2/r3/").status_code == 200


# ===================================================================
# 7. Schema vs runtime consistency
# ===================================================================


class TestSchemaRuntimeConsistency:
    """OpenAPI schema tags must match what actually runs at runtime."""

    def test_schema_tags_match_runtime_tags(self):
        r1 = Router(tags=["Parent"])
        r2 = Router(tags=["Child"])
        r3 = Router(tags=["Grandchild"])

        @r3.get("/test")
        def op(request):
            return {"ok": True}

        r2.add_router("/r3", r3)
        r1.add_router("/r2", r2)

        api = NinjaAPI(urls_namespace="schema-runtime")
        api.add_router("/r1", r1)

        # Schema tags
        schema = api.get_openapi_schema(path_prefix="")
        schema_tags = schema["paths"]["/r1/r2/r3/test"]["get"].get("tags", [])

        # Runtime tags (from bound router's operation)
        bound_routers = api._get_bound_routers()
        r3_bound = next(b for b in bound_routers if b.template is r3)
        for path_view in r3_bound.path_operations.values():
            for operation in path_view.operations:
                runtime_tags = operation.tags or []
                assert sorted(schema_tags) == sorted(runtime_tags), (
                    f"Schema tags {schema_tags} != runtime tags {runtime_tags}"
                )

    def test_schema_auth_matches_runtime(self):
        """Operations in schema with security should have auth at runtime too."""
        api = NinjaAPI(auth=Auth("api_auth"), urls_namespace="schema-auth")

        r1 = Router()
        r2 = Router()
        r3 = Router(auth=Auth("r3_auth"))
        r4 = Router(auth=None)

        @r2.get("/")
        def op2(request):
            return request.auth

        @r3.get("/")
        def op3(request):
            return request.auth

        @r4.get("/")
        def op4(request):
            return "ok"

        r3.add_router("/r4", r4)
        r2.add_router("/r3", r3)
        r1.add_router("/r2", r2)
        api.add_router("/r1", r1)

        client = TestClient(api)

        # r2 has api_auth (inherited)
        assert client.get("/r1/r2/").status_code == 401
        assert client.get("/r1/r2/?key=api_auth").status_code == 200

        # r3 has r3_auth
        assert client.get("/r1/r2/r3/").status_code == 401
        assert client.get("/r1/r2/r3/?key=r3_auth").status_code == 200

        # r4 has auth=None
        assert client.get("/r1/r2/r3/r4/").status_code == 200


# ===================================================================
# 8. Edge cases
# ===================================================================


class TestEdgeCases:
    def test_add_router_auth_does_not_leak_between_siblings(self):
        """Auth set via add_router on one child shouldn't affect a sibling."""
        parent = Router()
        child_a = Router()
        child_b = Router()

        @child_a.get("/")
        def op_a(request):
            return request.auth

        @child_b.get("/")
        def op_b(request):
            return request.auth

        parent.add_router("/a", child_a, auth=Auth("a_auth"))
        parent.add_router("/b", child_b)  # no auth override

        api = NinjaAPI(urls_namespace="sibling-auth")
        api.add_router("/parent", parent, auth=Auth("parent_auth"))

        client = TestClient(api)

        # child_a has mount auth=a_auth
        assert client.get("/parent/a/?key=a_auth").status_code == 200
        assert client.get("/parent/a/?key=parent_auth").status_code == 401

        # child_b inherits parent_auth
        assert client.get("/parent/b/?key=parent_auth").status_code == 200
        assert client.get("/parent/b/?key=a_auth").status_code == 401

    def test_operation_level_auth_overrides_everything(self):
        """Operation-level auth takes precedence over all router-level settings."""
        api = NinjaAPI(auth=Auth("api_auth"), urls_namespace="op-override")

        r1 = Router()
        r2 = Router()

        @r2.get("/a")
        def op_a(request):
            return request.auth

        @r2.get("/b", auth=Auth("op_auth"))
        def op_b(request):
            return request.auth

        r1.add_router("/r2", r2)
        api.add_router("/r1", r1, auth=Auth("r1_auth"))

        client = TestClient(api)

        # /a inherits r1_auth
        assert client.get("/r1/r2/a?key=r1_auth").status_code == 200

        # /b has operation-level auth
        assert client.get("/r1/r2/b?key=op_auth").status_code == 200
        assert client.get("/r1/r2/b?key=r1_auth").status_code == 401

    def test_empty_middle_router_passes_through_inheritance(self):
        """A middle router with no settings should pass inheritance through."""
        api = NinjaAPI(auth=Auth("api_auth"), urls_namespace="passthrough")

        r1 = Router(tags=["R1"])
        r2 = Router()  # completely empty
        r3 = Router()  # completely empty

        @r3.get("/test")
        def op(request):
            return request.auth

        r2.add_router("/r3", r3)
        r1.add_router("/r2", r2)
        api.add_router("/r1", r1)

        client = TestClient(api)

        # r3 should inherit api_auth through empty r2
        assert client.get("/r1/r2/r3/test").status_code == 401
        assert client.get("/r1/r2/r3/test?key=api_auth").status_code == 200

        # r3 should inherit tags through empty r2
        schema = api.get_openapi_schema(path_prefix="")
        tags = schema["paths"]["/r1/r2/r3/test"]["get"].get("tags", [])
        assert "R1" in tags

    def test_double_mount_same_router_different_overrides(self):
        """Same child template mounted twice with different auth."""
        child = Router()

        @child.get("/test")
        def op(request):
            return request.auth

        parent = Router()
        parent.add_router("/v1", child, auth=Auth("v1_auth"))
        parent.add_router("/v2", child, auth=Auth("v2_auth"))

        api = NinjaAPI(urls_namespace="double-mount")
        api.add_router("/p", parent)

        client = TestClient(api)

        assert client.get("/p/v1/test?key=v1_auth").status_code == 200
        assert client.get("/p/v1/test?key=v2_auth").status_code == 401

        assert client.get("/p/v2/test?key=v2_auth").status_code == 200
        assert client.get("/p/v2/test?key=v1_auth").status_code == 401
