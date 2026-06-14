"""Fixture URLconf for tests/test_openapi_consistency.py.

Mounts a NinjaAPI on a *parametrized* root (``/papi/<tenant>/``) and configures
``servers`` + extra ``info`` via ``openapi_extra``.  Used with
``@override_settings(ROOT_URLCONF="consistency_urls")``.
"""

from django.urls import path

from ninja import NinjaAPI

api = NinjaAPI(
    version="cons-1.0",
    openapi_extra={
        "servers": [{"url": "https://api.example.com"}],
        "info": {"termsOfService": "https://example.com/terms/"},
    },
)


@api.get("ping")
def ping(request):
    return {"pong": True}


@api.get("secret", include_in_schema=False)
def secret(request):
    return {"hidden": True}


urlpatterns = [
    path("papi/<str:tenant>/", api.urls),
]
