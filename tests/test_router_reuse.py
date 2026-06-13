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
from ninja.errors import ConfigError
from ninja.operation import Operation, PathView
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
        """Router.add_router() should accept Router instance."""
        parent = Router()
        child = Router()
        parent.add_router("/test", child)

        assert len(parent._routers) == 1
        entry = parent._routers[0]
        added_child = entry[1]
        mount_tags = entry[2]
        assert isinstance(added_child, Router)
        assert added_child is child
        assert mount_tags is None  # No tags specified in add_router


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

        # Verify throttle was set on child
        assert child.throttle is not None

        api = NinjaAPI(urls_namespace="throttle-add-router-test")
        api.add_router("", parent)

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


class TestNestedRouterReuseAcrossAPIs:
    """Test that nested routers work correctly when parent is mounted to multiple APIs."""

    def test_nested_router_reuse_response(self):
        """Nested child operations return correct responses on both API mounts."""
        from ninja import Schema
        from typing import List

        class Item(Schema):
            id: int
            name: str

        parent = Router(tags=["parent"])
        child = Router(tags=["child"])

        @child.get("/items", response=List[Item])
        def list_items(request):
            return [{"id": 1, "name": "nested"}]

        parent.add_router("/child", child)

        api1 = NinjaAPI(urls_namespace="nested-reuse-api1")
        api1.add_router("/v1", parent)

        api2 = NinjaAPI(urls_namespace="nested-reuse-api2")
        api2.add_router("/v2", parent)

        client1 = TestClient(api1)
        client2 = TestClient(api2)

        r1 = client1.get("/v1/child/items")
        r2 = client2.get("/v2/child/items")

        assert r1.status_code == 200
        assert r2.status_code == 200
        assert r1.json() == [{"id": 1, "name": "nested"}]
        assert r2.json() == [{"id": 1, "name": "nested"}]

    def test_nested_router_reuse_decorators(self):
        """Decorators on parent apply correctly to child routes on both mounts."""
        parent = Router()
        child = Router()
        calls = []

        def tracking_decorator(func):
            def wrapper(*args, **kwargs):
                calls.append("parent-deco")
                return func(*args, **kwargs)
            return wrapper

        parent.add_decorator(tracking_decorator, mode="operation")

        @child.get("/test")
        def child_op(request):
            return {"ok": True}

        parent.add_router("/child", child)

        api1 = NinjaAPI(urls_namespace="nested-deco-api1")
        api1.add_router("", parent)

        api2 = NinjaAPI(urls_namespace="nested-deco-api2")
        api2.add_router("", parent)

        client1 = TestClient(api1)
        client2 = TestClient(api2)

        calls.clear()
        r1 = client1.get("/child/test")
        assert r1.status_code == 200
        assert calls.count("parent-deco") == 1, f"Expected 1 call, got {calls}"

        calls.clear()
        r2 = client2.get("/child/test")
        assert r2.status_code == 200
        assert calls.count("parent-deco") == 1, f"Expected 1 call, got {calls}"


class TestChildAuthThrottleIsolation:
    """Test that add_router(auth=..., throttle=...) does NOT mutate child routers."""

    def test_add_router_auth_does_not_mutate_child(self):
        """Router.add_router(auth=X) should not change child.auth."""
        parent = Router()
        child = Router()

        def my_auth(request):
            return True

        original_child_auth = child.auth
        parent.add_router("/child", child, auth=my_auth)

        # child.auth must NOT be mutated
        assert child.auth is original_child_auth, (
            "add_router(auth=...) mutated child router's auth"
        )

    def test_add_router_throttle_does_not_mutate_child(self):
        """Router.add_router(throttle=X) should not change child.throttle."""
        from ninja.throttling import BaseThrottle

        class TestThrottle(BaseThrottle):
            def allow_request(self, request):
                return True
            def wait(self):
                return None

        parent = Router()
        child = Router()

        original_child_throttle = child.throttle
        parent.add_router("/child", child, throttle=TestThrottle())

        # child.throttle must NOT be mutated
        assert child.throttle is original_child_throttle, (
            "add_router(throttle=...) mutated child router's throttle"
        )

    def test_child_reuse_different_auth(self):
        """Same child mounted with different auth in different parents."""
        def auth_a(request):
            return "A"

        def auth_b(request):
            return "B"

        child = Router()

        @child.get("/whoami")
        def whoami(request):
            return {"auth": str(getattr(request, "auth", None))}

        parent_a = Router()
        parent_a.add_router("/child", child, auth=auth_a)

        parent_b = Router()
        parent_b.add_router("/child", child, auth=auth_b)

        api_a = NinjaAPI(urls_namespace="auth-iso-a")
        api_a.add_router("/a", parent_a)

        api_b = NinjaAPI(urls_namespace="auth-iso-b")
        api_b.add_router("/b", parent_b)

        # Verify bound operations have different auth
        bound_a = [b for b in api_a._get_bound_routers() if b.template is child][0]
        bound_b = [b for b in api_b._get_bound_routers() if b.template is child][0]

        for pv in bound_a.path_operations.values():
            for op in pv.operations:
                assert auth_a in op.auth_callbacks

        for pv in bound_b.path_operations.values():
            for op in pv.operations:
                assert auth_b in op.auth_callbacks

    def test_child_reuse_same_api_different_auth(self):
        """Same child mounted with different auth on same API via different parents."""
        def auth_admin(request):
            return "admin"

        def auth_public(request):
            return "public"

        child = Router()

        @child.get("/data")
        def get_data(request):
            return {"ok": True}

        parent_admin = Router()
        parent_admin.add_router("/child", child, auth=auth_admin)

        parent_public = Router()
        parent_public.add_router("/child", child, auth=auth_public)

        api = NinjaAPI(urls_namespace="same-api-auth-iso")
        api.add_router("/admin", parent_admin)
        api.add_router("/public", parent_public)

        # Both mounts should work
        client = TestClient(api)
        r1 = client.get("/admin/child/data")
        r2 = client.get("/public/child/data")
        assert r1.status_code == 200
        assert r2.status_code == 200


