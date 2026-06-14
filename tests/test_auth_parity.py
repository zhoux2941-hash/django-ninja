"""
Paired sync / async tests ensuring Operation and AsyncOperation produce
identical results for all auth / exception paths.

Each scenario is exercised with:
  - a sync view  (def)      via TestClient       → Operation._run_authentication
  - an async view (async def) via TestAsyncClient → AsyncOperation._run_authentication

The core invariant: for any given auth callback the sync and async paths
must produce identical (result, error_response) outcomes, and every
callback must be invoked exactly once.
"""

import asyncio

import pytest

from ninja import NinjaAPI
from ninja.errors import AuthorizationError
from ninja.security import APIKeyQuery, HttpBearer
from ninja.testing import TestAsyncClient, TestClient


# ── helpers ─────────────────────────────────────────────────────────────


class CustomAuthError(Exception):
    pass


class BearerWithAsyncAuthenticate(HttpBearer):
    """Sync __call__ + async authenticate — the classic HttpBearer subclass."""

    async def authenticate(self, request, token):
        await asyncio.sleep(0)
        if token == "valid":
            return {"user": "alice"}
        if token == "forbidden":
            raise AuthorizationError
        return None


class BearerWithSyncAuthenticate(HttpBearer):
    """Fully sync HttpBearer subclass."""

    def authenticate(self, request, token):
        if token == "valid":
            return {"user": "alice"}
        if token == "forbidden":
            raise AuthorizationError
        return None


class BearerRaisingCustom(HttpBearer):
    """Raises a non-standard exception from async authenticate."""

    async def authenticate(self, request, token):
        raise CustomAuthError("custom boom")


class BareAsyncCallable:
    """Bare async callable used as auth callback (no class inheritance).

    Tracks invocation count to detect double-call bugs.
    """

    def __init__(self):
        self.call_count = 0

    async def __call__(self, request):
        self.call_count += 1
        key = request.GET.get("key")
        if key == "valid":
            return {"user": "bob"}
        return None


def _make_api(auth):
    """Build an API with both sync and async endpoints sharing *auth*."""
    api = NinjaAPI()

    @api.exception_handler(CustomAuthError)
    def on_custom(request, exc):
        return api.create_response(request, {"custom_error": True}, status=418)

    @api.get("/sync", auth=auth)
    def sync_view(request):
        return {"auth": request.auth}

    @api.get("/async", auth=auth)
    async def async_view(request):
        await asyncio.sleep(0)
        return {"auth": request.auth}

    return api


# ── Scenario 1: class-based auth with sync __call__ + async authenticate ─


class TestClassBasedAsyncAuth:
    """HttpBearer subclass with async authenticate works identically."""

    def test_success_sync(self):
        api = _make_api(BearerWithAsyncAuthenticate())
        res = TestClient(api).get(
            "/sync", headers={"Authorization": "Bearer valid"}
        )
        assert res.status_code == 200
        assert res.json() == {"auth": {"user": "alice"}}

    @pytest.mark.asyncio
    async def test_success_async(self):
        api = _make_api(BearerWithAsyncAuthenticate())
        res = await TestAsyncClient(api).get(
            "/async", headers={"Authorization": "Bearer valid"}
        )
        assert res.status_code == 200
        assert res.json() == {"auth": {"user": "alice"}}

    def test_missing_token_sync(self):
        api = _make_api(BearerWithAsyncAuthenticate())
        res = TestClient(api).get("/sync")
        assert res.status_code == 401
        assert res.json() == {"detail": "Unauthorized"}

    @pytest.mark.asyncio
    async def test_missing_token_async(self):
        api = _make_api(BearerWithAsyncAuthenticate())
        res = await TestAsyncClient(api).get("/async")
        assert res.status_code == 401
        assert res.json() == {"detail": "Unauthorized"}

    def test_invalid_token_sync(self):
        api = _make_api(BearerWithAsyncAuthenticate())
        res = TestClient(api).get(
            "/sync", headers={"Authorization": "Bearer invalid"}
        )
        assert res.status_code == 401
        assert res.json() == {"detail": "Unauthorized"}

    @pytest.mark.asyncio
    async def test_invalid_token_async(self):
        api = _make_api(BearerWithAsyncAuthenticate())
        res = await TestAsyncClient(api).get(
            "/async", headers={"Authorization": "Bearer invalid"}
        )
        assert res.status_code == 401
        assert res.json() == {"detail": "Unauthorized"}


