import inspect
from io import BytesIO
from json import dumps as json_dumps
from json import loads as json_loads
from typing import Any, Callable, Dict, List, Optional, Tuple, Union
from unittest.mock import Mock
from urllib.parse import urljoin

from django.core.handlers.wsgi import WSGIRequest
from django.http import QueryDict, StreamingHttpResponse
from django.http.request import HttpHeaders, HttpRequest

from ninja import NinjaAPI, Router
from ninja.responses import NinjaJSONEncoder
from ninja.responses import Response as HttpResponse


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
    ) -> WSGIRequest:
        url_path = path.split("?")[0]
        query_string = path.split("?", 1)[1] if "?" in path else ""

        body = b""
        files = request_params.pop("FILES", {})
        explicit_headers = request_params.pop("headers", {})

        # Build WSGI environ with standard keys (minimal defaults —
        # closer to what Django's RequestFactory produces for simple requests)
        environ: Dict[str, Any] = {
            "REQUEST_METHOD": method,
            "SERVER_NAME": "testlocation",
            "SERVER_PORT": "80",
            "PATH_INFO": url_path,
            "QUERY_STRING": query_string,
            "SCRIPT_NAME": "",
            "wsgi.input": BytesIO(),
            "wsgi.url_scheme": "http",
        }

        # Start with default META, then merge user-provided META on top
        user_meta = request_params.pop("META", {"REMOTE_ADDR": "127.0.0.1"})
        environ.update(user_meta)

        # Convert headers to META entries (matching Django RequestFactory semantics)
        # - Content-Type/Content-Length go without HTTP_ prefix (CGI convention)
        # - All other headers get HTTP_ prefix and are uppercased
        for k, v in explicit_headers.items():
            upper_key = k.upper().replace("-", "_")
            if upper_key == "CONTENT_TYPE":
                environ["CONTENT_TYPE"] = v
            elif upper_key == "CONTENT_LENGTH":
                environ["CONTENT_LENGTH"] = v
            else:
                environ[f"HTTP_{upper_key}"] = v

        # Handle body and form data, setting CONTENT_TYPE/CONTENT_LENGTH as needed
        if "body" in request_params:
            raw_body = request_params.pop("body")
            body = raw_body.encode("utf-8") if isinstance(raw_body, str) else raw_body
            if "CONTENT_TYPE" not in environ:
                environ["CONTENT_TYPE"] = "application/json"
            environ.setdefault("CONTENT_LENGTH", str(len(body)))
        elif isinstance(data, (str, bytes)):
            body = data.encode("utf-8") if isinstance(data, str) else data
            environ.setdefault("CONTENT_LENGTH", str(len(body)))
        elif data or files:
            if files:
                environ["CONTENT_TYPE"] = "multipart/form-data; boundary=BoUnDaRy"
            elif "CONTENT_TYPE" not in environ:
                environ["CONTENT_TYPE"] = "application/x-www-form-urlencoded"

        environ["wsgi.input"] = BytesIO(body)
        if body:
            environ.setdefault("CONTENT_LENGTH", str(len(body)))

        # Create a real WSGIRequest (not a Mock) so that isinstance checks,
        # property access, and middleware behavior match production Django.
        request = WSGIRequest(environ)

        # Override body via Django's internal cache attribute
        request._body = body  # type: ignore[attr-defined]

        # CSRF bypass (matches previous Mock behavior)
        request._dont_enforce_csrf_checks = True

        # Auth / session / user defaults
        request.auth = None  # type: ignore[attr-defined]
        request.session = {}
        request.user = Mock()
        if "user" not in request_params:
            request.user.is_authenticated = False
            request.user.is_staff = False
            request.user.is_superuser = False

        async def _auser() -> Any:
            return request.user

        request.auser = _auser  # type: ignore[attr-defined]

        # Override FILES via Django's internal cache attribute
        request._files = files  # type: ignore[attr-defined]

        # Build HttpHeaders from the fully-populated META
        request.headers = HttpHeaders(request.META)

        # Override POST via Django's internal cache attribute
        if isinstance(data, QueryDict):
            request._post = data  # type: ignore[attr-defined]
        else:
            post = QueryDict(mutable=True)
            if isinstance(data, dict) and data:
                for k, v in data.items():
                    post[k] = v
            request._post = post  # type: ignore[attr-defined]

        # Query params: from URL query string, or explicit query_params kwarg
        if "?" in path:
            # Already handled via QUERY_STRING in environ; WSGIRequest.GET
            # lazily parses it.  But we still allow explicit override below.
            pass

        query_params = request_params.pop("query_params", None)
        if query_params:
            query_dict = QueryDict(mutable=True)
            for k, v in query_params.items():
                if isinstance(v, list):
                    for item in v:
                        query_dict.appendlist(k, item)
                else:
                    query_dict[k] = v
            request.GET = query_dict

        # Remaining kwargs become request attributes (e.g. content_type)
        for k, v in request_params.items():
            setattr(request, k, v)

        # Override build_absolute_uri for backward compatibility:
        # always anchored at http://testlocation/ regardless of ALLOWED_HOSTS
        def build_absolute_uri(location: Optional[str] = None) -> str:
            base = "http://testlocation/"
            if location:
                base = urljoin(base, location)
            return base

        request.build_absolute_uri = build_absolute_uri  # type: ignore[assignment]

        return request


class TestClient(NinjaClientBase):
    def _call(self, func: Callable, request: HttpRequest, kwargs: Dict) -> "NinjaResponse":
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
