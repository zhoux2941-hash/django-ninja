"""
Regression tests for inheritance of auth / throttle / tags / decorators across
*nested* routers and across *reused* routers.

Background (the bug these guard against):

* Effective auth/throttle/tags used to be computed in two different places
  (``Router.build_routers`` for what gets threaded to children vs
  ``BoundRouter.__init__`` for the mount itself) using *different* logic. The
  single-layer case looked fine, but the result drifted once you nested a third
  level or mounted the same router again.
* Tags only threaded a single ancestor level down, so a grandparent's tags
  silently disappeared at depth >= 3.
* ``Router.add_router(auth=..., throttle=...)`` mutated the *child template*,
  so mounting the same router twice (or under two parents / two APIs) leaked the
  last configuration onto every mount point.

The fix resolves the effective value exactly once per node and threads the
resolved value to children (single source of truth), and stops mutating
templates. These tests pin down the resulting stable rule and explicitly cover
the multi-level / re-mount paths, not just the happy single-layer path.
"""

import pytest

from ninja import NinjaAPI, Router
from ninja.constants import NOT_SET
from ninja.router import _merge_tags
from ninja.security import APIKeyQuery
from ninja.testing import TestClient
from ninja.throttling import BaseThrottle


class Auth(APIKeyQuery):
    def __init__(self, secret):
        self.secret = secret
        super().__init__()

    def authenticate(self, request, key):
        if key == self.secret:
            return key


class AllowThrottle(BaseThrottle):
    """Throttle that always allows - we only assert which instance is attached."""

    def allow_request(self, request):
        return True

    def wait(self):
        return None


def _ops(bound_router):
    for path_view in bound_router.path_operations.values():
        yield from path_view.operations


# --------------------------------------------------------------------------- #
# Tags
# --------------------------------------------------------------------------- #
class TestNestedTags:
    def test_tags_accumulate_through_three_levels(self):
        """Grandparent tags must survive to depth >= 3 (the original bug)."""
        gp = Router(tags=["gp"])
        p = Router(tags=["p"])
        c = Router(tags=["c"])

        @c.get("/leaf")
        def leaf(request):
            return {"ok": True}

        gp.add_router("/p", p)
        p.add_router("/c", c)

        api = NinjaAPI(urls_namespace="nested-tags-3")
        api.add_router("/gp", gp)

        schema = api.get_openapi_schema(path_prefix="")
        tags = schema["paths"]["/gp/p/c/leaf"]["get"]["tags"]
        assert tags == ["gp", "p", "c"]

    def test_tags_accumulate_four_levels(self):
        a = Router(tags=["a"])
        b = Router(tags=["b"])
        c = Router(tags=["c"])
        d = Router(tags=["d"])

        @d.get("/leaf")
        def leaf(request):
            return {"ok": True}

        a.add_router("/b", b)
        b.add_router("/c", c)
        c.add_router("/d", d)

        api = NinjaAPI(urls_namespace="nested-tags-4")
        api.add_router("/a", a)

        schema = api.get_openapi_schema(path_prefix="")
        tags = schema["paths"]["/a/b/c/d/leaf"]["get"]["tags"]
        assert tags == ["a", "b", "c", "d"]

    def test_intermediate_router_without_tags_is_transparent(self):
        gp = Router(tags=["gp"])
        middle = Router()  # no tags
        c = Router(tags=["c"])

        @c.get("/leaf")
        def leaf(request):
            return {"ok": True}

        gp.add_router("/m", middle)
        middle.add_router("/c", c)

        api = NinjaAPI(urls_namespace="nested-tags-transparent")
        api.add_router("/gp", gp)

        schema = api.get_openapi_schema(path_prefix="")
        tags = schema["paths"]["/gp/m/c/leaf"]["get"]["tags"]
        assert tags == ["gp", "c"]

    def test_mount_tags_override_replaces_and_propagates(self):
        """
        ``add_router(tags=...)`` is an override: it replaces the inherited+own
        set for that mount AND becomes what descendants accumulate from.
        """
        top = Router(tags=["own-top"])
        child = Router(tags=["child"])

        @top.get("/t")
        def t(request):
            return {"ok": True}

        @child.get("/c")
        def c(request):
            return {"ok": True}

        top.add_router("/child", child)

        api = NinjaAPI(urls_namespace="nested-tags-override")
        api.add_router("/top", top, tags=["override"])

        schema = api.get_openapi_schema(path_prefix="")
        # Override replaces the router's own ["own-top"].
        assert schema["paths"]["/top/t"]["get"]["tags"] == ["override"]
        # Override propagates and accumulates with the child's own tags.
        assert schema["paths"]["/top/child/c"]["get"]["tags"] == ["override", "child"]

    def test_tags_not_duplicated_when_repeated(self):
        gp = Router(tags=["shared"])
        c = Router(tags=["shared"])

        @c.get("/leaf")
        def leaf(request):
            return {"ok": True}

        gp.add_router("/c", c)

        api = NinjaAPI(urls_namespace="nested-tags-dedup")
        api.add_router("/gp", gp)

        schema = api.get_openapi_schema(path_prefix="")
        assert schema["paths"]["/gp/c/leaf"]["get"]["tags"] == ["shared"]

    def test_operation_tags_take_precedence(self):
        parent = Router(tags=["parent"])
        child = Router(tags=["child"])

        @child.get("/leaf", tags=["op-only"])
        def leaf(request):
            return {"ok": True}

        parent.add_router("/c", child)

        api = NinjaAPI(urls_namespace="nested-tags-op")
        api.add_router("/p", parent)

        schema = api.get_openapi_schema(path_prefix="")
        # Operation-level tags win outright (router tags are not merged in).
        assert schema["paths"]["/p/c/leaf"]["get"]["tags"] == ["op-only"]


