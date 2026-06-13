import inspect
from json import dumps as json_dumps
from json import loads as json_loads
from typing import Any, Callable, Dict, List, Optional, Tuple, Union
from unittest.mock import Mock
from urllib.parse import urljoin

from django.http import QueryDict, StreamingHttpResponse
from django.http.request import HttpRequest
from django.test import RequestFactory
from django.test.client import BOUNDARY, MULTIPART_CONTENT, encode_multipart
from django.utils.datastructures import MultiValueDict

from ninja import NinjaAPI, Router
from ninja.responses import NinjaJSONEncoder
from ninja.responses import Response as HttpResponse


def build_absolute_uri(location: Optional[str] = None) -> str:
    base = "http://testlocation/"

    if location:
        base = urljoin(base, location)

    return base


# TODO: this should be changed
# maybe add here urlconf object and add urls from here
class NinjaClientBase:
    __test__ = False  # <- skip pytest

    def __init__(
        self,
        router_or_app: Union[NinjaAPI, Router],
        headers: Optional[Dict[str, str]] = None,
        COOKIES: Optional[Dict[str, str]] = None,
    ) -> None:
        self.headers = headers or {}
        self.cookies = COOKIES or {}
        self.router_or_app = router_or_app

    def get(
        self, path: str, data: Optional[Dict] = None, **request_params: Any
    ) -> "NinjaResponse":
        return self.request("GET", path, data, **request_params)

    def post(
        self,
        path: str,
        data: Optional[Dict] = None,
        json: Any = None,
        **request_params: Any,
    ) -> "NinjaResponse":
        return self.request("POST", path, data, json, **request_params)

    def patch(
        self,
        path: str,
        data: Optional[Dict] = None,
        json: Any = None,
        **request_params: Any,
    ) -> "NinjaResponse":
        return self.request("PATCH", path, data, json, **request_params)

    def put(
        self,
        path: str,
        data: Optional[Dict] = None,
        json: Any = None,
        **request_params: Any,
    ) -> "NinjaResponse":
        return self.request("PUT", path, data, json, **request_params)

    def delete(
        self,
        path: str,
        data: Optional[Dict] = None,
        json: Any = None,
        **request_params: Any,
    ) -> "NinjaResponse":
        return self.request("DELETE", path, data, json, **request_params)

    def _prepare_request(
        self,
        method: str,
        path: str,
        data: Optional[Dict] = None,
        json: Any = None,
        **request_params: Any,
    ) -> Tuple[Callable, HttpRequest, Dict]:
        if json is not None:
            request_params["body"] = json_dumps(json, cls=NinjaJSONEncoder)
        if data is None:
            data = {}
        if self.headers or request_params.get("headers"):
            request_params["headers"] = {
                **self.headers,
                **request_params.get("headers", {}),
            }
        if self.cookies or request_params.get("COOKIES"):
            request_params["COOKIES"] = {
                **self.cookies,
                **request_params.get("COOKIES", {}),
            }
        return self._resolve(method, path, data, request_params)

    def request(
        self,
        method: str,
        path: str,
        data: Optional[Dict] = None,
        json: Any = None,
        **request_params: Any,
    ) -> "NinjaResponse":
        func, request, kwargs = self._prepare_request(
            method, path, data, json, **request_params
        )
        return self._call(func, request, kwargs)  # type: ignore

    @property
    def urls(self) -> List:
        if not hasattr(self, "_urls_cache"):
            self._urls_cache: List
            if isinstance(self.router_or_app, NinjaAPI):
                self._urls_cache = self.router_or_app.urls[0]
            else:
                # Create temporary API without mutating router
                # Unique namespace prevents registry conflicts
                api = NinjaAPI(urls_namespace=f"test-{id(self)}")
                api.add_router("", self.router_or_app)
                self._urls_cache = api.urls[0]
        return self._urls_cache

    def _resolve(
        self, method: str, path: str, data: Dict, request_params: Any
    ) -> Tuple[Callable, HttpRequest, Dict]:
        url_path = path.split("?")[0].lstrip("/")
        for url in self.urls:
            match = url.resolve(url_path)
            if match:
                request = self._build_request(method, path, data, request_params)
                request.resolver_match = match
                return match.func, request, match.kwargs
        raise Exception(f'Cannot resolve "{path}"')

    def _build_request(
        self, method: str, path: str, data: Dict, request_params: Any
    ) -> HttpRequest:
        # Build the request envelope through Django's own request-construction
        # path (RequestFactory) so META, headers, content_type, body, encoding and
        # scheme match a real WSGIRequest. ninja-specific extras are layered on top.
        headers: Dict[str, str] = dict(request_params.pop("headers", {}))
        cookies: Dict[str, str] = request_params.pop("COOKIES", {})
        meta_override: Dict[str, Any] = request_params.pop("META", {})
        files_override = request_params.pop("FILES", None)
        query_params = request_params.pop("query_params", None)
        content_type: Optional[str] = request_params.pop("content_type", None)
        has_body = "body" in request_params
        explicit_body = request_params.pop("body", None)
        has_user = "user" in request_params
        user = request_params.pop("user", None)

        # --- path + query string ---
        if "?" in path:
            path_only, query_string = path.split("?", 1)
        else:
            path_only, query_string = path, ""
            if query_params:
                qd = QueryDict(mutable=True)
                for k, v in query_params.items():
                    if isinstance(v, list):
                        for item in v:
                            qd.appendlist(k, item)
                    else:
                        qd[k] = v
                query_string = qd.urlencode()
        full_path = f"{path_only}?{query_string}" if query_string else path_only

        # --- Content-Type is special-cased by Django (META["CONTENT_TYPE"]) ---
        for hkey in list(headers):
            if hkey.lower() == "content-type":
                if content_type is None:
                    content_type = headers[hkey]
                headers.pop(hkey)

        # --- body + content type ---
        form_post: Optional[QueryDict] = None
        body_bytes: Optional[Union[str, bytes]] = None
        if has_body:
            body_bytes = explicit_body
            if content_type is None:
                content_type = "application/json"
        elif isinstance(data, (str, bytes)):
            body_bytes = data
            if content_type is None:
                content_type = "application/octet-stream"
        elif isinstance(data, QueryDict) and data:
            form_post = data
            body_bytes = encode_multipart(BOUNDARY, data)
            if content_type is None:
                content_type = MULTIPART_CONTENT
        elif isinstance(data, dict) and data:
            form_post = QueryDict(mutable=True)
            for k, v in data.items():
                if isinstance(v, (list, tuple)):
                    for item in v:
                        form_post.appendlist(k, item)
                else:
                    form_post[k] = v
            body_bytes = encode_multipart(BOUNDARY, form_post)
            if content_type is None:
                content_type = MULTIPART_CONTENT

        if isinstance(body_bytes, str):
            body_bytes = body_bytes.encode("utf-8")

        # --- construct the genuine request ---
        factory = RequestFactory()
        if body_bytes is not None:
            request = factory.generic(
                method,
                full_path,
                data=body_bytes,
                content_type=content_type,
                headers=headers,
            )
        else:
            request = factory.generic(method, full_path, headers=headers)

        # --- POST / FILES: set the backing attrs so the lazy stream parser never
        # runs (FILES has no public setter; this also avoids RawPostDataException) ---
        if form_post is not None:
            request._post = form_post  # type: ignore[attr-defined]
            request._files = MultiValueDict()  # type: ignore[attr-defined]
        if files_override is not None:
            if isinstance(files_override, MultiValueDict):
                request._files = files_override  # type: ignore[attr-defined]
            else:
                mvd: MultiValueDict = MultiValueDict()
                for k, v in files_override.items():
                    if isinstance(v, (list, tuple)):
                        mvd.setlist(k, list(v))
                    else:
                        mvd.appendlist(k, v)
                request._files = mvd  # type: ignore[attr-defined]
            if not hasattr(request, "_post"):
                request._post = QueryDict()  # type: ignore[attr-defined]

        # --- META overrides (e.g. REMOTE_ADDR for ip-based auth/throttling) ---
        if meta_override:
            request.META.update(meta_override)

        # --- ninja extras ---
        # RequestFactory always injects an (often empty) HTTP_COOKIE; keep the
        # Cookie header consistent with the supplied cookies (and absent if none).
        request.COOKIES = dict(cookies)
        if cookies:
            request.META["HTTP_COOKIE"] = "; ".join(
                f"{k}={v}" for k, v in cookies.items()
            )
        else:
            request.META.pop("HTTP_COOKIE", None)
        request.__dict__.pop("headers", None)  # rebuild headers from updated META
        request._dont_enforce_csrf_checks = True  # type: ignore[attr-defined]
        request.build_absolute_uri = build_absolute_uri  # type: ignore[method-assign]
        request.auth = None  # type: ignore[attr-defined]
        request.session = {}  # type: ignore[assignment]

        if has_user:
            request.user = user
        else:
            request.user = Mock()
            request.user.is_authenticated = False
            request.user.is_staff = False
            request.user.is_superuser = False

        async def _auser() -> Any:
            return request.user

        request.auser = _auser

        # --- any remaining custom attributes ---
        for k, v in request_params.items():
            setattr(request, k, v)

        return request


