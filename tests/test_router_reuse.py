"""
Tests for router reuse (template/instance architecture).

These tests verify that:
1. Routers can be mounted to multiple APIs
2. Routers can be mounted multiple times with url_name_prefix
3. Decorators are isolated between mounts
4. Freeze mechanism works correctly
5. Operation.clone() copies all attributes
"""

import pytest

from ninja import NinjaAPI, Router
from ninja.constants import NOT_SET
from ninja.errors import ConfigError
from ninja.operation import Operation, PathView
from ninja.security import APIKeyQuery
from ninja.testing import TestClient


class TestRouterReuse:
    """Test that routers can be reused across multiple APIs."""

    def test_same_router_different_apis(self):
        """Same router can be mounted to different NinjaAPI instances."""
        router = Router(tags=["shared"])

        @router.get("/items")
        def list_items(request):
            return [{"id": 1}]

        api_v1 = NinjaAPI(version="1.0", urls_namespace="api-v1")
        api_v1.add_router("/v1", router)

        api_v2 = NinjaAPI(version="2.0", urls_namespace="api-v2")
        api_v2.add_router("/v2", router)

        # Both APIs should work
        client_v1 = TestClient(api_v1)
        client_v2 = TestClient(api_v2)

        response_v1 = client_v1.get("/v1/items")
        response_v2 = client_v2.get("/v2/items")

        assert response_v1.status_code == 200
        assert response_v2.status_code == 200
        assert response_v1.json() == [{"id": 1}]
        assert response_v2.json() == [{"id": 1}]

    def test_same_router_multiple_mounts_requires_url_name_prefix(self):
        """Mounting same router twice without url_name_prefix raises ConfigError."""
        router = Router()

        @router.get("/items")
        def list_items(request):
            return []

        api = NinjaAPI()
        api.add_router("/v1", router)

        with pytest.raises(ConfigError, match="url_name_prefix"):
            api.add_router("/v2", router)

    def test_same_router_multiple_mounts_with_url_name_prefix(self):
        """Same router can be mounted multiple times with different url_name_prefix."""
        router = Router()

        @router.get("/items")
        def list_items(request):
            return [{"source": "shared"}]

        api = NinjaAPI(urls_namespace="multi-mount")
        api.add_router("/admin", router, url_name_prefix="admin")
        api.add_router("/public", router, url_name_prefix="public")

        client = TestClient(api)

        response_admin = client.get("/admin/items")
        response_public = client.get("/public/items")

        assert response_admin.status_code == 200
        assert response_public.status_code == 200


class TestDecoratorIsolation:
    """Test that decorators are isolated between mounts."""

    def test_decorators_not_shared_between_apis(self):
        """Decorators added to one API don't affect the same router on another API."""
        router = Router()
        calls = {"api1": 0, "api2": 0}

        @router.get("/test")
        def test_endpoint(request):
            return {"ok": True}

        def api1_decorator(func):
            def wrapper(*args, **kwargs):
                calls["api1"] += 1
                return func(*args, **kwargs)

            return wrapper

        def api2_decorator(func):
            def wrapper(*args, **kwargs):
                calls["api2"] += 1
                return func(*args, **kwargs)

            return wrapper

        api1 = NinjaAPI(urls_namespace="iso-api1")
        api1.add_decorator(api1_decorator)
        api1.add_router("", router)

        api2 = NinjaAPI(urls_namespace="iso-api2")
        api2.add_decorator(api2_decorator)
        api2.add_router("", router)

        client1 = TestClient(api1)
        client2 = TestClient(api2)

        # Reset calls
        calls["api1"] = 0
        calls["api2"] = 0

        client1.get("/test")
        assert calls["api1"] == 1
        assert calls["api2"] == 0

        client2.get("/test")
        assert calls["api1"] == 1
        assert calls["api2"] == 1


