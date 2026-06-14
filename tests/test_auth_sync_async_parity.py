"""
Parity tests asserting the sync and async auth chains behave identically.

Both ``Operation`` (sync) and ``AsyncOperation`` (async) now share a single
authentication contract and differ only in how one callback is invoked. These
tests pin that the two paths agree byte-for-byte on the response *and* on how
many times a callback runs.

Note on the comparison technique: the sync ``TestClient`` is invoked through
``sync_to_async`` so it runs the way ASGI actually runs a sync operation
(``PathView._async_view`` wraps ``operation.run`` in ``sync_to_async``). Calling
the sync client directly inside an ``asyncio`` test would raise
"cannot use AsyncToSync in the same thread as a running event loop".
"""

import pytest
from asgiref.sync import sync_to_async

from ninja import NinjaAPI
from ninja.security import HttpBearer
from ninja.testing import TestAsyncClient, TestClient


def _make_clients(auth):
    """Expose the *same* auth on a sync and an async endpoint of one API."""
    api = NinjaAPI()

    @api.get("/sync", auth=auth)
    def sync_view(request):
        return {"auth": request.auth}

    @api.get("/async", auth=auth)
    async def async_view(request):
        return {"auth": request.auth}

    return TestClient(api), TestAsyncClient(api)


@pytest.mark.asyncio
async def test_parity_async_callback_invoked_exactly_once():
    # The core of the fix: an async callback used to be invoked twice in the
    # sync path (the first, un-awaited coroutine was discarded). It must run
    # exactly once, with the same result as the async path.
    invocations = []

    async def auth(request):
        invocations.append(1)
        return "user" if request.GET.get("key") == "secret" else None

    sync_client, async_client = _make_clients(auth)

    invocations.clear()
    sync_res = await sync_to_async(sync_client.get)("/sync?key=secret")
    sync_calls = len(invocations)

    invocations.clear()
    async_res = await async_client.get("/async?key=secret")
    async_calls = len(invocations)

    assert sync_res.status_code == async_res.status_code == 200
    assert sync_res.json() == async_res.json() == {"auth": "user"}
    assert sync_calls == 1, "sync path must invoke the async callback exactly once"
    assert async_calls == 1


@pytest.mark.asyncio
async def test_parity_httpbearer_async_authenticate_no_double_call():
    # HttpBearer.__call__ is sync but returns a coroutine when authenticate is
    # async. The old sync path called __call__ twice (re-running header parsing
    # / CSRF / _get_key). Assert __call__ -> authenticate runs once on both.
    invocations = []

    class BearerAuth(HttpBearer):
        async def authenticate(self, request, token):
            invocations.append(1)
            return token if token == "secret" else None

    sync_client, async_client = _make_clients(BearerAuth())
    headers = {"Authorization": "Bearer secret"}

    invocations.clear()
    sync_res = await sync_to_async(sync_client.get)("/sync", headers=headers)
    sync_calls = len(invocations)

    invocations.clear()
    async_res = await async_client.get("/async", headers=headers)
    async_calls = len(invocations)

    assert sync_res.status_code == async_res.status_code == 200
    assert sync_res.json() == async_res.json() == {"auth": "secret"}
    assert sync_calls == 1, "HttpBearer authenticate must run once in the sync path"
    assert async_calls == 1


@pytest.mark.asyncio
async def test_parity_unauthorized():
    async def auth(request):
        return None

    sync_client, async_client = _make_clients(auth)

    sync_res = await sync_to_async(sync_client.get)("/sync")
    async_res = await async_client.get("/async")

    assert sync_res.status_code == async_res.status_code == 401
    assert sync_res.json() == async_res.json() == {"detail": "Unauthorized"}


@pytest.mark.asyncio
async def test_parity_exception_handler_alignment():
    # An exception raised inside an async callback must reach the same exception
    # handler and produce the same response in both paths.
    class Boom(Exception):
        pass

    async def auth(request):
        raise Boom()

    api = NinjaAPI()

    @api.exception_handler(Boom)
    def handle_boom(request, exc):
        return api.create_response(request, {"boom": True}, status=418)

    @api.get("/sync", auth=auth)
    def sync_view(request):
        return {"auth": request.auth}

    @api.get("/async", auth=auth)
    async def async_view(request):
        return {"auth": request.auth}

    sync_client, async_client = TestClient(api), TestAsyncClient(api)

    sync_res = await sync_to_async(sync_client.get)("/sync")
    async_res = await async_client.get("/async")

    assert sync_res.status_code == async_res.status_code == 418
    assert sync_res.json() == async_res.json() == {"boom": True}


@pytest.mark.asyncio
async def test_parity_multi_auth_short_circuit_order():
    # A mixed sync/async callback chain must short-circuit in the same order and
    # bind the first truthy result identically in both paths.
    order = []

    def auth_sync_none(request):
        order.append("sync_none")
        return None

    async def auth_async_none(request):
        order.append("async_none")
        return None

    async def auth_async_ok(request):
        order.append("async_ok")
        return request.GET.get("key")

    auth = [auth_sync_none, auth_async_none, auth_async_ok]
    sync_client, async_client = _make_clients(auth)

    order.clear()
    sync_res = await sync_to_async(sync_client.get)("/sync?key=secret")
    sync_order = list(order)

    order.clear()
    async_res = await async_client.get("/async?key=secret")
    async_order = list(order)

    assert sync_res.status_code == async_res.status_code == 200
    assert sync_res.json() == async_res.json() == {"auth": "secret"}
    assert sync_order == async_order == ["sync_none", "async_none", "async_ok"]