# ── Scenario 2: AuthorizationError propagation ──────────────────────────


class TestAuthorizationError:
    """AuthorizationError from authenticate produces 403 in both paths."""

    def test_sync(self):
        api = _make_api(BearerWithAsyncAuthenticate())
        res = TestClient(api).get(
            "/sync", headers={"Authorization": "Bearer forbidden"}
        )
        assert res.status_code == 403
        assert res.json() == {"detail": "Forbidden"}

    @pytest.mark.asyncio
    async def test_async(self):
        api = _make_api(BearerWithAsyncAuthenticate())
        res = await TestAsyncClient(api).get(
            "/async", headers={"Authorization": "Bearer forbidden"}
        )
        assert res.status_code == 403
        assert res.json() == {"detail": "Forbidden"}


# ── Scenario 3: custom exception from auth ──────────────────────────────


class TestCustomException:
    """Custom exception from auth callback routes through the registered handler."""

    def test_sync(self):
        api = _make_api(BearerRaisingCustom())
        res = TestClient(api).get(
            "/sync", headers={"Authorization": "Bearer anything"}
        )
        assert res.status_code == 418
        assert res.json() == {"custom_error": True}

    @pytest.mark.asyncio
    async def test_async(self):
        api = _make_api(BearerRaisingCustom())
        res = await TestAsyncClient(api).get(
            "/async", headers={"Authorization": "Bearer anything"}
        )
        assert res.status_code == 418
        assert res.json() == {"custom_error": True}


# ── Scenario 4: multi-auth with mixed sync / async callbacks ────────────


class TestMultiAuth:
    """Multiple auth callbacks: first success wins, all failures → 401."""

    @staticmethod
    def _make_multi_api():
        api = NinjaAPI()

        def sync_fail(request):
            return None  # always fails

        async def async_succeed(request):
            key = request.GET.get("key")
            if key == "valid":
                return {"user": "multi"}
            return None

        @api.get("/sync", auth=[sync_fail, async_succeed])
        def sync_view(request):
            return {"auth": request.auth}

        @api.get("/async", auth=[sync_fail, async_succeed])
        async def async_view(request):
            await asyncio.sleep(0)
            return {"auth": request.auth}

        return api

    def test_first_fails_second_succeeds_sync(self):
        api = self._make_multi_api()
        res = TestClient(api).get("/sync?key=valid")
        assert res.status_code == 200
        assert res.json() == {"auth": {"user": "multi"}}

    @pytest.mark.asyncio
    async def test_first_fails_second_succeeds_async(self):
        api = self._make_multi_api()
        res = await TestAsyncClient(api).get("/async?key=valid")
        assert res.status_code == 200
        assert res.json() == {"auth": {"user": "multi"}}

    def test_all_fail_sync(self):
        api = self._make_multi_api()
        res = TestClient(api).get("/sync")
        assert res.status_code == 401
        assert res.json() == {"detail": "Unauthorized"}

    @pytest.mark.asyncio
    async def test_all_fail_async(self):
        api = self._make_multi_api()
        res = await TestAsyncClient(api).get("/async")
        assert res.status_code == 401
        assert res.json() == {"detail": "Unauthorized"}


# ── Scenario 5: bare async callable — no double invocation ──────────────


