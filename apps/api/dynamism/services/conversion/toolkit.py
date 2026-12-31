"""Phase 2 organisation and IT tools.

Every tool is a pure function from form fields, optional uploaded files and options
to one or more output files. No tool calls a model and nothing is persisted.
"""

from __future__ import annotations

import base64
import csv
import difflib
import hashlib
import html as html_lib
import io
import json
import math
import os
import re
import secrets
import string
import tomllib
import uuid
from datetime import date, datetime, time as dt_time, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote, unquote, urlparse

import yaml

from ...errors import ErrorCode, DynamismError
from .hub import (
    MAX_TOTAL_BYTES,
    Output,
    Uploaded,
    _check_total,
    _err,
    _ext,
    _html_to_pdf,
    _open_image,
    _open_pdf,
    _option_float,
    _option_int,
    _parse_pages,
    _pdf_bytes,
    _require,
    _save_image,
    _stem,
    _text,
)

MAX_TEXT_CHARS = 500_000
MAX_ROWS = 20_000


def _require_text(options: dict[str, Any], key: str, label: str, *, required: bool = True, default: str = "") -> str:
    raw = options.get(key)
    value = str(raw) if raw is not None else default
    if required and not value.strip():
        raise _err(f"{label} is required.")
    if len(value) > MAX_TEXT_CHARS:
        raise _err(f"{label} is too long (limit {MAX_TEXT_CHARS} characters).")
    return value


def _s(options: dict[str, Any], key: str, default: str = "") -> str:
    raw = options.get(key)
    if raw is None:
        return default
    return str(raw).strip()


def _json_load(raw: str, label: str = "JSON"):
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise _err(f"{label} is not valid: {exc.msg} (line {exc.lineno}, column {exc.colno}).") from exc


def _json_records(value: Any, label: str = "JSON") -> list[dict[str, Any]]:
    if isinstance(value, list):
        records = value
    elif isinstance(value, dict):
        list_values = [item for item in value.values() if isinstance(item, list)]
        if len(list_values) == 1 and all(isinstance(item, dict) for item in list_values[0]):
            records = list_values[0]
        else:
            records = [value]
    else:
        raise _err(f"{label} must contain an object or an array of objects.")
    if not records:
        raise _err("The input has no records.")
    if not all(isinstance(item, dict) for item in records):
        raise _err("Every record must be a JSON object.")
    return records


def _safe_float(raw: Any, label: str) -> float:
    if raw is None or str(raw).strip() == "":
        return 0.0
    text = str(raw).strip().replace(",", "").replace("$", "").replace("€", "").replace("£", "")
    try:
        return float(text)
    except (TypeError, ValueError) as exc:
        raise _err(f"{label} must be a number (got {raw!r}).") from exc


def _file(files: list[Uploaded], *, required: bool = True) -> Uploaded | None:
    if not files:
        if required:
            raise _err("Choose a file first.")
        return None
    if len(files) > 1:
        raise _err("This tool accepts one file at a time.")
    return files[0]


def _parse_item_lines(raw: str, min_fields: int, label: str = "Items") -> list[list[str]]:
    rows: list[list[str]] = []
    for line_no, line in enumerate(raw.splitlines(), start=1):
        if not line.strip():
            continue
        if "|" in line:
            parts = [part.strip() for part in line.split("|")]
        elif "\t" in line:
            parts = [part.strip() for part in line.split("\t")]
        else:
            parts = [line.strip()]
        if len(parts) < min_fields:
            raise _err(f"{label} line {line_no} needs at least {min_fields} fields separated by |.")
        rows.append(parts)
    if not rows:
        raise _err(f"Add at least one line to {label}.")
    return rows


