"""Regression: the global RequestValidationError handler 500'd when a
pydantic error ctx contained the ValueError a field validator raised
(ctx={'error': ValueError(...)} is not JSON-serializable), turning a
422 into a 500. The handler must sanitize ctx values to strings.

App imports are deferred into the tests (collection-order rule, see
test_admin_logs.py)."""
import asyncio
import json


def _validation_exc():
    from fastapi.exceptions import RequestValidationError
    from pydantic import BaseModel, field_validator

    class Body(BaseModel):
        name: str

        @field_validator("name")
        @classmethod
        def _strip_required(cls, value):
            if not value.strip():
                raise ValueError("name must not be blank")
            return value.strip()

    try:
        Body(name="   ")
    except Exception as exc:  # pydantic ValidationError
        errors = exc.errors()
    assert errors and isinstance(errors[0]["ctx"]["error"], ValueError)
    return RequestValidationError(errors)


def test_handler_returns_422_with_sanitized_ctx():
    from app.main import validation_error

    response = asyncio.run(validation_error(None, _validation_exc()))
    assert response.status_code == 422
    body = json.loads(response.body)  # must be JSON-serializable
    assert body["error"]["code"] == "validation_error"
    detail = body["error"]["details"][0]
    assert detail["loc"] == ["name"]
    assert "name must not be blank" in detail["msg"]
    assert detail["ctx"]["error"] == "name must not be blank"


def test_json_safe_nested_non_serializable():
    from app.main import _json_safe

    out = _json_safe({"ctx": {"error": ValueError("boom")},
                      "loc": ("body", "name"), "n": 3, "ok": True,
                      "items": [ValueError("x"), None, 1.5]})
    assert out == {"ctx": {"error": "boom"}, "loc": ["body", "name"],
                   "n": 3, "ok": True, "items": ["x", None, 1.5]}
    json.dumps(out)