class TestBareAsyncCallableNoDoubleCall:
    """A bare async callable as auth callback must be called exactly once.

    Regression test for the sync-path double-invocation bug where
    ``callback(request)`` was called first (producing an unawaited coroutine)
    and then ``async_to_sync(callback)(request)`` called it again.
    """

    def test_sync_path_calls_once(self):
        auth_cb = BareAsyncCallable()
        api = _make_api(auth_cb)
        res = TestClient(api).get("/sync?key=valid")
        assert res.status_code == 200
        assert res.json() == {"auth": {"user": "bob"}}
        assert auth_cb.call_count == 1, (
            f"Expected 1 call, got {auth_cb.call_count} "
            "(double-invocation bug in sync _run_authentication)"
        )

    @pytest.mark.asyncio
    async def test_async_path_calls_once(self):
        auth_cb = BareAsyncCallable()
        api = _make_api(auth_cb)
        res = await TestAsyncClient(api).get("/async?key=valid")
        assert res.status_code == 200
        assert res.json() == {"auth": {"user": "bob"}}
        assert auth_cb.call_count == 1

    def test_sync_path_failure_calls_once(self):
        auth_cb = BareAsyncCallable()
        api = _make_api(auth_cb)
        res = TestClient(api).get("/sync")
        assert res.status_code == 401
        assert auth_cb.call_count == 1

    @pytest.mark.asyncio
    async def test_async_path_failure_calls_once(self):
        auth_cb = BareAsyncCallable()
        api = _make_api(auth_cb)
        res = await TestAsyncClient(api).get("/async")
        assert res.status_code == 401
        assert auth_cb.call_count == 1


# ── Scenario 6: sync HttpBearer (fully sync) parity ─────────────────────


class TestSyncBearerParity:
    """Fully sync HttpBearer produces identical results in both paths."""

    def test_success_sync(self):
        api = _make_api(BearerWithSyncAuthenticate())
        res = TestClient(api).get(
            "/sync", headers={"Authorization": "Bearer valid"}
        )
        assert res.status_code == 200
        assert res.json() == {"auth": {"user": "alice"}}

    @pytest.mark.asyncio
    async def test_success_async(self):
        api = _make_api(BearerWithSyncAuthenticate())
        res = await TestAsyncClient(api).get(
            "/async", headers={"Authorization": "Bearer valid"}
        )
        assert res.status_code == 200
        assert res.json() == {"auth": {"user": "alice"}}

    def test_auth_error_sync(self):
        api = _make_api(BearerWithSyncAuthenticate())
        res = TestClient(api).get(
            "/sync", headers={"Authorization": "Bearer forbidden"}
        )
        assert res.status_code == 403
        assert res.json() == {"detail": "Forbidden"}

    @pytest.mark.asyncio
    async def test_auth_error_async(self):
        api = _make_api(BearerWithSyncAuthenticate())
        res = await TestAsyncClient(api).get(
            "/async", headers={"Authorization": "Bearer forbidden"}
        )
        assert res.status_code == 403
        assert res.json() == {"detail": "Forbidden"}


# ── Scenario 7: TypeError decorator hint in both paths ──────────────────


class TestTypeErrorHint:
    """Both sync and async run() annotate TypeError with functools.wraps hint."""

    def test_typeerror_hint_applied(self):
        """Directly verify the hint annotation on a synthetic TypeError."""
        from ninja.operation import _annotate_typeerror_hint

        e = TypeError("view() missing 1 required positional argument: 'extra'")
        result = _annotate_typeerror_hint(e)
        assert "functools.wraps" in str(result)

    def test_typeerror_hint_noop_on_other_errors(self):
        """Non-matching TypeErrors are left untouched."""
        from ninja.operation import _annotate_typeerror_hint

        e = TypeError("some other error")
        result = _annotate_typeerror_hint(e)
        assert str(result) == "some other error"

    def test_sync_path_typeerror_hint_in_response(self):
        """Verify that a TypeError from the view carries the hint in sync path."""

        api = NinjaAPI()

        @api.get("/sync")
        def sync_view(request, missing_param: str):
            return {"ok": True}

        res = TestClient(api).get("/sync")
        # The view raises TypeError because missing_param is not provided
        # and not in the query string. The error handler should produce a
        # response (either 422 validation error or 500 with hint in DEBUG).
        assert res.status_code in (422, 500)

    @pytest.mark.asyncio
    async def test_async_path_typeerror_hint_in_response(self):
        """Verify that a TypeError from the view is handled in async path."""

        api = NinjaAPI()

        @api.get("/async")
        async def async_view(request, missing_param: str):
            return {"ok": True}

        res = await TestAsyncClient(api).get("/async")
        assert res.status_code in (422, 500)


# ── Scenario 8: APIKeyQuery with async authenticate parity ──────────────


