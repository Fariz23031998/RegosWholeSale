"""Company-wide label custom variables: JS function bodies evaluated in a QuickJS sandbox.

Each variable is ``{"id", "name", "code", "enabled"}``. ``code`` is the body of
``function (item) { ... }`` where ``item`` holds the built-in label fields plus the
custom variables defined earlier in the list. The returned value becomes a plain
string field on the label row, so HTML templates and BarTender data sources use it
like any built-in field.
"""

import asyncio
import json
import logging
import re
import uuid
from dataclasses import dataclass
from typing import Any

import quickjs

from app.core.exceptions import bad_request
from app.services.label_render import SAMPLE_LABEL_FIELDS

logger = logging.getLogger(__name__)

CUSTOM_VARIABLES_KEY = "label_custom_variables"
MAX_CUSTOM_VARIABLES = 30
MAX_CODE_BYTES = 4_000
TIME_LIMIT_SECONDS = 0.05
MEMORY_LIMIT_BYTES = 16 * 1024 * 1024
MAX_STACK_BYTES = 256 * 1024

NAME_RE = re.compile(r"^[a-z_][a-z0-9_]{0,39}$")
RESERVED_NAMES = frozenset(SAMPLE_LABEL_FIELDS) | {
    "barcode_src",
    "qr_src",
    "image_src",
    "logos",
    "item",
}
_PRICE_LOG_RE = re.compile(r"\b(current_price|old_price)\b")

_PRELUDE = """
var __fns = {};
var __item = {};
function __str(value) {
  if (value === null || value === undefined) return "";
  if (typeof value === "object") {
    try { return JSON.stringify(value); } catch (e) { return ""; }
  }
  return String(value);
}
function __define(name, src) { __fns[name] = new Function("item", src); }
function __call(name) {
  var value = __str(__fns[name](Object.assign({}, __item)));
  __item[name] = value;
  return value;
}
"""


@dataclass(frozen=True)
class CustomVariableResult:
    name: str
    value: str
    error: str | None = None


def normalize_custom_variables(raw: Any) -> list[dict[str, Any]]:
    """Lenient read path: drop malformed or duplicate entries instead of failing."""
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        code = item.get("code")
        if not NAME_RE.match(name) or name in RESERVED_NAMES or name in seen:
            continue
        if not isinstance(code, str) or len(code.encode("utf-8")) > MAX_CODE_BYTES:
            continue
        seen.add(name)
        out.append(
            {
                "id": str(item.get("id") or "").strip() or str(uuid.uuid4()),
                "name": name,
                "code": code,
                "enabled": item.get("enabled", True) is not False,
            }
        )
        if len(out) >= MAX_CUSTOM_VARIABLES:
            break
    return out


def validate_custom_variables(raw: Any) -> list[dict[str, Any]]:
    """Strict write path: reject bad names, oversized code, and code that does not compile."""
    if not isinstance(raw, list):
        raise bad_request("Custom variables must be a list.", "INVALID_LABEL_CUSTOM_VARIABLE")
    if len(raw) > MAX_CUSTOM_VARIABLES:
        raise bad_request(
            f"At most {MAX_CUSTOM_VARIABLES} custom variables are allowed.",
            "INVALID_LABEL_CUSTOM_VARIABLE",
        )
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            raise bad_request("Invalid custom variable.", "INVALID_LABEL_CUSTOM_VARIABLE")
        name = str(item.get("name") or "").strip()
        if not NAME_RE.match(name):
            raise bad_request(
                f'Invalid variable name "{name}". Use lowercase letters, digits and "_", '
                "starting with a letter or \"_\" (max 40 characters).",
                "INVALID_LABEL_CUSTOM_VARIABLE",
            )
        if name in RESERVED_NAMES:
            raise bad_request(
                f'Variable name "{name}" is a built-in label field.',
                "INVALID_LABEL_CUSTOM_VARIABLE",
            )
        if name in seen:
            raise bad_request(
                f'Variable name "{name}" is used more than once.',
                "INVALID_LABEL_CUSTOM_VARIABLE",
            )
        seen.add(name)
        code = item.get("code")
        if not isinstance(code, str) or not code.strip():
            raise bad_request(
                f'Variable "{name}" has no code.', "INVALID_LABEL_CUSTOM_VARIABLE"
            )
        if len(code.encode("utf-8")) > MAX_CODE_BYTES:
            raise bad_request(
                f'Variable "{name}" code is larger than {MAX_CODE_BYTES} bytes.',
                "INVALID_LABEL_CUSTOM_VARIABLE",
            )
    variables = normalize_custom_variables(raw)
    for name, error in compile_errors(variables):
        raise bad_request(
            f'Variable "{name}" does not compile: {error}',
            "INVALID_LABEL_CUSTOM_VARIABLE",
        )
    return variables


