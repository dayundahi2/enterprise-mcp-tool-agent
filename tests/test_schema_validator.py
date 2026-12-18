from src.agent.schema_validator import validate


SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "minLength": 2, "maxLength": 10},
        "mode": {"type": "string", "enum": ["a", "b"]},
        "count": {"type": "integer", "minimum": 1, "maximum": 5},
        "code": {"type": "string", "pattern": r"^[A-Z]{2}-\d+$"},
        "tags": {"type": "array", "items": {"type": "string", "minLength": 1}, "maxItems": 2},
    },
    "required": ["name"],
    "additionalProperties": False,
}


def test_valid_object_has_no_errors():
    assert validate({"name": "ok", "mode": "a", "count": 3, "code": "AB-12", "tags": ["x"]}, SCHEMA) == []


def test_missing_required_reports_path():
    errors = validate({"mode": "a"}, SCHEMA)
    assert any(e["path"] == "$.name" and "required" in e["message"] for e in errors)


def test_type_mismatch_and_bool_is_not_integer():
    errors = validate({"name": "ok", "count": True}, SCHEMA)
    assert any(e["path"] == "$.count" for e in errors)
    errors2 = validate({"name": "ok", "count": "3"}, SCHEMA)
    assert any(e["path"] == "$.count" for e in errors2)


def test_enum_violation_includes_allowed_values():
    errors = validate({"name": "ok", "mode": "c"}, SCHEMA)
    assert errors and errors[0]["allowed_values"] == ["a", "b"]


def test_additional_property_is_rejected():
    errors = validate({"name": "ok", "extra": 1}, SCHEMA)
    assert any(e["path"] == "$.extra" for e in errors)


def test_string_length_bounds():
    assert any(e["path"] == "$.name" for e in validate({"name": "x"}, SCHEMA))
    assert any(e["path"] == "$.name" for e in validate({"name": "x" * 11}, SCHEMA))


def test_pattern_mismatch():
    errors = validate({"name": "ok", "code": "ab-1"}, SCHEMA)
    assert any(e["path"] == "$.code" for e in errors)


def test_numeric_bounds():
    assert any(e["path"] == "$.count" for e in validate({"name": "ok", "count": 0}, SCHEMA))
    assert any(e["path"] == "$.count" for e in validate({"name": "ok", "count": 6}, SCHEMA))


def test_array_items_and_max_items():
    errors = validate({"name": "ok", "tags": ["a", ""]}, SCHEMA)
    assert any(e["path"] == "$.tags[1]" for e in errors)
    errors2 = validate({"name": "ok", "tags": ["a", "b", "c"]}, SCHEMA)
    assert any(e["path"] == "$.tags" for e in errors2)


def test_multiple_errors_are_collected():
    errors = validate({"name": "x", "mode": "z", "extra": True}, SCHEMA)
    assert len(errors) >= 3


def test_non_object_root():
    errors = validate("not-an-object", SCHEMA)
    assert errors and errors[0]["path"] == "$"
