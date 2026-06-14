"""
Tests that the three OpenAPI schema output paths produce identical results:
  1. Direct method call:       api.get_openapi_schema()
  2. HTTP /openapi.json endpoint
  3. ``export_openapi_schema`` management command

This is the canonical proof that the three outputs are consistent.
"""

import json
from io import StringIO

from django.core.management import call_command
from django.test import Client

from ninja import NinjaAPI, Schema
from ninja.management.commands.export_openapi_schema import Command as ExportCmd
from ninja.responses import NinjaJSONEncoder


class Item(Schema):
    id: int
    name: str


class Order(Schema):
    order_id: int
    item: Item
    quantity: int


def _make_api() -> NinjaAPI:
    api = NinjaAPI(
        title="Consistency Test API",
        version="1.0.0",
        description="API used to verify three-way schema consistency",
        servers=[{"url": "https://api.example.com", "description": "Production"}],
    )

    @api.get("/items", response=list[Item], tags=["items"])
    def list_items(request):
        pass

    @api.get("/items/{item_id}", response=Item, tags=["items"])
    def get_item(request, item_id: int):
        pass

    @api.post("/orders", response=Order, tags=["orders"])
    def create_order(request, item: Item, quantity: int = 1):
        pass

    return api


def _schema_json_from_method(api: NinjaAPI) -> str:
    """Schema via direct api.get_openapi_schema() call."""
    schema = api.get_openapi_schema()
    return json.dumps(schema, cls=NinjaJSONEncoder, sort_keys=True)


def _schema_json_from_endpoint(api: NinjaAPI) -> str:
    """Schema via HTTP /openapi.json endpoint (using Django test client)."""
    # Mount the API at a known URL so we can hit the endpoint
    from django.urls import path, resolve

    client = Client()
    # The demo project's api_v1 is at /api/ with namespace "api-1.0.0"
    # We use it to fetch the openapi.json from the live endpoint.
    # But since our custom API isn't mounted there, we instead test
    # by directly calling the openapi_json view function.
    from ninja.openapi.views import openapi_json
    from unittest.mock import Mock
    from django.http import HttpRequest

    request = Mock(spec=HttpRequest)
    request.method = "GET"
    response = openapi_json(request, api=api)
    return json.dumps(json.loads(response.content), cls=NinjaJSONEncoder, sort_keys=True)


def _schema_json_from_command(api: NinjaAPI) -> str:
    """Schema via ``export_openapi_schema`` management command."""
    from unittest.mock import patch

    output = StringIO()
    # Patch _get_api_instance to return our test API
    with patch.object(ExportCmd, "_get_api_instance", return_value=api):
        call_command(ExportCmd(), stdout=output)
    return json.dumps(
        json.loads(output.getvalue()), cls=NinjaJSONEncoder, sort_keys=True
    )


def test_three_way_schema_consistency():
    """
    The direct method call, the HTTP endpoint, and the management command
    must all produce byte-for-byte identical JSON when serialized with the
    same encoder and sort_keys=True.
    """
    api = _make_api()

    method_json = _schema_json_from_method(api)
    endpoint_json = _schema_json_from_endpoint(api)
    command_json = _schema_json_from_command(api)

    # All three must be identical
    assert method_json == endpoint_json, (
        "Schema from direct method call differs from HTTP endpoint.\n"
        f"Method:   {method_json[:200]}...\n"
        f"Endpoint: {endpoint_json[:200]}..."
    )
    assert method_json == command_json, (
        "Schema from direct method call differs from management command.\n"
        f"Method:  {method_json[:200]}...\n"
        f"Command: {command_json[:200]}..."
    )


def test_consistency_with_custom_path_prefix():
    """
    When a custom path_prefix is provided, all paths that accept it must
    produce the same schema.
    """
    api = _make_api()

    prefix = "/v1"

    # Direct call with explicit prefix
    schema_direct = api.get_openapi_schema(path_prefix=prefix)
    direct_json = json.dumps(schema_direct, cls=NinjaJSONEncoder, sort_keys=True)

    # Management command with --path-prefix
    from unittest.mock import patch

    output = StringIO()
    with patch.object(ExportCmd, "_get_api_instance", return_value=api):
        call_command(ExportCmd(), path_prefix=prefix, stdout=output)
    command_json = json.dumps(
        json.loads(output.getvalue()), cls=NinjaJSONEncoder, sort_keys=True
    )

    assert direct_json == command_json, (
        "Schema with custom path_prefix differs between direct call and command.\n"
        f"Direct:  {direct_json[:200]}...\n"
        f"Command: {command_json[:200]}..."
    )

    # Verify the prefix actually appears in the paths
    schema = json.loads(direct_json)
    for path_key in schema["paths"]:
        assert path_key.startswith(prefix), (
            f"Path {path_key!r} does not start with prefix {prefix!r}"
        )


def test_schema_paths_use_no_prefix_by_default():
    """
    By default (no path_prefix), paths should be relative to the mount point
    (i.e., start with the operation's own path, not the API mount URL).
    """
    api = _make_api()
    schema = api.get_openapi_schema()

    expected_paths = {"/items", "/items/{item_id}", "/orders"}
    actual_paths = set(schema["paths"].keys())

    assert actual_paths == expected_paths, (
        f"Expected paths {expected_paths}, got {actual_paths}"
    )


def test_docs_page_references_same_endpoint():
    """
    The docs page (Swagger/Redoc) must reference the same /openapi.json
    URL that serves the schema, ensuring the rendered docs display the
    identical schema as the endpoint.
    """
    api = _make_api()

    # The docs view's get_openapi_url must resolve to the openapi-json endpoint
    from django.urls import reverse

    docs_url = api.docs.get_openapi_url(api, {})
    endpoint_url = reverse(f"{api.urls_namespace}:openapi-json", kwargs={})

    assert docs_url == endpoint_url, (
        f"Docs page references {docs_url!r} but endpoint is at {endpoint_url!r}"
    )