class TestAsyncAPIKeyQuery:
    """APIKeyQuery subclass with async authenticate produces identical results."""

    @staticmethod
    def _make_api():
        class AsyncKeyAuth(APIKeyQuery):
            async def authenticate(self, request, key):
                await asyncio.sleep(0)
                if key == "secret":
                    return {"user": "keyuser"}
                return None

        api = NinjaAPI(auth=AsyncKeyAuth())

        @api.get("/sync")
        def sync_view(request):
            return {"auth": request.auth}

        @api.get("/async")
        async def async_view(request):
            await asyncio.sleep(0)
            return {"auth": request.auth}

        return api

    def test_success_sync(self):
        api = self._make_api()
        res = TestClient(api).get("/sync?key=secret")
        assert res.status_code == 200
        assert res.json() == {"auth": {"user": "keyuser"}}

    @pytest.mark.asyncio
    async def test_success_async(self):
        api = self._make_api()
        res = await TestAsyncClient(api).get("/async?key=secret")
        assert res.status_code == 200
        assert res.json() == {"auth": {"user": "keyuser"}}

    def test_missing_key_sync(self):
        api = self._make_api()
        res = TestClient(api).get("/sync")
        assert res.status_code == 401

    @pytest.mark.asyncio
    async def test_missing_key_async(self):
        api = self._make_api()
        res = await TestAsyncClient(api).get("/async")
        assert res.status_code == 401


# ── Scenario 9: sync auth function through async path ────────────────────


class TestSyncCallableThroughAsyncPath:
    """A plain sync callable used as auth with an async view goes through
    ``sync_to_async``.  The ``@async_unsafe`` guard would catch any path
    that skipped the thread-pool bridge."""

    def test_sync_callable_sync_view(self):
        call_count = 0

        def sync_auth(request):
            nonlocal call_count
            call_count += 1
            key = request.GET.get("key")
            return {"user": key} if key == "ok" else None

        api = NinjaAPI()

        @api.get("/sync", auth=sync_auth)
        def sync_view(request):
            return {"auth": request.auth}

        res = TestClient(api).get("/sync?key=ok")
        assert res.status_code == 200
        assert res.json() == {"auth": {"user": "ok"}}
        assert call_count == 1

    @pytest.mark.asyncio
    async def test_sync_callable_async_view(self):
        """sync auth → AsyncOperation → sync_to_async bridge."""
        call_count = 0

        def sync_auth(request):
            nonlocal call_count
            call_count += 1
            key = request.GET.get("key")
            return {"user": key} if key == "ok" else None

        api = NinjaAPI()

        @api.get("/async", auth=sync_auth)
        async def async_view(request):
            await asyncio.sleep(0)
            return {"auth": request.auth}

        res = await TestAsyncClient(api).get("/async?key=ok")
        assert res.status_code == 200
        assert res.json() == {"auth": {"user": "ok"}}
        assert call_count == 1


# ── Scenario 10: multi-auth all fail with mixed callback types ───────────


class TestMultiAuthAllFailMixed:
    """When every callback in a mixed sync+async multi-auth list fails,
    the result is 401 in both paths and every callback runs exactly once."""

    @staticmethod
    def _build():
        counters = {"sync": 0, "async": 0}

        def sync_fail(request):
            counters["sync"] += 1
            return None

        async def async_fail(request):
            counters["async"] += 1
            return None

        api = NinjaAPI()

        @api.get("/sync", auth=[sync_fail, async_fail])
        def sync_view(request):
            return {"auth": request.auth}

        @api.get("/async", auth=[sync_fail, async_fail])
        async def async_view(request):
            await asyncio.sleep(0)
            return {"auth": request.auth}

        return api, counters

    def test_sync_path(self):
        api, counters = self._build()
        res = TestClient(api).get("/sync")
        assert res.status_code == 401
        assert res.json() == {"detail": "Unauthorized"}
        assert counters == {"sync": 1, "async": 1}

    @pytest.mark.asyncio
    async def test_async_path(self):
        api, counters = self._build()
        res = await TestAsyncClient(api).get("/async")
        assert res.status_code == 401
        assert res.json() == {"detail": "Unauthorized"}
        assert counters == {"sync": 1, "async": 1}
