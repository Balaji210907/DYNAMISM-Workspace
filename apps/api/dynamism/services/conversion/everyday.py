"""Phase 3 everyday tools.

Every tool is a pure function from form fields, an optional uploaded file and options
to one or more output files. No tool calls a model and nothing is persisted.
"""

from __future__ import annotations

import calendar
import difflib
import html as html_lib
import io
import json
import math
import os
import random
import re
import shutil
import subprocess
import tempfile
from collections import Counter
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ...errors import DynamismError, ErrorCode
from .hub import (
    MAX_TOTAL_BYTES,
    Output,
    Uploaded,
    _check_total,
    _err,
    _ext,
    _option_int,
    _stem,
)
from .toolkit import (
    MAX_TEXT_CHARS,
    _file,
    _require_text,
    _s,
    _safe_float,
)

MEDIA_TIMEOUT_SECONDS = 600

# --------------------------------------------------------------------------- text tools


def _tool_text_cleaner(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    raw = _require_text(options, "text", "Text")
    mode = _s(options, "mode", "Clean everything")
    case = _s(options, "case", "Keep case")
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    if mode == "Strip HTML tags":
        text = html_lib.unescape(re.sub(r"<[^>]+>", "", text))
    elif mode == "Clean everything":
        text = html_lib.unescape(re.sub(r"<[^>]+>", "", text))
        lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
        text = "\n".join(line for line in lines if line)
    elif mode == "Trim lines":
        text = "\n".join(line.strip() for line in text.split("\n"))
    elif mode == "Collapse spaces":
        lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
        text = "\n".join(lines)
    elif mode == "Remove empty lines":
        text = "\n".join(line for line in text.split("\n") if line.strip())
    elif mode == "Remove line breaks":
        text = re.sub(r"\s*\n\s*", " ", text).strip()
        text = re.sub(r"[ \t]+", " ", text)
    else:
        raise _err("Choose a cleaning mode.")
    if case == "lowercase":
        text = text.lower()
    elif case == "UPPERCASE":
        text = text.upper()
    elif case == "Title Case":
        text = re.sub(
            r"[A-Za-z]+(?:'[A-Za-z]+)?",
            lambda match: match.group(0)[:1].upper() + match.group(0)[1:].lower(),
            text,
        )
    elif case != "Keep case":
        raise _err("Choose a valid case option.")
    rendered = text.strip("\n") + ("\n" if text.strip("\n") else "")
    return [Output("cleaned.txt", "text/plain", rendered.encode("utf-8"))]


def _tool_word_counter(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    raw = _require_text(options, "text", "Text")
    words = re.findall(r"\b\w+(?:['’\-]\w+)*\b", raw, flags=re.UNICODE)
    sentences = [part for part in re.split(r"[.!?]+(?:\s+|$)", raw.strip()) if part.strip()]
    paragraphs = [part for part in re.split(r"\n\s*\n", raw.strip()) if part.strip()]
    lines = raw.splitlines()
    chars_no_spaces = len(re.sub(r"\s", "", raw))
    lower_words = [word.lower() for word in words if len(word) > 1]
    top_words = Counter(lower_words).most_common(10)
    stats = {
        "characters": len(raw),
        "characters_without_spaces": chars_no_spaces,
        "words": len(words),
        "unique_words": len({word.lower() for word in words}),
        "sentences": len(sentences),
        "paragraphs": len(paragraphs),
        "lines": len(lines),
        "average_words_per_sentence": round(len(words) / len(sentences), 2) if sentences else 0,
        "reading_time_minutes": round(len(words) / 200, 2),
        "speaking_time_minutes": round(len(words) / 130, 2),
        "top_words": [{"word": word, "count": count} for word, count in top_words],
    }
    return [Output("text-stats.json", "application/json", json.dumps(stats, ensure_ascii=False, indent=2).encode("utf-8"))]


def _tool_line_tools(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    raw = _require_text(options, "text", "Text")
    action = _s(options, "action", "Remove duplicates")
    lines = raw.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if lines and lines[-1] == "":
        lines = lines[:-1]
    if not lines:
        raise _err("Add at least one line of text.")
    if action == "Remove duplicates":
        seen: set[str] = set()
        result = [line for line in lines if not (line in seen or seen.add(line))]  # type: ignore[func-returns-value]
    elif action == "Remove duplicates (ignore case)":
        seen_lower: set[str] = set()
        result = []
        for line in lines:
            key = line.strip().lower()
            if key not in seen_lower:
                seen_lower.add(key)
                result.append(line)
    elif action == "Sort A to Z":
        result = sorted(lines, key=lambda item: (item.casefold(), item))
    elif action == "Sort Z to A":
        result = sorted(lines, key=lambda item: (item.casefold(), item), reverse=True)
    elif action == "Sort by length":
        result = sorted(lines, key=lambda item: (len(item), item.casefold()))
    elif action == "Reverse lines":
        result = list(reversed(lines))
    elif action == "Shuffle lines":
        result = list(lines)
        random.SystemRandom().shuffle(result)
    elif action == "Remove empty lines":
        result = [line for line in lines if line.strip()]
    elif action == "Trim line spaces":
        result = [line.strip() for line in lines]
    else:
        raise _err("Choose a valid line action.")
    if not result:
        raise _err("The result is empty after applying that action.")
    return [Output("lines.txt", "text/plain", ("\n".join(result) + "\n").encode("utf-8"))]


def _tool_find_replace(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    text = _require_text(options, "text", "Text")
    find = str(options.get("find") or "")
    if find == "":
        raise _err("Find text is required.")
    replace = str(options.get("replace") or "")
    mode = _s(options, "mode", "Literal")
    case_sensitive = _s(options, "case_sensitive", "no").lower() == "yes"
    whole_word = _s(options, "whole_word", "no").lower() == "yes"
    if mode == "Literal":
        pattern = re.escape(find)
    elif mode == "Regex":
        pattern = find
    else:
        raise _err("Choose Literal or Regex match mode.")
    if whole_word:
        pattern = f"(?<!\\w)(?:{pattern})(?!\\w)"
    flags = 0 if case_sensitive else re.IGNORECASE
    try:
        regex = re.compile(pattern, flags)
    except re.error as exc:
        raise _err(f"The regular expression is not valid: {exc}.") from exc
    try:
        if mode == "Regex":
            replaced = regex.sub(replace, text)
        else:
            replaced = regex.sub(lambda _match: replace, text)
    except re.error as exc:
        raise _err(f"The replacement pattern is not valid: {exc}.") from exc
    return [Output("replaced.txt", "text/plain", replaced.encode("utf-8"))]


def _tool_extract_data(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    text = _require_text(options, "text", "Text")
    mode = _s(options, "mode", "Emails")
    unique = _s(options, "unique", "yes").lower() != "no"
    if mode == "Emails":
        pattern = r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"
        found = re.findall(pattern, text)
    elif mode == "URLs":
        pattern = r"https?://[^\s<>\"']+"
        found = [item.rstrip(".,;:!?)") for item in re.findall(pattern, text)]
    elif mode == "Phone numbers":
        pattern = r"(?:\+?\d{1,3}[\s.\-]?)?(?:\(?\d{2,4}\)?[\s.\-]?){2,4}\d{2,4}"
        found = [item.strip() for item in re.findall(pattern, text) if len(re.sub(r"\D", "", item)) >= 7]
    elif mode == "Numbers":
        found = re.findall(r"-?\d+(?:[.,]\d+)?", text)
    elif mode == "Dates":
        pattern = r"\b(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4})\b"
        found = re.findall(pattern, text)
    elif mode == "Hashtags":
        found = re.findall(r"(?<!\w)#[A-Za-z0-9_]+", text)
    elif mode == "IP addresses":
        candidates = re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", text)
        found = [item for item in candidates if all(0 <= int(part) <= 255 for part in item.split("."))]
    else:
        raise _err("Choose a valid extraction type.")
    if unique:
        seen: set[str] = set()
        found = [item for item in found if not (item in seen or seen.add(item))]  # type: ignore[func-returns-value]
    if not found:
        raise _err(f"No {mode.lower()} were found in the text.")
    rendered = "\n".join(found) + "\n"
    return [Output("extracted.txt", "text/plain", rendered.encode("utf-8"))]


def _html_document(title: str, body: str) -> str:
    safe_title = html_lib.escape(title)
    return (
        "<!doctype html>\n"
        '<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{safe_title}</title>\n"
        "<style>\n"
        "body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;"
        "max-width:860px;margin:2rem auto;padding:0 1rem;line-height:1.65;color:#111827;background:#fff}\n"
        "h1,h2,h3,h4{line-height:1.25;margin:1.4em 0 .5em}\n"
        "h1{border-bottom:1px solid #e5e7eb;padding-bottom:.3em}\n"
        "a{color:#2563eb}\n"
        "pre{background:#f3f4f6;padding:1rem;border-radius:8px;overflow:auto}\n"
        "code{background:#f3f4f6;padding:.1em .35em;border-radius:4px;font-size:.9em}\n"
        "pre code{background:none;padding:0}\n"
        "table{border-collapse:collapse;width:100%;margin:1rem 0}\n"
        "th,td{border:1px solid #d1d5db;padding:.45rem .7rem;text-align:left}\n"
        "th{background:#f9fafb}\n"
        "blockquote{border-left:4px solid #d1d5db;margin:1rem 0;padding:.1rem 1rem;color:#4b5563}\n"
        "img{max-width:100%}\n"
        ".diff-table td{vertical-align:top;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;"
        "font-size:12px;white-space:pre-wrap}\n"
        ".diff-add{background:#dcfce7}\n.diff-del{background:#fee2e2}\n.diff-chg{background:#fef9c3}\n"
        ".diff-empty{background:#f9fafb}\n"
        "</style>\n</head>\n<body>\n"
        f"{body}\n</body>\n</html>\n"
    )


def _markdown_to_html(markdown_text: str) -> str:
    import markdown as markdown_lib

    try:
        body = markdown_lib.markdown(
            markdown_text,
            extensions=["extra", "tables", "fenced_code", "sane_lists", "nl2br"],
        )
    except Exception as exc:  # noqa: BLE001
        raise _err(f"The Markdown could not be rendered: {exc}.") from exc
    return _html_document("Markdown preview", body)


def _tool_markdown_preview(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    raw = _require_text(options, "text", "Markdown")
    document = _markdown_to_html(raw)
    return [Output("preview.html", "text/html", document.encode("utf-8"))]


def _tool_text_diff(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    text_a = str(options.get("text_a") or "")
    text_b = str(options.get("text_b") or "")
    if not text_a.strip() and not text_b.strip():
        raise _err("Add text to both sides to compare.")
    if len(text_a) > MAX_TEXT_CHARS or len(text_b) > MAX_TEXT_CHARS:
        raise _err(f"Each text must be shorter than {MAX_TEXT_CHARS} characters.")
    ignore_case = _s(options, "ignore_case", "no").lower() == "yes"
    ignore_spaces = _s(options, "ignore_spaces", "no").lower() == "yes"
    view = _s(options, "view", "Unified diff")

    def normalize(line: str) -> str:
        result = line.rstrip("\r\n")
        if ignore_spaces:
            result = re.sub(r"\s+", " ", result).strip()
        if ignore_case:
            result = result.casefold()
        return result

    a_lines = text_a.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    b_lines = text_b.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if a_lines and a_lines[-1] == "" and len(a_lines) > 1:
        a_lines = a_lines[:-1]
    if b_lines and b_lines[-1] == "" and len(b_lines) > 1:
        b_lines = b_lines[:-1]
    a_norm = [normalize(line) for line in a_lines]
    b_norm = [normalize(line) for line in b_lines]

    if a_norm == b_norm:
        return [Output("diff.txt", "text/plain", b"No differences found.\n")]

    if view == "Side-by-side":
        matcher = difflib.SequenceMatcher(None, a_norm, b_norm)
        rows: list[str] = []
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            left_chunk = a_lines[i1:i2]
            right_chunk = b_lines[j1:j2]
            if tag == "equal":
                for offset, line in enumerate(left_chunk):
                    rows.append(
                        f'<tr><td>{i1 + offset + 1}</td><td>{html_lib.escape(line)}</td>'
                        f'<td>{j1 + offset + 1}</td><td>{html_lib.escape(right_chunk[offset])}</td></tr>'
                    )
            else:
                count = max(len(left_chunk), len(right_chunk))
                for offset in range(count):
                    left = left_chunk[offset] if offset < len(left_chunk) else None
                    right = right_chunk[offset] if offset < len(right_chunk) else None
                    left_class = "diff-empty" if left is None else ("diff-del" if right is None else "diff-chg")
                    right_class = "diff-empty" if right is None else ("diff-add" if left is None else "diff-chg")
                    left_no = str(i1 + offset + 1) if left is not None else ""
                    right_no = str(j1 + offset + 1) if right is not None else ""
                    left_text = html_lib.escape(left) if left is not None else ""
                    right_text = html_lib.escape(right) if right is not None else ""
                    rows.append(
                        f'<tr><td>{left_no}</td><td class="{left_class}">{left_text}</td>'
                        f'<td>{right_no}</td><td class="{right_class}">{right_text}</td></tr>'
                    )
        body = (
            "<h1>Side-by-side text diff</h1>\n"
            '<table class="diff-table"><thead><tr><th>#</th><th>Original</th>'
            "<th>#</th><th>Changed</th></tr></thead><tbody>\n"
            + "\n".join(rows)
            + "\n</tbody></table>"
        )
        return [Output("diff.html", "text/html", _html_document("Text diff", body).encode("utf-8"))]

    diff_lines = list(
        difflib.unified_diff(
            [line + "\n" for line in a_lines],
            [line + "\n" for line in b_lines],
            fromfile="original",
            tofile="changed",
            lineterm="\n",
        )
    )
    rendered = "".join(line if line.endswith("\n") else line + "\n" for line in diff_lines)
    return [Output("diff.txt", "text/plain", rendered.encode("utf-8"))]


def _tool_html_markdown(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    raw = _require_text(options, "text", "Input")
    direction = _s(options, "direction", "HTML to Markdown")
    if direction == "HTML to Markdown":
        import markdownify

        try:
            converted = markdownify.markdownify(raw, heading_style="ATX", bullets="-")
        except Exception as exc:  # noqa: BLE001
            raise _err(f"The HTML could not be converted: {exc}.") from exc
        converted = re.sub(r"\n{3,}", "\n\n", converted).strip() + "\n"
        return [Output("converted.md", "text/markdown", converted.encode("utf-8"))]
    if direction == "Markdown to HTML":
        document = _markdown_to_html(raw)
        return [Output("converted.html", "text/html", document.encode("utf-8"))]
    raise _err("Choose HTML to Markdown or Markdown to HTML.")


# --------------------------------------------------------------------------- utility tools

_UNITS: dict[str, dict[str, float]] = {
    "Length": {
        "millimeter": 0.001,
        "centimeter": 0.01,
        "meter": 1.0,
        "kilometer": 1000.0,
        "inch": 0.0254,
        "foot": 0.3048,
        "yard": 0.9144,
        "mile": 1609.344,
        "nautical mile": 1852.0,
    },
    "Weight": {
        "milligram": 0.000001,
        "gram": 0.001,
        "kilogram": 1.0,
        "metric ton": 1000.0,
        "ounce": 0.028349523125,
        "pound": 0.45359237,
        "stone": 6.35029318,
    },
    "Temperature": {"Celsius": 1.0, "Fahrenheit": 1.0, "Kelvin": 1.0},
    "Volume": {
        "milliliter": 0.001,
        "liter": 1.0,
        "cubic meter": 1000.0,
        "teaspoon": 0.00492892159375,
        "tablespoon": 0.01478676478125,
        "cup": 0.2365882365,
        "US fluid ounce": 0.0295735295625,
        "pint": 0.473176473,
        "quart": 0.946352946,
        "gallon": 3.785411784,
    },
    "Area": {
        "square centimeter": 0.0001,
        "square meter": 1.0,
        "square kilometer": 1000000.0,
        "hectare": 10000.0,
        "square foot": 0.09290304,
        "square yard": 0.83612736,
        "acre": 4046.8564224,
        "square mile": 2589988.110336,
    },
    "Speed": {
        "meter per second": 1.0,
        "kilometer per hour": 0.2777777777777778,
        "mile per hour": 0.44704,
        "knot": 0.5144444444444445,
        "foot per second": 0.3048,
    },
    "Digital storage": {
        "bit": 0.125,
        "byte": 1.0,
        "kilobyte (1000 B)": 1000.0,
        "megabyte (1000 KB)": 1000000.0,
        "gigabyte (1000 MB)": 1000000000.0,
        "terabyte (1000 GB)": 1000000000000.0,
        "kibibyte (1024 B)": 1024.0,
        "mebibyte (1024 KiB)": 1048576.0,
        "gibibyte (1024 MiB)": 1073741824.0,
        "tebibyte (1024 GiB)": 1099511627776.0,
    },
    "Time": {
        "millisecond": 0.001,
        "second": 1.0,
        "minute": 60.0,
        "hour": 3600.0,
        "day": 86400.0,
        "week": 604800.0,
    },
}


def _unit_choices() -> dict[str, list[str]]:
    return {category: list(units) for category, units in _UNITS.items()}


def _stable_number(value: float) -> float:
    if not math.isfinite(value):
        raise _err("The result is not a finite number.")
    return float(f"{value:.10g}")


def _tool_unit_converter(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    category = _s(options, "category", "Length")
    if category not in _UNITS:
        raise _err("Choose a valid unit category.")
    units = _UNITS[category]
    from_unit = _s(options, "from_unit", "meter")
    to_unit = _s(options, "to_unit", "kilometer")
    if from_unit not in units:
        raise _err(f"{from_unit!r} is not a valid unit for {category}. Choose from: {', '.join(units)}.")
    if to_unit not in units:
        raise _err(f"{to_unit!r} is not a valid unit for {category}. Choose from: {', '.join(units)}.")
    value = _safe_float(options.get("value"), "Value")
    if category == "Temperature":
        def to_celsius(v: float, unit: str) -> float:
            if unit == "Fahrenheit":
                return (v - 32.0) * 5.0 / 9.0
            if unit == "Kelvin":
                return v - 273.15
            return v

        def from_celsius(v: float, unit: str) -> float:
            if unit == "Fahrenheit":
                return v * 9.0 / 5.0 + 32.0
            if unit == "Kelvin":
                return v + 273.15
            return v

        if from_unit == "Kelvin" and value < 0:
            raise _err("Kelvin cannot be below zero.")
        result = from_celsius(to_celsius(value, from_unit), to_unit)
        if result < -0.000001 and to_unit == "Kelvin":
            raise _err("That temperature is below absolute zero.")
    else:
        result = value * units[from_unit] / units[to_unit]
    result = _stable_number(result)
    payload = {
        "category": category,
        "value": value,
        "from": from_unit,
        "to": to_unit,
        "result": result,
        "formula": f"{value:g} {from_unit} = {result:g} {to_unit}",
    }
    return [Output("conversion.json", "application/json", json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"))]


def _tool_percentage_calculator(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    mode = _s(options, "mode", "What is X% of Y")
    x = _safe_float(options.get("x"), "X")
    y = _safe_float(options.get("y"), "Y")
    if mode == "What is X% of Y":
        result = y * x / 100.0
        formula = "Result = Y × X / 100"
    elif mode == "X is what % of Y":
        if y == 0:
            raise _err("Y must not be zero for this calculation.")
        result = x / y * 100.0
        formula = "Result = X / Y × 100"
    elif mode == "Add X% to Y":
        result = y * (1.0 + x / 100.0)
        formula = "Result = Y × (1 + X / 100)"
    elif mode == "Subtract X% from Y":
        result = y * (1.0 - x / 100.0)
        formula = "Result = Y × (1 − X / 100)"
    elif mode == "Percent change from X to Y":
        if x == 0:
            raise _err("X must not be zero for a percent change calculation.")
        result = (y - x) / x * 100.0
        formula = "Result = (Y − X) / X × 100"
    else:
        raise _err("Choose a valid percentage calculation.")
    payload = {
        "mode": mode,
        "x": x,
        "y": y,
        "result": _stable_number(result),
        "formula": formula,
    }
    return [Output("percentage-results.json", "application/json", json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"))]


def _parse_date(value: str, label: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise _err(f"{label} must be a valid date in YYYY-MM-DD format.") from exc


def _add_months(start: date, months: int) -> date:
    total = start.year * 12 + (start.month - 1) + months
    year, month_index = divmod(total, 12)
    month = month_index + 1
    day = min(start.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def _add_business_days(start: date, count: int) -> date:
    current = start
    step = 1 if count >= 0 else -1
    remaining = abs(count)
    while remaining > 0:
        current += timedelta(days=step)
        if current.weekday() < 5:
            remaining -= 1
    return current


def _tool_date_difference(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    mode = _s(options, "mode", "Difference between dates")
    start_raw = _s(options, "start_date")
    start = _parse_date(start_raw, "Start date") if start_raw else date.today()
    if mode == "Difference between dates":
        end_raw = _s(options, "end_date")
        end = _parse_date(end_raw, "End date") if end_raw else date.today()
        if end < start:
            raise _err("End date must be on or after the start date.")
        days = (end - start).days
        full_weeks, extra = divmod(days, 7)
        weekdays = full_weeks * 5
        for offset in range(extra):
            if (start + timedelta(days=full_weeks * 7 + offset + 1)).weekday() < 5:
                weekdays += 1
        years = end.year - start.year
        months = end.month - start.month
        day_part = end.day - start.day
        if day_part < 0:
            months -= 1
            prev_year = end.year if end.month > 1 else end.year - 1
            prev_month = end.month - 1 if end.month > 1 else 12
            day_part += calendar.monthrange(prev_year, prev_month)[1]
        if months < 0:
            years -= 1
            months += 12
        payload = {
            "mode": mode,
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "total_days": days,
            "weeks": full_weeks,
            "remaining_days": extra,
            "years_months_days": {"years": years, "months": months, "days": day_part},
            "working_days": weekdays,
            "weekend_days": days - weekdays,
            "total_hours": days * 24,
            "total_minutes": days * 24 * 60,
        }
        return [Output("date-difference.json", "application/json", json.dumps(payload, indent=2).encode("utf-8"))]
    if mode == "Add or subtract time":
        amount_value = _option_int(options, "amount", 0)
        amount = int(amount_value or 0)
        unit = _s(options, "unit", "days")
        if unit == "days":
            result = start + timedelta(days=amount)
        elif unit == "weeks":
            result = start + timedelta(weeks=amount)
        elif unit == "months":
            result = _add_months(start, amount)
        elif unit == "years":
            result = _add_months(start, amount * 12)
        elif unit == "business days":
            result = _add_business_days(start, amount)
        else:
            raise _err("Choose a valid time unit.")
        payload = {
            "mode": mode,
            "start_date": start.isoformat(),
            "amount": amount,
            "unit": unit,
            "result_date": result.isoformat(),
            "weekday": result.strftime("%A"),
            "days_from_start": (result - start).days,
        }
        return [Output("date-result.json", "application/json", json.dumps(payload, indent=2).encode("utf-8"))]
    raise _err("Choose Difference between dates or Add or subtract time.")


_TIMEZONES = [
    "UTC",
    "America/New_York",
    "America/Chicago",
    "America/Denver",
    "America/Los_Angeles",
    "America/Toronto",
    "America/Sao_Paulo",
    "Europe/London",
    "Europe/Paris",
    "Europe/Berlin",
    "Europe/Madrid",
    "Europe/Moscow",
    "Africa/Cairo",
    "Africa/Lagos",
    "Africa/Johannesburg",
    "Asia/Dubai",
    "Asia/Kolkata",
    "Asia/Shanghai",
    "Asia/Singapore",
    "Asia/Tokyo",
    "Asia/Seoul",
    "Australia/Sydney",
    "Pacific/Auckland",
    "Pacific/Honolulu",
]


def _format_offset(value: timedelta | None) -> str:
    total = int((value or timedelta()).total_seconds())
    sign = "+" if total >= 0 else "-"
    total = abs(total)
    return f"UTC{sign}{total // 3600:02d}:{(total % 3600) // 60:02d}"


def _tool_timezone_converter(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    raw = _s(options, "datetime_local", "2026-01-01 12:00")
    if not raw:
        raise _err("Date and time is required.")
    from_tz_name = _s(options, "from_tz", "UTC")
    to_tz_name = _s(options, "to_tz", "Asia/Kolkata")
    if from_tz_name not in _TIMEZONES:
        raise _err("Choose a valid source time zone.")
    if to_tz_name not in _TIMEZONES:
        raise _err("Choose a valid target time zone.")
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as exc:
        raise _err("Enter the date and time as YYYY-MM-DD HH:MM (for example 2026-01-15 14:30).") from exc
    if parsed.tzinfo is not None:
        parsed = parsed.replace(tzinfo=None)
    try:
        source_zone = ZoneInfo(from_tz_name)
        target_zone = ZoneInfo(to_tz_name)
    except ZoneInfoNotFoundError as exc:
        raise _err("Time zone data is not available on this machine.") from exc
    source_dt = parsed.replace(tzinfo=source_zone)
    target_dt = source_dt.astimezone(target_zone)
    source_offset = source_dt.utcoffset()
    target_offset = target_dt.utcoffset()
    difference_hours = ((target_offset or timedelta()) - (source_offset or timedelta())).total_seconds() / 3600.0
    payload = {
        "input": parsed.strftime("%Y-%m-%d %H:%M"),
        "from_timezone": from_tz_name,
        "from_offset": _format_offset(source_offset),
        "from_datetime": source_dt.strftime("%Y-%m-%d %H:%M %Z"),
        "to_timezone": to_tz_name,
        "to_offset": _format_offset(target_offset),
        "converted": target_dt.strftime("%Y-%m-%d %H:%M"),
        "converted_full": target_dt.strftime("%Y-%m-%d %H:%M %Z"),
        "utc": source_dt.astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%d %H:%M UTC"),
        "utc_iso": source_dt.astimezone(ZoneInfo("UTC")).isoformat(),
        "difference_hours": difference_hours,
        "weekday": target_dt.strftime("%A"),
    }
    return [Output("timezone-converted.json", "application/json", json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"))]


def _tool_loan_calculator(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    mode = _s(options, "mode", "Loan / EMI")
    principal = _safe_float(options.get("principal"), "Principal / loan amount")
    annual_rate = _safe_float(options.get("annual_rate"), "Annual interest rate (%)")
    term_years = _safe_float(options.get("term_years"), "Term in years")
    compounding = _s(options, "compounding", "Monthly")
    if principal <= 0:
        raise _err("Principal must be greater than zero.")
    if annual_rate < 0:
        raise _err("Annual interest rate must be zero or more.")
    if term_years <= 0 or term_years > 60:
        raise _err("Term must be greater than zero and no more than 60 years.")
    rate = annual_rate / 100.0
    if mode == "Loan / EMI":
        payments = int(round(term_years * 12))
        if payments < 1:
            raise _err("The loan term must be at least one month.")
        monthly_rate = rate / 12.0
        if monthly_rate == 0:
            monthly_payment = principal / payments
        else:
            factor = (1 + monthly_rate) ** payments
            monthly_payment = principal * monthly_rate * factor / (factor - 1)
        total_payment = monthly_payment * payments
        payload = {
            "mode": mode,
            "loan_amount": principal,
            "annual_rate_percent": annual_rate,
            "term_years": term_years,
            "monthly_payments": payments,
            "monthly_payment": round(monthly_payment, 2),
            "total_payment": round(total_payment, 2),
            "total_interest": round(total_payment - principal, 2),
            "total_interest_percent": round((total_payment - principal) / principal * 100, 2),
            "formula": "EMI = P × r × (1 + r)^n / ((1 + r)^n − 1)",
            "note": "Monthly payment uses the monthly interest rate (annual rate / 12).",
        }
        return [Output("loan-results.json", "application/json", json.dumps(payload, indent=2).encode("utf-8"))]
    if mode == "Compound interest":
        periods_map = {"Annually": 1, "Quarterly": 4, "Monthly": 12, "Daily": 365}
        if compounding not in periods_map:
            raise _err("Choose Annually, Quarterly, Monthly or Daily compounding.")
        periods = periods_map[compounding]
        rate_per_period = rate / periods
        future_value = principal * (1 + rate_per_period) ** (periods * term_years)
        total_interest = future_value - principal
        effective_rate = ((1 + rate_per_period) ** periods - 1) * 100 if periods > 0 else 0
        payload = {
            "mode": mode,
            "principal": principal,
            "annual_rate_percent": annual_rate,
            "term_years": term_years,
            "compounding": compounding,
            "future_value": round(future_value, 2),
            "total_interest": round(total_interest, 2),
            "effective_annual_rate_percent": round(effective_rate, 4),
            "formula": "A = P × (1 + r / n)^(n × t)",
        }
        return [Output("loan-results.json", "application/json", json.dumps(payload, indent=2).encode("utf-8"))]
    raise _err("Choose Loan / EMI or Compound interest.")


def _tool_qr_generator(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    content = _require_text(options, "text", "Text or URL")
    if len(content) > 1500:
        raise _err("The content is too long for a QR code (limit 1500 characters).")
    fmt = _s(options, "format", "PNG").upper()
    level = _s(options, "error_correction", "M").upper()
    if level not in {"L", "M", "Q", "H"}:
        raise _err("Choose error correction L, M, Q or H.")
    size = _option_int(options, "size", 320) or 320
    size = max(64, min(1200, size))
    import qrcode
    import qrcode.image.svg
    from PIL import Image

    error_correction = {
        "L": qrcode.constants.ERROR_CORRECT_L,
        "M": qrcode.constants.ERROR_CORRECT_M,
        "Q": qrcode.constants.ERROR_CORRECT_Q,
        "H": qrcode.constants.ERROR_CORRECT_H,
    }[level]
    try:
        if fmt == "SVG":
            image = qrcode.make(
                content,
                image_factory=qrcode.image.svg.SvgPathImage,
                error_correction=error_correction,
            )
            buffer = io.BytesIO()
            image.save(buffer)
            return [Output("qrcode.svg", "image/svg+xml", buffer.getvalue())]
        if fmt != "PNG":
            raise _err("Choose PNG or SVG output format.")
        qr = qrcode.QRCode(error_correction=error_correction, box_size=10, border=4)
        qr.add_data(content)
        qr.make(fit=True)
        modules = qr.modules_count + 8
        box_size = max(1, int(round(size / modules)))
        qr.box_size = box_size
        image = qr.make_image(fill_color="black", back_color="white").convert("RGB")
        if image.size[0] > size:
            image = image.resize((size, size), Image.NEAREST)
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        return [Output("qrcode.png", "image/png", buffer.getvalue())]
    except DynamismError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise _err(f"The QR code could not be generated: {str(exc)[:180]}.") from exc


_BARCODE_KINDS = {
    "Code 128": ("code128", "code128"),
    "Code 39": ("code39", "code39"),
    "EAN-13": ("ean13", "ean13"),
    "EAN-8": ("ean8", "ean8"),
    "UPC-A": ("upca", "upca"),
    "ISBN-13": ("isbn13", "isbn13"),
}


def _tool_barcode_generator(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    data = _require_text(options, "data", "Barcode data").strip()
    if len(data) > 200:
        raise _err("Barcode data is too long (limit 200 characters).")
    kind = _s(options, "kind", "Code 128")
    if kind not in _BARCODE_KINDS:
        raise _err("Choose a valid barcode type.")
    module_name, slug = _BARCODE_KINDS[kind]
    fmt = _s(options, "format", "PNG").upper()
    if fmt not in {"PNG", "SVG"}:
        raise _err("Choose PNG or SVG output format.")
    import barcode
    from barcode.writer import ImageWriter, SVGWriter

    try:
        barcode_class = barcode.get_barcode_class(module_name)
    except Exception as exc:  # noqa: BLE001
        raise _err(f"The barcode type {kind!r} is not available: {exc}.") from exc
    writer = ImageWriter() if fmt == "PNG" else SVGWriter()
    try:
        instance = barcode_class(data, writer=writer)
    except Exception as exc:  # noqa: BLE001
        raise _err(f"{kind} cannot encode {data!r}: {str(exc)[:160]}.") from exc
    buffer = io.BytesIO()
    options_map = {
        "module_width": 0.3,
        "module_height": 15.0,
        "font_size": 11,
        "text_distance": 5.0,
        "quiet_zone": 4.0,
        "write_text": True,
    }
    try:
        instance.write(buffer, options_map)
    except Exception as exc:  # noqa: BLE001
        raise _err(f"The barcode could not be generated: {str(exc)[:180]}.") from exc
    raw = buffer.getvalue()
    if not raw:
        raise _err("The barcode generator returned no image.")
    if fmt == "PNG":
        return [Output(f"barcode-{slug}.png", "image/png", raw)]
    return [Output(f"barcode-{slug}.svg", "image/svg+xml", raw)]


_CURRENCIES = {
    "INR": ("Indian Rupee", "Rupees", "Paise", "Paise"),
    "USD": ("US Dollar", "Dollars", "Cent", "Cents"),
    "EUR": ("Euro", "Euros", "Cent", "Cents"),
    "GBP": ("British Pound", "Pounds", "Penny", "Pence"),
    "AED": ("UAE Dirham", "Dirhams", "Fils", "Fils"),
    "CAD": ("Canadian Dollar", "Dollars", "Cent", "Cents"),
    "AUD": ("Australian Dollar", "Dollars", "Cent", "Cents"),
}

_CURRENCY_CHOICES = [
    "INR — Indian Rupee",
    "USD — US Dollar",
    "EUR — Euro",
    "GBP — British Pound",
    "AED — UAE Dirham",
    "CAD — Canadian Dollar",
    "AUD — Australian Dollar",
]

_ONES = [
    "", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten",
    "Eleven", "Twelve", "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen",
    "Eighteen", "Nineteen",
]
_TENS = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]


def _below_hundred(number: int) -> str:
    if number < 20:
        return _ONES[number]
    tens, ones = divmod(number, 10)
    return _TENS[tens] + ("-" + _ONES[ones] if ones else "")


def _below_thousand(number: int) -> str:
    parts: list[str] = []
    hundreds, rest = divmod(number, 100)
    if hundreds:
        parts.append(f"{_ONES[hundreds]} Hundred")
    if rest:
        parts.append(_below_hundred(rest))
    return " ".join(parts)


def _number_words(number: int, indian: bool) -> str:
    if number == 0:
        return "Zero"
    if indian:
        parts: list[str] = []
        low = number % 1000
        number //= 1000
        if low:
            parts.append(_below_thousand(low))
        names = ["Thousand", "Lakh", "Crore", "Arab", "Kharab", "Neel"]
        index = 0
        while number > 0:
            group = number % 100
            number //= 100
            if group:
                if index >= len(names):
                    raise _err("Amount is too large to write in words.")
                parts.append(f"{_below_hundred(group)} {names[index]}")
            index += 1
        return " ".join(reversed(parts))
    names = ["", "Thousand", "Million", "Billion", "Trillion"]
    parts = []
    index = 0
    while number > 0:
        group = number % 1000
        number //= 1000
        if group:
            name = names[index] if index < len(names) else ""
            parts.append(f"{_below_thousand(group)} {name}".strip())
        index += 1
    return " ".join(reversed(parts))


def _tool_amount_in_words(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    raw_amount = _s(options, "amount")
    if not raw_amount:
        raise _err("Amount is required.")
    cleaned = re.sub(r"[,\s]", "", raw_amount).lstrip("$€£₹")
    if not re.fullmatch(r"\d+(?:\.\d{1,2})?", cleaned):
        raise _err("Enter a valid amount with digits and up to 2 decimal places.")
    try:
        amount = Decimal(cleaned).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    except InvalidOperation as exc:
        raise _err("Enter a valid amount with digits and up to 2 decimal places.") from exc
    if amount >= Decimal("1000000000000000"):
        raise _err("Amount is too large (limit 999,999,999,999,999.99).")
    currency_choice = _s(options, "currency", "INR — Indian Rupee")
    code = currency_choice.split("—")[0].strip().upper()
    if code not in _CURRENCIES:
        code = currency_choice.strip().upper()
    if code not in _CURRENCIES:
        raise _err("Choose a valid currency.")
    numbering = _s(options, "numbering", "International")
    indian = numbering.lower().startswith("indian")
    major_name, major_plural, minor_name, minor_plural = _CURRENCIES[code]
    whole = int(amount)
    minor = int((amount - whole) * 100)
    whole_words = _number_words(whole, indian)
    minor_words = _number_words(minor, indian) if minor else ""
    major_word = major_name if whole == 1 else major_plural
    minor_word = minor_name if minor == 1 else minor_plural
    if minor:
        words = f"{whole_words} {major_word} and {minor_words} {minor_word} Only"
        cheque_tail = f"and {minor_plural} {minor_words} Only"
    else:
        words = f"{whole_words} {major_word} Only"
        cheque_tail = "Only"
    if indian or code == "INR":
        cheque = f"{major_plural} {whole_words} {cheque_tail}"
    else:
        cheque = words
    output = (
        f"Amount: {amount:,.2f} {code}\n"
        f"Currency: {code} ({major_name})\n"
        f"Numbering: {'Indian (lakh, crore)' if indian else 'International (million, billion)'}\n"
        f"Amount in words: {words}\n"
        f"Cheque line: {cheque}\n"
    )
    return [Output("amount-in-words.txt", "text/plain", output.encode("utf-8"))]


# --------------------------------------------------------------------------- media tools

_AUDIO_FORMATS = {
    "mp3": (["-c:a", "libmp3lame"], "audio/mpeg"),
    "wav": (["-c:a", "pcm_s16le"], "audio/wav"),
    "flac": (["-c:a", "flac"], "audio/flac"),
    "ogg": (["-c:a", "libvorbis"], "audio/ogg"),
    "m4a": (["-c:a", "aac"], "audio/mp4"),
    "aac": (["-c:a", "aac"], "audio/aac"),
    "opus": (["-c:a", "libopus"], "audio/opus"),
}

_VIDEO_FORMATS = {
    "mp4": "video/mp4",
    "webm": "video/webm",
    "mkv": "video/x-matroska",
    "mov": "video/quicktime",
    "avi": "video/x-msvideo",
    "gif": "image/gif",
}


def _ffmpeg_tool(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    local = os.environ.get("LOCALAPPDATA") or ""
    if local:
        base = Path(local) / "Microsoft" / "WinGet" / "Packages"
        if base.exists():
            for pattern in (f"Gyan.FFmpeg*/**/bin/{name}.exe", f"**/bin/{name}.exe"):
                for candidate in base.glob(pattern):
                    if candidate.is_file():
                        return str(candidate)
    raise _err(
        f"{name} was not found on this machine. Install FFmpeg to use the media tools.",
        status=501,
        code=ErrorCode.NOT_FOUND,
    )


def _run_ffmpeg(args: list[str], cwd: Path, *, timeout: int = MEDIA_TIMEOUT_SECONDS) -> None:
    executable = _ffmpeg_tool("ffmpeg")
    command = [executable, "-y", "-hide_banner", "-loglevel", "error", *args]
    try:
        proc = subprocess.run(
            command,
            cwd=str(cwd),
            capture_output=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired as exc:
        raise _err("The media operation took too long and was stopped.") from exc
    except OSError as exc:
        raise _err(f"FFmpeg could not be started: {exc}.") from exc
    if proc.returncode != 0:
        lines = proc.stderr.decode("utf-8", errors="replace").strip().splitlines()
        detail = lines[-1] if lines else f"FFmpeg exited with code {proc.returncode}."
        raise _err(f"The media operation failed: {detail[:240]}")


def _media_duration(path: Path) -> float:
    executable = _ffmpeg_tool("ffprobe")
    try:
        proc = subprocess.run(
            [
                executable,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            capture_output=True,
            timeout=30,
            stdin=subprocess.DEVNULL,
        )
        return max(0.0, float(proc.stdout.decode("utf-8", errors="replace").strip() or 0))
    except (ValueError, OSError, subprocess.TimeoutExpired):
        return 0.0


def _parse_time(value: str, label: str) -> float:
    text = value.strip()
    if not text:
        raise _err(f"{label} is required (use seconds or MM:SS).")
    parts = text.split(":")
    try:
        if len(parts) == 1:
            seconds = float(parts[0])
        elif len(parts) == 2:
            seconds = int(parts[0]) * 60 + float(parts[1])
        elif len(parts) == 3:
            seconds = int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
        else:
            raise ValueError
    except ValueError as exc:
        raise _err(f"{label} must be in seconds, MM:SS or HH:MM:SS format.") from exc
    if not math.isfinite(seconds) or seconds < 0:
        raise _err(f"{label} must be zero or more.")
    return seconds


def _audio_codec_args(fmt: str, bitrate: str = "192k") -> list[str]:
    if fmt not in _AUDIO_FORMATS:
        raise _err("Choose a supported audio format.")
    if fmt == "wav":
        return ["-c:a", "pcm_s16le"]
    if fmt == "flac":
        return ["-c:a", "flac"]
    return [*_AUDIO_FORMATS[fmt][0], "-b:a", bitrate]


def _video_codec_args(fmt: str, quality: str, resolution: str) -> list[str]:
    args: list[str] = []
    filters: list[str] = []
    if resolution and resolution != "Keep original":
        try:
            width, height = resolution.split(":")
            int(width)
            int(height)
        except ValueError as exc:
            raise _err("Choose a valid output resolution.") from exc
        filters.append(
            f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2"
        )
    if fmt == "gif":
        filters.append("fps=12")
        args += ["-vf", ",".join(filters), "-an", "-loop", "0"]
        return args
    if fmt == "webm":
        crf = {"High": 28, "Balanced": 34, "Small file": 40}.get(quality, 34)
        if filters:
            args += ["-vf", ",".join(filters)]
        args += [
            "-c:v", "libvpx-vp9", "-b:v", "0", "-crf", str(crf),
            "-deadline", "good", "-cpu-used", "4", "-row-mt", "1",
            "-c:a", "libopus", "-b:a", "128k",
        ]
        return args
    if fmt == "avi":
        q_value = {"High": 3, "Balanced": 5, "Small file": 8}.get(quality, 5)
        if filters:
            args += ["-vf", ",".join(filters)]
        args += ["-c:v", "mpeg4", "-q:v", str(q_value), "-c:a", "libmp3lame", "-b:a", "128k"]
        return args
    crf = {"High": 20, "Balanced": 26, "Small file": 32}.get(quality, 26)
    if filters:
        args += ["-vf", ",".join(filters)]
    args += ["-c:v", "libx264", "-preset", "fast", "-crf", str(crf), "-c:a", "aac", "-b:a", "128k"]
    if fmt in {"mp4", "mov"}:
        args += ["-movflags", "+faststart"]
    return args


def _tool_audio_converter(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    item = _file(files)
    assert item is not None
    fmt = _s(options, "format", "mp3").lower()
    if fmt not in _AUDIO_FORMATS:
        raise _err("Choose mp3, wav, flac, ogg, m4a, aac or opus.")
    bitrate = _s(options, "bitrate", "192k")
    if bitrate not in {"128k", "192k", "256k", "320k"}:
        raise _err("Choose a valid bitrate.")
    sample_rate = _s(options, "sample_rate", "Keep original")
    args = ["-i", ""]
    with tempfile.TemporaryDirectory(prefix="dynamism-audio-") as tmp:
        workdir = Path(tmp)
        source = workdir / f"input{_ext(item.filename) or '.bin'}"
        source.write_bytes(item.data)
        target = workdir / f"output.{fmt}"
        args[1] = str(source)
        command = [*args, "-vn", *_audio_codec_args(fmt, bitrate)]
        if sample_rate != "Keep original":
            if sample_rate not in {"22050", "44100", "48000"}:
                raise _err("Choose a valid sample rate.")
            command += ["-ar", sample_rate]
        command.append(str(target))
        _run_ffmpeg(command, workdir)
        if not target.exists() or target.stat().st_size == 0:
            raise _err("The audio conversion produced no output.")
        data = target.read_bytes()
    mime = _AUDIO_FORMATS[fmt][1]
    return [Output(f"{_stem(item.filename)}.{fmt}", mime, data)]


def _tool_video_converter(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    item = _file(files)
    assert item is not None
    fmt = _s(options, "format", "mp4").lower()
    if fmt not in _VIDEO_FORMATS:
        raise _err("Choose mp4, webm, mkv, mov, avi or gif.")
    quality = _s(options, "quality", "Balanced")
    if quality not in {"High", "Balanced", "Small file"}:
        raise _err("Choose High, Balanced or Small file quality.")
    resolution = _s(options, "resolution", "Keep original")
    with tempfile.TemporaryDirectory(prefix="dynamism-video-") as tmp:
        workdir = Path(tmp)
        source = workdir / f"input{_ext(item.filename) or '.bin'}"
        source.write_bytes(item.data)
        target = workdir / f"output.{fmt}"
        command = ["-i", str(source), *_video_codec_args(fmt, quality, resolution), str(target)]
        _run_ffmpeg(command, workdir)
        if not target.exists() or target.stat().st_size == 0:
            raise _err("The video conversion produced no output.")
        data = target.read_bytes()
    return [Output(f"{_stem(item.filename)}.{fmt}", _VIDEO_FORMATS[fmt], data)]


def _tool_audio_trimmer(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    item = _file(files)
    assert item is not None
    start = _parse_time(_s(options, "start_time", "0"), "Start time")
    end_raw = _s(options, "end_time")
    fmt = _s(options, "format", "mp3").lower()
    if fmt not in {"mp3", "wav", "m4a", "ogg"}:
        raise _err("Choose mp3, wav, m4a or ogg output format.")
    fade_in = _safe_float(options.get("fade_in"), "Fade in")
    fade_out = _safe_float(options.get("fade_out"), "Fade out")
    if fade_in < 0 or fade_out < 0:
        raise _err("Fade times must be zero or more.")
    with tempfile.TemporaryDirectory(prefix="dynamism-audio-trim-") as tmp:
        workdir = Path(tmp)
        source = workdir / f"input{_ext(item.filename) or '.bin'}"
        source.write_bytes(item.data)
        duration = _media_duration(source)
        if end_raw:
            end = _parse_time(end_raw, "End time")
            if end <= start:
                raise _err("End time must be after the start time.")
            if duration > 0 and end > duration + 0.05:
                raise _err(f"End time is beyond the audio duration ({duration:.2f} seconds).")
        elif duration > 0:
            end = min(duration, max(duration, start))
            if end <= start:
                raise _err("Start time is beyond the audio duration.")
        else:
            end = 0.0
        clip_length = (end - start) if end > 0 else 0.0
        if clip_length > 0:
            if fade_in + fade_out > clip_length + 0.001:
                raise _err("Fade in plus fade out cannot be longer than the trimmed clip.")
        elif fade_out > 0:
            raise _err("Could not read the audio duration for the fade out.")
        filters: list[str] = []
        if fade_in > 0:
            filters.append(f"afade=t=in:st=0:d={fade_in:g}")
        if fade_out > 0:
            filters.append(f"afade=t=out:st={max(0.0, clip_length - fade_out):g}:d={fade_out:g}")
        target = workdir / f"output.{fmt}"
        command = ["-ss", f"{start:g}", "-i", str(source)]
        if clip_length > 0:
            command += ["-t", f"{clip_length:.3f}"]
        command += ["-vn", *_audio_codec_args(fmt), *(["-af", ",".join(filters)] if filters else []), str(target)]
        _run_ffmpeg(command, workdir)
        if not target.exists() or target.stat().st_size == 0:
            raise _err("The audio trim produced no output.")
        data = target.read_bytes()
    return [Output(f"{_stem(item.filename)}-trimmed.{fmt}", _AUDIO_FORMATS[fmt][1], data)]


def _tool_video_trimmer(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    item = _file(files)
    assert item is not None
    start = _parse_time(_s(options, "start_time", "0"), "Start time")
    end_raw = _s(options, "end_time")
    fmt = _s(options, "format", "mp4").lower()
    if fmt not in {"mp4", "webm", "mkv"}:
        raise _err("Choose mp4, webm or mkv output format.")
    quality = _s(options, "quality", "Balanced")
    if quality not in {"High", "Balanced", "Small file"}:
        raise _err("Choose High, Balanced or Small file quality.")
    resolution = _s(options, "resolution", "Keep original")
    with tempfile.TemporaryDirectory(prefix="dynamism-video-trim-") as tmp:
        workdir = Path(tmp)
        source = workdir / f"input{_ext(item.filename) or '.bin'}"
        source.write_bytes(item.data)
        duration = _media_duration(source)
        clip_length = 0.0
        if end_raw:
            end = _parse_time(end_raw, "End time")
            if end <= start:
                raise _err("End time must be after the start time.")
            if duration > 0 and end > duration + 0.05:
                raise _err(f"End time is beyond the video duration ({duration:.2f} seconds).")
            clip_length = end - start
        elif duration > 0:
            if start >= duration:
                raise _err("Start time is beyond the video duration.")
            clip_length = duration - start
        target = workdir / f"output.{fmt}"
        command = ["-ss", f"{start:g}", "-i", str(source)]
        if clip_length > 0:
            command += ["-t", f"{clip_length:.3f}"]
        command += [*_video_codec_args(fmt, quality, resolution), str(target)]
        _run_ffmpeg(command, workdir)
        if not target.exists() or target.stat().st_size == 0:
            raise _err("The video trim produced no output.")
        data = target.read_bytes()
    return [Output(f"{_stem(item.filename)}-trimmed.{fmt}", _VIDEO_FORMATS[fmt], data)]


def _tool_extract_media(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    item = _file(files)
    assert item is not None
    mode = _s(options, "mode", "Audio from video")
    if mode == "Audio from video":
        fmt = _s(options, "audio_format", "mp3").lower()
        if fmt not in {"mp3", "wav", "m4a"}:
            raise _err("Choose mp3, wav or m4a audio format.")
        with tempfile.TemporaryDirectory(prefix="dynamism-extract-audio-") as tmp:
            workdir = Path(tmp)
            source = workdir / f"input{_ext(item.filename) or '.bin'}"
            source.write_bytes(item.data)
            target = workdir / f"output.{fmt}"
            _run_ffmpeg(["-i", str(source), "-vn", *_audio_codec_args(fmt), str(target)], workdir)
            if not target.exists() or target.stat().st_size == 0:
                raise _err("No audio track was found in the file.")
            data = target.read_bytes()
        return [Output(f"{_stem(item.filename)}-audio.{fmt}", _AUDIO_FORMATS[fmt][1], data)]
    if mode == "Video frames (images)":
        frame_format = _s(options, "image_format", "jpg").lower()
        if frame_format not in {"jpg", "png"}:
            raise _err("Choose jpg or png image format.")
        interval = _safe_float(options.get("interval_seconds"), "Frame interval")
        if interval < 0.05 or interval > 3600:
            raise _err("Frame interval must be between 0.05 and 3600 seconds.")
        max_frames = _option_int(options, "max_frames", 12) or 12
        max_frames = max(1, min(60, max_frames))
        with tempfile.TemporaryDirectory(prefix="dynamism-frames-") as tmp:
            workdir = Path(tmp)
            source = workdir / f"input{_ext(item.filename) or '.bin'}"
            source.write_bytes(item.data)
            frames_dir = workdir / "frames"
            frames_dir.mkdir()
            fps = 1.0 / interval
            target_pattern = frames_dir / f"frame-%03d.{frame_format}"
            command = [
                "-i", str(source),
                "-vf", f"fps={fps:.6f}",
                "-frames:v", str(max_frames),
            ]
            if frame_format == "jpg":
                command += ["-q:v", "2"]
            command.append(str(target_pattern))
            _run_ffmpeg(command, workdir)
            frame_files = sorted(frames_dir.glob(f"frame-*.{frame_format}"))
            if not frame_files:
                raise _err("No video frames were extracted. Check that the file contains video.")
            outputs = [
                Output(
                    f"{_stem(item.filename)}-frame-{index:03d}.{frame_format}",
                    "image/jpeg" if frame_format == "jpg" else "image/png",
                    frame.read_bytes(),
                )
                for index, frame in enumerate(frame_files, start=1)
            ]
        return outputs
    raise _err("Choose Audio from video or Video frames (images).")


# --------------------------------------------------------------------------- catalog
def _in(key: str, label: str, kind: str = "text", default: Any = "", **extra: Any) -> dict[str, Any]:
    item = {"key": key, "label": label, "type": kind, "default": default}
    item.update(extra)
    return item


_TOOL_LIST: list[dict[str, Any]] = [
    # Text (8)
    {
        "id": "text-cleaner", "name": "Text cleaner", "description": "Clean pasted text: trim spaces, collapse gaps, remove blank lines or strip HTML tags.",
        "category": "text", "icon": "sparkles", "multiple": False,
        "inputs": [
            _in("text", "Text", "textarea", "  Hello   world!  \n\n  This   is   a   test.  "),
            _in("mode", "Cleaning action", "select", "Clean everything", choices=["Clean everything", "Trim lines", "Collapse spaces", "Remove empty lines", "Remove line breaks", "Strip HTML tags"]),
            _in("case", "Letter case", "select", "Keep case", choices=["Keep case", "lowercase", "UPPERCASE", "Title Case"]),
        ],
    },
    {
        "id": "word-counter", "name": "Word and character counter", "description": "Count words, characters, sentences, paragraphs and reading time.",
        "category": "text", "icon": "hash", "multiple": False,
        "inputs": [_in("text", "Text", "textarea", "Write or paste your text here to count words, characters, sentences and reading time.")],
    },
    {
        "id": "line-tools", "name": "Remove duplicate and sort lines", "description": "Remove duplicate lines, sort lines, reverse them or shuffle them.",
        "category": "text", "icon": "list", "multiple": False,
        "inputs": [
            _in("text", "Lines of text", "textarea", "banana\napple\ncherry\napple\nbanana"),
            _in("action", "Action", "select", "Remove duplicates", choices=["Remove duplicates", "Remove duplicates (ignore case)", "Sort A to Z", "Sort Z to A", "Sort by length", "Reverse lines", "Shuffle lines", "Remove empty lines", "Trim line spaces"]),
        ],
    },
    {
        "id": "find-replace", "name": "Find and replace", "description": "Replace words or patterns in text with optional case and whole-word matching.",
        "category": "text", "icon": "search", "multiple": False,
        "inputs": [
            _in("text", "Text", "textarea", "The quick brown fox jumps over the lazy dog."),
            _in("find", "Find", "text", "fox"),
            _in("replace", "Replace with", "text", "cat"),
            _in("mode", "Match mode", "select", "Literal", choices=["Literal", "Regex"]),
            _in("case_sensitive", "Case sensitive", "select", "no", choices=["no", "yes"]),
            _in("whole_word", "Match whole words only", "select", "no", choices=["no", "yes"]),
        ],
    },
    {
        "id": "extract-data", "name": "Extract emails, URLs and numbers", "description": "Pull emails, links, phone numbers, dates, numbers, hashtags or IP addresses from text.",
        "category": "text", "icon": "filter", "multiple": False,
        "inputs": [
            _in("text", "Text", "textarea", "Contact support@example.com or visit https://example.com on 2026-01-15. Call +1 555 010 1234."),
            _in("mode", "Extract", "select", "Emails", choices=["Emails", "URLs", "Phone numbers", "Numbers", "Dates", "Hashtags", "IP addresses"]),
            _in("unique", "Remove duplicates", "select", "yes", choices=["yes", "no"]),
        ],
    },
    {
        "id": "markdown-preview", "name": "Markdown editor and preview", "description": "Render Markdown into a clean HTML preview document.",
        "category": "text", "icon": "filetext", "multiple": False,
        "inputs": [_in("text", "Markdown", "textarea", "# Hello\n\nThis is **bold** and this is *italic*.\n\n- First item\n- Second item\n\n```\ncode block\n```")],
    },
    {
        "id": "text-diff", "name": "Text diff", "description": "Compare two texts and show differences as a unified or side-by-side view.",
        "category": "text", "icon": "compare", "multiple": False,
        "inputs": [
            _in("text_a", "Original text", "textarea", "Line one\nLine two\nLine three"),
            _in("text_b", "Changed text", "textarea", "Line one\nLine two changed\nLine three\nLine four"),
            _in("view", "View", "select", "Unified diff", choices=["Unified diff", "Side-by-side"]),
            _in("ignore_case", "Ignore case", "select", "no", choices=["no", "yes"]),
            _in("ignore_spaces", "Ignore extra spaces", "select", "no", choices=["no", "yes"]),
        ],
    },
    {
        "id": "html-markdown", "name": "HTML and Markdown converter", "description": "Convert HTML to Markdown or Markdown to clean HTML.",
        "category": "text", "icon": "code", "multiple": False,
        "inputs": [
            _in("direction", "Direction", "select", "HTML to Markdown", choices=["HTML to Markdown", "Markdown to HTML"]),
            _in("text", "Input", "textarea", "<h1>Title</h1><p>Some <strong>bold</strong> text and a <a href=\"https://example.com\">link</a>.</p>"),
        ],
    },
    # Utilities (8)
    {
        "id": "unit-converter", "name": "Unit converter", "description": "Convert length, weight, temperature, volume, area, speed, storage and time units.",
        "category": "utilities", "icon": "ruler", "multiple": False,
        "inputs": [
            _in("category", "Category", "select", "Length", choices=list(_UNITS.keys())),
            _in("value", "Value", "number", 1),
            _in("from_unit", "From unit", "select", "meter", choices=_unit_choices()["Length"], choices_by=_unit_choices(), choices_by_source="category"),
            _in("to_unit", "To unit", "select", "kilometer", choices=_unit_choices()["Length"], choices_by=_unit_choices(), choices_by_source="category"),
        ],
    },
    {
        "id": "percentage-calculator", "name": "Percentage calculator", "description": "Find a percent of a number, percent change, or add and subtract a percent.",
        "category": "utilities", "icon": "percent", "multiple": False,
        "inputs": [
            _in("mode", "Calculation", "select", "What is X% of Y", choices=["What is X% of Y", "X is what % of Y", "Add X% to Y", "Subtract X% from Y", "Percent change from X to Y"]),
            _in("x", "X (percent or start value)", "number", 15),
            _in("y", "Y (value or total)", "number", 200),
        ],
    },
    {
        "id": "date-difference", "name": "Date difference and working days", "description": "Count days and working days between dates, or add and subtract time from a date.",
        "category": "utilities", "icon": "calendar", "multiple": False,
        "inputs": [
            _in("mode", "Mode", "select", "Difference between dates", choices=["Difference between dates", "Add or subtract time"]),
            _in("start_date", "Start date", "text", "", placeholder="YYYY-MM-DD (blank = today)"),
            _in("end_date", "End date", "text", "", placeholder="YYYY-MM-DD (blank = today)"),
            _in("amount", "Amount to add / subtract", "number", 30),
            _in("unit", "Unit", "select", "days", choices=["days", "weeks", "months", "years", "business days"]),
        ],
    },
    {
        "id": "timezone-converter", "name": "Time zone converter", "description": "Convert a date and time between 24 common world time zones.",
        "category": "utilities", "icon": "globe", "multiple": False,
        "inputs": [
            _in("datetime_local", "Date and time (YYYY-MM-DD HH:MM)", "text", "2026-01-15 14:30"),
            _in("from_tz", "From time zone", "select", "UTC", choices=_TIMEZONES),
            _in("to_tz", "To time zone", "select", "Asia/Kolkata", choices=_TIMEZONES),
        ],
    },
    {
        "id": "loan-calculator", "name": "Loan EMI and compound interest", "description": "Calculate loan EMI, total interest or compound interest growth.",
        "category": "utilities", "icon": "calculator", "multiple": False,
        "inputs": [
            _in("mode", "Mode", "select", "Loan / EMI", choices=["Loan / EMI", "Compound interest"]),
            _in("principal", "Principal / loan amount", "number", 100000),
            _in("annual_rate", "Annual interest rate (%)", "number", 8.5),
            _in("term_years", "Term (years)", "number", 5),
            _in("compounding", "Compounding (compound interest only)", "select", "Monthly", choices=["Annually", "Quarterly", "Monthly", "Daily"]),
        ],
    },
    {
        "id": "qr-generator", "name": "QR code generator", "description": "Generate a QR code PNG or SVG from text, a link or contact details.",
        "category": "utilities", "icon": "qr", "multiple": False,
        "inputs": [
            _in("text", "Text or URL", "textarea", "https://example.com"),
            _in("format", "Output format", "select", "PNG", choices=["PNG", "SVG"]),
            _in("error_correction", "Error correction", "select", "M", choices=["L", "M", "Q", "H"]),
            _in("size", "PNG size in pixels", "number", 320, min=64, max=1200),
        ],
    },
    {
        "id": "barcode-generator", "name": "Barcode generator", "description": "Generate Code 128, Code 39, EAN, UPC or ISBN barcodes as PNG or SVG.",
        "category": "utilities", "icon": "barcode", "multiple": False,
        "inputs": [
            _in("data", "Barcode data", "text", "DYNAMISM-2026"),
            _in("kind", "Barcode type", "select", "Code 128", choices=list(_BARCODE_KINDS.keys())),
            _in("format", "Output format", "select", "PNG", choices=["PNG", "SVG"]),
        ],
    },
    {
        "id": "amount-in-words", "name": "Amount in words and cheque writer", "description": "Write a number amount in words for cheques, invoices and receipts.",
        "category": "utilities", "icon": "banknote", "multiple": False,
        "inputs": [
            _in("amount", "Amount", "text", "12345.67", placeholder="For example 12345.67"),
            _in("currency", "Currency", "select", "INR — Indian Rupee", choices=_CURRENCY_CHOICES),
            _in("numbering", "Numbering system", "select", "International", choices=["International", "Indian"]),
        ],
    },
    # Media (5)
    {
        "id": "audio-converter", "name": "Audio converter", "description": "Convert audio to MP3, WAV, FLAC, OGG, M4A, AAC or Opus.",
        "category": "media", "icon": "music", "multiple": False,
        "inputs": [
            _in("format", "Output format", "select", "mp3", choices=["mp3", "wav", "flac", "ogg", "m4a", "aac", "opus"]),
            _in("bitrate", "Bitrate (lossy formats)", "select", "192k", choices=["128k", "192k", "256k", "320k"]),
            _in("sample_rate", "Sample rate", "select", "Keep original", choices=["Keep original", "22050", "44100", "48000"]),
            _in("file", "Audio file", "file", "", accept="audio/*,video/*,.mp3,.wav,.flac,.ogg,.m4a,.aac,.opus,.wma"),
        ],
    },
    {
        "id": "video-converter", "name": "Video converter", "description": "Convert video to MP4, WebM, MKV, MOV, AVI or animated GIF.",
        "category": "media", "icon": "film", "multiple": False,
        "inputs": [
            _in("format", "Output format", "select", "mp4", choices=["mp4", "webm", "mkv", "mov", "avi", "gif"]),
            _in("quality", "Quality", "select", "Balanced", choices=["High", "Balanced", "Small file"]),
            _in("resolution", "Resolution", "select", "Keep original", choices=["Keep original", "1920:1080", "1280:720", "854:480", "640:360"]),
            _in("file", "Video file", "file", "", accept="video/*,audio/*,.mp4,.webm,.mkv,.mov,.avi,.gif"),
        ],
    },
    {
        "id": "audio-trimmer", "name": "Audio trimmer", "description": "Cut an audio clip by start and end time, with optional fade in and fade out.",
        "category": "media", "icon": "scissors", "multiple": False,
        "inputs": [
            _in("format", "Output format", "select", "mp3", choices=["mp3", "wav", "m4a", "ogg"]),
            _in("start_time", "Start time", "text", "0", placeholder="Seconds or MM:SS"),
            _in("end_time", "End time", "text", "10", placeholder="Seconds or MM:SS (blank = end)"),
            _in("fade_in", "Fade in (seconds)", "number", 0, min=0),
            _in("fade_out", "Fade out (seconds)", "number", 0, min=0),
            _in("file", "Audio file", "file", "", accept="audio/*,.mp3,.wav,.flac,.ogg,.m4a,.aac,.opus,.wma"),
        ],
    },
    {
        "id": "video-trimmer", "name": "Video trimmer and compressor", "description": "Cut a video clip and compress it by changing quality, resolution or format.",
        "category": "media", "icon": "film", "multiple": False,
        "inputs": [
            _in("format", "Output format", "select", "mp4", choices=["mp4", "webm", "mkv"]),
            _in("quality", "Quality / compression", "select", "Balanced", choices=["High", "Balanced", "Small file"]),
            _in("resolution", "Resolution", "select", "Keep original", choices=["Keep original", "1920:1080", "1280:720", "854:480", "640:360"]),
            _in("start_time", "Start time", "text", "0", placeholder="Seconds or MM:SS"),
            _in("end_time", "End time", "text", "", placeholder="Seconds or MM:SS (blank = end)"),
            _in("file", "Video file", "file", "", accept="video/*,.mp4,.webm,.mkv,.mov,.avi,.gif"),
        ],
    },
    {
        "id": "extract-media", "name": "Extract audio and video frames", "description": "Save the audio track from a video or capture frames as JPG or PNG images.",
        "category": "media", "icon": "image", "multiple": False,
        "inputs": [
            _in("mode", "Mode", "select", "Audio from video", choices=["Audio from video", "Video frames (images)"]),
            _in("audio_format", "Audio format (audio mode)", "select", "mp3", choices=["mp3", "wav", "m4a"]),
            _in("image_format", "Frame format (frames mode)", "select", "jpg", choices=["jpg", "png"]),
            _in("interval_seconds", "Seconds between frames (frames mode)", "number", 1, min=0.05, max=3600),
            _in("max_frames", "Maximum frames (frames mode)", "number", 12, min=1, max=60),
            _in("file", "Video file", "file", "", accept="video/*,.mp4,.webm,.mkv,.mov,.avi,.gif"),
        ],
    },
]

_HANDLERS: dict[str, Callable[[list[Uploaded], dict[str, Any]], list[Output]]] = {
    "text-cleaner": _tool_text_cleaner,
    "word-counter": _tool_word_counter,
    "line-tools": _tool_line_tools,
    "find-replace": _tool_find_replace,
    "extract-data": _tool_extract_data,
    "markdown-preview": _tool_markdown_preview,
    "text-diff": _tool_text_diff,
    "html-markdown": _tool_html_markdown,
    "unit-converter": _tool_unit_converter,
    "percentage-calculator": _tool_percentage_calculator,
    "date-difference": _tool_date_difference,
    "timezone-converter": _tool_timezone_converter,
    "loan-calculator": _tool_loan_calculator,
    "qr-generator": _tool_qr_generator,
    "barcode-generator": _tool_barcode_generator,
    "amount-in-words": _tool_amount_in_words,
    "audio-converter": _tool_audio_converter,
    "video-converter": _tool_video_converter,
    "audio-trimmer": _tool_audio_trimmer,
    "video-trimmer": _tool_video_trimmer,
    "extract-media": _tool_extract_media,
}


def catalog_payload() -> dict[str, Any]:
    categories: dict[str, int] = {}
    for tool in _TOOL_LIST:
        categories[tool["category"]] = categories.get(tool["category"], 0) + 1
    return {
        "phase": 3,
        "name": "Everyday tools hub",
        "count": len(_TOOL_LIST),
        "categories": [{"id": key, "count": value} for key, value in categories.items()],
        "tools": _TOOL_LIST,
        "note": "All tools run locally. Inputs and files are processed in memory and never stored by the hub.",
    }


def run_tool(tool_id: str, files: list[Uploaded], options: dict[str, Any] | None = None) -> dict[str, Any]:
    handler = _HANDLERS.get(tool_id)
    if handler is None:
        raise DynamismError(ErrorCode.NOT_FOUND, 404, "Tool not found", f"No everyday tool named {tool_id!r}.")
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