# --------------------------------------------------------------------------- data & developer
def _tool_json_studio(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    raw = _require_text(options, "text", "JSON input")
    parsed = _json_load(raw)
    indent_choice = _s(options, "indent", "2")
    if indent_choice == "minified":
        rendered = json.dumps(parsed, ensure_ascii=False, separators=(",", ":"))
    else:
        try:
            indent = int(indent_choice)
        except ValueError:
            indent = 2
        rendered = json.dumps(parsed, ensure_ascii=False, indent=indent, sort_keys=_s(options, "sort_keys") == "yes")
    return [Output("formatted.json", "application/json", (rendered + "\n").encode("utf-8"))]


def _tool_json_csv(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    raw = _require_text(options, "text", "Input")
    direction = _s(options, "direction", "JSON to CSV").lower()
    if direction.startswith("json"):
        records = _json_records(_json_load(raw))
        columns: list[str] = []
        for record in records:
            for key in record:
                if str(key) not in columns:
                    columns.append(str(key))
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(columns)
        for record in records:
            row = []
            for column in columns:
                value = record.get(column)
                if isinstance(value, (dict, list)):
                    row.append(json.dumps(value, ensure_ascii=False))
                elif value is None:
                    row.append("")
                elif isinstance(value, bool):
                    row.append("true" if value else "false")
                else:
                    row.append(value)
            writer.writerow(row)
        return [Output("data.csv", "text/csv", buffer.getvalue().encode("utf-8-sig"))]
    try:
        records = list(csv.DictReader(io.StringIO(raw)))
    except csv.Error as exc:
        raise _err(f"The CSV could not be read: {exc}.") from exc
    records = [{key: (value if value is not None else "") for key, value in row.items()} for row in records[:MAX_ROWS]]
    return [Output("data.json", "application/json", json.dumps(records, ensure_ascii=False, indent=2).encode("utf-8"))]


def _tool_json_yaml(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    raw = _require_text(options, "text", "Input")
    direction = _s(options, "direction", "JSON to YAML").lower()
    if direction.startswith("json"):
        parsed = _json_load(raw)
        try:
            rendered = yaml.safe_dump(parsed, sort_keys=False, allow_unicode=True)
        except yaml.YAMLError as exc:
            raise _err(f"The data could not be written as YAML: {exc}.") from exc
        return [Output("data.yaml", "application/yaml", rendered.encode("utf-8"))]
    try:
        parsed = yaml.safe_load(raw)
    except yaml.YAMLError as exc:
        raise _err(f"The YAML is not valid: {exc}.") from exc
    return [Output("data.json", "application/json", json.dumps(parsed, ensure_ascii=False, indent=2, default=str).encode("utf-8"))]


def _tool_toml_to_json(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    raw = _require_text(options, "text", "TOML input")
    try:
        parsed = tomllib.loads(raw)
    except tomllib.TOMLDecodeError as exc:
        raise _err(f"The TOML is not valid: {exc}.") from exc
    return [Output("data.json", "application/json", json.dumps(parsed, ensure_ascii=False, indent=2, default=str).encode("utf-8"))]


def _tool_xml_formatter(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    from defusedxml import ElementTree as SafeET
    import xml.etree.ElementTree as StdET

    raw = _require_text(options, "text", "XML input").strip()
    try:
        root = SafeET.fromstring(raw)
    except Exception as exc:  # noqa: BLE001 - defusedxml raises several parse errors
        raise _err(f"The XML is not valid: {str(exc)[:200]}.") from exc
    indent = _option_int(options, "indent", 2) or 2
    indent = 4 if indent >= 4 else 2
    StdET.indent(root, space=" " * indent)
    rendered = StdET.tostring(root, encoding="unicode")
    rendered = '<?xml version="1.0" encoding="UTF-8"?>\n' + rendered + "\n"
    return [Output("formatted.xml", "application/xml", rendered.encode("utf-8"))]


def _delimiter_for(choice: str) -> str | None:
    mapping = {"comma": ",", "tab": "\t", "semicolon": ";", "pipe": "|"}
    return mapping.get(choice.lower())


def _detect_delimiter(sample: str, choice: str) -> str:
    chosen = _delimiter_for(choice)
    if chosen:
        return chosen
    if choice.lower() == "auto":
        try:
            return csv.Sniffer().sniff(sample[:4096], delimiters=",;\t|").delimiter
        except csv.Error:
            pass
        return "\t" if "\t" in sample.splitlines()[0] else ","
    return ","


def _tool_csv_studio(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    raw = _require_text(options, "text", "CSV input")
    delimiter = _detect_delimiter(raw, _s(options, "delimiter", "auto"))
    try:
        rows = list(csv.reader(io.StringIO(raw), delimiter=delimiter))
    except csv.Error as exc:
        raise _err(f"The CSV could not be read: {exc}.") from exc
    rows = [row for row in rows if any(cell.strip() for cell in row)]
    if not rows:
        raise _err("The CSV is empty.")
    if len(rows) > MAX_ROWS + 1:
        raise _err(f"The CSV has more than {MAX_ROWS} rows.")
    has_header = _s(options, "has_header", "yes").lower() != "no"
    headers = [cell.strip() or f"column_{index + 1}" for index, cell in enumerate(rows[0])] if has_header else []
    data_rows = rows[1:] if has_header else rows
    width = max(len(row) for row in rows)
    if not headers:
        headers = [f"column_{index + 1}" for index in range(width)]
    seen: dict[str, int] = {}
    unique_headers: list[str] = []
    for header in headers:
        seen[header] = seen.get(header, 0) + 1
        unique_headers.append(header if seen[header] == 1 else f"{header}_{seen[header]}")
    empty_cells = 0
    sample: list[dict[str, str]] = []
    row_keys: list[tuple[str, ...]] = []
    for row in data_rows:
        padded = row + [""] * max(0, len(unique_headers) - len(row))
        empty_cells += sum(1 for cell in padded[: len(unique_headers)] if not cell.strip())
        row_keys.append(tuple(padded[: len(unique_headers)]))
        if len(sample) < 20:
            sample.append({unique_headers[i]: padded[i] for i in range(len(unique_headers))})
    duplicates = len(row_keys) - len(set(row_keys))
    report = {
        "rows": len(data_rows),
        "columns": len(unique_headers),
        "headers": unique_headers,
        "header_row": has_header,
        "delimiter": delimiter,
        "empty_cells": empty_cells,
        "duplicate_rows": duplicates,
        "sample": sample,
    }
    return [Output("csv-analysis.json", "application/json", json.dumps(report, ensure_ascii=False, indent=2).encode("utf-8"))]


def _tool_csv_tsv(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    raw = _require_text(options, "text", "Input")
    direction = _s(options, "direction", "CSV to TSV").lower()
    source, target = (",", "\t") if direction.startswith("csv") else ("\t", ",")
    try:
        rows = list(csv.reader(io.StringIO(raw), delimiter=source))
    except csv.Error as exc:
        raise _err(f"The input could not be read: {exc}.") from exc
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=target, lineterminator="\n")
    writer.writerows(rows)
    if direction.startswith("csv"):
        return [Output("data.tsv", "text/tab-separated-values", buffer.getvalue().encode("utf-8"))]
    return [Output("data.csv", "text/csv", buffer.getvalue().encode("utf-8"))]


def _sql_quote(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
            return "NULL"
        return str(value)
    text = json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else str(value)
    return "'" + text.replace("'", "''") + "'"


def _sql_type(values: list[Any]) -> str:
    present = [value for value in values if value is not None and value != ""]
    if not present:
        return "TEXT"
    if all(isinstance(value, bool) for value in present):
        return "INTEGER"
    if all(isinstance(value, int) and not isinstance(value, bool) for value in present):
        return "INTEGER"
    if all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in present):
        return "REAL"
    return "TEXT"


def _tool_csv_json_sql(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    raw = _require_text(options, "text", "Input")
    source = _s(options, "source", "CSV to SQL").lower()
    table = re.sub(r"[^A-Za-z0-9_]", "_", _s(options, "table_name", "data_table")) or "data_table"
    if source.startswith("json"):
        records = _json_records(_json_load(raw))
        columns: list[str] = []
        for record in records:
            for key in record:
                if str(key) not in columns:
                    columns.append(str(key))
    else:
        try:
            records = list(csv.DictReader(io.StringIO(raw)))
        except csv.Error as exc:
            raise _err(f"The CSV could not be read: {exc}.") from exc
        columns = [str(key) for key in (records[0].keys() if records else [])]
    if not records:
        raise _err("The input has no rows.")
    records = records[:MAX_ROWS]
    types = {column: _sql_type([record.get(column) for record in records]) for column in columns}
    col_sql = ",\n".join(f'  "{column.replace(chr(34), chr(34) * 2)}" {types[column]}' for column in columns)
    lines = [f'CREATE TABLE "{table}" (', col_sql, ");", ""]
    col_names = ", ".join(f'"{column.replace(chr(34), chr(34) * 2)}"' for column in columns)
    for record in records:
        values = ", ".join(_sql_quote(record.get(column)) for column in columns)
        lines.append(f'INSERT INTO "{table}" ({col_names}) VALUES ({values});')
    return [Output(f"{table}.sql", "application/sql", ("\n".join(lines) + "\n").encode("utf-8"))]


def _infer_schema(value: Any) -> dict[str, Any]:
    if value is None:
        return {"type": "null"}
    if isinstance(value, bool):
        return {"type": "boolean"}
    if isinstance(value, int):
        return {"type": "integer"}
    if isinstance(value, float):
        return {"type": "number"}
    if isinstance(value, str):
        return {"type": "string"}
    if isinstance(value, list):
        if not value:
            return {"type": "array", "items": {}}
        merged = _infer_schema(value[0])
        for item in value[1:]:
            merged = _merge_schema(merged, _infer_schema(item))
        return {"type": "array", "items": merged}
    if isinstance(value, dict):
        properties = {str(key): _infer_schema(item) for key, item in value.items()}
        schema: dict[str, Any] = {"type": "object", "properties": properties}
        if properties:
            schema["required"] = [str(key) for key in value.keys()]
        return schema
    return {"type": "string"}


def _merge_schema(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    if left == right:
        return left
    if left.get("type") == right.get("type") == "object":
        properties = dict(left.get("properties") or {})
        for key, schema in (right.get("properties") or {}).items():
            properties[key] = _merge_schema(properties[key], schema) if key in properties else schema
        return {"type": "object", "properties": properties}
    if left.get("type") == right.get("type") == "array":
        return {"type": "array", "items": _merge_schema(left.get("items") or {}, right.get("items") or {})}
    left_type = left.get("type")
    right_type = right.get("type")
    if left_type == "null":
        return {"type": [right_type, "null"]} if isinstance(right_type, str) else right
    if right_type == "null":
        return {"type": [left_type, "null"]} if isinstance(left_type, str) else left
    return {"anyOf": [left, right]}


def _ts_primitive(schema: dict[str, Any], name: str, interfaces: list[tuple[str, dict[str, Any]]]) -> str:
    kind = schema.get("type")
    if isinstance(kind, list):
        return " | ".join(_ts_primitive({**schema, "type": item}, name, interfaces) for item in kind)
    if kind == "string":
        return "string"
    if kind == "integer" or kind == "number":
        return "number"
    if kind == "boolean":
        return "boolean"
    if kind == "null":
        return "null"
    if kind == "array":
        items = schema.get("items") or {}
        item_type = _ts_primitive(items, f"{name}Item", interfaces)
        if " | " in item_type or "{" in item_type:
            return f"({item_type})[]"
        return f"{item_type}[]"
    if kind == "object":
        properties = schema.get("properties") or {}
        if not properties:
            return "Record<string, unknown>"
        interface_name = re.sub(r"[^A-Za-z0-9_]", "", name) or "Item"
        fields = []
        for key, child in properties.items():
            safe_key = key if re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$]*", key) else json.dumps(key)
            fields.append(f"  {safe_key}: {_ts_primitive(child, f'{interface_name}_{key}', interfaces)};")
        interfaces.append((interface_name, {}))
        return "{\n" + "\n".join(fields) + "\n}"
    if "anyOf" in schema:
        return " | ".join(_ts_primitive(item, name, interfaces) for item in schema["anyOf"])
    return "unknown"


def _tool_json_typescript_schema(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    raw = _require_text(options, "text", "JSON input")
    parsed = _json_load(raw)
    root = re.sub(r"[^A-Za-z0-9_]", "", _s(options, "root_name", "Root")) or "Root"
    if not root[0].isalpha() and root[0] != "_":
        root = f"_{root}"
    schema = _infer_schema(parsed)
    schema = {"$schema": "https://json-schema.org/draft/2020-12/schema", "title": root, **schema}
    interfaces: list[tuple[str, dict[str, Any]]] = []
    root_type = _ts_primitive(_infer_schema(parsed), root, interfaces)
    if root_type.startswith("{\n"):
        ts = f"export interface {root} {root_type}\n"
    else:
        ts = f"export type {root} = {root_type};\n"
    return [
        Output(f"{root}.ts", "text/typescript", ts.encode("utf-8")),
        Output(f"{root}.schema.json", "application/json", json.dumps(schema, ensure_ascii=False, indent=2).encode("utf-8")),
    ]


def _tool_diff_checker(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    left = str(options.get("text_a") or "")
    right = str(options.get("text_b") or "")
    if len(left) > MAX_TEXT_CHARS or len(right) > MAX_TEXT_CHARS:
        raise _err("Each text input must be 500,000 characters or less.")
    ignore_space = _s(options, "ignore_whitespace", "no") == "yes"
    left_lines = left.splitlines()
    right_lines = right.splitlines()
    if ignore_space:
        cmp_left = [re.sub(r"\s+", " ", line).strip() for line in left_lines]
        cmp_right = [re.sub(r"\s+", " ", line).strip() for line in right_lines]
    else:
        cmp_left, cmp_right = left_lines, right_lines
    diff = list(difflib.unified_diff(cmp_left, cmp_right, fromfile="A", tofile="B", lineterm=""))
    added = sum(1 for line in diff if line.startswith("+") and not line.startswith("+++"))
    removed = sum(1 for line in diff if line.startswith("-") and not line.startswith("---"))
    if not diff:
        body = "No differences found.\n"
    else:
        body = f"# Added lines: {added}\n# Removed lines: {removed}\n" + "\n".join(diff) + "\n"
    return [Output("diff.txt", "text/plain", body.encode("utf-8"))]


def _tool_regex_tester(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    pattern = str(options.get("pattern") or "")
    if not pattern:
        raise _err("Pattern is required.")
    text = _require_text(options, "text", "Test text", required=False)
    flag_text = _s(options, "flags", "")
    flags = 0
    for letter in flag_text.lower():
        if letter == "i":
            flags |= re.IGNORECASE
        elif letter == "m":
            flags |= re.MULTILINE
        elif letter == "s":
            flags |= re.DOTALL
        elif letter == "x":
            flags |= re.VERBOSE
        elif letter == "a":
            flags |= re.ASCII
        elif letter in {"g", "u"}:
            continue
        elif not letter.isspace():
            raise _err(f"Unknown regex flag {letter!r}. Use i, m, s, x or a.")
    try:
        compiled = re.compile(pattern, flags)
    except re.error as exc:
        raise _err(f"The regular expression is not valid: {exc}.") from exc
    matches = []
    for match in compiled.finditer(text):
        matches.append(
            {
                "match": match.group(0),
                "start": match.start(),
                "end": match.end(),
                "groups": list(match.groups()),
                "named_groups": match.groupdict(),
            }
        )
        if len(matches) >= 1000:
            break
    report: dict[str, Any] = {
        "pattern": pattern,
        "flags": flag_text,
        "match_count": len(matches),
        "truncated": len(matches) >= 1000,
        "matches": matches,
    }
    replacement = str(options.get("replacement") or "")
    if replacement:
        try:
            replaced = compiled.sub(replacement, text)
        except re.error as exc:
            raise _err(f"The replacement pattern is not valid: {exc}.") from exc
        report["replaced_preview"] = replaced[:5000]
        report["replaced_length"] = len(replaced)
    return [Output("regex-report.json", "application/json", json.dumps(report, ensure_ascii=False, indent=2).encode("utf-8"))]


def _tool_base64(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    raw = _require_text(options, "text", "Input")
    direction = _s(options, "direction", "Encode").lower()
    if direction.startswith("dec"):
        try:
            decoded = base64.b64decode("".join(raw.split()), validate=True)
        except Exception as exc:  # noqa: BLE001
            raise _err("The input is not valid Base64.") from exc
        return [Output("decoded.txt", "text/plain", decoded)]
    return [Output("encoded.txt", "text/plain", base64.b64encode(raw.encode("utf-8")))]


def _tool_url_encode(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    raw = _require_text(options, "text", "Input")
    direction = _s(options, "direction", "Encode").lower()
    mode = _s(options, "mode", "Component").lower()
    if direction.startswith("dec"):
        result = unquote(raw)
        name = "decoded.txt"
    else:
        if mode.startswith("full"):
            result = quote(raw, safe=":/?&=#%+@;,$[]!*'()~")
        else:
            result = quote(raw, safe="")
        name = "encoded.txt"
    return [Output(name, "text/plain", result.encode("utf-8"))]


def _b64url_decode(segment: str) -> bytes:
    padded = segment + "=" * (-len(segment) % 4)
    try:
        return base64.urlsafe_b64decode(padded.encode("ascii"))
    except Exception as exc:  # noqa: BLE001
        raise _err("The JWT segment is not valid Base64URL.") from exc


def _iso_claim(value: Any) -> str | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc).isoformat().replace("+00:00", "Z")
        except (OverflowError, OSError, ValueError):
            return None
    return None


def _tool_jwt_decoder(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    token = _require_text(options, "token", "JWT").strip()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    parts = token.split(".")
    if len(parts) != 3:
        raise _err("A JWT must have three parts separated by dots.")
    try:
        header = json.loads(_b64url_decode(parts[0]).decode("utf-8"))
        payload = json.loads(_b64url_decode(parts[1]).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise _err("The JWT header or payload is not valid JSON.") from exc
    if not isinstance(header, dict) or not isinstance(payload, dict):
        raise _err("The JWT header and payload must be JSON objects.")
    now = datetime.now(timezone.utc).timestamp()
    claims: dict[str, Any] = {}
    for key in ("exp", "iat", "nbf"):
        if key in payload:
            iso = _iso_claim(payload[key])
            claims[key] = {"value": payload[key], "iso": iso}
            if isinstance(payload[key], (int, float)):
                claims[key]["status"] = "expired" if key == "exp" and payload[key] < now else (
                    "not_yet_valid" if key == "nbf" and payload[key] > now else "ok"
                )
    report = {
        "header": header,
        "payload": payload,
        "signature_present": bool(parts[2]),
        "signature_verified": False,
        "claims": claims,
        "note": "Decoded locally. The signature was not verified. Do not trust this token without verification.",
    }
    return [Output("jwt-decoded.json", "application/json", json.dumps(report, ensure_ascii=False, indent=2).encode("utf-8"))]


def _uuid_v7() -> str:
    timestamp_ms = int(datetime.now(timezone.utc).timestamp() * 1000) & ((1 << 48) - 1)
    random_a = secrets.randbits(12)
    random_b = secrets.randbits(62)
    value = (timestamp_ms << 80) | (0x7 << 76) | (random_a << 64) | (0x2 << 62) | random_b
    return str(uuid.UUID(int=value))


def _tool_uuid_generator(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    count = max(1, min(100, _option_int(options, "count", 5) or 5))
    version = _s(options, "version", "v4").lower()
    uppercase = _s(options, "uppercase", "no").lower() == "yes"
    values = []
    for _ in range(count):
        if version == "v7":
            value = _uuid_v7()
        elif version == "v4":
            value = str(uuid.uuid4())
        else:
            raise _err("Choose UUID version v4 or v7.")
        values.append(value.upper() if uppercase else value)
    return [Output("uuids.txt", "text/plain", ("\n".join(values) + "\n").encode("utf-8"))]


def _parse_timestamp(value: str) -> datetime:
    raw = value.strip()
    if not raw or raw.lower() == "now":
        return datetime.now(timezone.utc)
    normalized = raw.replace("Z", "+00:00")
    if re.fullmatch(r"-?\d+(?:\.\d+)?", normalized):
        number = float(normalized)
        if abs(number) >= 1e11:
            number /= 1000.0
        try:
            return datetime.fromtimestamp(number, tz=timezone.utc)
        except (OverflowError, OSError, ValueError) as exc:
            raise _err("The Unix timestamp is outside the supported range.") from exc
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise _err("Enter a Unix timestamp (seconds or milliseconds) or an ISO date such as 2026-12-27T10:30:00Z.") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _tool_timestamp_converter(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    raw = _s(options, "value", "")
    dt = _parse_timestamp(raw)
    report = {
        "input": raw or "now",
        "unix_seconds": int(dt.timestamp()),
        "unix_milliseconds": int(dt.timestamp() * 1000),
        "iso_utc": dt.isoformat().replace("+00:00", "Z"),
        "date_utc": dt.strftime("%Y-%m-%d"),
        "time_utc": dt.strftime("%H:%M:%S"),
        "weekday": dt.strftime("%A"),
        "timezone": "UTC",
    }
    return [Output("timestamp.json", "application/json", json.dumps(report, indent=2).encode("utf-8"))]


_CRON_MONTHS = {name: index + 1 for index, name in enumerate(["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"])}
_CRON_DAYS = {name: index for index, name in enumerate(["SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT"])}


def _parse_cron_field(field: str, minimum: int, maximum: int, names: dict[str, int] | None = None) -> tuple[set[int], str]:
    values: set[int] = set()
    for piece in field.split(","):
        piece = piece.strip().upper()
        if not piece:
            raise _err(f"Empty value in cron field {field!r}.")
        step = 1
        if "/" in piece:
            base, step_text = piece.split("/", 1)
            if not re.fullmatch(r"\d+", step_text) or int(step_text) < 1:
                raise _err(f"Invalid cron step in {piece!r}.")
            step = int(step_text)
        else:
            base = piece
        if base in {"*", "?"}:
            start, end = minimum, maximum
        elif "-" in base:
            left, right = base.split("-", 1)
            start = names[left] if names and left in names else int(left)
            end = names[right] if names and right in names else int(right)
        elif names and base in names:
            start = end = names[base]
        elif re.fullmatch(r"\d+", base):
            start = end = int(base)
        else:
            raise _err(f"Invalid cron value {piece!r}.")
        if start < minimum or end > maximum or start > end:
            raise _err(f"Cron value {piece!r} is outside the range {minimum}-{maximum}.")
        values.update(range(start, end + 1, step))
    return values, field


def _cron_explain(field: str, label: str, minimum: int, maximum: int, names: dict[str, int] | None = None) -> str:
    _parse_cron_field(field, minimum, maximum, names)
    if field in {"*", "?"}:
        return f"{label}: every value"
    if field.startswith("*/"):
        return f"{label}: every {field[2:]}"
    if "," in field:
        return f"{label}: one of {field}"
    if "-" in field:
        return f"{label}: range {field}"
    return f"{label}: {field}"


_CRON_PRESETS = {
    "every-minute": "* * * * *",
    "every-5-minutes": "*/5 * * * *",
    "hourly": "0 * * * *",
    "daily-midnight": "0 0 * * *",
    "weekdays-9am": "0 9 * * 1-5",
    "weekly-sunday-midnight": "0 0 * * 0",
    "monthly-1st-midnight": "0 0 1 * *",
}


def _cron_next(expression: str, count: int) -> tuple[list[str], dict[str, Any]]:
    fields = expression.split()
    if len(fields) != 5:
        raise _err("Cron expressions must have five fields: minute hour day month weekday.")
    minutes, _ = _parse_cron_field(fields[0], 0, 59)
    hours, _ = _parse_cron_field(fields[1], 0, 23)
    days, _ = _parse_cron_field(fields[2], 1, 31)
    months, _ = _parse_cron_field(fields[3], 1, 12, _CRON_MONTHS)
    weekdays, _ = _parse_cron_field(fields[4], 0, 7)
    weekdays = {0 if value == 7 else value for value in weekdays}
    dom_any = fields[2] in {"*", "?"}
    dow_any = fields[4] in {"*", "?"}
    explanation = {
        "minute": _cron_explain(fields[0], "Minute", 0, 59),
        "hour": _cron_explain(fields[1], "Hour", 0, 23),
        "day_of_month": _cron_explain(fields[2], "Day of month", 1, 31),
        "month": _cron_explain(fields[3], "Month", 1, 12, _CRON_MONTHS),
        "day_of_week": _cron_explain(fields[4], "Day of week", 0, 7, _CRON_DAYS),
        "summary": f"Runs at minute {fields[0]}, hour {fields[1]}, day {fields[2]}, month {fields[3]}, weekday {fields[4]}.",
    }
    start = datetime.now(timezone.utc).replace(second=0, microsecond=0) + timedelta(minutes=1)
    found: list[str] = []
    sorted_hours = sorted(hours)
    sorted_minutes = sorted(minutes)
    current_day = start.date()
    last_day = (start + timedelta(days=366 * 5)).date()
    while current_day <= last_day and len(found) < count:
        cron_dow = (current_day.weekday() + 1) % 7
        if dom_any and dow_any:
            day_match = True
        elif dom_any:
            day_match = cron_dow in weekdays
        elif dow_any:
            day_match = current_day.day in days
        else:
            day_match = current_day.day in days or cron_dow in weekdays
        if current_day.month in months and day_match:
            for hour in sorted_hours:
                for minute in sorted_minutes:
                    candidate = datetime.combine(current_day, dt_time(hour, minute), tzinfo=timezone.utc)
                    if candidate < start:
                        continue
                    found.append(candidate.strftime("%Y-%m-%dT%H:%M:%SZ"))
                    if len(found) >= count:
                        break
                if len(found) >= count:
                    break
        current_day += timedelta(days=1)
    if not found:
        raise _err("This cron expression has no upcoming runs in the next five years.")
    return found, explanation


def _tool_cron_helper(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    preset = _s(options, "preset", "custom").lower()
    expression = _CRON_PRESETS.get(preset, "") if preset != "custom" else _s(options, "expression", "*/5 * * * *")
    expression = re.sub(r"\s+", " ", expression).strip()
    count = max(1, min(20, _option_int(options, "count", 5) or 5))
    runs, explanation = _cron_next(expression, count)
    report = {
        "expression": expression,
        "preset": preset,
        "valid": True,
        "explanation": explanation,
        "next_runs_utc": runs,
        "timezone": "UTC",
    }
    return [Output("cron-report.json", "application/json", json.dumps(report, indent=2).encode("utf-8"))]


_SQL_KEYWORDS = {
    "SELECT", "FROM", "WHERE", "GROUP", "BY", "ORDER", "HAVING", "LIMIT", "OFFSET", "JOIN", "LEFT",
    "RIGHT", "INNER", "OUTER", "FULL", "CROSS", "UNION", "ALL", "INSERT", "INTO", "VALUES", "UPDATE",
    "SET", "DELETE", "CREATE", "TABLE", "ALTER", "DROP", "INDEX", "VIEW", "AS", "ON", "AND", "OR",
    "NOT", "NULL", "IS", "IN", "LIKE", "BETWEEN", "CASE", "WHEN", "THEN", "ELSE", "END", "DISTINCT",
    "ASC", "DESC", "PRIMARY", "KEY", "FOREIGN", "REFERENCES", "DEFAULT", "IF", "EXISTS", "RETURNING",
    "WITH", "CAST", "COUNT", "SUM", "AVG", "MIN", "MAX",
}
_SQL_CLAUSES = {"SELECT", "FROM", "WHERE", "GROUP BY", "ORDER BY", "HAVING", "LIMIT", "OFFSET", "UNION", "UNION ALL", "INSERT INTO", "VALUES", "UPDATE", "SET", "DELETE FROM", "LEFT JOIN", "RIGHT JOIN", "INNER JOIN", "FULL JOIN", "CROSS JOIN", "JOIN", "ON"}
_SQL_TOKEN_RE = re.compile(
    r"(--[^\n]*|/\*.*?\*/|'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|`[^`]*`|\[[^\]]*\]|\s+|[A-Za-z_][A-Za-z0-9_$]*|\d+(?:\.\d+)?|<>|!=|<=|>=|\|\||[^\s])",
    re.S,
)


def _format_sql(sql: str) -> str:
    raw_tokens = _SQL_TOKEN_RE.findall(sql)
    tokens: list[tuple[str, str]] = []
    for token in raw_tokens:
        if token.isspace():
            continue
        if token.startswith(("'", '"', "`", "[", "--", "/*")):
            tokens.append(("literal", token))
        else:
            upper = token.upper()
            if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$]*", token) and upper in _SQL_KEYWORDS:
                tokens.append(("word", upper))
            else:
                tokens.append(("word", token))
    lines: list[str] = []
    current = ""
    indent = 0
    index = 0
    while index < len(tokens):
        kind, token = tokens[index]
        upper = token.upper()
        combined = upper
        if kind == "word" and index + 1 < len(tokens) and tokens[index + 1][0] == "word":
            pair = f"{upper} {tokens[index + 1][1].upper()}"
            if pair in _SQL_CLAUSES:
                combined = pair
        if kind == "word" and combined in _SQL_CLAUSES and current.strip():
            lines.append("  " * indent + current.strip())
            current = ""
        token_text = token
        if combined != upper and combined in _SQL_CLAUSES:
            token_text = combined
            index += 2
        else:
            index += 1
        if token_text == "(":
            if current and not current.endswith((" ", ".")):
                current += " "
            current += "("
            indent += 1
        elif token_text == ")":
            indent = max(0, indent - 1)
            current = current.rstrip() + ")"
        elif token_text == ",":
            current = current.rstrip() + ", "
        elif token_text == ";":
            current = current.rstrip() + ";"
            if current.strip():
                lines.append("  " * indent + current.strip())
                current = ""
        elif token_text == ".":
            current = current.rstrip() + "."
        elif token_text in {"<>", "!=", "<=", ">=", "=", "<", ">", "+", "-", "*", "/", "||"}:
            current = current.rstrip() + f" {token_text} "
        else:
            if current and not current.endswith((" ", "(", ".")):
                current += " "
            current += token_text
    if current.strip():
        lines.append("  " * indent + current.strip())
    return "\n".join(lines).strip() + "\n"


def _tool_sql_formatter(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    sql = _require_text(options, "sql", "SQL input").strip()
    if not sql:
        raise _err("SQL input is required.")
    return [Output("formatted.sql", "application/sql", _format_sql(sql).encode("utf-8"))]


def _split_css_strings(value: str) -> list[tuple[bool, str]]:
    parts: list[tuple[bool, str]] = []
    buffer = ""
    index = 0
    while index < len(value):
        char = value[index]
        if char in {'"', "'"}:
            if buffer:
                parts.append((False, buffer))
                buffer = ""
            quote_char = char
            literal = char
            index += 1
            while index < len(value):
                literal += value[index]
                if value[index] == "\\" and index + 1 < len(value):
                    index += 1
                    literal += value[index]
                elif value[index] == quote_char:
                    break
                index += 1
            parts.append((True, literal))
            index += 1
            continue
        buffer += char
        index += 1
    if buffer:
        parts.append((False, buffer))
    return parts


def _css_minify(css: str) -> str:
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    out = ""
    for is_string, part in _split_css_strings(css):
        if is_string:
            out += part
        else:
            part = re.sub(r"\s+", " ", part)
            part = re.sub(r"\s*([{}:;,>+~])\s*", r"\1", part)
            part = part.replace(":0 0", ":0 0")
            out += part
    return out.strip()


def _css_format(css: str) -> str:
    css = _css_minify(css)
    out = ""
    indent = 0
    for is_string, part in _split_css_strings(css):
        if is_string:
            out += part
            continue
        for char in part:
            if char == "{":
                out = out.rstrip() + " {\n"
                indent += 1
                out += "  " * indent
            elif char == "}":
                indent = max(0, indent - 1)
                out = out.rstrip() + "\n" + "  " * indent + "}\n" + "  " * indent
            elif char == ";":
                out = out.rstrip() + ";\n" + "  " * indent
            elif char == ":":
                out = out.rstrip() + ": "
            elif char == ",":
                out = out.rstrip() + ", "
            else:
                out += char
    return re.sub(r"[ \t]+\n", "\n", out).strip() + "\n"


def _tool_html_css_formatter(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    from bs4 import BeautifulSoup, Comment

    raw = _require_text(options, "input", "Input")
    mode = _s(options, "mode", "HTML").lower()
    action = _s(options, "action", "Format").lower()
    if mode.startswith("css"):
        rendered = _css_format(raw) if action.startswith("format") else _css_minify(raw) + "\n"
        return [Output("styles.css", "text/css", rendered.encode("utf-8"))]
    try:
        soup = BeautifulSoup(raw, "html.parser")
    except Exception as exc:  # noqa: BLE001
        raise _err(f"The HTML could not be parsed: {exc}.") from exc
    if action.startswith("min"):
        for node in soup.find_all(string=lambda text: isinstance(text, Comment)):
            node.extract()
        rendered = re.sub(r">\s+<", "><", str(soup)).strip()
    else:
        rendered = soup.prettify()
    return [Output("formatted.html", "text/html", (rendered + "\n").encode("utf-8"))]


def _tool_env_validator(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    raw = _require_text(options, "text", "Environment file text")
    errors: list[str] = []
    warnings: list[str] = []
    variables: list[dict[str, Any]] = []
    seen: dict[str, int] = {}
    for line_no, raw_line in enumerate(raw.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            errors.append(f"Line {line_no}: missing '='.")
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]*", key):
            errors.append(f"Line {line_no}: invalid variable name {key!r}.")
            continue
        if key in seen:
            warnings.append(f"Line {line_no}: duplicate key {key} (first on line {seen[key]}).")
        else:
            seen[key] = line_no
        if value == "":
            warnings.append(f"Line {line_no}: {key} has an empty value.")
        elif value[0] in {'"', "'"}:
            if len(value) < 2 or value[-1] != value[0]:
                errors.append(f"Line {line_no}: {key} has an unclosed quote.")
        elif re.search(r"\s", value):
            warnings.append(f"Line {line_no}: {key} contains spaces and is not quoted.")
        lowered = key.lower()
        if any(word in lowered for word in ("password", "secret", "token", "api_key", "private_key")):
            clean = value.strip("\"'")
            if clean.lower() in {"", "changeme", "password", "secret", "test", "1234", "admin"} or len(clean) < 8:
                warnings.append(f"Line {line_no}: {key} looks like a weak or placeholder secret.")
        variables.append({"line": line_no, "key": key, "has_value": bool(value), "value_preview": (value[:2] + "***") if len(value) > 2 else "***"})
    report = {
        "valid": not errors,
        "variables_count": len(variables),
        "variables": variables,
        "errors": errors,
        "warnings": warnings,
    }
    return [Output("env-report.json", "application/json", json.dumps(report, ensure_ascii=False, indent=2).encode("utf-8"))]


# --------------------------------------------------------------------------- security & privacy
_PASSPHRASE_WORDS = (
    "apple anchor arrow autumn beacon berry breeze bridge candle canyon cedar citrus clover cobalt comet coral "
    "crystal delta desert ember falcon fern forest garden glacier harbor hazel horizon island ivory jasmine "
    "juniper kettle lantern lemon linen lotus maple meadow meteor mist nectar ocean olive orbit orchid pebble "
    "pepper pine planet plum pocket prism quartz quiet rabbit river rocket saddle saffron shadow silver solar "
    "sparrow spice spring spruce stone summit sunset swift tiger timber topaz trail tulip valley velvet violet "
    "willow winter amber bamboo basil blossom brook butter cedar cherry cloud cocoa copper cotton daisy dawn "
    "dolphin eagle earth echo field flame flint flower galaxy golden granite grape grove honey indigo jade jungle "
    "kiwi lake leaf light lunar mango marble marsh mint moon moss nutmeg oak oasis onion opal palm papaya peach "
    "pearl pine pollen pond poppy pumpkin rainbow raven reef rice ripple rose ruby sage sand shell sky snow "
    "spark star straw sugar sun tanager teal thorn thunder tide toast turtle umber urchin vanilla vapor vine "
    "wave wheat whisper wind wood yarn zephyr"
).split()


def _tool_password_generator(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    mode = _s(options, "mode", "Password").lower()
    count = max(1, min(20, _option_int(options, "count", 3) or 3))
    if mode.startswith("passphrase"):
        word_count = max(3, min(10, _option_int(options, "word_count", 4) or 4))
        separator = _s(options, "separator", "-")
        if len(separator) > 3:
            raise _err("Separator must be at most 3 characters.")
        values = []
        for _ in range(count):
            words = [secrets.choice(_PASSPHRASE_WORDS) for _ in range(word_count)]
            if _s(options, "uppercase", "yes").lower() == "yes":
                words[0] = words[0].capitalize()
            if _s(options, "digits", "yes").lower() == "yes":
                words.append(str(secrets.randbelow(100)))
            values.append(separator.join(words))
    else:
        length = max(8, min(128, _option_int(options, "length", 16) or 16))
        lower = string.ascii_lowercase if _s(options, "lowercase", "yes").lower() != "no" else ""
        upper = string.ascii_uppercase if _s(options, "uppercase", "yes").lower() != "no" else ""
        digits = string.digits if _s(options, "digits", "yes").lower() != "no" else ""
        symbols = "!@#$%^&*()-_=+[]{};:,.?/" if _s(options, "symbols", "yes").lower() != "no" else ""
        pools = [pool for pool in (lower, upper, digits, symbols) if pool]
        if not pools:
            raise _err("Choose at least one character type.")
        alphabet = "".join(pools)
        values = []
        for _ in range(count):
            chars = [secrets.choice(pool) for pool in pools]
            chars += [secrets.choice(alphabet) for _ in range(length - len(chars))]
            secrets.SystemRandom().shuffle(chars)
            values.append("".join(chars))
    return [Output("passwords.txt", "text/plain", ("\n".join(values) + "\n").encode("utf-8"))]


def _tool_text_redactor(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    text = _require_text(options, "text", "Text")
    terms_raw = _require_text(options, "terms", "Terms to redact")
    terms = [term.strip() for term in re.split(r"[\n,]+", terms_raw) if term.strip()]
    if not terms:
        raise _err("Add at least one term to redact.")
    replacement = str(options.get("replacement") if options.get("replacement") is not None else "[REDACTED]")
    mode = _s(options, "mode", "Literal").lower()
    total = 0
    redacted = text
    if mode.startswith("regex"):
        for term in terms:
            try:
                compiled = re.compile(term)
            except re.error as exc:
                raise _err(f"Invalid regular expression {term!r}: {exc}.") from exc
            redacted, count = compiled.subn(replacement, redacted)
            total += count
    else:
        for term in sorted(terms, key=len, reverse=True):
            total += redacted.count(term)
            redacted = redacted.replace(term, replacement)
    if total == 0:
        raise _err("None of the redaction terms were found in the text.")
    return [Output("redacted.txt", "text/plain", redacted.encode("utf-8"))]


def _tool_exif_viewer_remover(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    from PIL import ExifTags, Image, ImageOps

    item = _file(files)
    assert item is not None
    mode = _s(options, "mode", "View EXIF").lower()
    try:
        image = Image.open(io.BytesIO(item.data))
        image.load()
        image = ImageOps.exif_transpose(image)
    except Exception as exc:  # noqa: BLE001
        raise _err("The image could not be opened.") from exc
    if mode.startswith("remove"):
        ext = _ext(item.filename).lstrip(".") or "png"
        fmt = "jpg" if ext in {"jpg", "jpeg"} else ("tiff" if ext in {"tif", "tiff"} else ext)
        if fmt not in {"jpg", "png", "webp", "tiff", "gif", "bmp"}:
            fmt = "png"
        data, mime, out_ext = _save_image(image.copy(), fmt, quality=95)
        return [Output(f"{_stem(item.filename)}-clean.{out_ext}", mime, data)]
    raw_exif = image.getexif()
    tags: dict[str, Any] = {}
    for tag_id, value in raw_exif.items():
        tag = ExifTags.TAGS.get(tag_id, str(tag_id))
        if isinstance(value, bytes):
            tags[str(tag)] = f"<{len(value)} bytes>"
        elif isinstance(value, dict):
            tags[str(tag)] = {str(k): str(v) for k, v in value.items()}
        else:
            tags[str(tag)] = str(value)
    gps: dict[str, str] = {}
    try:
        gps_ifd = raw_exif.get_ifd(ExifTags.IFD.GPSInfo)
        for tag_id, value in gps_ifd.items():
            gps[str(ExifTags.GPSTAGS.get(tag_id, tag_id))] = str(value)
    except Exception:  # noqa: BLE001
        gps = {}
    report = {
        "filename": item.filename,
        "width": image.width,
        "height": image.height,
        "format": image.format or _ext(item.filename).lstrip(".").upper(),
        "mode": image.mode,
        "has_exif": bool(raw_exif),
        "exif": tags,
        "gps": gps,
    }
    return [Output(f"{_stem(item.filename)}-exif.json", "application/json", json.dumps(report, ensure_ascii=False, indent=2).encode("utf-8"))]


def _tool_hash_generator(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    item = _file(files, required=False)
    algorithm = _s(options, "algorithm", "All").lower()
    if item is not None:
        payload = item.data
        source = item.filename
    else:
        text = _require_text(options, "text", "Text or file")
        payload = text.encode("utf-8")
        source = "text"
    algorithms = {
        "sha256": hashlib.sha256,
        "sha512": hashlib.sha512,
        "sha1": hashlib.sha1,
        "md5": hashlib.md5,
    }
    if algorithm == "all":
        selected = list(algorithms)
    else:
        key = algorithm.replace("-", "").lower()
        if key not in algorithms:
            raise _err("Choose All, SHA-256, SHA-512, SHA-1 or MD5.")
        selected = [key]
    labels = {"sha256": "SHA-256", "sha512": "SHA-512", "sha1": "SHA-1", "md5": "MD5"}
    hashes = {labels[name]: algorithms[name](payload).hexdigest() for name in selected}
    report = {"source": source, "size_bytes": len(payload), "hashes": hashes}
    return [Output("hash-report.json", "application/json", json.dumps(report, indent=2).encode("utf-8"))]


def _derive_key(password: str, salt: bytes) -> bytes:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

    return PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=200_000).derive(password.encode("utf-8"))


def _tool_file_encrypt_decrypt(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    item = _file(files)
    assert item is not None
    password = _require_text(options, "password", "Password")
    mode = _s(options, "mode", "Encrypt").lower()
    magic = b"DYNF1"
    if mode.startswith("enc"):
        salt = os.urandom(16)
        nonce = os.urandom(12)
        ciphertext = AESGCM(_derive_key(password, salt)).encrypt(nonce, item.data, magic)
        return [Output(f"{Path(item.filename).name}.dynenc", "application/octet-stream", magic + salt + nonce + ciphertext)]
    data = item.data
    if not data.startswith(magic) or len(data) < len(magic) + 28 + 16:
        raise _err("This is not a DYNAMISM encrypted file.")
    salt = data[len(magic) : len(magic) + 16]
    nonce = data[len(magic) + 16 : len(magic) + 28]
    ciphertext = data[len(magic) + 28 :]
    try:
        plain = AESGCM(_derive_key(password, salt)).decrypt(nonce, ciphertext, magic)
    except InvalidTag as exc:
        raise _err("Wrong password or damaged file.") from exc
    name = Path(item.filename).name
    if name.lower().endswith(".dynenc"):
        name = name[:-7]
    else:
        name = f"{name}.decrypted"
    return [Output(name, "application/octet-stream", plain)]


def _tool_text_encrypt_decrypt(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    password = _require_text(options, "password", "Password")
    text = _require_text(options, "text", "Text")
    mode = _s(options, "mode", "Encrypt").lower()
    magic = b"DYNT1:"
    if mode.startswith("enc"):
        salt = os.urandom(16)
        nonce = os.urandom(12)
        cipher = AESGCM(_derive_key(password, salt)).encrypt(nonce, text.encode("utf-8"), magic)
        token = "DYNT1:" + base64.urlsafe_b64encode(salt + nonce + cipher).decode("ascii")
        return [Output("encrypted.txt", "text/plain", token.encode("utf-8"))]
    raw = "".join(text.split())
    if not raw.startswith("DYNT1:"):
        raise _err("This is not a DYNAMISM encrypted text token.")
    try:
        payload = base64.urlsafe_b64decode(raw[6:].encode("ascii"))
    except Exception as exc:  # noqa: BLE001
        raise _err("The encrypted text token is damaged.") from exc
    if len(payload) < 28 + 16:
        raise _err("The encrypted text token is damaged.")
    salt, nonce, cipher = payload[:16], payload[16:28], payload[28:]
    try:
        plain = AESGCM(_derive_key(password, salt)).decrypt(nonce, cipher, magic)
    except InvalidTag as exc:
        raise _err("Wrong password or damaged text.") from exc
    return [Output("decrypted.txt", "text/plain", plain)]


def _tool_pdf_protect_unlock(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    from pypdf import PdfReader, PdfWriter

    item = _file(files)
    assert item is not None
    if not item.data.startswith(b"%PDF-"):
        raise _err("Choose a valid PDF file.")
    password = _require_text(options, "password", "Password")
    mode = _s(options, "mode", "Protect").lower()
    try:
        reader = PdfReader(io.BytesIO(item.data))
    except Exception as exc:  # noqa: BLE001
        raise _err("The PDF could not be opened.") from exc
    writer = PdfWriter()
    if mode.startswith("unlock"):
        if reader.is_encrypted:
            try:
                result = reader.decrypt(password)
            except Exception:  # noqa: BLE001
                result = 0
            if result == 0:
                raise _err("Wrong password for this PDF.")
        for page in reader.pages:
            writer.add_page(page)
        buffer = io.BytesIO()
        writer.write(buffer)
        return [Output(f"{_stem(item.filename)}-unlocked.pdf", "application/pdf", buffer.getvalue())]
    if reader.is_encrypted:
        raise _err("This PDF is already protected. Unlock it first.")
    for page in reader.pages:
        writer.add_page(page)
    try:
        writer.encrypt(user_password=password, owner_password=password, algorithm="AES-256")
    except Exception:  # noqa: BLE001 - keep the standard 128-bit encryption as a fallback
        writer.encrypt(user_password=password, owner_password=password, use_128bit=True)
    buffer = io.BytesIO()
    writer.write(buffer)
    return [Output(f"{_stem(item.filename)}-protected.pdf", "application/pdf", buffer.getvalue())]


def _split_terms(raw: str) -> list[str]:
    return [term.strip() for term in re.split(r"[\n,]+", raw) if term.strip()]


def _tool_pdf_redact(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    item = _file(files)
    assert item is not None
    terms = _split_terms(_require_text(options, "terms", "Terms to redact"))
    if not terms:
        raise _err("Add at least one term to redact.")
    spec = _s(options, "pages", "")
    doc = _open_pdf(item.data)
    try:
        groups = _parse_pages(spec, len(doc), default_all=True)
        pages = [number for group in groups for number in group]
        hits: dict[str, int] = {term: 0 for term in terms}
        for page_number in pages:
            page = doc[page_number - 1]
            for term in terms:
                rects = page.search_for(term)
                for rect in rects:
                    page.add_redact_annot(rect, fill=(0, 0, 0))
                    hits[term] += 1
            page.apply_redactions()
        total = sum(hits.values())
        if total == 0:
            raise _err("None of the redaction terms were found in the selected pages.")
        report = {"redacted_pages": pages, "total_hits": total, "hits_by_term": hits}
        pdf_data = _pdf_bytes(doc)
    finally:
        doc.close()
    return [
        Output(f"{_stem(item.filename)}-redacted.pdf", "application/pdf", pdf_data),
        Output("redaction-report.json", "application/json", json.dumps(report, indent=2).encode("utf-8")),
    ]


def _tool_pdf_metadata_remover(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    item = _file(files)
    assert item is not None
    doc = _open_pdf(item.data)
    try:
        doc.set_metadata({})
        try:
            doc.del_xml_metadata()
        except Exception:  # noqa: BLE001
            pass
        data = _pdf_bytes(doc)
    finally:
        doc.close()
    return [Output(f"{_stem(item.filename)}-clean.pdf", "application/pdf", data)]


def _parse_areas(raw: str) -> list[tuple[float, float, float, float]]:
    areas: list[tuple[float, float, float, float]] = []
    for chunk in re.split(r"[\n;]+", raw or ""):
        chunk = chunk.strip()
        if not chunk:
            continue
        parts = [part.strip() for part in chunk.split(",")]
        if len(parts) != 4:
            raise _err("Each area must have four values: x0,y0,x1,y1 in percent.")
        try:
            x0, y0, x1, y1 = (float(part) for part in parts)
        except ValueError as exc:
            raise _err("Area coordinates must be numbers.") from exc
        if not (0 <= x0 < x1 <= 100 and 0 <= y0 < y1 <= 100):
            raise _err("Area coordinates must use 0-100 percent with x0<x1 and y0<y1.")
        areas.append((x0, y0, x1, y1))
    if not areas:
        raise _err("Add at least one area, for example 10,10,50,40.")
    return areas


def _tool_image_redact_blur(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    from PIL import ImageDraw, ImageFilter

    item = _file(files)
    assert item is not None
    image = _open_image(item.data, item.filename)
    areas = _parse_areas(_require_text(options, "areas", "Areas"))
    mode = _s(options, "mode", "Redact").lower()
    if image.mode == "P":
        image = image.convert("RGBA")
    width, height = image.size
    if mode.startswith("blur"):
        radius = max(1, min(100, _option_int(options, "blur_radius", 20) or 20))
        for x0, y0, x1, y1 in areas:
            box = (int(width * x0 / 100), int(height * y0 / 100), int(width * x1 / 100), int(height * y1 / 100))
            if box[2] <= box[0] or box[3] <= box[1]:
                continue
            region = image.crop(box).filter(ImageFilter.GaussianBlur(radius=radius))
            image.paste(region, box)
        suffix = "blurred"
    else:
        draw = ImageDraw.Draw(image)
        for x0, y0, x1, y1 in areas:
            draw.rectangle(
                [int(width * x0 / 100), int(height * y0 / 100), int(width * x1 / 100), int(height * y1 / 100)],
                fill=(0, 0, 0),
            )
        suffix = "redacted"
    ext = _ext(item.filename).lstrip(".") or "png"
    fmt = "jpg" if ext in {"jpg", "jpeg"} else ("tiff" if ext in {"tif", "tiff"} else ext)
    if fmt not in {"jpg", "png", "webp", "tiff", "bmp"}:
        fmt = "png"
    data, mime, out_ext = _save_image(image, fmt, quality=95)
    return [Output(f"{_stem(item.filename)}-{suffix}.{out_ext}", mime, data)]


# --------------------------------------------------------------------------- business documents
_CURRENCIES = ["USD", "EUR", "GBP", "INR", "AUD", "CAD", "AED", "JPY", "SGD"]


def _money(value: float, currency: str) -> str:
    return f"{currency} {value:,.2f}"


def _business_html(
    *,
    doc_title: str,
    doc_number: str,
    business_name: str,
    business_details: str,
    party_label: str,
    party_name: str,
    party_details: str,
    meta_rows: list[tuple[str, str]],
    table_headers: list[str],
    table_rows: list[list[str]],
    totals: list[tuple[str, str]],
    notes: str,
    footer: str,
) -> str:
    esc = html_lib.escape

    def detail_lines(text: str) -> str:
        return "<br>".join(esc(line.strip()) for line in text.splitlines() if line.strip())

    meta_html = "".join(f"<tr><th>{esc(label)}</th><td>{esc(value)}</td></tr>" for label, value in meta_rows if value)
    head_html = "".join(f"<th>{esc(header)}</th>" for header in table_headers)
    body_html = "".join(
        "<tr>" + "".join(f"<td>{esc(cell)}</td>" for cell in row) + "</tr>" for row in table_rows
    )
    totals_html = "".join(
        f'<tr><th>{esc(label)}</th><td>{esc(value)}</td></tr>' for label, value in totals
    )
    notes_html = (
        f'<section class="notes"><h2>Notes</h2><p>{detail_lines(notes)}</p></section>' if notes.strip() else ""
    )
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>{esc(doc_title)} {esc(doc_number)}</title>
<style>
  * {{ box-sizing: border-box; }}
  body {{ font-family: Arial, Helvetica, sans-serif; color: #172033; margin: 0; padding: 36px 40px; font-size: 12px; line-height: 1.5; }}
  .top {{ display: flex; justify-content: space-between; gap: 24px; border-bottom: 3px solid #c83834; padding-bottom: 18px; }}
  .brand h1 {{ margin: 0 0 4px; font-size: 22px; color: #101828; }}
  .brand p {{ margin: 0; color: #475467; }}
  .doc-title {{ text-align: right; }}
  .doc-title h2 {{ margin: 0; font-size: 28px; letter-spacing: 1px; color: #c83834; text-transform: uppercase; }}
  .doc-title p {{ margin: 4px 0 0; font-weight: bold; font-size: 14px; }}
  .parties {{ display: flex; justify-content: space-between; gap: 24px; margin-top: 22px; }}
  .party {{ flex: 1; }}
  .party h3 {{ margin: 0 0 4px; font-size: 10px; letter-spacing: 1.4px; text-transform: uppercase; color: #667085; }}
  .party strong {{ display: block; font-size: 14px; margin-bottom: 2px; }}
  table.meta {{ border-collapse: collapse; margin-top: 18px; width: 100%; }}
  table.meta th, table.meta td {{ text-align: left; padding: 4px 8px; border-bottom: 1px solid #eaecf0; }}
  table.meta th {{ width: 150px; color: #667085; font-weight: normal; }}
  table.items {{ width: 100%; border-collapse: collapse; margin-top: 22px; }}
  table.items th {{ background: #f4f5f7; text-align: left; padding: 9px 10px; border-bottom: 2px solid #d0d5dd; font-size: 11px; text-transform: uppercase; letter-spacing: .5px; }}
  table.items td {{ padding: 9px 10px; border-bottom: 1px solid #eaecf0; vertical-align: top; }}
  table.totals {{ margin-left: auto; margin-top: 14px; border-collapse: collapse; min-width: 290px; }}
  table.totals th, table.totals td {{ padding: 7px 10px; text-align: right; border-bottom: 1px solid #eaecf0; }}
  table.totals th {{ text-align: left; color: #475467; font-weight: normal; }}
  table.totals tr:last-child th, table.totals tr:last-child td {{ font-weight: bold; font-size: 14px; color: #101828; border-top: 2px solid #101828; }}
  .notes {{ margin-top: 26px; padding-top: 12px; border-top: 1px solid #d0d5dd; }}
  .notes h2 {{ margin: 0 0 4px; font-size: 11px; text-transform: uppercase; letter-spacing: 1px; color: #667085; }}
  .notes p {{ margin: 0; }}
  .footer {{ margin-top: 34px; font-size: 10px; color: #667085; border-top: 1px solid #eaecf0; padding-top: 10px; }}
</style></head><body>
<div class="top">
  <div class="brand"><h1>{esc(business_name)}</h1><p>{detail_lines(business_details)}</p></div>
  <div class="doc-title"><h2>{esc(doc_title)}</h2><p>{esc(doc_number)}</p></div>
</div>
<div class="parties">
  <div class="party"><h3>{esc(party_label)}</h3><strong>{esc(party_name)}</strong><p>{detail_lines(party_details)}</p></div>
</div>
<table class="meta">{meta_html}</table>
<table class="items"><thead><tr>{head_html}</tr></thead><tbody>{body_html}</tbody></table>
<table class="totals">{totals_html}</table>
{notes_html}
<div class="footer">{esc(footer)} Generated locally with DYNAMISM.</div>
</body></html>"""


def _business_document(kind: str, files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    business_name = _s(options, "business_name", "Your Business") or "Your Business"
    business_details = str(options.get("business_details") or "")
    party_name = _s(options, "customer_name", "Customer") or "Customer"
    party_details = str(options.get("customer_details") or "")
    number = _s(options, "document_number", "DOC-001") or "DOC-001"
    currency = _s(options, "currency", "USD") or "USD"
    if currency not in _CURRENCIES:
        currency = "USD"
    doc_date = _s(options, "date", "") or date.today().isoformat()
    due_date = _s(options, "due_date", "")
    notes = str(options.get("notes") or "")
    tax_rate = _safe_float(options.get("tax_rate"), "Tax rate")
    discount = _safe_float(options.get("discount"), "Discount")
    if tax_rate < 0 or tax_rate > 100:
        raise _err("Tax rate must be between 0 and 100.")
    if discount < 0 or discount > 100:
        raise _err("Discount must be between 0 and 100.")
    title_map = {
        "invoice": "Invoice",
        "receipt": "Receipt",
        "quote": "Quote",
        "purchase": "Purchase Order",
        "credit": "Credit Note",
        "expense": "Expense Report",
        "packing": "Packing Slip",
        "timesheet_invoice": "Invoice",
    }
    title = title_map[kind]
    if kind == "purchase":
        title = _s(options, "document_kind", "Purchase order").title() or "Purchase order"
    if kind == "quote":
        title = "Quote / Estimate"
    meta_rows: list[tuple[str, str]] = [("Document date", doc_date)]
    party_label = "Bill to"
    table_headers: list[str] = ["#", "Description", "Qty", "Unit price", "Amount"]
    table_rows: list[list[str]] = []
    totals: list[tuple[str, str]] = []
    footer = "Review all details before sending."
    if kind == "expense":
        party_label = "Employee"
        employee = _s(options, "employee", "") or party_name
        party_name = employee
        if _s(options, "department"):
            meta_rows.append(("Department", _s(options, "department")))
        if _s(options, "period_start") or _s(options, "period_end"):
            meta_rows.append(("Period", f"{_s(options, 'period_start') or '...'} to {_s(options, 'period_end') or '...'}"))
        raw_items = _require_text(options, "items", "Expense lines")
        rows = _parse_item_lines(raw_items, 4, "Expense lines")
        total = 0.0
        for index, parts in enumerate(rows, start=1):
            item_date, category = parts[0], parts[1]
            amount = _safe_float(parts[-1], f"Expense amount on line {index}")
            description = " | ".join(parts[2:-1])
            total += amount
            table_rows.append([item_date, category, description, _money(amount, currency)])
        table_headers = ["Date", "Category", "Description", "Amount"]
        totals = [("Total expenses", _money(total, currency))]
    elif kind == "packing":
        party_label = "Ship to"
        raw_items = _require_text(options, "items", "Packing slip items")
        rows = _parse_item_lines(raw_items, 2, "Packing slip items")
        for index, parts in enumerate(rows, start=1):
            description = parts[0]
            quantity = parts[1] if len(parts) > 1 else ""
            unit = parts[2] if len(parts) > 2 else ""
            table_rows.append([str(index), description, quantity, unit])
        table_headers = ["#", "Description", "Quantity", "Unit"]
        if _s(options, "shipping_info"):
            meta_rows.append(("Shipping", _s(options, "shipping_info")))
        footer = "Check all items against this packing slip on receipt."
    elif kind == "timesheet_invoice":
        party_label = "Bill to"
        raw_items = _require_text(options, "items", "Time entries")
        rows = _parse_item_lines(raw_items, 4, "Time entries")
        subtotal = 0.0
        for index, parts in enumerate(rows, start=1):
            entry_date = parts[0]
            hours = _safe_float(parts[-2], f"Hours on line {index}")
            rate = _safe_float(parts[-1], f"Rate on line {index}")
            task = " | ".join(parts[1:-2])
            amount = hours * rate
            subtotal += amount
            table_rows.append([entry_date, task, f"{hours:g}", _money(rate, currency), _money(amount, currency)])
        table_headers = ["Date", "Task", "Hours", "Rate", "Amount"]
        discount_amount = subtotal * discount / 100
        taxable = subtotal - discount_amount
        tax = taxable * tax_rate / 100
        total = taxable + tax
        totals = [("Subtotal", _money(subtotal, currency))]
        if discount:
            totals.append((f"Discount ({discount:g}%)", "-" + _money(discount_amount, currency)))
        if tax_rate:
            totals.append((f"Tax ({tax_rate:g}%)", _money(tax, currency)))
        totals.append(("Total", _money(total, currency)))
        if _s(options, "payment_terms"):
            meta_rows.append(("Payment terms", _s(options, "payment_terms")))
        if due_date:
            meta_rows.append(("Due date", due_date))
    else:
        raw_items = _require_text(options, "items", "Line items")
        rows = _parse_item_lines(raw_items, 2, "Line items")
        subtotal = 0.0
        for index, parts in enumerate(rows, start=1):
            description = parts[0]
            if len(parts) >= 3:
                quantity = _safe_float(parts[1], f"Quantity on line {index}")
                unit_price = _safe_float(parts[2], f"Unit price on line {index}")
            else:
                quantity = 1.0
                unit_price = _safe_float(parts[1], f"Unit price on line {index}")
            amount = quantity * unit_price
            subtotal += amount
            table_rows.append([str(index), description, f"{quantity:g}", _money(unit_price, currency), _money(amount, currency)])
        discount_amount = subtotal * discount / 100
        taxable = subtotal - discount_amount
        tax = taxable * tax_rate / 100
        total = taxable + tax
        if kind == "credit":
            party_label = "Credit to"
            if _s(options, "original_invoice"):
                meta_rows.append(("Original invoice", _s(options, "original_invoice")))
            if _s(options, "reason"):
                meta_rows.append(("Reason", _s(options, "reason")))
            if due_date:
                meta_rows.append(("Credit date", due_date))
            totals = [("Subtotal", _money(subtotal, currency))]
            if discount:
                totals.append((f"Discount ({discount:g}%)", "-" + _money(discount_amount, currency)))
            if tax_rate:
                totals.append((f"Tax ({tax_rate:g}%)", _money(tax, currency)))
            totals.append(("Total credit", _money(total, currency)))
        else:
            totals = [("Subtotal", _money(subtotal, currency))]
            if discount:
                totals.append((f"Discount ({discount:g}%)", "-" + _money(discount_amount, currency)))
            if tax_rate:
                totals.append((f"Tax ({tax_rate:g}%)", _money(tax, currency)))
            total_label = {
                "invoice": "Total due",
                "receipt": "Amount paid",
                "quote": "Estimated total",
                "purchase": "Order total",
            }.get(kind, "Total")
            totals.append((total_label, _money(total, currency)))
        if kind == "invoice":
            if due_date:
                meta_rows.append(("Due date", due_date))
            if _s(options, "payment_terms"):
                meta_rows.append(("Payment terms", _s(options, "payment_terms")))
        elif kind == "receipt":
            if _s(options, "payment_method"):
                meta_rows.append(("Payment method", _s(options, "payment_method")))
            if due_date:
                meta_rows.append(("Payment date", due_date))
        elif kind == "quote":
            if due_date:
                meta_rows.append(("Valid until", due_date))
            party_label = "Prepared for"
        elif kind == "purchase":
            party_label = "Vendor / supplier"
            if due_date:
                meta_rows.append(("Expected date", due_date))
        elif kind == "credit":
            pass
    html_text = _business_html(
        doc_title=title,
        doc_number=number,
        business_name=business_name,
        business_details=business_details,
        party_label=party_label,
        party_name=party_name,
        party_details=party_details,
        meta_rows=meta_rows,
        table_headers=table_headers,
        table_rows=table_rows,
        totals=totals,
        notes=notes,
        footer=footer,
    )
    pdf = _html_to_pdf(html_text)
    filename = f"{_stem(number).lower()}-{kind.replace('_', '-')}.pdf"
    return [Output(filename, "application/pdf", pdf)]


def _tool_business_calculators(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    calculator = _s(options, "calculator", "VAT / GST").lower()
    currency = _s(options, "currency", "USD") or "USD"
    amount = _safe_float(options.get("amount"), "Amount")
    rate = _safe_float(options.get("rate_percent"), "Rate percent")
    cost = _safe_float(options.get("cost"), "Cost")
    price = _safe_float(options.get("price"), "Price")
    fixed_costs = _safe_float(options.get("fixed_costs"), "Fixed costs")
    revenue = _safe_float(options.get("revenue"), "Revenue / return amount")
    investment = _safe_float(options.get("investment"), "Investment")
    if "vat" in calculator or "gst" in calculator:
        if amount < 0 or rate < 0:
            raise _err("Amount and rate must be zero or more.")
        tax = amount * rate / 100
        results = {"net_amount": amount, "tax_rate_percent": rate, "tax_amount": tax, "gross_amount": amount + tax}
        formula = "Tax = amount × rate / 100; gross = amount + tax."
    elif "margin" in calculator:
        if cost < 0 or price < 0:
            raise _err("Cost and price must be zero or more.")
        if price == 0:
            raise _err("Price must be greater than zero for a margin calculation.")
        profit = price - cost
        results = {"cost": cost, "price": price, "profit": profit, "margin_percent": profit / price * 100, "markup_percent": (profit / cost * 100) if cost else None}
        formula = "Profit = price − cost; margin = profit / price × 100; markup = profit / cost × 100."
    elif "break" in calculator:
        if fixed_costs < 0 or price <= 0 or cost < 0:
            raise _err("Fixed costs, price and cost must be valid, and price must be greater than zero.")
        contribution = price - cost
        if contribution <= 0:
            raise _err("Price must be greater than cost to reach break-even.")
        exact_units = fixed_costs / contribution
        results = {
            "fixed_costs": fixed_costs,
            "price_per_unit": price,
            "variable_cost_per_unit": cost,
            "contribution_per_unit": contribution,
            "break_even_units_exact": exact_units,
            "break_even_units_rounded_up": math.ceil(exact_units),
            "break_even_revenue": exact_units * price,
        }
        formula = "Contribution = price − variable cost; break-even units = fixed costs / contribution."
    elif "roi" in calculator or "return" in calculator:
        if investment <= 0:
            raise _err("Investment must be greater than zero.")
        net_return = revenue - investment
        results = {"investment": investment, "revenue_or_return": revenue, "net_return": net_return, "roi_percent": net_return / investment * 100}
        formula = "Net return = revenue − investment; ROI = net return / investment × 100."
    else:
        raise _err("Choose VAT / GST, Profit margin, Break-even or ROI.")
    report = {"calculator": calculator, "currency": currency, "results": results, "formula": formula}
    return [Output("calculator-results.json", "application/json", json.dumps(report, indent=2).encode("utf-8"))]


# --------------------------------------------------------------------------- catalog
def _in(key: str, label: str, kind: str = "text", default: Any = "", **extra: Any) -> dict[str, Any]:
    item = {"key": key, "label": label, "type": kind, "default": default}
    item.update(extra)
    return item


def _business_inputs(kind: str) -> list[dict[str, Any]]:
    inputs: list[dict[str, Any]] = [
        _in("business_name", "Business name", "text", "Your Business"),
        _in("business_details", "Business address, email and phone", "textarea", ""),
    ]
    if kind == "expense":
        inputs += [
            _in("customer_name", "Employee name", "text", "Employee"),
            _in("customer_details", "Employee details", "textarea", ""),
            _in("employee", "Employee ID (optional)", "text", ""),
            _in("department", "Department (optional)", "text", ""),
            _in("document_number", "Report number", "text", "EXP-001"),
            _in("date", "Report date", "text", "", placeholder="YYYY-MM-DD"),
            _in("period_start", "Period start", "text", "", placeholder="YYYY-MM-DD"),
            _in("period_end", "Period end", "text", "", placeholder="YYYY-MM-DD"),
            _in("currency", "Currency", "select", "USD", choices=_CURRENCIES),
            _in("items", "Expense lines (Date | Category | Description | Amount)", "textarea", "2026-01-15 | Travel | Train ticket | 42.50", help="One line per expense."),
            _in("notes", "Notes", "textarea", ""),
        ]
        return inputs
    party_label = "Customer / recipient name"
    party_details_label = "Customer details"
    if kind == "purchase":
        party_label = "Vendor / supplier name"
    elif kind == "packing":
        party_label = "Ship to name"
    elif kind == "timesheet_invoice":
        party_label = "Client name"
    elif kind == "quote":
        party_label = "Prepared for"
    inputs += [
        _in("customer_name", party_label, "text", "Customer"),
        _in("customer_details", party_details_label, "textarea", ""),
        _in("document_number", "Document number", "text", {
            "invoice": "INV-001", "receipt": "REC-001", "quote": "QUO-001", "purchase": "PO-001",
            "credit": "CN-001", "packing": "PS-001", "timesheet_invoice": "INV-002",
        }.get(kind, "DOC-001")),
        _in("date", "Document date", "text", "", placeholder="YYYY-MM-DD"),
    ]
    if kind == "purchase":
        inputs.append(_in("document_kind", "Document type", "select", "Purchase order", choices=["Purchase order", "Proforma invoice"]))
        inputs.append(_in("due_date", "Expected date", "text", "", placeholder="YYYY-MM-DD"))
    elif kind == "credit":
        inputs.append(_in("due_date", "Credit date", "text", "", placeholder="YYYY-MM-DD"))
        inputs.append(_in("original_invoice", "Original invoice number", "text", "INV-000"))
        inputs.append(_in("reason", "Reason for credit", "text", "Returned goods"))
    elif kind == "quote":
        inputs.append(_in("due_date", "Valid until", "text", "", placeholder="YYYY-MM-DD"))
    elif kind == "receipt":
        inputs.append(_in("due_date", "Payment date", "text", "", placeholder="YYYY-MM-DD"))
        inputs.append(_in("payment_method", "Payment method", "select", "Bank transfer", choices=["Bank transfer", "Card", "Cash", "Other"]))
    elif kind == "packing":
        inputs.append(_in("mode", "Mode", "select", "Packing slip", choices=["Packing slip", "Timesheet to invoice"]))
        inputs.append(_in("due_date", "Due date", "text", "", placeholder="YYYY-MM-DD"))
    elif kind == "timesheet_invoice":
        inputs.append(_in("due_date", "Due date", "text", "", placeholder="YYYY-MM-DD"))
        inputs.append(_in("payment_terms", "Payment terms", "text", "Payment due within 30 days"))
    elif kind == "invoice":
        inputs.append(_in("due_date", "Due date", "text", "", placeholder="YYYY-MM-DD"))
        inputs.append(_in("payment_terms", "Payment terms", "text", "Payment due within 30 days"))
    inputs.append(_in("currency", "Currency", "select", "USD", choices=_CURRENCIES))
    if kind == "packing":
        inputs.append(_in("shipping_info", "Shipping info (optional)", "text", ""))
        inputs.append(
            _in(
                "items",
                "Items or time entries",
                "textarea",
                "Widget A | 10 | box",
                help="Packing slip: Description | Quantity | Unit. Timesheet: Date | Task | Hours | Rate.",
            )
        )
        inputs += [
            _in("tax_rate", "Tax rate (%) (timesheet invoice only)", "number", 0, min=0, max=100),
            _in("discount", "Discount (%) (timesheet invoice only)", "number", 0, min=0, max=100),
            _in("payment_terms", "Payment terms (timesheet invoice only)", "text", "Payment due within 30 days"),
        ]
    elif kind == "timesheet_invoice":
        inputs.append(_in("items", "Time entries (Date | Task | Hours | Rate)", "textarea", "2026-01-15 | Consulting | 2 | 150.00", help="One line per entry."))
    else:
        inputs.append(_in("items", "Line items (Description | Quantity | Unit price)", "textarea", "Consulting service | 2 | 150.00", help="One line per item."))
    if kind not in {"packing"}:
        inputs += [
            _in("tax_rate", "Tax rate (%)", "number", 0, min=0, max=100),
            _in("discount", "Discount (%)", "number", 0, min=0, max=100),
        ]
    inputs.append(_in("notes", "Notes", "textarea", ""))
    return inputs


def _business_tool(tool_id: str, name: str, description: str, kind: str, icon: str) -> dict[str, Any]:
    return {
        "id": tool_id,
        "name": name,
        "description": description,
        "category": "business",
        "icon": icon,
        "multiple": False,
        "inputs": _business_inputs(kind),
    }


TOOLS: list[dict[str, Any]] = [
    # Data and developer (20)
    {"id": "json-studio", "name": "JSON studio", "description": "Format, validate and inspect JSON locally.", "category": "data", "icon": "braces", "multiple": False, "inputs": [_in("text", "JSON input", "textarea", "{\"name\": \"DYNAMISM\", \"items\": [1, 2, 3]}"), _in("indent", "Indent", "select", "2", choices=["2", "4", "minified"]), _in("sort_keys", "Sort keys", "select", "no", choices=["no", "yes"])]},
    {"id": "json-csv", "name": "JSON to CSV / CSV to JSON", "description": "Convert between JSON arrays and CSV tables.", "category": "data", "icon": "table", "multiple": False, "inputs": [_in("direction", "Direction", "select", "JSON to CSV", choices=["JSON to CSV", "CSV to JSON"]), _in("text", "Input", "textarea", "[{\"name\": \"Alice\", \"score\": 10}, {\"name\": \"Bob\", \"score\": 20}]")]},
    {"id": "json-yaml", "name": "JSON to YAML / YAML to JSON", "description": "Convert configuration data between JSON and YAML.", "category": "data", "icon": "braces", "multiple": False, "inputs": [_in("direction", "Direction", "select", "JSON to YAML", choices=["JSON to YAML", "YAML to JSON"]), _in("text", "Input", "textarea", "{\"service\": \"api\", \"port\": 8000}")]},
    {"id": "toml-to-json", "name": "TOML to JSON", "description": "Validate TOML and convert it to JSON.", "category": "data", "icon": "braces", "multiple": False, "inputs": [_in("text", "TOML input", "textarea", "title = \"Config\"\n[server]\nport = 8080")]},
    {"id": "xml-formatter", "name": "XML formatter and validator", "description": "Validate XML and print it with clean indentation.", "category": "data", "icon": "code", "multiple": False, "inputs": [_in("text", "XML input", "textarea", "<root><item id=\"1\">Hello</item></root>"), _in("indent", "Indent", "select", "2", choices=["2", "4"])]},
    {"id": "csv-studio", "name": "CSV studio", "description": "Analyze CSV columns, rows, empty cells and duplicates.", "category": "data", "icon": "table", "multiple": False, "inputs": [_in("text", "CSV input", "textarea", "name,role,team\nAlice,Analyst,Data\nBob,Engineer,IT"), _in("delimiter", "Delimiter", "select", "auto", choices=["auto", "comma", "tab", "semicolon", "pipe"]), _in("has_header", "First row is a header", "select", "yes", choices=["yes", "no"])]},
    {"id": "csv-tsv", "name": "CSV to TSV / TSV to CSV", "description": "Convert between comma and tab separated tables.", "category": "data", "icon": "table", "multiple": False, "inputs": [_in("direction", "Direction", "select", "CSV to TSV", choices=["CSV to TSV", "TSV to CSV"]), _in("text", "Input", "textarea", "name,score\nAlice,10\nBob,20")]},
    {"id": "csv-json-sql", "name": "CSV / JSON to SQL", "description": "Generate CREATE TABLE and INSERT statements from data.", "category": "data", "icon": "database", "multiple": False, "inputs": [_in("source", "Input format", "select", "CSV to SQL", choices=["CSV to SQL", "JSON to SQL"]), _in("table_name", "Table name", "text", "data_table"), _in("text", "Input", "textarea", "id,name,score\n1,Alice,10\n2,Bob,20")]},
    {"id": "json-to-typescript-schema", "name": "JSON to TypeScript and JSON Schema", "description": "Infer TypeScript interfaces and a JSON Schema from sample JSON.", "category": "data", "icon": "code", "multiple": False, "inputs": [_in("root_name", "Type name", "text", "Root"), _in("text", "JSON input", "textarea", "{\"id\": 1, \"name\": \"Alice\", \"tags\": [\"admin\"]}")]},
    {"id": "diff-checker", "name": "Diff checker", "description": "Compare two texts and show added and removed lines.", "category": "data", "icon": "compare", "multiple": False, "inputs": [_in("text_a", "Original text", "textarea", "Line one\nLine two"), _in("text_b", "Changed text", "textarea", "Line one\nLine two changed"), _in("ignore_whitespace", "Ignore whitespace changes", "select", "no", choices=["no", "yes"])]},
    {"id": "regex-tester", "name": "Regex tester", "description": "Test a regular expression, see matches and preview replacements.", "category": "data", "icon": "search", "multiple": False, "inputs": [_in("pattern", "Regular expression", "text", "\\b\\w+@\\w+\\.\\w+\\b"), _in("flags", "Flags (i, m, s, x, a)", "text", ""), _in("text", "Test text", "textarea", "Contact support@example.com or sales@example.org"), _in("replacement", "Replacement (optional)", "text", "")]},
    {"id": "base64", "name": "Base64 encode / decode", "description": "Encode text to Base64 or decode Base64 to text.", "category": "data", "icon": "code", "multiple": False, "inputs": [_in("direction", "Direction", "select", "Encode", choices=["Encode", "Decode"]), _in("text", "Input", "textarea", "Hello DYNAMISM")]},
    {"id": "url-encode", "name": "URL encode / decode", "description": "Percent-encode or decode URLs and query values.", "category": "data", "icon": "link", "multiple": False, "inputs": [_in("direction", "Direction", "select", "Encode", choices=["Encode", "Decode"]), _in("mode", "Mode", "select", "Component", choices=["Component", "Full URL"]), _in("text", "Input", "textarea", "hello world & more")]},
    {"id": "jwt-decoder", "name": "JWT decoder", "description": "Inspect JWT header, payload and time claims without verifying the signature.", "category": "data", "icon": "key", "multiple": False, "inputs": [_in("token", "JWT", "textarea", "")]},
    {"id": "uuid-generator", "name": "UUID generator", "description": "Generate random UUID v4 or time-ordered UUID v7 values.", "category": "data", "icon": "hash", "multiple": False, "inputs": [_in("version", "Version", "select", "v4", choices=["v4", "v7"]), _in("count", "Count", "number", 5, min=1, max=100), _in("uppercase", "Uppercase", "select", "no", choices=["no", "yes"])]},
    {"id": "timestamp-converter", "name": "Timestamp converter", "description": "Convert Unix timestamps and ISO dates to readable UTC values.", "category": "data", "icon": "clock", "multiple": False, "inputs": [_in("value", "Timestamp or ISO date", "text", "1700000000", placeholder="Unix seconds, milliseconds or ISO date")]},
    {"id": "cron-helper", "name": "Cron helper and builder", "description": "Explain a cron expression and show its next run times.", "category": "data", "icon": "clock", "multiple": False, "inputs": [_in("preset", "Preset", "select", "custom", choices=["custom", "every-minute", "every-5-minutes", "hourly", "daily-midnight", "weekdays-9am", "weekly-sunday-midnight", "monthly-1st-midnight"]), _in("expression", "Cron expression (minute hour day month weekday)", "text", "*/5 * * * *"), _in("count", "Next runs to show", "number", 5, min=1, max=20)]},
    {"id": "sql-formatter", "name": "SQL formatter", "description": "Format SQL with uppercase keywords and clear clause breaks.", "category": "data", "icon": "database", "multiple": False, "inputs": [_in("sql", "SQL input", "textarea", "select id, name from users where active = 1 order by name;")]},
    {"id": "html-css-formatter", "name": "HTML and CSS formatter / minifier", "description": "Format or minify HTML and CSS.", "category": "data", "icon": "code", "multiple": False, "inputs": [_in("mode", "Language", "select", "HTML", choices=["HTML", "CSS"]), _in("action", "Action", "select", "Format", choices=["Format", "Minify"]), _in("input", "Input", "textarea", "<div><h1>Title</h1><p>Hello</p></div>")]},
    {"id": "env-validator", "name": ".env file validator", "description": "Check an environment file for syntax issues, duplicates and weak secrets.", "category": "data", "icon": "shield", "multiple": False, "inputs": [_in("text", ".env content", "textarea", "APP_ENV=production\nAPI_URL=https://example.com\nSECRET_KEY=replace-this")]},
    # Security and privacy (10)
    {"id": "password-generator", "name": "Password and passphrase generator", "description": "Generate strong random passwords or word passphrases locally.", "category": "security", "icon": "key", "multiple": False, "inputs": [_in("mode", "Mode", "select", "Password", choices=["Password", "Passphrase"]), _in("length", "Password length", "number", 16, min=8, max=128), _in("word_count", "Words in passphrase", "number", 4, min=3, max=10), _in("count", "How many", "number", 3, min=1, max=20), _in("lowercase", "Lowercase letters", "select", "yes", choices=["yes", "no"]), _in("uppercase", "Uppercase letters", "select", "yes", choices=["yes", "no"]), _in("digits", "Digits", "select", "yes", choices=["yes", "no"]), _in("symbols", "Symbols", "select", "yes", choices=["yes", "no"]), _in("separator", "Passphrase separator", "text", "-")]},
    {"id": "text-redactor", "name": "Text redactor", "description": "Replace names, numbers or patterns in text with a marker.", "category": "security", "icon": "shield", "multiple": False, "inputs": [_in("text", "Text", "textarea", "Call John at 555-0100 about the account."), _in("terms", "Terms to redact (one per line or comma separated)", "textarea", "John, 555-0100"), _in("mode", "Match mode", "select", "Literal", choices=["Literal", "Regex"]), _in("replacement", "Replacement marker", "text", "[REDACTED]")]},
    {"id": "exif-viewer-remover", "name": "EXIF viewer and remover", "description": "Inspect photo EXIF metadata or save a copy without it.", "category": "security", "icon": "image", "multiple": False, "inputs": [_in("mode", "Mode", "select", "View EXIF", choices=["View EXIF", "Remove EXIF"]), _in("file", "Image file", "file", "", accept="image/*,.jpg,.jpeg,.png,.webp,.tif,.tiff")]},
    {"id": "hash-generator", "name": "Hash generator", "description": "Generate SHA-256, SHA-512, SHA-1 and MD5 hashes from text or a file.", "category": "security", "icon": "hash", "multiple": False, "inputs": [_in("algorithm", "Algorithm", "select", "All", choices=["All", "SHA-256", "SHA-512", "SHA-1", "MD5"]), _in("text", "Text (optional if a file is added)", "textarea", "Hello DYNAMISM"), _in("file", "File (optional)", "file", "", accept="*/*")]},
    {"id": "file-encrypt-decrypt", "name": "Encrypt / decrypt file", "description": "Encrypt a file with a password using AES-256-GCM.", "category": "security", "icon": "lock", "multiple": False, "inputs": [_in("mode", "Mode", "select", "Encrypt", choices=["Encrypt", "Decrypt"]), _in("password", "Password", "password", ""), _in("file", "File", "file", "", accept="*/*")]},
    {"id": "text-encrypt-decrypt", "name": "Encrypt / decrypt text", "description": "Encrypt text into a token or decrypt a token with a password.", "category": "security", "icon": "lock", "multiple": False, "inputs": [_in("mode", "Mode", "select", "Encrypt", choices=["Encrypt", "Decrypt"]), _in("password", "Password", "password", ""), _in("text", "Text or token", "textarea", "Secret message")]},
    {"id": "pdf-protect-unlock", "name": "PDF protect and unlock", "description": "Add password protection to a PDF or unlock a protected PDF.", "category": "security", "icon": "lock", "multiple": False, "inputs": [_in("mode", "Mode", "select", "Protect", choices=["Protect", "Unlock"]), _in("password", "Password", "password", ""), _in("file", "PDF file", "file", "", accept=".pdf")]},
    {"id": "pdf-redact", "name": "PDF redact", "description": "Permanently remove selected words from a PDF and cover them in black.", "category": "security", "icon": "shield", "multiple": False, "inputs": [_in("terms", "Terms to redact (one per line or comma separated)", "textarea", "CONFIDENTIAL"), _in("pages", "Pages (blank = all)", "text", "", placeholder="1-3,5"), _in("file", "PDF file", "file", "", accept=".pdf")]},
    {"id": "pdf-metadata-remover", "name": "Remove PDF metadata", "description": "Remove author, title, producer and XMP metadata from a PDF.", "category": "security", "icon": "shield", "multiple": False, "inputs": [_in("file", "PDF file", "file", "", accept=".pdf")]},
    {"id": "image-redact-blur", "name": "Image redact and blur", "description": "Cover or blur areas of an image using percentage coordinates.", "category": "security", "icon": "image", "multiple": False, "inputs": [_in("mode", "Mode", "select", "Redact", choices=["Redact", "Blur"]), _in("areas", "Areas (x0,y0,x1,y1 in percent, one per line)", "textarea", "10,10,50,40"), _in("blur_radius", "Blur radius", "number", 20, min=1, max=100), _in("file", "Image file", "file", "", accept="image/*")]},
    # Business documents (8)
    _business_tool("invoice-generator", "Invoice generator", "Create a clean PDF invoice from line items.", "invoice", "invoice"),
    _business_tool("receipt-generator", "Receipt generator", "Create a payment receipt PDF with line items and totals.", "receipt", "invoice"),
    _business_tool("quote-generator", "Quote / estimate generator", "Create a quote or estimate PDF with validity dates.", "quote", "invoice"),
    _business_tool("purchase-order-generator", "Purchase order and proforma invoice", "Create a purchase order or proforma invoice PDF.", "purchase", "invoice"),
    _business_tool("credit-note-generator", "Credit note generator", "Create a credit note PDF linked to an original invoice.", "credit", "invoice"),
    _business_tool("expense-report-generator", "Expense report generator", "Create an expense report PDF with categories and totals.", "expense", "invoice"),
    {"id": "packing-slip-timesheet", "name": "Packing slip and timesheet to invoice", "description": "Create a packing slip or turn a timesheet into an invoice PDF.", "category": "business", "icon": "invoice", "multiple": False, "inputs": _business_inputs("packing")},
    {"id": "business-calculators", "name": "Business calculators", "description": "Calculate VAT/GST, profit margin, break-even units and ROI.", "category": "business", "icon": "calculator", "multiple": False, "inputs": [_in("calculator", "Calculator", "select", "VAT / GST", choices=["VAT / GST", "Profit margin", "Break-even", "ROI"]), _in("currency", "Currency", "select", "USD", choices=_CURRENCIES), _in("amount", "Amount / net amount (VAT/GST)", "number", 1000), _in("rate_percent", "Rate percent (VAT/GST)", "number", 20), _in("cost", "Cost / variable cost per unit", "number", 500), _in("price", "Price / price per unit", "number", 750), _in("fixed_costs", "Fixed costs (break-even)", "number", 10000), _in("revenue", "Revenue / return amount (ROI)", "number", 5000), _in("investment", "Investment (ROI)", "number", 1000)]},
]

_HANDLERS: dict[str, Callable[[list[Uploaded], dict[str, Any]], list[Output]]] = {
    "json-studio": _tool_json_studio,
    "json-csv": _tool_json_csv,
    "json-yaml": _tool_json_yaml,
    "toml-to-json": _tool_toml_to_json,
    "xml-formatter": _tool_xml_formatter,
    "csv-studio": _tool_csv_studio,
    "csv-tsv": _tool_csv_tsv,
    "csv-json-sql": _tool_csv_json_sql,
    "json-to-typescript-schema": _tool_json_typescript_schema,
    "diff-checker": _tool_diff_checker,
    "regex-tester": _tool_regex_tester,
    "base64": _tool_base64,
    "url-encode": _tool_url_encode,
    "jwt-decoder": _tool_jwt_decoder,
    "uuid-generator": _tool_uuid_generator,
    "timestamp-converter": _tool_timestamp_converter,
    "cron-helper": _tool_cron_helper,
    "sql-formatter": _tool_sql_formatter,
    "html-css-formatter": _tool_html_css_formatter,
    "env-validator": _tool_env_validator,
    "password-generator": _tool_password_generator,
    "text-redactor": _tool_text_redactor,
    "exif-viewer-remover": _tool_exif_viewer_remover,
    "hash-generator": _tool_hash_generator,
    "file-encrypt-decrypt": _tool_file_encrypt_decrypt,
    "text-encrypt-decrypt": _tool_text_encrypt_decrypt,
    "pdf-protect-unlock": _tool_pdf_protect_unlock,
    "pdf-redact": _tool_pdf_redact,
    "pdf-metadata-remover": _tool_pdf_metadata_remover,
    "image-redact-blur": _tool_image_redact_blur,
    "invoice-generator": lambda files, options: _business_document("invoice", files, options),
    "receipt-generator": lambda files, options: _business_document("receipt", files, options),
    "quote-generator": lambda files, options: _business_document("quote", files, options),
    "purchase-order-generator": lambda files, options: _business_document("purchase", files, options),
    "credit-note-generator": lambda files, options: _business_document("credit", files, options),
    "expense-report-generator": lambda files, options: _business_document("expense", files, options),
    "packing-slip-timesheet": lambda files, options: _business_document(
        "packing" if _s(options, "mode", "Packing slip").lower().startswith("packing") else "timesheet_invoice",
        files,
        options,
    ),
    "business-calculators": _tool_business_calculators,
}


def catalog_payload() -> dict[str, Any]:
    categories: dict[str, int] = {}
    for tool in TOOLS:
        categories[tool["category"]] = categories.get(tool["category"], 0) + 1
    return {
        "phase": 2,
        "name": "Organization and IT hub",
        "count": len(TOOLS),
        "categories": [{"id": key, "count": value} for key, value in categories.items()],
        "tools": TOOLS,
        "note": "All tools run locally. Inputs and files are processed in memory and never stored by the hub.",
    }


def run_tool(tool_id: str, files: list[Uploaded], options: dict[str, Any] | None = None) -> dict[str, Any]:
    handler = _HANDLERS.get(tool_id)
    if handler is None:
        raise DynamismError(ErrorCode.NOT_FOUND, 404, "Tool not found", f"No toolkit tool named {tool_id!r}.")
    if len(files) > 40:
        raise _err("Add no more than 40 files at once.")
    _check_total(files)
    for item in files:
        if not item.filename:
            raise _err("One uploaded file has no name.")
        if not item.data:
            raise _err(f"{item.filename} is empty.")
        if len(item.data) > MAX_TOTAL_BYTES:
            raise _err(
                f"{item.filename} exceeds the {MAX_TOTAL_BYTES // (1024 * 1024)} MB file limit.",
                status=413,
                code=ErrorCode.FILE_TOO_LARGE,
            )
    try:
        outputs = handler(files, options or {})
    except DynamismError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise _err(f"The tool failed: {type(exc).__name__}: {str(exc)[:200]}") from exc
    if not outputs:
        raise _err("The tool produced no output.")
    return {
        "tool_id": tool_id,
        "status": "COMPLETED",
        "count": len(outputs),
        "outputs": [output.as_dict() for output in outputs],
        "note": "Generated locally. Review before sharing.",
    }
