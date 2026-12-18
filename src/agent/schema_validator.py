"""외부 라이브러리 없이 동작하는 JSON Schema(부분 집합) 검증기.

MCP Tool의 inputSchema 검증에 필요한 키워드를 지원한다:
type(object/string/integer/number/boolean/array), properties, required,
additionalProperties, enum, minLength, maxLength, pattern, minimum, maximum,
minItems, maxItems, items.
"""

from __future__ import annotations

import re
from typing import Any


def _type_name(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _matches_type(value: Any, expected: str) -> bool:
    if expected == "null":
        return value is None
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return (isinstance(value, (int, float)) and not isinstance(value, bool))
    if expected == "string":
        return isinstance(value, str)
    if expected == "array":
        return isinstance(value, list)
    if expected == "object":
        return isinstance(value, dict)
    return True


def validate(value: Any, schema: dict, path: str = "$") -> list[dict]:
    """스키마에 맞지 않으면 오류 목록([{path, message}])을 반환, 맞으면 빈 리스트."""
    errors: list[dict] = []
    if not isinstance(schema, dict):
        return errors

    expected_type = schema.get("type")
    if expected_type is not None:
        types = expected_type if isinstance(expected_type, list) else [expected_type]
        if not any(_matches_type(value, t) for t in types):
            errors.append(
                {
                    "path": path,
                    "message": f"expected type {expected_type}, got {_type_name(value)}",
                }
            )
            return errors

    if "enum" in schema:
        if value not in schema["enum"]:
            errors.append(
                {
                    "path": path,
                    "message": f"value {value!r} is not one of allowed values",
                    "allowed_values": schema["enum"],
                }
            )

    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            errors.append(
                {"path": path, "message": f"length must be >= {schema['minLength']}"}
            )
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errors.append(
                {"path": path, "message": f"length must be <= {schema['maxLength']}"}
            )
        if "pattern" in schema:
            try:
                if re.search(schema["pattern"], value) is None:
                    errors.append(
                        {"path": path, "message": f"does not match pattern {schema['pattern']!r}"}
                    )
            except re.error:
                pass

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append({"path": path, "message": f"must be >= {schema['minimum']}"})
        if "maximum" in schema and value > schema["maximum"]:
            errors.append({"path": path, "message": f"must be <= {schema['maximum']}"})

    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            errors.append({"path": path, "message": f"must have >= {schema['minItems']} items"})
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errors.append({"path": path, "message": f"must have <= {schema['maxItems']} items"})
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for i, item in enumerate(value):
                errors.extend(validate(item, item_schema, f"{path}[{i}]"))

    if isinstance(value, dict):
        properties = schema.get("properties", {}) if isinstance(schema.get("properties"), dict) else {}
        required = schema.get("required", [])
        for req in required:
            if req not in value:
                errors.append({"path": f"{path}.{req}", "message": "required property is missing"})
        for key, sub_value in value.items():
            if key in properties:
                errors.extend(validate(sub_value, properties[key], f"{path}.{key}"))
            elif schema.get("additionalProperties") is False:
                errors.append({"path": f"{path}.{key}", "message": "additional property is not allowed"})

    return errors