def test_merge_tags_helper_dedup_and_order():
    assert _merge_tags(None, None) is None
    assert _merge_tags([], []) is None
    assert _merge_tags(["a"], None) == ["a"]
    assert _merge_tags(None, ["b"]) == ["b"]
    assert _merge_tags(["a", "b"], ["c"]) == ["a", "b", "c"]
    # de-dup, preserving first occurrence order
    assert _merge_tags(["a", "b"], ["b", "c", "a"]) == ["a", "b", "c"]


# --------------------------------------------------------------------------- #
# Auth - nesting depth and precedence
# --------------------------------------------------------------------------- #
class TestNestedAuth:
    def _build(self):
        api = NinjaAPI(urls_namespace="nested-auth-depth", auth=Auth("api"))
        r1 = Router()
        r2 = Router()
        r3 = Router()
        leaf = Router()

        @r3.get("/deep")
        def deep(request):
            return request.auth

        @r3.get("/op", auth=Auth("op"))
        def op(request):
            return request.auth

        @leaf.get("/x")
        def x(request):
            return request.auth

        # r1 carries a mount override; r2/r3 inherit it across two levels.
        r1.add_router("/r2", r2)
        r2.add_router("/r3", r3)
        r3.add_router("/leaf", leaf)
        api.add_router("/r1", r1, auth=Auth("r1"))
        return TestClient(api)

    @pytest.mark.parametrize(
        "route, status",
        [
            ("/r1/r2/r3/deep", 401),
            ("/r1/r2/r3/deep?key=r1", 200),  # inherited 3 levels down
            ("/r1/r2/r3/deep?key=api", 401),  # API auth must NOT win over r1
            ("/r1/r2/r3/leaf/x?key=r1", 200),  # inherited 4 levels down
            ("/r1/r2/r3/op?key=op", 200),  # operation-level wins
            ("/r1/r2/r3/op?key=r1", 401),  # operation override replaces inherited
        ],
    )
    def test_auth_depth(self, route, status):
        assert self._build().get(route).status_code == status

    def test_nearer_override_beats_farther(self):
        api = NinjaAPI(urls_namespace="nested-auth-nearer")
        outer = Router()
        inner = Router()

        @inner.get("/x")
        def x(request):
            return request.auth

        outer.add_router("/inner", inner, auth=Auth("inner"))
        api.add_router("/outer", outer, auth=Auth("outer"))

        client = TestClient(api)
        assert client.get("/outer/inner/x?key=inner").status_code == 200
        assert client.get("/outer/inner/x?key=outer").status_code == 401

    def test_auth_none_disables_and_propagates(self):
        """``Router(auth=None)`` means *explicit* no-auth and propagates down."""
        api = NinjaAPI(urls_namespace="nested-auth-none", auth=Auth("api"))
        parent = Router()
        none = Router(auth=None)
        grand = Router()

        @none.get("/x")
        def x(request):
            assert request.auth is None
            return "ok"

        @grand.get("/y")
        def y(request):
            assert request.auth is None
            return "ok"

        none.add_router("/grand", grand)
        parent.add_router("/none", none)
        api.add_router("/p", parent, auth=Auth("p"))

        client = TestClient(api)
        # parent requires p-auth ...
        assert client.get("/p/none/x").status_code == 200  # ... but none disables it
        assert client.get("/p/none/grand/y").status_code == 200  # propagated to child


