# Altering the Response

Sometimes you'll want to change the response just before it gets served, for example, to add a header or alter a cookie.

To do this, simply declare a function parameter with a type of `HttpResponse`:

```python
from django.http import HttpRequest, HttpResponse

@api.get("/cookie/")
def feed_cookiemonster(request: HttpRequest, response: HttpResponse):
    # Set a cookie.
    response.set_cookie("cookie", "delicious")
    # Set a header.
    response["X-Cookiemonster"] = "blue"
    return {"cookiemonster_happy": True}
```


## Temporal response object

This response object is used for the base of all responses built by Django Ninja, including error responses.

Obviously this response object won't contain the content yet, but it does have the `content_type` set (but you probably don't want to be changing it).

### Status code

The `status_code` is resolved with the following precedence (highest first):

1. an explicit `Status(code, ...)` (or the deprecated `(code, ...)` two-part tuple) returned by the operation;
2. a `status_code` you set on this temporal response object;
3. the status code declared in `response=` (when a single one is declared);
4. `200`.

```python
@api.post("/items")
def create_item(request, response: HttpResponse):
    response.status_code = 201
    return {"created": True}
```

### Returning a Django `HttpResponse` directly

When an operation returns a Django `HttpResponse` (or `StreamingHttpResponse`) directly, that response keeps its own status, body and `Content-Type`. Any headers and cookies you set on the temporal response object are still merged onto it, but the returned response wins on conflicts:

```python
@api.get("/download")
def download(request, response: HttpResponse):
    response.set_cookie("downloaded", "yes")  # kept
    return HttpResponse(b"...", content_type="application/pdf")
```


## Changing the base response object

You can alter this temporal response object by overriding the `NinjaAPI.create_temporal_response` method.

```python
    def create_temporal_response(self, request: HttpRequest) -> HttpResponse:
        response = super().create_temporal_response(request)
        # Do your magic here...
        return response
```