class TestFreezeBehavior:
    """Test that routers are frozen after URLs are generated."""

    def test_router_frozen_after_urls_accessed(self):
        """Router becomes frozen after api.urls is accessed."""
        router = Router()

        @router.get("/items")
        def list_items(request):
            return []

        api = NinjaAPI(urls_namespace="freeze-test")
        api.add_router("", router)

        # Access urls (triggers freezing)
        _ = api.urls

        # Trying to add more operations should fail
        with pytest.raises(ConfigError, match="frozen"):

            @router.get("/new")
            def new_endpoint(request):
                return []

    def test_cannot_add_router_after_urls_accessed(self):
        """Cannot add routers after URLs have been generated."""
        api = NinjaAPI(urls_namespace="freeze-add-router")

        # Access urls
        _ = api.urls

        router = Router()

        with pytest.raises(ConfigError, match="Cannot add routers"):
            api.add_router("/new", router)

    def test_cannot_add_decorator_to_frozen_router(self):
        """Cannot add decorator to frozen router."""
        router = Router()

        @router.get("/items")
        def list_items(request):
            return []

        api = NinjaAPI(urls_namespace="freeze-decorator")
        api.add_router("", router)

        # Access urls (triggers freezing)
        _ = api.urls

        def some_decorator(func):
            return func

        with pytest.raises(ConfigError, match="frozen"):
            router.add_decorator(some_decorator)


class TestOperationClone:
    """Test Operation.clone() method completeness."""

    def test_clone_copies_all_attributes(self):
        """clone() should copy all essential attributes from original operation."""

        def dummy_view(request):
            return {"test": True}

        original = Operation(
            path="/test/{id}",
            methods=["GET", "POST"],
            view_func=dummy_view,
            operation_id="test_op",
            summary="Test Summary",
            description="Test Description",
            tags=["tag1", "tag2"],
            deprecated=True,
            by_alias=True,
            exclude_unset=True,
            exclude_defaults=True,
            exclude_none=True,
            include_in_schema=False,
            url_name="custom_url_name",
            openapi_extra={"x-custom": "value"},
        )

        cloned = original.clone()

        # Verify all key attributes are copied
        assert cloned.path == original.path
        assert cloned.methods == original.methods
        assert cloned.methods is not original.methods  # Should be a copy
        assert cloned.view_func is original.view_func  # Same callable reference
        assert cloned.operation_id == original.operation_id
        assert cloned.summary == original.summary
        assert cloned.description == original.description
        assert cloned.tags == original.tags
        assert cloned.tags is not original.tags  # Should be a copy
        assert cloned.deprecated == original.deprecated
        assert cloned.by_alias == original.by_alias
        assert cloned.exclude_unset == original.exclude_unset
        assert cloned.exclude_defaults == original.exclude_defaults
        assert cloned.exclude_none == original.exclude_none
        assert cloned.include_in_schema == original.include_in_schema
        assert cloned.url_name == original.url_name
        assert cloned.openapi_extra == original.openapi_extra
        assert cloned.openapi_extra is not original.openapi_extra  # Should be a copy

        # These should be references (immutable after creation)
        assert cloned.signature is original.signature
        assert cloned.models is original.models

        # Response models should be copied
        assert cloned.response_models == original.response_models
        assert cloned.response_models is not original.response_models

        # API should be None on clone (not bound yet)
        assert cloned.api is None

    def test_clone_preserves_auth_settings(self):
        """clone() should preserve auth settings."""

        def auth_callback(request):
            return True

        def dummy_view(request):
            return {"test": True}

        original = Operation(
            path="/test",
            methods=["GET"],
            view_func=dummy_view,
            auth=[auth_callback],
        )

        cloned = original.clone()

        assert cloned.auth_param == original.auth_param
        assert cloned.auth_callbacks == original.auth_callbacks
        assert cloned.auth_callbacks is not original.auth_callbacks

    def test_pathview_clone(self):
        """PathView.clone() should clone all contained operations."""
        pv = PathView()

        def view1(request):
            return {"method": "get"}

        def view2(request, data: dict):
            return {"method": "post"}

        pv.add_operation("/test", ["GET"], view1)
        pv.add_operation("/test", ["POST"], view2)

        cloned = pv.clone()

        assert len(cloned.operations) == len(pv.operations)
        assert cloned.is_async == pv.is_async
        assert cloned.url_name == pv.url_name

        # Operations should be cloned, not same instances
        for orig_op, clone_op in zip(pv.operations, cloned.operations):
            assert orig_op is not clone_op
            assert clone_op.path == orig_op.path
            assert clone_op.methods == orig_op.methods


