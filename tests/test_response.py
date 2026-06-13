import json
from enum import Enum
from ipaddress import IPv4Address, IPv6Address
from typing import List, Union

import pytest
from django.http import HttpResponse
from pydantic import BaseModel, HttpUrl, ValidationError
from pydantic_core import Url

from ninja import NinjaAPI, Router
from ninja.errors import ConfigError
from ninja.responses import Response, Status
from ninja.testing import TestAsyncClient, TestClient

router = Router()


@router.get("/check_int", response=int)
def check_int(request):
    return "1"


@router.get("/check_int2", response=int)
def check_int2(request):
    return "str"


class User:
    def __init__(self, id, user_name, password):
        self.id = id
        self.user_name = user_name
        self.password = password


class MyEnum(Enum):
    first = "first"
    second = "second"


def to_camel(string: str) -> str:
    words = string.split("_")
    return words[0].lower() + "".join(word.capitalize() for word in words[1:])


class UserModel(BaseModel):
    id: int
    user_name: str
    # skipping password output to responses

    model_config = dict(
        from_attributes=True,
        alias_generator=to_camel,
        populate_by_name=True,
    )


@router.get("/check_model", response=UserModel)
def check_model(request):
    return User(1, "John", "Password")


@router.get("/check_list_model", response=List[UserModel])
def check_list_model(request):
    return [User(1, "John", "Password")]


@router.get("/check_model_alias", response=UserModel, by_alias=True)
def check_model_alias(request):
    return User(1, "John", "Password")


@router.get("/check_union", response=Union[int, UserModel])
def check_union(request, q: int):
    if q == 0:
        return 1
    if q == 1:
        return User(1, "John", "Password")
    return "invalid"


@router.get("/check_set_header")
def check_set_header(request, response: HttpResponse):
    response["Cache-Control"] = "no-cache"
    return 1


@router.get("/check_set_cookie")
def check_set_cookie(request, set: bool, response: HttpResponse):
    if set:
        response.set_cookie("test", "me")
    return 1


@router.get("/check_del_cookie")
def check_del_cookie(request, response: HttpResponse):
    response.delete_cookie("test")
    return 1


client = TestClient(router)


@pytest.mark.parametrize(
    "path,expected_response",
    [
        ("/check_int", 1),
        ("/check_model", {"id": 1, "user_name": "John"}),  # the password is skipped
        (
            "/check_list_model",
            [{"id": 1, "user_name": "John"}],
        ),  # the password is skipped
        ("/check_model", {"id": 1, "user_name": "John"}),  # the password is skipped
        ("/check_model_alias", {"id": 1, "userName": "John"}),  # result is camelCase
        ("/check_union?q=0", 1),
        ("/check_union?q=1", {"id": 1, "user_name": "John"}),
    ],
)
def test_responses(path, expected_response):
    response = client.get(path)
    assert response.status_code == 200, response.content
    assert response.json() == expected_response
    assert response.data == response.data == expected_response  # Ensures cache works


def test_validates():
    with pytest.raises(ValidationError):
        client.get("/check_int2")

    with pytest.raises(ValidationError):
        client.get("/check_union?q=2")


def test_set_header():
    response = client.get("/check_set_header")
    assert response.status_code == 200
    assert response.content == b"1"
    assert response["Cache-Control"] == "no-cache"


def test_set_cookie():
    response = client.get("/check_set_cookie?set=0")
    assert "test" not in response.cookies

    response = client.get("/check_set_cookie?set=1")
    cookie = response.cookies.get("test")
    assert cookie
    assert cookie.value == "me"


def test_del_cookie():
    response = client.get("/check_del_cookie")
    cookie = response.cookies.get("test")
    assert cookie
    assert cookie["expires"] == "Thu, 01 Jan 1970 00:00:00 GMT"
    assert cookie["max-age"] == 0


def test_ipv4address_encoding():
    data = {"ipv4": IPv4Address("127.0.0.1")}
    response = Response(data)
    response_data = json.loads(response.content)
    assert response_data["ipv4"] == str(data["ipv4"])


def test_ipv6address_encoding():
    data = {"ipv6": IPv6Address("::1")}
    response = Response(data)
    response_data = json.loads(response.content)
    assert response_data["ipv6"] == str(data["ipv6"])


def test_enum_encoding():
    data = {"enum": MyEnum.first}
    response = Response(data)
    response_data = json.loads(response.content)
    assert response_data["enum"] == str(data["enum"])


def test_pydantic_url():
    data = {"url": Url("https://django-ninja.dev/")}
    response = Response(data)
    response_data = json.loads(response.content)
    assert response_data == {"url": "https://django-ninja.dev/"}


def test_pydantic_httpurl():
    data = {"url": HttpUrl("https://django-ninja.dev/")}
    response = Response(data)
    response_data = json.loads(response.content)
    assert response_data == {"url": "https://django-ninja.dev/"}


class HttpUrlSchema(BaseModel):
    url: HttpUrl


@router.get("/check_httpurl", response=HttpUrlSchema)
def check_httpurl(request):
    return HttpUrlSchema(url="https://django-ninja.dev/")


def test_pydantic_httpurl_schema():
    response = client.get("/check_httpurl")
    assert response.status_code == 200
    assert response.json() == {"url": "https://django-ninja.dev/"}


# ---------------------------------------------------------------------------
# Unified return paths through the temporal response.
#
# raw HttpResponse / empty 204 / None / Status / schema responses must all
# treat the temporal response (status + headers + cookies set via the
# `response` param) consistently.
# ---------------------------------------------------------------------------


class Item(BaseModel):
    name: str


unified_router = Router()


