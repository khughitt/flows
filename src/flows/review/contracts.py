"""Validate review input and the enriched documents readers consume."""

from datetime import datetime
from functools import cache
import json
from pathlib import Path
import re

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

__all__ = [
    "ContractError", "encode", "parse_decisions", "parse_review",
    "validate_stored_decisions", "validate_stored_review",
]

SCHEMAS = Path(__file__).resolve().parents[3] / "flow" / "schemas"
_FORMATS = FormatChecker()
_TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]+)?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])",
    re.IGNORECASE | re.ASCII,
)


class ContractError(ValueError):
    """The review document does not satisfy its input or storage contract."""


@_FORMATS.checks("date-time", raises=ValueError)
def _valid_timestamp(value):
    if not isinstance(value, str) or not _TIMESTAMP.fullmatch(value):
        return False
    datetime.fromisoformat(value.upper())
    return True


@cache
def _validators():
    registry = Registry()
    documents = {}
    for name in ("review-record", "review-decisions"):
        schema = json.loads((SCHEMAS / f"{name}.schema.json").read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
        documents[name] = schema["$id"]
        registry = registry.with_resource(schema["$id"], Resource.from_contents(schema))
    return {
        (name, form): Draft202012Validator(
            {"$ref": f"{uri}#/$defs/{form}"},
            registry=registry,
            format_checker=_FORMATS,
        )
        for name, uri in documents.items()
        for form in ("submitted", "stored")
    }


def _unique_object(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ContractError(f"duplicate JSON field {name!r}")
        result[name] = value
    return result


def _invalid_constant(value):
    raise ContractError(f"invalid JSON constant {value}")


def _decode(raw):
    try:
        return json.loads(
            raw.decode("utf-8"), object_pairs_hook=_unique_object, parse_constant=_invalid_constant,
        )
    except (UnicodeError, json.JSONDecodeError, RecursionError) as error:
        raise ContractError(f"expected a UTF-8 JSON document: {error}") from error


def _validate(document, name, form):
    error = next(_validators()[name, form].iter_errors(document), None)
    if error is not None:
        raise ContractError(f"{error.json_path}: {error.message}")


def _require_unique(items, label):
    seen = set()
    for item in items:
        if item in seen:
            raise ContractError(f"duplicate {label} {item!r}")
        seen.add(item)
    return seen


def _require_one_commit_per_repository(revision):
    """A tree revision's `secondary` list names each other repository once."""
    _require_unique((entry["repository"] for entry in revision.get("secondary", [])), "secondary repository")


def _validate_review(document, form):
    _validate(document, "review-record", form)
    _require_one_commit_per_repository(document["artifact"]["ref"])
    findings = document["findings"]
    _require_unique((finding["id"] for finding in findings), "finding ID")
    for finding in findings:
        if finding["kind"] == "decision":
            decision = finding["decision"]
            options = _require_unique((option["id"] for option in decision.get("options", [])), "option ID")
            recommendation = decision["recommendation"]
            if "option" in recommendation and recommendation["option"] not in options:
                raise ContractError(f"{finding['id']}: recommendation names an unknown option")


def parse_review(raw: bytes, task_id: str) -> dict:
    document = _decode(raw)
    _validate_review(document, "submitted")
    if document["task"] != task_id:
        raise ContractError(f"review is for {document['task']}, expected {task_id}")
    return document


def _validate_decisions(document, form):
    _validate(document, "review-decisions", form)
    kind = document["review"]["kind"]
    for event in document["events"]:
        if "revision" not in event:
            continue
        if ("tree" in event["revision"]) != (kind == "impl"):
            route = ": a tree, with another repository's commit under its `secondary` list" if kind == "impl" else ""
            raise ContractError(f"{kind} decisions require revisions of the reviewed artifact kind{route}")
        _require_one_commit_per_repository(event["revision"])


def parse_decisions(raw: bytes, address: tuple[str, str, int]) -> dict:
    document = _decode(raw)
    _validate_decisions(document, "submitted")
    review = document["review"]
    if (review["task"], review["kind"], review["round"]) != address:
        raise ContractError(f"decisions address does not match {address}")
    return document


def validate_stored_review(document: dict) -> None:
    _validate_review(document, "stored")


def validate_stored_decisions(document: dict) -> None:
    _validate_decisions(document, "stored")


def encode(document: dict) -> bytes:
    """The one serialization of an attached JSON document: these bytes are hashed and written."""
    return (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
