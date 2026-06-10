"""Schema validation utility using JSON Schema."""

import json
from pathlib import Path
from typing import Any

# Use stdlib jsonschema-like validation or fail gracefully
try:
    import jsonschema
    HAS_JSONSCHEMA = True
except ImportError:
    HAS_JSONSCHEMA = False


SCHEMA_DIR = Path(__file__).parent


def load_schema(schema_name: str) -> dict[str, Any]:
    """Load a JSON schema by name."""
    schema_path = SCHEMA_DIR / f"{schema_name}.schema.json"
    if not schema_path.exists():
        raise FileNotFoundError(f"Schema not found: {schema_path}")
    with open(schema_path, "r") as f:
        return json.load(f)


def validate(data: dict[str, Any], schema_name: str) -> tuple[bool, str | None]:
    """
    Validate data against a named schema.

    Returns:
        (is_valid, error_message)
        - (True, None) if valid
        - (False, error_string) if invalid
    """
    try:
        schema = load_schema(schema_name)
    except FileNotFoundError as e:
        return False, str(e)

    if HAS_JSONSCHEMA:
        try:
            jsonschema.validate(instance=data, schema=schema)
            return True, None
        except jsonschema.ValidationError as e:
            return False, e.message
        except jsonschema.SchemaError as e:
            return False, f"Invalid schema: {e.message}"
    else:
        # Minimal fallback validation without jsonschema library
        return _minimal_validate(data, schema)


def _minimal_validate(data: dict[str, Any], schema: dict[str, Any]) -> tuple[bool, str | None]:
    """Minimal validation fallback when jsonschema not installed."""
    # Check type
    expected_type = schema.get("type")
    if expected_type == "object" and not isinstance(data, dict):
        return False, f"Expected object, got {type(data).__name__}"

    # Check required fields
    required = schema.get("required", [])
    for field in required:
        if field not in data:
            return False, f"Missing required field: {field}"

    # Check additionalProperties
    if schema.get("additionalProperties") is False:
        properties = set(schema.get("properties", {}).keys())
        extra = set(data.keys()) - properties
        if extra:
            return False, f"Additional properties not allowed: {extra}"

    # Check enum constraints
    properties = schema.get("properties", {})
    for field, field_schema in properties.items():
        if field in data:
            if "enum" in field_schema:
                if data[field] not in field_schema["enum"]:
                    return False, f"Field '{field}' must be one of {field_schema['enum']}"
            if "type" in field_schema:
                field_type = field_schema["type"]
                value = data[field]
                if field_type == "string" and not isinstance(value, str):
                    return False, f"Field '{field}' must be string"
                if field_type == "number" and not isinstance(value, (int, float)):
                    return False, f"Field '{field}' must be number"
                if field_type == "integer" and not isinstance(value, int):
                    return False, f"Field '{field}' must be integer"

    return True, None
