"""Proof that the three OpenAPI output chains stay consistent.

django-ninja can emit the OpenAPI schema three ways:

1. the served ``/openapi.json`` endpoint (``ninja/openapi/views.py``),
2. the interactive docs page (``ninja/openapi/docs.py``), which simply points the
   browser at the ``openapi-json`` URL, and
3. the ``export_openapi_schema`` management command.

All three must produce byte-identical schemas for a given mount path.  These
tests build the schema through every channel and assert deep-equality, covering
the path prefix, ``servers``, extra ``info`` and operation visibility.
"""

import json
from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, override_settings

from ninja import NinjaAPI
from ninja.management.commands.export_openapi_schema import Command as ExportCmd
from ninja.openapi.schema import get_schema
from ninja.responses import NinjaJSONEncoder


def _normalize(schema):
    """Round-trip through the same encoder the endpoint/command use, so all three
    channels are compared as plain, identically-serialized JSON structures."""
    return json.loads(json.dumps(schema, cls=NinjaJSONEncoder))


def _via_builder(api, path_params):
    return _normalize(api.get_openapi_schema(path_params=path_params))


def _via_command(api_path, path_params_args=None):
    out = StringIO()
    kwargs = {"api": api_path, "stdout": out}
    if path_params_args is not None:
        kwargs["path_params"] = path_params_args
    call_command(ExportCmd(), **kwargs)
    return json.loads(out.getvalue())


def _via_endpoint(url):
    resp = Client().get(url)
    assert resp.status_code == 200, resp.content
    return resp.json()


def test_three_channels_consistent_static_root():
    from demo.urls import api_v3

    builder = _via_builder(api_v3, {})
    command = _via_command("demo.urls.api_v3")
    endpoint = _via_endpoint("/api/v3/openapi.json")

    assert builder == command == endpoint
    assert builder["paths"], "expected at least one path in the schema"
    assert all(p.startswith("/api/v3/") for p in builder["paths"])


@override_settings(ROOT_URLCONF="consistency_urls")
def test_three_channels_consistent_parametrized_root():
    import consistency_urls

    api = consistency_urls.api
    builder = _via_builder(api, {"tenant": "acme"})
    command = _via_command("consistency_urls.api", ["tenant=acme"])
    endpoint = _via_endpoint("/papi/acme/openapi.json")

    # The core guarantee: all three chains agree exactly.
    assert builder == command == endpoint

    # prefix: the concrete tenant is baked into every path identically
    assert set(endpoint["paths"]) == {"/papi/acme/ping"}
    # servers: previously dropped when set via openapi_extra, now present
    assert endpoint["servers"] == [{"url": "https://api.example.com"}]
    # extra info: merged into the info block
    assert endpoint["info"]["termsOfService"] == "https://example.com/terms/"
    # operation visibility: include_in_schema=False op is absent everywhere
    assert "/papi/acme/secret" not in endpoint["paths"]


@override_settings(ROOT_URLCONF="consistency_urls")
def test_command_errors_clearly_without_path_params():
    """The command must explain how to fix a parametrized root, not raise a raw
    NoReverseMatch."""
    with pytest.raises(CommandError) as exc:
        call_command(ExportCmd(), api="consistency_urls.api", stdout=StringIO())
    assert "--path-params" in str(exc.value)


@override_settings(ROOT_URLCONF="consistency_urls")
def test_command_path_params_match_endpoint():
    command = _via_command("consistency_urls.api", ["tenant=acme"])
    endpoint = _via_endpoint("/papi/acme/openapi.json")
    assert command == endpoint


def test_invalid_path_params_value_raises():
    with pytest.raises(CommandError) as exc:
        call_command(
            ExportCmd(),
            api="demo.urls.api_v3",
            path_params=["not-a-pair"],
            stdout=StringIO(),
        )
    assert "KEY=VALUE" in str(exc.value)


def test_openapi_extra_servers_now_applied():
    api = NinjaAPI(openapi_extra={"servers": [{"url": "https://from-extra"}]})
    schema = get_schema(api, "")
    assert schema["servers"] == [{"url": "https://from-extra"}]


def test_openapi_extra_servers_does_not_mutate_api_servers():
    """Building the schema twice must not double-append servers (guards the
    ``list(api.servers)`` copy in OpenAPISchema.__init__)."""
    api = NinjaAPI(openapi_extra={"servers": [{"url": "https://from-extra"}]})
    first = get_schema(api, "")["servers"]
    second = get_schema(api, "")["servers"]
    assert first == second == [{"url": "https://from-extra"}]
    assert api.servers == []