def enabled_variables(variables: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    return [item for item in variables or [] if item.get("enabled", True)]


def references_price_log(variables: list[dict[str, Any]] | None) -> bool:
    return any(_PRICE_LOG_RE.search(item.get("code") or "") for item in enabled_variables(variables))


class _Sandbox:
    """One QuickJS context with every variable compiled; not thread-safe."""

    def __init__(self, variables: list[dict[str, Any]]):
        self.context = quickjs.Context()
        self.context.set_memory_limit(MEMORY_LIMIT_BYTES)
        self.context.set_max_stack_size(MAX_STACK_BYTES)
        self.context.set_time_limit(TIME_LIMIT_SECONDS)
        self.context.eval(_PRELUDE)
        self.names: list[str] = []
        self.compile_errors: dict[str, str] = {}
        for item in variables:
            name = item["name"]
            try:
                self.context.set("__name", name)
                self.context.set("__src", item["code"])
                self.context.eval("__define(__name, __src)")
            except Exception as exc:  # noqa: BLE001 - any JS failure disables just this variable
                self.compile_errors[name] = _error_text(exc)
            self.names.append(name)

    def run(self, row: dict[str, Any]) -> list[CustomVariableResult]:
        self.context.set("__row", json.dumps({key: _plain(value) for key, value in row.items()}))
        self.context.eval("__item = JSON.parse(__row)")
        results: list[CustomVariableResult] = []
        for name in self.names:
            self.context.set("__name", name)
            error = self.compile_errors.get(name)
            if error is None:
                try:
                    value = self.context.eval("__call(__name)")
                    results.append(CustomVariableResult(name, value if isinstance(value, str) else ""))
                    continue
                except Exception as exc:  # noqa: BLE001
                    error = _error_text(exc)
            self.context.eval('__item[__name] = ""')
            results.append(CustomVariableResult(name, "", error))
        return results


def compile_errors(variables: list[dict[str, Any]]) -> list[tuple[str, str]]:
    if not variables:
        return []
    sandbox = _Sandbox(variables)
    return list(sandbox.compile_errors.items())


def evaluate_rows(
    variables: list[dict[str, Any]], rows: list[dict[str, Any]]
) -> list[dict[str, str]]:
    """Values per row for the enabled variables. Failing variables yield ``""``."""
    active = enabled_variables(variables)
    if not active or not rows:
        return [{} for _ in rows]
    sandbox = _Sandbox(active)
    logged: set[str] = set()
    out: list[dict[str, str]] = []
    for row in rows:
        values: dict[str, str] = {}
        for result in sandbox.run(row):
            values[result.name] = result.value
            if result.error and result.name not in logged:
                logged.add(result.name)
                logger.warning("Label custom variable %r failed: %s", result.name, result.error)
        out.append(values)
    return out


def test_variables(
    variables: list[dict[str, Any]], row: dict[str, Any]
) -> list[CustomVariableResult]:
    active = enabled_variables(variables)
    if not active:
        return []
    return _Sandbox(active).run(row)


async def apply_custom_variables(
    variables: list[dict[str, Any]] | None, rows: list[dict[str, Any]]
) -> None:
    """Merge custom variable values into ``rows`` in place."""
    active = enabled_variables(variables)
    if not active or not rows:
        return
    values = await asyncio.to_thread(evaluate_rows, active, rows)
    for row, extra in zip(rows, values):
        row.update(extra)


def _plain(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _error_text(exc: Exception) -> str:
    text = str(exc).strip()
    first = text.splitlines()[0] if text else type(exc).__name__
    return first[:300]
