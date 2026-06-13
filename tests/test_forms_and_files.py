import json
from typing import Optional

from django.core.files.uploadedfile import SimpleUploadedFile

from ninja import Body, File, Form, NinjaAPI, Schema, UploadedFile
from ninja.testing import TestClient

api = NinjaAPI()


class Payload(Schema):
    name: str
    count: int


@api.post("/str_and_file")
def str_and_file(
    request,
    title: str = Form(...),
    description: str = Form(""),
    file: UploadedFile = File(...),
):
    return {"title": title, "data": file.read().decode()}


@api.post("/optstr_and_form")
def optstr_and_form(request, s: Optional[str] = Body(None), q: str = Form(...)):
    return {"s": s, "q": q}


@api.post("/str_and_form")
def str_and_form(request, s: str = Body(...), q: str = Form(...)):
    return {"s": s, "q": q}


@api.post("/int_body_and_file")
def int_body_and_file(request, num: int = Body(...), file: UploadedFile = File(...)):
    return {"num": num, "data": file.read().decode()}


@api.post("/model_body_and_form")
def model_body_and_form(request, payload: Payload = Body(...), q: str = Form(...)):
    return {"payload": payload.dict(), "q": q}


client = TestClient(api)


def test_files():
    file = SimpleUploadedFile("test.txt", b"data123")
    response = client.post(
        "/str_and_file",
        FILES={"file": file},
        POST={"title": "hello"},
    )
    assert response.status_code == 200
    assert response.json() == {"title": "hello", "data": "data123"}

    schema = api.get_openapi_schema()["paths"]["/api/str_and_file"]
    r_body = schema["post"]["requestBody"]

    assert r_body == {
        "content": {
            "multipart/form-data": {
                "schema": {
                    "title": "MultiPartBodyParams",
                    "type": "object",
                    "properties": {
                        "title": {"title": "Title", "type": "string"},
                        "description": {
                            "title": "Description",
                            "default": "",
                            "type": "string",
                        },
                        "file": {
                            "title": "File",
                            "type": "string",
                            "format": "binary",
                        },
                    },
                    "required": ["title", "file"],
                }
            }
        },
        "required": True,
    }


def test_str_body_combined_with_form_and_file():
    # Optional[str] body param must behave like the JSON main path (regression: was 400)
    resp = client.post("/optstr_and_form", POST={"s": "hello", "q": "z"})
    assert resp.status_code == 200, resp.content
    assert resp.json() == {"s": "hello", "q": "z"}

    # empty string body value must not crash (regression: IndexError -> 500)
    resp = client.post("/str_and_form", POST={"s": "", "q": "z"})
    assert resp.status_code == 200, resp.content
    assert resp.json() == {"s": "", "q": "z"}

    # strings containing quotes must round-trip (regression: produced invalid JSON)
    resp = client.post("/str_and_form", POST={"s": 'he said "hi"', "q": "z"})
    assert resp.status_code == 200, resp.content
    assert resp.json() == {"s": 'he said "hi"', "q": "z"}

    # a body param combined with a file parses like the JSON main path
    file = SimpleUploadedFile("test.txt", b"data123")
    resp = client.post("/int_body_and_file", POST={"num": "5"}, FILES={"file": file})
    assert resp.status_code == 200, resp.content
    assert resp.json() == {"num": 5, "data": "data123"}

    # validation errors are located identically to the JSON main path
    bad = json.dumps({"name": "x", "count": "NaN"})
    resp = client.post("/model_body_and_form", POST={"payload": bad, "q": "z"})
    assert resp.status_code == 422, resp.content
    assert resp.json()["detail"][0]["loc"] == ["body", "payload", "count"]