class TestCloneCompleteness:
    """Test that clone() is updated when new attributes are added to Operation."""

    def test_clone_attribute_completeness(self):
        """
        Verify that all instance attributes set in __init__ are handled by clone().

        This test helps catch cases where new attributes are added to Operation
        but clone() is not updated accordingly.
        """

        def dummy_view(request):
            return {}

        # Create operation with all parameters
        op = Operation(
            path="/test",
            methods=["GET"],
            view_func=dummy_view,
        )

        cloned = op.clone()

        # Get all instance attributes that should be present
        # These are the key attributes that clone() should handle
        expected_attrs = [
            "is_async",
            "path",
            "methods",
            "view_func",
            "csrf_exempt",
            "auth_param",
            "auth_callbacks",
            "throttle_param",
            "throttle_objects",
            "signature",
            "models",
            "response_models",
            "operation_id",
            "summary",
            "description",
            "tags",
            "deprecated",
            "include_in_schema",
            "openapi_extra",
            "by_alias",
            "exclude_unset",
            "exclude_defaults",
            "exclude_none",
        ]

        for attr in expected_attrs:
            assert hasattr(cloned, attr), f"clone() missing attribute: {attr}"

            # For mutable types, ensure they're copies (not same reference)
            orig_val = getattr(op, attr)
            clone_val = getattr(cloned, attr)

            if isinstance(orig_val, (list, dict)) and orig_val:
                assert clone_val is not orig_val, f"clone() should copy {attr}"

    def test_clone_catches_new_attributes(self):
        """
        IMPORTANT: This test will FAIL if you add a new attribute to Operation
        but forget to handle it in clone().

        When this test fails, update Operation.clone() to handle the new attribute,
        then add it to the KNOWN_ATTRIBUTES set below.
        """

        def dummy_view(request):
            return {}

        op = Operation(
            path="/test/{id}",
            methods=["GET", "POST"],
            view_func=dummy_view,
            auth=lambda r: True,
            response={200: dict},
            tags=["test"],
            summary="Test summary",
            description="Test description",
            operation_id="test_op",
            deprecated=True,
            by_alias=True,
            exclude_unset=True,
            exclude_defaults=True,
            exclude_none=True,
            url_name="test_url",
            include_in_schema=True,
            openapi_extra={"x-custom": "value"},
        )

        cloned = op.clone()

        # Attributes that are known and handled by clone()
        # If you add a new attribute to Operation, you MUST:
        # 1. Add it to clone() method
        # 2. Add it to this set
        KNOWN_ATTRIBUTES = {
            # Core operation attributes
            "is_async",
            "path",
            "methods",
            "view_func",
            "api",
            # Auth/security
            "csrf_exempt",
            "auth_param",
            "auth_callbacks",
            # Throttling
            "throttle_param",
            "throttle_objects",
            # Signature and models
            "signature",
            "models",
            "response_models",
            # Streaming
            "stream_format",
            "stream_item_model",
            # OpenAPI metadata
            "operation_id",
            "summary",
            "description",
            "tags",
            "deprecated",
            "include_in_schema",
            "openapi_extra",
            "url_name",
            # Response serialization options
            "by_alias",
            "exclude_unset",
            "exclude_defaults",
            "exclude_none",
        }

        # Attributes that are intentionally not cloned (internal/runtime state)
        EXCLUDED_ATTRIBUTES = {
            "_run_decorators",  # Re-applied during clone, not copied
            "_applied_decorators",  # Router-level decorator tracking
        }

        # Get all instance attributes from the original operation
        original_attrs = {
            attr
            for attr in dir(op)
            if not attr.startswith("_")  # Skip private/dunder
            and not callable(getattr(op, attr))  # Skip methods
            and not isinstance(
                getattr(type(op), attr, None), property
            )  # Skip properties
        }

        # Also check for underscore attributes that we explicitly track
        for attr in dir(op):
            if attr.startswith("_") and not attr.startswith("__"):
                if attr in EXCLUDED_ATTRIBUTES:
                    continue
                if hasattr(op, attr) and not callable(getattr(op, attr)):
                    original_attrs.add(attr)

        # Find any attributes that exist on original but aren't in our known set
        unknown_attrs = original_attrs - KNOWN_ATTRIBUTES - EXCLUDED_ATTRIBUTES

        if unknown_attrs:
            raise AssertionError(
                f"New attribute(s) found on Operation that may not be handled by clone(): "
                f"{unknown_attrs}\n\n"
                f"If you added a new attribute to Operation:\n"
                f"1. Update Operation.clone() to handle it\n"
                f"2. Add it to KNOWN_ATTRIBUTES in this test\n"
                f"3. Add it to EXCLUDED_ATTRIBUTES if it should NOT be cloned"
            )

        # Verify all known attributes exist on both original and clone
        for attr in KNOWN_ATTRIBUTES:
            assert hasattr(
                op, attr
            ), f"KNOWN_ATTRIBUTES lists '{attr}' but Operation doesn't have it"
            assert hasattr(cloned, attr), f"clone() doesn't set attribute: {attr}"