class TestRoutersTupleStability:
    """Test that Router._routers remains valid after multiple builds."""

    def test_routers_not_overwritten_after_api_urls(self):
        """Router._routers should remain in original format after api.urls."""
        parent = Router()
        child = Router()

        @child.get("/test")
        def test_op(request):
            return {"ok": True}

        parent.add_router("/child", child)

        # Store original _routers reference
        original_routers = parent._routers
        original_len = len(original_routers)

        api1 = NinjaAPI(urls_namespace="tuple-stability-1")
        api1.add_router("/v1", parent)
        _ = api1.urls  # triggers build + freeze

        # _routers should still be the same object with same format
        assert parent._routers is original_routers
        assert len(parent._routers) == original_len
        # Should still be usable (5-tuple format)
        entry = parent._routers[0]
        assert len(entry) == 5

    def test_build_routers_callable_multiple_times(self):
        """Router.build_routers() can be called multiple times safely."""
        parent = Router(tags=["p"])
        child = Router(tags=["c"])

        @child.get("/test")
        def test_op(request):
            return {"ok": True}

        parent.add_router("/child", child)

        # Call build_routers multiple times
        mounts1 = parent.build_routers("/v1")
        mounts2 = parent.build_routers("/v2")

        assert len(mounts1) == 2  # parent + child
        assert len(mounts2) == 2

        # Both should have correct prefixes
        assert mounts1[0].prefix == "/v1"
        assert mounts1[1].prefix == "v1/child"
        assert mounts2[0].prefix == "/v2"
        assert mounts2[1].prefix == "v2/child"


class TestUrlsPathsNonMutating:
    """Test that Router.urls_paths() does not mutate the template."""

    def test_urls_paths_does_not_apply_decorators_to_template(self):
        """Calling urls_paths() should not modify template operations."""
        router = Router()
        decorator_calls = []

        def tracking_decorator(func):
            def wrapper(*args, **kwargs):
                decorator_calls.append("called")
                return func(*args, **kwargs)
            return wrapper

        router.add_decorator(tracking_decorator, mode="operation")

        @router.get("/test")
        def test_op(request):
            return {"ok": True}

        # Generate URL patterns (consume the generator)
        patterns = list(router.urls_paths("/prefix"))
        assert len(patterns) == 1

        # Template operations should NOT have _applied_decorators tracking set
        # (that was the old mutating behavior)
        original_op = router.path_operations["/test"].operations[0]
        assert not hasattr(original_op, "_applied_decorators"), (
            "urls_paths() should not set _applied_decorators on template operations"
        )

        # Calling urls_paths again should work without double-applying decorators
        patterns2 = list(router.urls_paths("/prefix2"))
        assert len(patterns2) == 1

    def test_urls_paths_works_after_bound_router(self):
        """urls_paths() works correctly even after BoundRouter has been created."""
        router = Router()

        @router.get("/test")
        def test_op(request):
            return {"ok": True}

        # First, create a BoundRouter via api.urls
        api = NinjaAPI(urls_namespace="urls-after-bound")
        api.add_router("", router)
        _ = api.urls  # triggers binding + freeze

        # Now call urls_paths directly (backward compat)
        patterns = list(router.urls_paths("/direct"))
        assert len(patterns) == 1


