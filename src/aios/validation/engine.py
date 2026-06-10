"""JSON Schema validation engine — works with or without jsonschema library."""

import json
from pathlib import Path
from typing import Any


try:
    import jsonschema
    _HAS_JSONSCHEMA = True
except ImportError:
    _HAS_JSONSCHEMA = False


def validate_against_file(
    data: dict[str, Any], schema_path: Path
) -> tuple[bool, str | None]:
    """
    Validate data against a schema file.

    Returns:
        (True, None) on success
        (False, error_message) on failure
    """
    if not schema_path.exists():
        return False, f"Schema file not found: {schema_path}"
    with open(schema_path) as f:
        schema = json.load(f)
    return validate_against_schema(data, schema)


def validate_against_schema(
    data: dict[str, Any], schema: dict[str, Any]
) -> tuple[bool, str | None]:
    """
    Validate data against an in-memory schema dict.

    Falls back to minimal stdlib validation if jsonschema not installed.
    """
    if _HAS_JSONSCHEMA:
        try:
            jsonschema.validate(instance=data, schema=schema)
            return True, None
        except jsonschema.ValidationError as e:
            return False, e.message
        except jsonschema.SchemaError as e:
            return False, f"Invalid schema: {e.message}"
    return _minimal_validate(data, schema)


def _minimal_validate(data: Any, schema: dict[str, Any]) -> tuple[bool, str | None]:
    """Minimal validation fallback using stdlib only."""
    expected_type = schema.get("type")
    if expected_type == "object" and not isinstance(data, dict):
        return False, f"Expected object, got {type(data).__name__}"

    for field in schema.get("required", []):
        if field not in data:
            return False, f"Missing required field: {field}"

    if schema.get("additionalProperties") is False:
        allowed = set(schema.get("properties", {}).keys())
        extra = set(data.keys()) - allowed
        if extra:
            return False, f"Additional properties not allowed: {extra}"

    for field, field_schema in schema.get("properties", {}).items():
        if field not in data:
            continue
        value = data[field]
        if "enum" in field_schema and value not in field_schema["enum"]:
            return False, f"Field '{field}' must be one of {field_schema['enum']}"
        expected = field_schema.get("type")
        if expected == "string" and not isinstance(value, str):
            return False, f"Field '{field}' must be string"
        if expected == "number" and not isinstance(value, (int, float)):
            return False, f"Field '{field}' must be number"
        if expected == "integer" and not isinstance(value, int):
            return False, f"Field '{field}' must be integer"

    return True, None