class TestThrottleAndTagsInheritance:
    """Test throttle and tags inheritance in BoundRouter."""

    def test_throttle_inheritance_from_template(self):
        """Router's own throttle takes precedence over inherited."""
        from ninja.throttling import BaseThrottle

        class TestThrottle(BaseThrottle):
            def allow_request(self, request):
                return True

            def wait(self):
                return None

        router = Router(throttle=TestThrottle())

        @router.get("/test")
        def test_op(request):
            return {"ok": True}

        api = NinjaAPI(urls_namespace="throttle-template-test")
        api.add_router("", router)
        _ = api.urls

        bound = api._get_bound_routers()[1]  # Skip default router
        assert bound.throttle is not None
        # Check that operations have throttle applied
        for path_view in bound.path_operations.values():
            for op in path_view.operations:
                assert len(op.throttle_objects) == 1

    def test_throttle_inheritance_from_parent(self):
        """Child router inherits throttle from parent."""
        from ninja.throttling import BaseThrottle

        class ParentThrottle(BaseThrottle):
            def allow_request(self, request):
                return True

            def wait(self):
                return None

        parent = Router(throttle=ParentThrottle())
        child = Router()

        @child.get("/test")
        def test_op(request):
            return {"ok": True}

        parent.add_router("/child", child)

        api = NinjaAPI(urls_namespace="throttle-inherit-test")
        api.add_router("/parent", parent)
        _ = api.urls

        # Find the child's bound router
        bound_routers = api._get_bound_routers()
        child_bound = next(b for b in bound_routers if b.template is child)
        assert child_bound.throttle is not None

    def test_tags_inheritance_from_parent(self):
        """Child router inherits tags from parent if not set."""
        parent = Router(tags=["parent-tag"])
        child = Router()

        @child.get("/test")
        def test_op(request):
            return {"ok": True}

        parent.add_router("/child", child)

        api = NinjaAPI(urls_namespace="tags-inherit-test")
        api.add_router("/parent", parent)
        _ = api.urls

        # Find the child's bound router
        bound_routers = api._get_bound_routers()
        child_bound = next(b for b in bound_routers if b.template is child)
        assert child_bound.tags == ["parent-tag"]

    def test_tags_accumulation(self):
        """
        Test for issue #794: Tags from parent routers should accumulate with child tags.

        When a child router has its own tags, they should be combined with parent tags,
        not replace them.
        """
        parent = Router(tags=["Parent Tag"])
        child = Router(tags=["Child Tag"])

        @child.get("/test")
        def test_op(request):
            return {"ok": True}

        parent.add_router("/child", child)

        api = NinjaAPI()
        api.add_router("/", parent)

        # Check OpenAPI schema
        schema = api.get_openapi_schema(path_prefix="")
        path_info = schema["paths"]["/child/test"]["get"]

        # Tags should include BOTH parent and child tags
        tags = path_info.get("tags", [])
        assert "Parent Tag" in tags, f"Parent tag missing. Got: {tags}"
        assert "Child Tag" in tags, f"Child tag missing. Got: {tags}"


class TestRouterUrlsPathsMethod:
    """Test Router.urls_paths() method for backward compatibility."""

    def test_urls_paths_generates_patterns(self):
        """Router.urls_paths() should generate URL patterns."""
        router = Router()

        @router.get("/test")
        def test_op(request):
            return {"ok": True}

        patterns = list(router.urls_paths("prefix"))
        assert len(patterns) == 1
        assert "prefix/test" in str(patterns[0].pattern)

    def test_urls_paths_with_api(self):
        """Router.urls_paths() with API generates proper URL names."""
        router = Router()

        @router.get("/test")
        def test_op(request):
            return {"ok": True}

        api = NinjaAPI(urls_namespace="urls-paths-test")
        patterns = list(router.urls_paths("prefix", api=api))
        assert len(patterns) == 1
        assert patterns[0].name == "test_op"