class TestStreamingReuse:
    """Test streaming (SSE/JSONL) works correctly with router reuse."""

    def test_sse_reuse_different_apis(self):
        """SSE streaming works on both API mounts."""
        from ninja import Schema
        from ninja.streaming import SSE

        class Event(Schema):
            type: str
            data: str

        router = Router()

        @router.get("/events", response=SSE[Event])
        def stream_events(request):
            yield {"type": "msg", "data": "hello"}
            yield {"type": "msg", "data": "world"}

        api1 = NinjaAPI(urls_namespace="sse-api1")
        api1.add_router("/v1", router)

        api2 = NinjaAPI(urls_namespace="sse-api2")
        api2.add_router("/v2", router)

        client1 = TestClient(api1)
        client2 = TestClient(api2)

        r1 = client1.get("/v1/events")
        r2 = client2.get("/v2/events")

        assert r1.status_code == 200
        assert r2.status_code == 200
        assert "text/event-stream" in r1.headers.get("Content-Type", "")
        assert "text/event-stream" in r2.headers.get("Content-Type", "")

    def test_streaming_reuse_same_api(self):
        """Streaming works when router is mounted twice on same API."""
        from ninja import Schema
        from ninja.streaming import SSE

        class Item(Schema):
            id: int

        router = Router()

        @router.get("/items", response=SSE[Item])
        def stream_items(request):
            yield {"id": 1}

        api = NinjaAPI(urls_namespace="sse-same-api")
        api.add_router("/a", router, url_name_prefix="a")
        api.add_router("/b", router, url_name_prefix="b")

        client = TestClient(api)

        r1 = client.get("/a/items")
        r2 = client.get("/b/items")

        assert r1.status_code == 200
        assert r2.status_code == 200


class TestResponseModelsReuse:
    """Test response models work correctly with router reuse."""

    def test_typed_response_reuse(self):
        """Typed responses work correctly on both mounts."""
        from ninja import Schema
        from typing import List

        class Item(Schema):
            id: int
            name: str

        router = Router()

        @router.get("/items", response=List[Item])
        def list_items(request):
            return [{"id": 1, "name": "test"}]

        api1 = NinjaAPI(urls_namespace="typed-resp-api1")
        api1.add_router("", router)

        api2 = NinjaAPI(urls_namespace="typed-resp-api2")
        api2.add_router("", router)

        client1 = TestClient(api1)
        client2 = TestClient(api2)

        r1 = client1.get("/items")
        r2 = client2.get("/items")

        assert r1.status_code == 200
        assert r2.status_code == 200
        assert r1.json() == [{"id": 1, "name": "test"}]
        assert r2.json() == [{"id": 1, "name": "test"}]

    def test_multiple_status_codes_reuse(self):
        """Multiple response status codes work on both mounts."""
        from ninja import Schema

        class Item(Schema):
            id: int

        router = Router()

        @router.get("/item", response={200: Item, 404: dict})
        def get_item(request):
            return {"id": 42}

        api = NinjaAPI(urls_namespace="multi-status-reuse")
        api.add_router("/a", router, url_name_prefix="a")
        api.add_router("/b", router, url_name_prefix="b")

        client = TestClient(api)

        r1 = client.get("/a/item")
        r2 = client.get("/b/item")

        assert r1.status_code == 200
        assert r2.status_code == 200
        assert r1.json() == {"id": 42}
        assert r2.json() == {"id": 42}


class TestRouterDefaultsReuse:
    """Test router-level serialization defaults work with reuse."""

    def test_exclude_none_reuse(self):
        """Router-level exclude_none works on both mounts."""
        from typing import Optional
        from ninja import Schema

        router = Router(exclude_none=True)

        class ResponseModel(Schema):
            id: int
            name: Optional[str] = None

        @router.get("/test", response=ResponseModel)
        def test_op(request):
            return {"id": 1}  # name defaults to None

        api1 = NinjaAPI(urls_namespace="excl-none-api1")
        api1.add_router("", router)

        api2 = NinjaAPI(urls_namespace="excl-none-api2")
        api2.add_router("", router)

        client1 = TestClient(api1)
        client2 = TestClient(api2)

        r1 = client1.get("/test")
        r2 = client2.get("/test")

        assert r1.status_code == 200
        assert r2.status_code == 200
        assert "name" not in r1.json(), f"api1 should exclude None: {r1.json()}"
        assert "name" not in r2.json(), f"api2 should exclude None: {r2.json()}"


class TestOpenAPISchemaReuse:
    """Test OpenAPI schema generation with router reuse."""

    def test_openapi_schema_both_mounts(self):
        """OpenAPI schema should include endpoints from both mounts."""
        from ninja import Schema
        from typing import List

        class Item(Schema):
            id: int

        router = Router(tags=["shared"])

        @router.get("/items", response=List[Item])
        def list_items(request):
            return []

        api1 = NinjaAPI(urls_namespace="schema-reuse-1")
        api1.add_router("/v1", router)

        api2 = NinjaAPI(urls_namespace="schema-reuse-2")
        api2.add_router("/v2", router)

        schema1 = api1.get_openapi_schema(path_prefix="")
        schema2 = api2.get_openapi_schema(path_prefix="")

        assert "/v1/items" in schema1["paths"]
        assert "/v2/items" in schema2["paths"]

        # Verify response schema is present in both
        resp1 = schema1["paths"]["/v1/items"]["get"]["responses"]
        resp2 = schema2["paths"]["/v2/items"]["get"]["responses"]
        assert 200 in resp1
        assert 200 in resp2