class TestClient(NinjaClientBase):
    def _call(
        self, func: Callable, request: HttpRequest, kwargs: Dict
    ) -> "NinjaResponse":
        return NinjaResponse(func(request, **kwargs))


class TestAsyncClient(NinjaClientBase):
    async def request(  # type: ignore[override]
        self,
        method: str,
        path: str,
        data: Optional[Dict] = None,
        json: Any = None,
        **request_params: Any,
    ) -> "NinjaResponse":
        func, request, kwargs = self._prepare_request(
            method, path, data, json, **request_params
        )
        return await self._call(func, request, kwargs)

    async def get(  # type: ignore[override]
        self, path: str, data: Optional[Dict] = None, **request_params: Any
    ) -> "NinjaResponse":
        return await self.request("GET", path, data, **request_params)

    async def post(  # type: ignore[override]
        self,
        path: str,
        data: Optional[Dict] = None,
        json: Any = None,
        **request_params: Any,
    ) -> "NinjaResponse":
        return await self.request("POST", path, data, json, **request_params)

    async def patch(  # type: ignore[override]
        self,
        path: str,
        data: Optional[Dict] = None,
        json: Any = None,
        **request_params: Any,
    ) -> "NinjaResponse":
        return await self.request("PATCH", path, data, json, **request_params)

    async def put(  # type: ignore[override]
        self,
        path: str,
        data: Optional[Dict] = None,
        json: Any = None,
        **request_params: Any,
    ) -> "NinjaResponse":
        return await self.request("PUT", path, data, json, **request_params)

    async def delete(  # type: ignore[override]
        self,
        path: str,
        data: Optional[Dict] = None,
        json: Any = None,
        **request_params: Any,
    ) -> "NinjaResponse":
        return await self.request("DELETE", path, data, json, **request_params)

    async def _call(
        self, func: Callable, request: HttpRequest, kwargs: Dict
    ) -> "NinjaResponse":
        http_response = await func(request, **kwargs)
        if http_response.streaming and inspect.isasyncgen(
            http_response.streaming_content
        ):
            # Async streaming: consume async iterator into bytes
            chunks = []
            async for chunk in http_response.streaming_content:
                chunks.append(
                    chunk.encode("utf-8") if isinstance(chunk, str) else chunk
                )
            # Replace with sync content for NinjaResponse
            http_response.streaming_content = iter(chunks)
        return NinjaResponse(http_response)


class NinjaResponse:
    def __init__(self, http_response: Union[HttpResponse, StreamingHttpResponse]):
        self._response = http_response
        self.status_code = http_response.status_code
        self.streaming = http_response.streaming
        if self.streaming:
            assert isinstance(http_response, StreamingHttpResponse)
            self.content = b"".join(
                chunk.encode("utf-8") if isinstance(chunk, str) else chunk
                for chunk in http_response.streaming_content  # type: ignore[union-attr]
            )
        else:
            self.content = http_response.content
        self._data = None

    def json(self) -> Any:
        return json_loads(self.content)

    @property
    def data(self) -> Any:
        if self._data is None:  # Recomputes if json() is None but cheap then
            self._data = self.json()
        return self._data

    def __getitem__(self, key: str) -> Any:
        return self._response[key]

    def __getattr__(self, attr: str) -> Any:
        return getattr(self._response, attr)