class TestRouterAddRouterStringImport:
    """Test Router.add_router() with string import path."""

    def test_add_router_direct(self):
        """Router.add_router() stores mount config without mutating the child."""
        parent = Router()
        child = Router()
        parent.add_router("/test", child)

        assert len(parent._routers) == 1
        prefix, added_child, mount_auth, mount_throttle, mount_tags = parent._routers[0]
        assert prefix == "/test"
        assert isinstance(added_child, Router)
        assert added_child is child
        # Nothing was passed to add_router(), so the mount record carries the
        # "unset" sentinels and the child template is left completely pristine.
        assert mount_auth is NOT_SET
        assert mount_throttle is NOT_SET
        assert mount_tags is None
        assert child.auth is NOT_SET
        assert child.throttle is NOT_SET
        assert child.tags is None


class TestBuildRoutersEdgeCases:
    """Test edge cases in build_routers."""

    def test_build_routers_without_inherited_decorators(self):
        """build_routers() called directly without inherited_decorators."""
        router = Router()

        @router.get("/test")
        def test_op(request):
            return {"ok": True}

        # Call build_routers directly without inherited_decorators
        mounts = router.build_routers("prefix")
        assert len(mounts) == 1
        assert mounts[0].prefix == "prefix"
        assert mounts[0].inherited_decorators == []


class TestApplyDecoratorsToOperations:
    """Test _apply_decorators_to_operations method."""

    def test_apply_decorators_view_mode(self):
        """Test applying decorators in view mode."""
        router = Router()

        calls = []

        def view_decorator(func):
            def wrapper(*args, **kwargs):
                calls.append("view")
                return func(*args, **kwargs)

            return wrapper

        @router.get("/test")
        def test_op(request):
            return {"ok": True}

        router.add_decorator(view_decorator, mode="view")

        # Force decorator application
        router._apply_decorators_to_operations()

        # Check decorator was applied
        for path_view in router.path_operations.values():
            for op in path_view.operations:
                assert hasattr(op, "_applied_decorators")
                assert len(op._applied_decorators) == 1

    def test_apply_decorators_operation_mode(self):
        """Test applying decorators in operation mode."""
        router = Router()

        calls = []

        def op_decorator(func):
            def wrapper(*args, **kwargs):
                calls.append("operation")
                return func(*args, **kwargs)

            return wrapper

        @router.get("/test")
        def test_op(request):
            return {"ok": True}

        router.add_decorator(op_decorator, mode="operation")

        # Force decorator application
        router._apply_decorators_to_operations()

        # Check decorator was applied
        for path_view in router.path_operations.values():
            for op in path_view.operations:
                assert hasattr(op, "_applied_decorators")
                assert len(op._applied_decorators) == 1

    def test_apply_decorators_idempotent(self):
        """Test that decorators are not applied twice."""
        router = Router()

        calls = []

        def decorator(func):
            def wrapper(*args, **kwargs):
                calls.append("called")
                return func(*args, **kwargs)

            return wrapper

        @router.get("/test")
        def test_op(request):
            return {"ok": True}

        router.add_decorator(decorator, mode="view")

        # Apply twice - should be idempotent
        router._apply_decorators_to_operations()
        router._apply_decorators_to_operations()

        # Check decorator was only applied once
        for path_view in router.path_operations.values():
            for op in path_view.operations:
                assert len(op._applied_decorators) == 1


class TestBoundRouterOperationModeDecorator:
    """Test BoundRouter with operation mode decorators."""

    def test_operation_mode_decorator_in_bound_router(self):
        """Test that operation mode decorators work in BoundRouter."""
        router = Router()
        calls = []

        def op_decorator(func):
            def wrapper(*args, **kwargs):
                calls.append("operation")
                return func(*args, **kwargs)

            return wrapper

        @router.get("/test")
        def test_op(request):
            return {"ok": True}

        router.add_decorator(op_decorator, mode="operation")

        api = NinjaAPI(urls_namespace="op-mode-decorator-test")
        api.add_router("", router)

        client = TestClient(api)
        response = client.get("/test")
        assert response.status_code == 200
        assert "operation" in calls