@unified_router.get("/schema_param_status", response=Item)
def schema_param_status(request, response: HttpResponse):
    response["X-Hdr"] = "schema"
    response.status_code = 201
    return {"name": "a"}


@unified_router.get("/notset_param_status")
def notset_param_status(request, response: HttpResponse):
    response.status_code = 202
    return {"name": "b"}


@unified_router.get("/explicit_beats_param", response={200: Item, 202: Item})
def explicit_beats_param(request, response: HttpResponse):
    # An explicit Status() must win over a status set on the param.
    response.status_code = 201
    return Status(202, {"name": "c"})


@unified_router.get("/raw_merges_temporal")
def raw_merges_temporal(request, response: HttpResponse):
    response["X-Hdr"] = "from-temporal"
    response["X-Both"] = "temporal"  # conflicts -> returned response wins
    response.set_cookie("tmp", "t")
    response.set_cookie("both", "temporal")  # conflicts -> returned wins
    raw = HttpResponse(b"raw-body", status=418, content_type="text/plain")
    raw["X-Both"] = "raw"
    raw.set_cookie("raw_only", "r")
    raw.set_cookie("both", "raw")
    return raw


@unified_router.get("/raw_untouched")
def raw_untouched(request):
    return HttpResponse(b"plain", status=203, content_type="text/plain")


@unified_router.get("/declared_empty", response={204: None})
def declared_empty(request, response: HttpResponse):
    response["X-Hdr"] = "empty"
    return None


@unified_router.get("/status_none_notset")
def status_none_notset(request):
    return Status(204, None)


@unified_router.get("/status_none_with_schema", response=Item)
def status_none_with_schema(request):
    # 204 has no declared schema, but an explicit empty body must not 500.
    return Status(204, None)


@unified_router.get("/undeclared_status_with_body", response=Item)
def undeclared_status_with_body(request):
    # A non-empty body for an undeclared status is still a config error.
    return Status(418, {"name": "boom"})


unified_client = TestClient(unified_router)


def test_schema_response_respects_param_status():
    response = unified_client.get("/schema_param_status")
    assert response.status_code == 201
    assert response.json() == {"name": "a"}
    assert response["X-Hdr"] == "schema"


def test_notset_response_respects_param_status():
    response = unified_client.get("/notset_param_status")
    assert response.status_code == 202
    assert response.json() == {"name": "b"}


def test_explicit_status_beats_param_status():
    response = unified_client.get("/explicit_beats_param")
    assert response.status_code == 202
    assert response.json() == {"name": "c"}


def test_raw_response_merges_temporal_headers_and_cookies():
    response = unified_client.get("/raw_merges_temporal")
    # The returned response's own status / body / content-type are preserved.
    assert response.status_code == 418
    assert response.content == b"raw-body"
    assert response["Content-Type"].startswith("text/plain")
    # Headers / cookies set only on the temporal response are inherited.
    assert response["X-Hdr"] == "from-temporal"
    assert response.cookies["tmp"].value == "t"
    assert response.cookies["raw_only"].value == "r"
    # The returned response wins on conflicts (header and cookie).
    assert response["X-Both"] == "raw"
    assert response.cookies["both"].value == "raw"


def test_raw_response_without_temporal_changes_passes_through():
    response = unified_client.get("/raw_untouched")
    assert response.status_code == 203
    assert response.content == b"plain"
    assert response["Content-Type"].startswith("text/plain")
    assert "tmp" not in response.cookies


def test_declared_empty_response_keeps_status_and_headers():
    response = unified_client.get("/declared_empty")
    assert response.status_code == 204
    assert response.content == b""
    assert response["X-Hdr"] == "empty"


def test_status_none_without_declared_schema_is_empty_not_error():
    response = unified_client.get("/status_none_notset")
    assert response.status_code == 204
    assert response.content == b""


def test_status_none_for_undeclared_status_is_empty():
    response = unified_client.get("/status_none_with_schema")
    assert response.status_code == 204
    assert response.content == b""


def test_undeclared_status_with_body_is_rejected():
    # Returning data for a status that has no schema is a misconfiguration and
    # must still raise, not be silently accepted as an empty/200 response.
    with pytest.raises(ConfigError, match="Schema for status 418 is not set"):
        unified_client.get("/undeclared_status_with_body")


# Async parity: AsyncOperation shares _result_to_response, so verify the key
# cases also hold for async views.

async_api = NinjaAPI()


@async_api.get("/schema_param_status", response=Item)
async def async_schema_param_status(request, response: HttpResponse):
    response.status_code = 201
    return {"name": "a"}


@async_api.get("/raw_merges_temporal")
async def async_raw_merges_temporal(request, response: HttpResponse):
    response["X-Hdr"] = "from-temporal"
    response.set_cookie("tmp", "t")
    return HttpResponse(b"raw-body", status=418, content_type="text/plain")


@async_api.get("/status_none_notset")
async def async_status_none_notset(request):
    return Status(204, None)


async_client = TestAsyncClient(async_api)


@pytest.mark.asyncio
async def test_async_respects_param_status():
    response = await async_client.get("/schema_param_status")
    assert response.status_code == 201
    assert response.json() == {"name": "a"}


@pytest.mark.asyncio
async def test_async_raw_response_merges_temporal():
    response = await async_client.get("/raw_merges_temporal")
    assert response.status_code == 418
    assert response.content == b"raw-body"
    assert response["X-Hdr"] == "from-temporal"
    assert response.cookies["tmp"].value == "t"


@pytest.mark.asyncio
async def test_async_status_none_is_empty():
    response = await async_client.get("/status_none_notset")
    assert response.status_code == 204
    assert response.content == b""