# --------------------------------------------------------------------------- #
# Reuse - the same router mounted more than once must not cross-contaminate
# --------------------------------------------------------------------------- #
class TestRouterReuseIsolation:
    def test_same_child_two_parents_one_api_auth_isolated(self):
        child = Router()

        @child.get("/x")
        def x(request):
            return request.auth

        parent_a = Router()
        parent_a.add_router("/c", child, auth=Auth("A"))
        parent_b = Router()
        parent_b.add_router("/c", child, auth=Auth("B"))

        api = NinjaAPI(urls_namespace="reuse-two-parents")
        api.add_router("/a", parent_a, url_name_prefix="a")
        api.add_router("/b", parent_b, url_name_prefix="b")

        client = TestClient(api)
        assert client.get("/a/c/x?key=A").status_code == 200
        assert client.get("/a/c/x?key=B").status_code == 401
        assert client.get("/b/c/x?key=B").status_code == 200
        assert client.get("/b/c/x?key=A").status_code == 401

        # The shared template was never mutated.
        assert child.auth is NOT_SET

    def test_add_router_auth_does_not_leak_across_apis(self):
        """
        The core "mount it once more and it breaks" regression: configuring a
        child via ``parent.add_router(auth=...)`` for one API must not bleed
        into a second API that reuses the same child without auth.
        """
        child = Router()

        @child.get("/x")
        def x(request):
            return getattr(request, "auth", None)

        parent = Router()
        parent.add_router("/c", child, auth=Auth("secret"))

        api1 = NinjaAPI(urls_namespace="reuse-leak-api1")
        api1.add_router("/p", parent)

        api2 = NinjaAPI(urls_namespace="reuse-leak-api2")
        api2.add_router("/c", child)  # plain reuse, no auth

        client1 = TestClient(api1)
        client2 = TestClient(api2)

        # api1 enforces the configured auth
        assert client1.get("/p/c/x").status_code == 401
        assert client1.get("/p/c/x?key=secret").status_code == 200
        # api2 must remain open - no leaked auth from api1's add_router
        assert client2.get("/c/x").status_code == 200

        assert child.auth is NOT_SET

    def test_same_child_two_parents_throttle_isolated(self):
        child = Router()

        @child.get("/x")
        def x(request):
            return {"ok": True}

        t1 = AllowThrottle()
        t2 = AllowThrottle()
        parent_a = Router()
        parent_a.add_router("/c", child, throttle=t1)
        parent_b = Router()
        parent_b.add_router("/c", child, throttle=t2)

        api = NinjaAPI(urls_namespace="reuse-throttle")
        api.add_router("/a", parent_a, url_name_prefix="a")
        api.add_router("/b", parent_b, url_name_prefix="b")
        _ = api.urls

        bounds = [
            b
            for b in api._get_bound_routers()
            if b.template is child
        ]
        by_prefix = {b.prefix: b for b in bounds}
        assert set(by_prefix) == {"a/c", "b/c"}
        assert [
            op.throttle_objects for op in _ops(by_prefix["a/c"])
        ] == [[t1]]
        assert [
            op.throttle_objects for op in _ops(by_prefix["b/c"])
        ] == [[t2]]

        assert child.throttle is NOT_SET

    def test_remount_same_parent_twice_is_stable(self):
        """Mounting the same parent subtree twice yields identical effective
        tags/auth for the deep op on both mounts (no drift)."""
        child = Router(tags=["child"])

        @child.get("/x")
        def x(request):
            return request.auth

        parent = Router(tags=["parent"])
        parent.add_router("/c", child, auth=Auth("c"))

        api = NinjaAPI(urls_namespace="reuse-remount")
        api.add_router("/m1", parent, url_name_prefix="m1")
        api.add_router("/m2", parent, url_name_prefix="m2")
        _ = api.urls

        child_bounds = [b for b in api._get_bound_routers() if b.template is child]
        assert len(child_bounds) == 2
        for b in child_bounds:
            assert b.tags == ["parent", "child"]
            ops = list(_ops(b))
            assert len(ops) == 1
            assert [cb.secret for cb in ops[0].auth_callbacks] == ["c"]

        client = TestClient(api)
        assert client.get("/m1/c/x?key=c").status_code == 200
        assert client.get("/m2/c/x?key=c").status_code == 200
        assert client.get("/m1/c/x").status_code == 401