class TestRouterAddRouterWithThrottle:
    """Test Router.add_router with throttle parameter."""

    def test_add_router_with_throttle(self):
        """Test adding a child router with throttle parameter."""
        from ninja.throttling import BaseThrottle

        class TestThrottle(BaseThrottle):
            def allow_request(self, request):
                return True

            def wait(self):
                return None

        parent = Router()
        child = Router()

        @child.get("/test")
        def test_op(request):
            return {"ok": True}

        parent.add_router("/child", child, throttle=TestThrottle())

        # Mount-level throttle must NOT be written onto the child template -
        # the template stays reusable (clean) across any other mounts.
        assert child.throttle is NOT_SET

        api = NinjaAPI(urls_namespace="throttle-add-router-test")
        api.add_router("", parent)
        _ = api.urls

        # ...but the throttle IS applied to this mount's bound operations.
        child_bound = next(b for b in api._get_bound_routers() if b.template is child)
        for path_view in child_bound.path_operations.values():
            for op in path_view.operations:
                assert len(op.throttle_objects) == 1

        client = TestClient(api)
        response = client.get("/child/test")
        assert response.status_code == 200


class TestDecorateViewMultipleCalls:
    """Test decorate_view called multiple times."""

    def test_decorate_view_multiple_decorators(self):
        """Test applying multiple view decorators to same operation."""
        from ninja.decorators import decorate_view

        router = Router()
        calls = []

        def decorator1(func):
            def wrapper(*args, **kwargs):
                calls.append("deco1")
                return func(*args, **kwargs)

            return wrapper

        def decorator2(func):
            def wrapper(*args, **kwargs):
                calls.append("deco2")
                return func(*args, **kwargs)

            return wrapper

        @router.get("/test")
        @decorate_view(decorator1)
        @decorate_view(decorator2)
        def test_op(request):
            return {"ok": True}

        api = NinjaAPI(urls_namespace="multi-decorate-view-test")
        api.add_router("", router)

        client = TestClient(api)
        response = client.get("/test")
        assert response.status_code == 200
        # Both decorators should be called
        assert "deco1" in calls
        assert "deco2" in calls


class _KeyAuth(APIKeyQuery):
    def __init__(self, secret):
        self.secret = secret
        super().__init__()

    def authenticate(self, request, key):
        if key == self.secret:
            return key


class _AllowThrottle:
    """Minimal throttle that always allows (avoids importing BaseThrottle twice)."""

    def allow_request(self, request):
        return True

    def wait(self):
        return None


