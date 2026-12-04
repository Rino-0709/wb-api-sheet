import json
from typing import Annotated, Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator

KNOWN_MODULES = frozenset({
    "manual", "planning", "settings", "marketing", "inventory", "unit",
    "finance", "organization", "ai", "imports", "exports",
})
MAX_REVISION = 2**53 - 1


def validate_json(value: Any) -> Any:
    """Reject non-JSON and strings PostgreSQL JSONB cannot represent."""
    def visit(item):
        if isinstance(item, str):
            if "\x00" in item:
                raise ValueError("JSON strings cannot contain NUL")
            item.encode("utf-8")
        elif isinstance(item, dict):
            for key, child in item.items():
                if not isinstance(key, str):
                    raise ValueError("JSON keys must be strings")
                visit(key)
                visit(child)
        elif isinstance(item, list):
            for child in item:
                visit(child)
        elif item is not None and type(item) not in (bool, int, float):
            raise ValueError("Unsupported JSON value")

    try:
        visit(value)
        json.dumps(value, allow_nan=False)
    except (TypeError, UnicodeError, RecursionError, OverflowError) as error:
        raise ValueError("Invalid JSON document") from error
    return value


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def strict_json_loads(value: str | bytes) -> Any:
    def pairs(items):
        result = {}
        for key, child in items:
            if key in result:
                raise ValueError("Duplicate JSON key")
            result[key] = child
        return result

    def reject_constant(_):
        raise ValueError("Nonfinite JSON number")

    return validate_json(json.loads(value, object_pairs_hook=pairs, parse_constant=reject_constant))


class ModuleDocument(BaseModel):
    model_config = ConfigDict(extra="forbid")
    modules: dict[str, dict[str, Any]]

    @field_validator("modules")
    @classmethod
    def valid_modules(cls, value):
        if not value or set(value) - KNOWN_MODULES:
            raise ValueError("Only known, nonempty module maps are supported")
        return validate_json(value)


class CommitRequest(ModuleDocument):
    expected_revision: Annotated[StrictInt, Field(ge=0, lt=MAX_REVISION)]
    mutation_id: UUID


class SeedDocument(ModuleDocument):
    schema_version: Annotated[StrictInt, Field(ge=1, le=1)] = 1
    read_models: dict[str, Any] = Field(default_factory=dict)

    @field_validator("modules")
    @classmethod
    def full_set(cls, value):
        if set(value) != KNOWN_MODULES:
            raise ValueError("Seed requires all eleven known modules")
        return value

    @field_validator("read_models")
    @classmethod
    def valid_read_models(cls, value):
        return validate_json(value)