# --------------------------------------------------------------------------- #
# Schema and runtime must agree (the user-visible symptom)
# --------------------------------------------------------------------------- #
class TestSchemaRuntimeConsistency:
    def test_deep_security_matches_enforcement(self):
        api = NinjaAPI(urls_namespace="schema-runtime")
        r1 = Router(tags=["r1"])
        r2 = Router(tags=["r2"])

        @r2.get("/deep")
        def deep(request):
            return request.auth

        r1.add_router("/r2", r2)
        api.add_router("/r1", r1, auth=Auth("tok"))

        schema = api.get_openapi_schema(path_prefix="")
        op = schema["paths"]["/r1/r2/deep"]["get"]

        # Schema advertises security (auth inherited 2 levels) ...
        assert "security" in op
        assert op["security"] == [{"Auth": []}]
        assert "Auth" in schema["components"]["securitySchemes"]
        # ... and tags accumulated.
        assert op["tags"] == ["r1", "r2"]

        # Runtime enforces exactly what the schema advertises.
        client = TestClient(api)
        assert client.get("/r1/r2/deep").status_code == 401
        assert client.get("/r1/r2/deep?key=tok").status_code == 200

    def test_no_security_when_no_auth_anywhere(self):
        api = NinjaAPI(urls_namespace="schema-runtime-open")
        parent = Router()
        child = Router()

        @child.get("/x")
        def x(request):
            return {"ok": True}

        parent.add_router("/c", child)
        api.add_router("/p", parent)

        schema = api.get_openapi_schema(path_prefix="")
        op = schema["paths"]["/p/c/x"]["get"]
        assert "security" not in op

        client = TestClient(api)
        assert client.get("/p/c/x").status_code == 200


# --------------------------------------------------------------------------- #
# Decorators still accumulate consistently through nesting
# --------------------------------------------------------------------------- #
class TestNestedDecorators:
    def test_decorators_accumulate_in_order_through_nesting(self):
        calls = []

        def make(name):
            def deco(func):
                def wrapper(*args, **kwargs):
                    calls.append(name)
                    return func(*args, **kwargs)

                return wrapper

            return deco

        gp = Router()
        p = Router()
        c = Router()

        @c.get("/leaf")
        def leaf(request):
            return {"ok": True}

        gp.add_decorator(make("gp"))
        p.add_decorator(make("p"))
        c.add_decorator(make("c"))

        gp.add_router("/p", p)
        p.add_router("/c", c)

        api = NinjaAPI(urls_namespace="nested-decorators")
        api.add_router("/gp", gp)

        client = TestClient(api)
        calls.clear()
        assert client.get("/gp/p/c/leaf").status_code == 200
        # Own decorator wraps outermost, ancestors in..  outer -> inner order:
        assert calls == ["c", "p", "gp"]