class TestMountConfigIsolation:
    """
    Regression tests: mounting the SAME router template more than once must keep
    each mount's auth/throttle/tags fully isolated. The mount-level configuration
    must never be written back onto the shared Router template (which previously
    caused the last mount to override earlier mounts and produced unstable OpenAPI).
    """

    def test_reused_router_auth_isolated_between_parents(self):
        """Same child router under two parents: each mount keeps its own auth."""
        shared = Router()

        @shared.get("/ping")
        def ping(request):
            return request.auth

        parent_a = Router()
        parent_a.add_router("/s", shared, auth=_KeyAuth("aaa"))
        parent_b = Router()
        parent_b.add_router("/s", shared, auth=_KeyAuth("bbb"))

        api = NinjaAPI(urls_namespace="reuse-nested-auth")
        api.add_router("/a", parent_a)
        api.add_router("/b", parent_b)

        client = TestClient(api)
        # The second mount's auth must NOT drag the first mount off course.
        assert client.get("/a/s/ping?key=aaa").status_code == 200
        assert client.get("/a/s/ping?key=bbb").status_code == 401
        assert client.get("/b/s/ping?key=bbb").status_code == 200
        assert client.get("/b/s/ping?key=aaa").status_code == 401

        # The shared template is left pristine and stays reusable.
        assert shared.auth is NOT_SET

    def test_reused_router_tags_isolated_in_openapi(self):
        """Same child router under two parents: OpenAPI tags are per-mount + stable."""
        shared = Router()

        @shared.get("/thing")
        def thing(request):
            return {"ok": True}

        parent_a = Router()
        parent_a.add_router("/s", shared, tags=["alpha"])
        parent_b = Router()
        parent_b.add_router("/s", shared, tags=["beta"])

        api = NinjaAPI(urls_namespace="reuse-nested-tags")
        api.add_router("/a", parent_a)
        api.add_router("/b", parent_b)

        schema = api.get_openapi_schema(path_prefix="")
        assert schema["paths"]["/a/s/thing"]["get"]["tags"] == ["alpha"]
        assert schema["paths"]["/b/s/thing"]["get"]["tags"] == ["beta"]

        # Building the schema twice must yield identical tags (no order-dependent
        # mutation of shared state).
        schema2 = api.get_openapi_schema(path_prefix="")
        assert schema2["paths"]["/a/s/thing"]["get"]["tags"] == ["alpha"]
        assert schema2["paths"]["/b/s/thing"]["get"]["tags"] == ["beta"]

        assert shared.tags is None

    def test_same_router_mounted_twice_directly_isolated(self):
        """Same router mounted twice on one API with url_name_prefix + tags."""
        shared = Router()

        @shared.get("/items")
        def list_items(request):
            return [{"ok": True}]

        api = NinjaAPI(urls_namespace="multi-mount-combo")
        api.add_router("/admin", shared, tags=["admin"], url_name_prefix="admin")
        api.add_router("/public", shared, tags=["public"], url_name_prefix="public")

        client = TestClient(api)
        assert client.get("/admin/items").status_code == 200
        assert client.get("/public/items").status_code == 200

        # OpenAPI tags are per-mount and stable.
        schema = api.get_openapi_schema(path_prefix="")
        assert schema["paths"]["/admin/items"]["get"]["tags"] == ["admin"]
        assert schema["paths"]["/public/items"]["get"]["tags"] == ["public"]

        # url_name_prefix yields distinct, prefixed URL names per mount.
        names = set()
        for bound in api._get_bound_routers():
            if bound.template is shared:
                names.update(pattern.name for pattern in bound.urls_paths(bound.prefix))
        assert "admin_list_items" in names
        assert "public_list_items" in names

        assert shared.tags is None

    def test_nested_router_reused_with_url_name_prefix(self):
        """A parent containing a nested child, mounted twice with url_name_prefix."""
        leaf = Router()

        @leaf.get("/leaf")
        def leaf_op(request):
            return {"ok": True}

        branch = Router()

        @branch.get("/branch")
        def branch_op(request):
            return {"ok": True}

        branch.add_router("/deep", leaf)

        api = NinjaAPI(urls_namespace="nested-reuse-prefix")
        api.add_router("/x", branch, url_name_prefix="x")
        api.add_router("/y", branch, url_name_prefix="y")

        client = TestClient(api)
        # Every nested endpoint is reachable under both mounts.
        assert client.get("/x/branch").status_code == 200
        assert client.get("/x/deep/leaf").status_code == 200
        assert client.get("/y/branch").status_code == 200
        assert client.get("/y/deep/leaf").status_code == 200

        # url_name_prefix is applied to nested routers' operations too.
        names = set()
        for bound in api._get_bound_routers():
            for pattern in bound.urls_paths(bound.prefix):
                if pattern.name:
                    names.add(pattern.name)
        assert {"x_branch_op", "x_leaf_op", "y_branch_op", "y_leaf_op"} <= names

    def test_mount_config_does_not_leak_into_template(self):
        """Auth + throttle + tags passed to add_router stay off the template."""
        shared = Router()

        @shared.get("/z")
        def z(request):
            return {"ok": True}

        auth = _KeyAuth("zzz")
        throttle = _AllowThrottle()
        tags = ["zmount"]

        parent = Router()
        parent.add_router("/s", shared, auth=auth, throttle=throttle, tags=tags)

        api = NinjaAPI(urls_namespace="no-leak")
        api.add_router("/p", parent)
        _ = api.urls  # force the full build + freeze

        # Template is completely untouched.
        assert shared.auth is NOT_SET
        assert shared.throttle is NOT_SET
        assert shared.tags is None

        # The mount-level config lives on the mount record instead.
        prefix, mounted, m_auth, m_throttle, m_tags = parent._routers[0]
        assert prefix == "/s"
        assert mounted is shared
        assert m_auth is auth
        assert m_throttle is throttle
        assert m_tags == tags
