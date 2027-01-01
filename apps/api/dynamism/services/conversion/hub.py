"""Phase 1 file-conversion hub tools.

Every tool is a pure function from uploaded bytes and options to one or more output files.
No tool calls a model. Outputs are returned to the caller as bytes; nothing is persisted.
"""

from __future__ import annotations

import base64
import csv
import hashlib
import html as html_lib
import io
import json
import math
import re
import tempfile
import zipfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ...context import get_settings
from ...errors import DynamismError, ErrorCode

MAX_FILES = 40
MAX_TOTAL_BYTES = 120 * 1024 * 1024
MAX_IMAGE_PIXELS = 60_000_000

try:  # HEIC/HEIF support is optional at import time; the tool reports a clear error if missing.
    import pillow_heif

    pillow_heif.register_heif_opener()
except Exception:  # noqa: BLE001
    pillow_heif = None  # type: ignore[assignment]

try:
    import pillow_avif  # noqa: F401
except Exception:  # noqa: BLE001
    pillow_avif = None  # type: ignore[assignment]


@dataclass
class Uploaded:
    filename: str
    data: bytes


@dataclass
class Output:
    filename: str
    mime: str
    data: bytes

    def as_dict(self) -> dict[str, Any]:
        return {
            "filename": self.filename,
            "mime_type": self.mime,
            "size_bytes": len(self.data),
            "data_base64": base64.b64encode(self.data).decode("ascii"),
        }


def _err(detail: str, *, status: int = 422, code: ErrorCode = ErrorCode.VALIDATION_FAILED) -> DynamismError:
    return DynamismError(code, status, "Conversion failed", detail)


def _require(files: list[Uploaded], minimum: int = 1, maximum: int = MAX_FILES) -> None:
    if len(files) < minimum:
        raise _err(f"Add at least {minimum} file(s).")
    if len(files) > maximum:
        raise _err(f"Add no more than {maximum} files at once.")


def _total(files: list[Uploaded]) -> int:
    return sum(len(item.data) for item in files)


def _check_total(files: list[Uploaded]) -> None:
    if _total(files) > MAX_TOTAL_BYTES:
        raise _err(
            f"The selected files exceed the {MAX_TOTAL_BYTES // (1024 * 1024)} MB total limit.",
            status=413,
            code=ErrorCode.FILE_TOO_LARGE,
        )


def _stem(filename: str) -> str:
    name = Path(filename or "file").name
    stem = name.rsplit(".", 1)[0].strip() or "file"
    return re.sub(r"[^A-Za-z0-9._ -]+", "_", stem)[:80] or "file"


def _ext(filename: str) -> str:
    return Path(filename or "").suffix.lower()


def _friendly_name(stem: str) -> str:
    return stem.replace("_", " ").strip() or "file"


def _zip_outputs(outputs: list[Output], filename: str) -> Output:
    buffer = io.BytesIO()
    used: set[str] = set()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for item in outputs:
            name = Path(item.filename.replace("\\", "/")).name.strip(". ") or "output"
            base, dot, suffix = name.rpartition(".")
            candidate = name
            counter = 2
            while candidate in used:
                candidate = f"{base}_{counter}{dot}{suffix}" if dot else f"{name}_{counter}"
                counter += 1
            used.add(candidate)
            archive.writestr(candidate, item.data)
    return Output(filename, "application/zip", buffer.getvalue())


def _text(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1", errors="replace")


def _limits():
    from ..ingestion.extract import limits_from_settings

    try:
        settings = get_settings()
    except RuntimeError:
        from ...config import Settings

        settings = Settings()
    return limits_from_settings(settings)


@contextmanager
def _temp_input(filename: str, data: bytes) -> Iterator[Path]:
    with tempfile.TemporaryDirectory(prefix="dyn_hub_") as directory:
        path = Path(directory) / (Path(filename or "file").name or "file")
        path.write_bytes(data)
        yield path


def _extract(filename: str, data: bytes, fmt: str):
    from ..ingestion.extract import extract_file

    with _temp_input(filename, data) as path:
        return extract_file(path, format_id=fmt, filename=filename, limits=_limits())


def _content_from_result(result: Any, *, title: str, fmt: str, source_name: str) -> dict[str, Any]:
    from . import engine

    return engine.build_content(result, title=title, source_format=fmt, source_name=source_name)


def _sections_from_paragraphs(text: str, title: str = "") -> dict[str, Any]:
    parts = [part.strip() for part in re.split(r"\n\s*\n", text or "") if part.strip()]
    blocks = [{"type": "paragraph", "text": part} for part in parts] or [
        {"type": "paragraph", "text": (text or "").strip() or "No content."}
    ]
    return {
        "definition_id": "conversion.hub_text",
        "title": title or "Converted document",
        "subtitle": "",
        "sections": [{"id": "content", "title": "Content", "blocks": blocks}],
        "citations": [],
        "gaps": [],
        "metadata": {"conversion": True, "uses_model": False},
    }


def _render_pdf_from_content(content: dict[str, Any]) -> bytes:
    from ..deliverables.renderers import RENDERERS

    renderer = RENDERERS.for_format("pdf")
    if renderer is None:
        raise _err("PDF renderer is unavailable.", status=503, code=ErrorCode.CAPABILITY_UNAVAILABLE)
    return renderer.render(content, options={"format": "pdf", "include_notes": False})


def _html_to_pdf(html_text: str) -> bytes:
    from ..deliverables.summaries import render_html_to_pdf_bytes

    pdf = render_html_to_pdf_bytes(html_text)
    if pdf:
        return pdf
    # Fallback: extract visible text and lay it out with the built-in PDF renderer.
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html_text, "lxml")
    text = soup.get_text("\n", strip=True)
    return _render_pdf_from_content(_sections_from_paragraphs(text, "Converted HTML"))


# --------------------------------------------------------------------------- images
def _open_image(data: bytes, filename: str):
    from PIL import Image, ImageOps, UnidentifiedImageError

    Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
    if _ext(filename) == ".svg" or data.lstrip()[:200].lower().startswith((b"<svg", b"<?xml")):
        try:
            import pymupdf

            doc = pymupdf.open(stream=data, filetype="svg")
            page = doc[0]
            pix = page.get_pixmap(matrix=pymupdf.Matrix(2, 2), alpha=True)
            return Image.open(io.BytesIO(pix.tobytes("png")))
        except Exception as exc:  # noqa: BLE001
            raise _err(f"The SVG could not be rendered: {type(exc).__name__}.") from exc
    try:
        image = Image.open(io.BytesIO(data))
        image.seek(0)
        image.load()
        image = ImageOps.exif_transpose(image)
        return image
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        if pillow_heif is None and _ext(filename) in {".heic", ".heif"}:
            raise _err("HEIC support is not installed on this machine.") from exc
        raise _err(f"The image could not be opened: {type(exc).__name__}.") from exc


def _flatten(image):
    from PIL import Image

    if image.mode in {"RGBA", "LA"} or (image.mode == "P" and "transparency" in image.info):
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.split()[-1])
        return background
    if image.mode not in {"RGB", "L"}:
        return image.convert("RGB")
    return image


def _save_image(image, fmt: str, *, quality: int = 85, sizes: list[int] | None = None) -> tuple[bytes, str, str]:

    fmt = (fmt or "png").strip().lower().replace("jpeg", "jpg")
    buffer = io.BytesIO()
    q = max(10, min(100, int(quality or 85)))
    if fmt == "png":
        if image.mode not in {"1", "L", "LA", "P", "RGB", "RGBA", "I", "I;16"}:
            image = image.convert("RGBA")
        image.save(buffer, format="PNG", optimize=True)
        return buffer.getvalue(), "image/png", "png"
    if fmt == "jpg":
        _flatten(image).save(buffer, format="JPEG", quality=q, optimize=True, progressive=True)
        return buffer.getvalue(), "image/jpeg", "jpg"
    if fmt == "webp":
        out = image.convert("RGBA") if image.mode in {"RGBA", "LA", "P"} else image.convert("RGB")
        out.save(buffer, format="WEBP", quality=q, method=6)
        return buffer.getvalue(), "image/webp", "webp"
    if fmt == "avif":
        out = image.convert("RGBA") if image.mode in {"RGBA", "LA", "P"} else image.convert("RGB")
        out.save(buffer, format="AVIF", quality=q)
        return buffer.getvalue(), "image/avif", "avif"
    if fmt == "bmp":
        _flatten(image).save(buffer, format="BMP")
        return buffer.getvalue(), "image/bmp", "bmp"
    if fmt in {"tif", "tiff"}:
        out = image.convert("RGBA") if image.mode in {"RGBA", "LA", "P"} else image.convert("RGB")
        out.save(buffer, format="TIFF", compression="tiff_deflate")
        return buffer.getvalue(), "image/tiff", "tiff"
    if fmt == "gif":
        out = image.convert("RGBA") if image.mode in {"RGBA", "LA", "P"} else image.convert("RGB")
        out.save(buffer, format="GIF")
        return buffer.getvalue(), "image/gif", "gif"
    if fmt == "ico":
        icon = _flatten(image)
        icon.thumbnail((256, 256))
        requested = sizes or [16, 32, 48, 64, 128, 256]
        valid = sorted({s for s in requested if 1 <= s <= 256})
        icon.save(buffer, format="ICO", sizes=[(s, s) for s in valid])
        return buffer.getvalue(), "image/x-icon", "ico"
    raise _err(f"Output format {fmt!r} is not supported for images.")


def _option_int(options: dict[str, Any], key: str, default: int | None = None) -> int | None:
    raw = options.get(key)
    if raw in (None, ""):
        return default
    try:
        return int(float(raw))
    except (TypeError, ValueError) as exc:
        raise _err(f"Option {key!r} must be a number.") from exc


def _option_float(options: dict[str, Any], key: str, default: float) -> float:
    raw = options.get(key)
    if raw in (None, ""):
        return default
    try:
        return float(raw)
    except (TypeError, ValueError) as exc:
        raise _err(f"Option {key!r} must be a number.") from exc


def _tool_image_convert(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)
    fmt = str(options.get("format") or "png")
    image = _open_image(files[0].data, files[0].filename)
    data, mime, ext = _save_image(image, fmt, quality=_option_int(options, "quality", 85) or 85)
    return [Output(f"{_stem(files[0].filename)}.{ext}", mime, data)]


def _tool_batch_image_convert(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1)
    _check_total(files)
    fmt = str(options.get("format") or "png")
    quality = _option_int(options, "quality", 85) or 85
    outputs: list[Output] = []
    for item in files:
        image = _open_image(item.data, item.filename)
        data, mime, ext = _save_image(image, fmt, quality=quality)
        outputs.append(Output(f"{_stem(item.filename)}.{ext}", mime, data))
    if len(outputs) == 1:
        return outputs
    return [_zip_outputs(outputs, f"converted-images-{fmt}.zip")]


def _compress_one(item: Uploaded, options: dict[str, Any]) -> Output:
    image = _open_image(item.data, item.filename)
    fmt = str(options.get("format") or "jpg").lower()
    quality = _option_int(options, "quality", 75) or 75
    data, mime, ext = _save_image(image, fmt, quality=quality)
    return Output(f"{_stem(item.filename)}-compressed.{ext}", mime, data)


def _tool_image_compress(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)
    return [_compress_one(files[0], options)]


def _tool_batch_image_compress(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1)
    _check_total(files)
    outputs = [_compress_one(item, options) for item in files]
    if len(outputs) == 1:
        return outputs
    return [_zip_outputs(outputs, "compressed-images.zip")]


def _resize_one(item: Uploaded, options: dict[str, Any]) -> Output:
    from PIL import Image

    image = _open_image(item.data, item.filename)
    percent = _option_float(options, "percent", 0)
    width = _option_int(options, "width")
    height = _option_int(options, "height")
    if percent > 0:
        width = max(1, round(image.width * percent / 100))
        height = max(1, round(image.height * percent / 100))
    elif width and not height:
        height = max(1, round(image.height * (width / image.width)))
    elif height and not width:
        width = max(1, round(image.width * (height / image.height)))
    elif not width and not height:
        raise _err("Enter a width, a height, or a percentage.")
    assert width and height
    if width > 12000 or height > 12000:
        raise _err("The requested size is too large (maximum 12000 px).")
    resized = image.resize((width, height), Image.Resampling.LANCZOS)
    fmt = str(options.get("format") or ("jpg" if _ext(item.filename) in {".jpg", ".jpeg"} else "png")).lower()
    data, mime, ext = _save_image(resized, fmt, quality=_option_int(options, "quality", 88) or 88)
    return Output(f"{_stem(item.filename)}-{width}x{height}.{ext}", mime, data)


def _tool_image_resize(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)
    return [_resize_one(files[0], options)]


def _tool_batch_image_resize(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1)
    _check_total(files)
    outputs = [_resize_one(item, options) for item in files]
    if len(outputs) == 1:
        return outputs
    return [_zip_outputs(outputs, "resized-images.zip")]


def _crop_one(item: Uploaded, options: dict[str, Any]) -> Output:
    image = _open_image(item.data, item.filename)
    ratio = str(options.get("ratio") or "1:1")
    if ratio == "original":
        cropped = image
    else:
        try:
            rw, rh = (float(part) for part in ratio.split(":", 1))
        except ValueError as exc:
            raise _err("Aspect ratio must look like 16:9.") from exc
        target = rw / rh
        current = image.width / image.height
        if current > target:
            new_w = round(image.height * target)
            left = (image.width - new_w) // 2
            cropped = image.crop((left, 0, left + new_w, image.height))
        else:
            new_h = round(image.width / target)
            top = (image.height - new_h) // 2
            cropped = image.crop((0, top, image.width, top + new_h))
    fmt = str(options.get("format") or ("jpg" if _ext(item.filename) in {".jpg", ".jpeg"} else "png")).lower()
    data, mime, ext = _save_image(cropped, fmt, quality=_option_int(options, "quality", 90) or 90)
    return Output(f"{_stem(item.filename)}-cropped.{ext}", mime, data)


def _tool_image_crop(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)
    return [_crop_one(files[0], options)]


def _rotate_one(item: Uploaded, options: dict[str, Any]) -> Output:
    from PIL import Image, ImageOps

    image = _open_image(item.data, item.filename)
    angle = _option_int(options, "angle", 0) or 0
    flip = str(options.get("flip") or "none").lower()
    if angle % 360:
        image = image.rotate(-angle, expand=True, resample=Image.Resampling.BICUBIC)
    if flip == "horizontal":
        image = ImageOps.mirror(image)
    elif flip == "vertical":
        image = ImageOps.flip(image)
    fmt = str(options.get("format") or ("jpg" if _ext(item.filename) in {".jpg", ".jpeg"} else "png")).lower()
    data, mime, ext = _save_image(image, fmt, quality=_option_int(options, "quality", 90) or 90)
    return Output(f"{_stem(item.filename)}-rotated.{ext}", mime, data)


def _tool_image_rotate(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)
    return [_rotate_one(files[0], options)]


def _tool_heic_to_jpg(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1)
    _check_total(files)
    fmt = str(options.get("format") or "jpg").lower()
    quality = _option_int(options, "quality", 90) or 90
    outputs: list[Output] = []
    for item in files:
        image = _open_image(item.data, item.filename)
        data, mime, ext = _save_image(image, fmt, quality=quality)
        outputs.append(Output(f"{_stem(item.filename)}.{ext}", mime, data))
    if len(outputs) == 1:
        return outputs
    return [_zip_outputs(outputs, f"converted-photos-{fmt}.zip")]


def _tool_svg_to_png(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)
    import pymupdf

    try:
        doc = pymupdf.open(stream=files[0].data, filetype="svg")
        page = doc[0]
        width = _option_int(options, "width", 1024) or 1024
        scale = max(0.1, min(20.0, width / max(1.0, page.rect.width)))
        pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=True)
        png = pix.tobytes("png")
    except Exception as exc:  # noqa: BLE001
        raise _err(f"The SVG could not be rendered: {type(exc).__name__}.") from exc
    return [Output(f"{_stem(files[0].filename)}.png", "image/png", png)]


def _tool_image_to_ico(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)
    image = _open_image(files[0].data, files[0].filename)
    data, mime, ext = _save_image(image, "ico", sizes=[16, 32, 48, 64, 128, 256])
    return [Output(f"{_stem(files[0].filename)}.ico", mime, data)]


def _images_to_pdf(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1)
    _check_total(files)
    import pymupdf

    doc = pymupdf.open()
    page_w, page_h = 595.0, 842.0
    margin = 24.0
    for item in files:
        image = _open_image(item.data, item.filename)
        image = _flatten(image)
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=92)
        image_bytes = buffer.getvalue()
        page = doc.new_page(width=page_w, height=page_h)
        max_w = page_w - 2 * margin
        max_h = page_h - 2 * margin
        scale = min(max_w / image.width, max_h / image.height)
        w = image.width * scale
        h = image.height * scale
        rect = pymupdf.Rect((page_w - w) / 2, (page_h - h) / 2, (page_w + w) / 2, (page_h + h) / 2)
        page.insert_image(rect, stream=image_bytes)
    data = doc.tobytes(garbage=4, deflate=True)
    name = "from-images.pdf" if len(files) > 1 else f"{_stem(files[0].filename)}.pdf"
    return [Output(name, "application/pdf", data)]


def _tool_heic_to_pdf(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    return _images_to_pdf(files, options)


def _extract_pdf_images_with_doc(doc) -> list[Output]:
    outputs: list[Output] = []
    seen: set[int] = set()
    for page_index, page in enumerate(doc, start=1):
        for image in page.get_images(full=True):
            xref = int(image[0])
            if xref in seen:
                continue
            seen.add(xref)
            try:
                info = doc.extract_image(xref)
            except Exception:  # noqa: BLE001
                continue
            ext = str(info.get("ext") or "png").lower()
            if ext == "jpeg":
                ext = "jpg"
            outputs.append(
                Output(
                    f"page-{page_index}-image-{len(outputs) + 1}.{ext}",
                    f"image/{'jpeg' if ext == 'jpg' else ext}",
                    info["image"],
                )
            )
    if not outputs:
        raise _err("This PDF has no embedded images.")
    return outputs


def _tool_pdf_extract_images(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)
    import pymupdf

    with pymupdf.open(stream=files[0].data, filetype="pdf") as doc:
        if doc.needs_pass:
            raise _err("The PDF is password protected. Unlock it first.", code=ErrorCode.PASSWORD_PROTECTED)
        outputs = _extract_pdf_images_with_doc(doc)
    if len(outputs) == 1:
        return outputs
    return [_zip_outputs(outputs, f"{_stem(files[0].filename)}-images.zip")]


def _tool_pdf_to_long_image(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)
    import pymupdf
    from PIL import Image

    dpi = _option_int(options, "dpi", 120) or 120
    dpi = max(48, min(200, dpi))
    fmt = str(options.get("format") or "png").lower()
    with pymupdf.open(stream=files[0].data, filetype="pdf") as doc:
        if doc.needs_pass:
            raise _err("The PDF is password protected. Unlock it first.", code=ErrorCode.PASSWORD_PROTECTED)
        if len(doc) == 0:
            raise _err("The PDF has no pages.")
        images = []
        for page in doc:
            pix = page.get_pixmap(dpi=dpi)
            images.append(Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB"))
    width = max(image.width for image in images)
    height = sum(image.height for image in images) + 8 * (len(images) - 1)
    canvas = Image.new("RGB", (width, height), (255, 255, 255))
    y = 0
    for image in images:
        canvas.paste(image, (0, y))
        y += image.height + 8
    data, mime, ext = _save_image(canvas, fmt, quality=88)
    return [Output(f"{_stem(files[0].filename)}-long.{ext}", mime, data)]


def _tool_contact_sheet(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 40)
    _check_total(files)
    from PIL import Image, ImageDraw

    columns = max(1, min(12, _option_int(options, "columns", 4) or 4))
    cell = max(80, min(800, _option_int(options, "size", 320) or 320))
    fmt = str(options.get("format") or "png").lower()
    padding = 12
    caption = 24
    thumbs = []
    for item in files:
        image = _open_image(item.data, item.filename)
        image = _flatten(image)
        image.thumbnail((cell, cell), Image.Resampling.LANCZOS)
        thumbs.append((item.filename, image.copy()))
    rows = math.ceil(len(thumbs) / columns)
    width = columns * cell + (columns + 1) * padding
    height = rows * (cell + caption) + (rows + 1) * padding
    canvas = Image.new("RGB", (width, height), (245, 247, 250))
    draw = ImageDraw.Draw(canvas)
    for index, (name, image) in enumerate(thumbs):
        row, col = divmod(index, columns)
        x = padding + col * (cell + padding)
        y = padding + row * (cell + caption + padding)
        canvas.paste(image, (x + (cell - image.width) // 2, y + (cell - image.height) // 2))
        draw.text((x + 4, y + cell + 4), name[:44], fill=(30, 41, 59))
    data, mime, ext = _save_image(canvas, fmt, quality=88)
    return [Output(f"contact-sheet.{ext}", mime, data)]


# --------------------------------------------------------------------------- PDF helpers
def _open_pdf(data: bytes):
    import pymupdf

    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:  # noqa: BLE001
        raise _err("The PDF could not be opened.") from exc
    if doc.needs_pass:
        doc.close()
        raise _err("The PDF is password protected. Unlock it first.", code=ErrorCode.PASSWORD_PROTECTED)
    if len(doc) == 0:
        doc.close()
        raise _err("The PDF has no pages.")
    return doc


def _pdf_bytes(doc) -> bytes:
    return doc.tobytes(garbage=4, deflate=True, deflate_images=True, deflate_fonts=True)


def _parse_pages(spec: str, total: int, *, default_all: bool = False) -> list[list[int]]:
    spec = (spec or "").strip().lower()
    if not spec:
        if default_all:
            return [list(range(1, total + 1))]
        return [[page] for page in range(1, total + 1)]
    if spec in {"all", "*"}:
        return [list(range(1, total + 1))]
    if spec in {"odd", "even"}:
        parity = 1 if spec == "odd" else 0
        return [[page for page in range(1, total + 1) if page % 2 == parity]]
    groups: list[list[int]] = []
    for chunk in spec.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        if re.fullmatch(r"\d+", chunk):
            page = int(chunk)
            if page < 1 or page > total:
                raise _err(f"Page {page} is outside the PDF (1–{total}).")
            groups.append([page])
        elif re.fullmatch(r"\d+\s*-\s*\d+", chunk):
            start, end = (int(part) for part in chunk.split("-", 1))
            if start > end:
                start, end = end, start
            if start < 1 or end > total:
                raise _err(f"Page range {chunk} is outside the PDF (1–{total}).")
            groups.append(list(range(start, end + 1)))
        else:
            raise _err(f"Page selection {chunk!r} is not valid. Use 1-3,5.")
    if not groups:
        raise _err("Enter at least one page or range.")
    return groups


def _new_pdf_from_pages(doc, pages: list[int]):
    import pymupdf

    new_doc = pymupdf.open()
    for page in pages:
        new_doc.insert_pdf(doc, from_page=page - 1, to_page=page - 1)
    return new_doc


def _tool_pdf_merge(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 2)
    _check_total(files)
    import pymupdf

    merged = pymupdf.open()
    try:
        for item in files:
            with _open_pdf(item.data) as doc:
                merged.insert_pdf(doc)
        return [Output("merged.pdf", "application/pdf", _pdf_bytes(merged))]
    finally:
        merged.close()


def _tool_pdf_split(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)
    spec = str(options.get("pages") or "").strip()
    with _open_pdf(files[0].data) as doc:
        groups = _parse_pages(spec, len(doc)) if spec else [[page] for page in range(1, len(doc) + 1)]
        outputs: list[Output] = []
        for group in groups:
            part = _new_pdf_from_pages(doc, group)
            label = f"{group[0]}" if len(group) == 1 else f"{group[0]}-{group[-1]}"
            outputs.append(Output(f"{_stem(files[0].filename)}-pages-{label}.pdf", "application/pdf", _pdf_bytes(part)))
            part.close()
    if len(outputs) == 1:
        return outputs
    return [_zip_outputs(outputs, f"{_stem(files[0].filename)}-split.zip")]


def _tool_pdf_compress(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)
    with _open_pdf(files[0].data) as doc:
        data = _pdf_bytes(doc)
    return [Output(f"{_stem(files[0].filename)}-compressed.pdf", "application/pdf", data)]


def _tool_pdf_compress_target(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)
    import pymupdf

    target_kb = _option_int(options, "target_kb", 500) or 500
    target_kb = max(20, min(50_000, target_kb))
    target = target_kb * 1024
    with _open_pdf(files[0].data) as doc:
        best = _pdf_bytes(doc)
        if len(best) <= target:
            return [Output(f"{_stem(files[0].filename)}-{target_kb}kb.pdf", "application/pdf", best)]
        best = best
        for dpi in (150, 120, 96, 72, 60, 48, 36, 28, 20):
            for quality in (80, 65, 50, 38, 26, 18):
                out = pymupdf.open()
                try:
                    for page in doc:
                        pix = page.get_pixmap(dpi=dpi)
                        img = pix.tobytes("jpeg", jpg_quality=quality)
                        new_page = out.new_page(width=page.rect.width, height=page.rect.height)
                        new_page.insert_image(page.rect, stream=img)
                    candidate = out.tobytes(garbage=4, deflate=True)
                finally:
                    out.close()
                if len(candidate) < len(best):
                    best = candidate
                if len(candidate) <= target:
                    return [Output(f"{_stem(files[0].filename)}-{target_kb}kb.pdf", "application/pdf", candidate)]
    return [Output(f"{_stem(files[0].filename)}-smallest.pdf", "application/pdf", best)]


def _tool_pdf_extract_pages(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)
    with _open_pdf(files[0].data) as doc:
        groups = _parse_pages(str(options.get("pages") or ""), len(doc), default_all=True)
        selected = [page for group in groups for page in group]
        out = _new_pdf_from_pages(doc, selected)
        data = _pdf_bytes(out)
        out.close()
    return [Output(f"{_stem(files[0].filename)}-extracted.pdf", "application/pdf", data)]


def _tool_pdf_delete_pages(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)
    with _open_pdf(files[0].data) as doc:
        groups = _parse_pages(str(options.get("pages") or ""), len(doc))
        remove = {page for group in groups for page in group}
        keep = [page for page in range(1, len(doc) + 1) if page not in remove]
        if not keep:
            raise _err("You cannot delete every page.")
        out = _new_pdf_from_pages(doc, keep)
        data = _pdf_bytes(out)
        out.close()
    return [Output(f"{_stem(files[0].filename)}-deleted.pdf", "application/pdf", data)]


def _tool_pdf_reorder_pages(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)
    with _open_pdf(files[0].data) as doc:
        groups = _parse_pages(str(options.get("pages") or ""), len(doc), default_all=True)
        order = groups[0]
        seen = set(order)
        if len(seen) != len(order):
            raise _err("Each page can appear only once in the new order.")
        for page in range(1, len(doc) + 1):
            if page not in seen:
                order.append(page)
        out = _new_pdf_from_pages(doc, order)
        data = _pdf_bytes(out)
        out.close()
    return [Output(f"{_stem(files[0].filename)}-reordered.pdf", "application/pdf", data)]


def _tool_pdf_rotate_pages(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)
    angle = _option_int(options, "angle", 90) or 90
    spec = str(options.get("pages") or "").strip()
    with _open_pdf(files[0].data) as doc:
        if spec:
            groups = _parse_pages(spec, len(doc))
            selected = {page for group in groups for page in group}
        else:
            selected = set(range(1, len(doc) + 1))
        for index, page in enumerate(doc, start=1):
            if index in selected:
                page.set_rotation((page.rotation + angle) % 360)
        data = _pdf_bytes(doc)
    return [Output(f"{_stem(files[0].filename)}-rotated.pdf", "application/pdf", data)]


def _tool_pdf_to_images(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)

    dpi = _option_int(options, "dpi", 150) or 150
    dpi = max(48, min(300, dpi))
    fmt = str(options.get("format") or "png").lower()
    outputs: list[Output] = []
    with _open_pdf(files[0].data) as doc:
        for index, page in enumerate(doc, start=1):
            pix = page.get_pixmap(dpi=dpi, alpha=False)
            from PIL import Image

            image = Image.open(io.BytesIO(pix.tobytes("png")))
            data, mime, ext = _save_image(image, fmt, quality=88)
            outputs.append(Output(f"{_stem(files[0].filename)}-page-{index}.{ext}", mime, data))
    if len(outputs) == 1:
        return outputs
    return [_zip_outputs(outputs, f"{_stem(files[0].filename)}-pages.zip")]


def _tool_pdf_to_text(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)
    with _open_pdf(files[0].data) as doc:
        pages = []
        for index, page in enumerate(doc, start=1):
            pages.append(f"--- Page {index} ---\n{page.get_text('text').strip()}")
        text = "\n\n".join(pages).strip() + "\n"
    return [Output(f"{_stem(files[0].filename)}.txt", "text/plain", text.encode("utf-8"))]


def _tool_pdf_to_word(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)
    from docx import Document
    from docx.shared import Pt

    document = Document()
    document.add_heading(_friendly_name(_stem(files[0].filename)), level=0)
    with _open_pdf(files[0].data) as doc:
        for index, page in enumerate(doc, start=1):
            if index > 1:
                document.add_page_break()
            document.add_heading(f"Page {index}", level=1)
            text = page.get_text("text").strip()
            for block in re.split(r"\n\s*\n", text):
                block = block.strip()
                if not block:
                    continue
                lines = [line.strip() for line in block.splitlines() if line.strip()]
                if len(lines) == 1 and len(lines[0]) < 90 and not lines[0].endswith("."):
                    heading = document.add_heading(lines[0], level=2)
                    for run in heading.runs:
                        run.font.size = Pt(13)
                else:
                    for line in lines:
                        document.add_paragraph(line)
    buffer = io.BytesIO()
    document.save(buffer)
    return [Output(f"{_stem(files[0].filename)}.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", buffer.getvalue())]


def _tool_pdf_to_excel(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)
    from openpyxl import Workbook

    workbook = Workbook()
    workbook.remove(workbook.active)
    with _open_pdf(files[0].data) as doc:
        for page_index, page in enumerate(doc, start=1):
            tables = []
            try:
                found = page.find_tables()
                tables = list(found.tables) if found else []
            except Exception:  # noqa: BLE001
                tables = []
            if tables:
                for table_index, table in enumerate(tables, start=1):
                    sheet = workbook.create_sheet(title=f"P{page_index} T{table_index}"[:31])
                    rows = table.extract() or []
                    for row in rows[:2000]:
                        sheet.append([("" if cell is None else str(cell)) for cell in row[:100]])
            else:
                sheet = workbook.create_sheet(title=f"Page {page_index}"[:31])
                for line in page.get_text("text").splitlines():
                    if line.strip():
                        sheet.append([line.strip()[:500]])
    if not workbook.worksheets:
        workbook.create_sheet("Empty")
    buffer = io.BytesIO()
    workbook.save(buffer)
    return [Output(f"{_stem(files[0].filename)}.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", buffer.getvalue())]


def _tool_pdf_to_html(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)
    esc = html_lib.escape
    bodies = []
    with _open_pdf(files[0].data) as doc:
        for index, page in enumerate(doc, start=1):
            text = page.get_text("text").strip()
            paragraphs = "\n".join(f"<p>{esc(line)}</p>" for line in text.splitlines() if line.strip())
            bodies.append(f"<section><h2>Page {index}</h2>{paragraphs}</section>")
    title = esc(_friendly_name(_stem(files[0].filename)))
    document = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>body{{font-family:system-ui,Arial,sans-serif;max-width:900px;margin:2rem auto;padding:0 1rem;line-height:1.55;color:#172033}}h1{{color:#0b3a8c}}h2{{border-bottom:1px solid #d9e2f0;margin-top:2rem}}p{{margin:.45rem 0}}</style>
</head><body><h1>{title}</h1>{''.join(bodies)}</body></html>"""
    return [Output(f"{_stem(files[0].filename)}.html", "text/html", document.encode("utf-8"))]


def _tool_ocr_pdf(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)
    fmt = str(options.get("format") or "txt").lower()
    language = str(options.get("language") or "en").lower()
    _ = language  # RapidOCR English model is bundled; the option is recorded for clarity.
    engine = _get_ocr_engine()
    import pymupdf
    from PIL import Image

    source_name = _stem(files[0].filename)
    is_pdf = _ext(files[0].filename) == ".pdf" or files[0].data.startswith(b"%PDF-")
    page_texts: list[str] = []
    searchable = None
    if is_pdf:
        with _open_pdf(files[0].data) as doc:
            page_payloads = []
            for page in doc:
                pix = page.get_pixmap(dpi=160)
                image = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
                page_payloads.append((page.rect, image))
        if fmt == "searchable-pdf":
            searchable = pymupdf.open()
        for rect, image in page_payloads:
            lines = _ocr_image(engine, image)
            page_texts.append("\n".join(lines))
            if searchable is not None:
                new_page = searchable.new_page(width=rect.width, height=rect.height)
                buffer = io.BytesIO()
                image.save(buffer, format="PNG")
                new_page.insert_image(new_page.rect, stream=buffer.getvalue())
                for index, line in enumerate(lines[:200]):
                    y = 18 + index * 14
                    if y > rect.height - 10:
                        break
                    new_page.insert_text((12, y), line[:160], fontsize=10, render_mode=3)
    else:
        image = _open_image(files[0].data, files[0].filename).convert("RGB")
        lines = _ocr_image(engine, image)
        page_texts.append("\n".join(lines))
        if fmt == "searchable-pdf":
            searchable = pymupdf.open()
            width, height = image.size
            new_page = searchable.new_page(width=width, height=height)
            buffer = io.BytesIO()
            image.save(buffer, format="PNG")
            new_page.insert_image(new_page.rect, stream=buffer.getvalue())
            for index, line in enumerate(lines[:200]):
                y = 18 + index * 14
                if y > height - 10:
                    break
                new_page.insert_text((12, y), line[:160], fontsize=10, render_mode=3)
    if fmt == "searchable-pdf":
        assert searchable is not None
        data = _pdf_bytes(searchable)
        searchable.close()
        return [Output(f"{source_name}-ocr.pdf", "application/pdf", data)]
    if fmt == "markdown":
        text = "\n\n".join(f"## Page {i}\n\n{content}" for i, content in enumerate(page_texts, start=1))
        return [Output(f"{source_name}-ocr.md", "text/markdown", (text.strip() + "\n").encode("utf-8"))]
    text = "\n\n".join(f"Page {i}\n-------\n{content}" for i, content in enumerate(page_texts, start=1))
    return [Output(f"{source_name}-ocr.txt", "text/plain", (text.strip() + "\n").encode("utf-8"))]


_OCR_ENGINE: Any = None


def _get_ocr_engine():
    global _OCR_ENGINE
    if _OCR_ENGINE is None:
        try:
            from rapidocr_onnxruntime import RapidOCR
        except Exception as exc:  # noqa: BLE001
            raise _err("Local OCR is not installed on this machine.", status=503, code=ErrorCode.CAPABILITY_UNAVAILABLE) from exc
        _OCR_ENGINE = RapidOCR()
    return _OCR_ENGINE


def _ocr_image(engine: Any, image) -> list[str]:
    import numpy as np

    try:
        result, _ = engine(np.array(image))
    except Exception as exc:  # noqa: BLE001
        raise _err(f"OCR failed: {type(exc).__name__}.") from exc
    if not result:
        return []
    lines: list[str] = []
    for entry in result:
        if isinstance(entry, list | tuple) and len(entry) >= 2:
            lines.append(str(entry[1]).strip())
    return [line for line in lines if line]


# --------------------------------------------------------------------------- documents
def _tool_word_to_markdown(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)
    from ..deliverables.renderers import RENDERERS

    result = _extract(files[0].filename, files[0].data, "docx")
    content = _content_from_result(result, title=_friendly_name(_stem(files[0].filename)), fmt="docx", source_name=files[0].filename)
    renderer = RENDERERS.for_format("md")
    assert renderer is not None
    data = renderer.render(content, options={"format": "md"})
    return [Output(f"{_stem(files[0].filename)}.md", "text/markdown", data)]


def _tool_word_to_excel(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)
    from docx import Document
    from openpyxl import Workbook

    try:
        document = Document(io.BytesIO(files[0].data))
    except Exception as exc:  # noqa: BLE001
        raise _err("The Word document could not be opened.") from exc
    workbook = Workbook()
    overview = workbook.active
    overview.title = "Overview"
    overview.append(["Paragraphs"])
    for paragraph in document.paragraphs:
        if paragraph.text.strip():
            overview.append([paragraph.text.strip()[:32000]])
    for index, table in enumerate(document.tables, start=1):
        sheet = workbook.create_sheet(title=f"Table {index}"[:31])
        for row in table.rows[:5000]:
            sheet.append([cell.text.strip()[:1000] for cell in row.cells[:100]])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return [Output(f"{_stem(files[0].filename)}.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", buffer.getvalue())]


def _tool_excel_to_word(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)
    from docx import Document
    from openpyxl import load_workbook

    try:
        workbook = load_workbook(io.BytesIO(files[0].data), data_only=True, read_only=True)
    except Exception as exc:  # noqa: BLE001
        raise _err("The Excel workbook could not be opened.") from exc
    document = Document()
    document.add_heading(_friendly_name(_stem(files[0].filename)), level=0)
    for sheet in workbook.worksheets:
        document.add_heading(sheet.title, level=1)
        rows = list(sheet.iter_rows(values_only=True))
        if not rows:
            document.add_paragraph("This sheet is empty.")
            continue
        width = min(max((len(row) for row in rows), default=0), 40)
        capped = rows[:1000]
        table = document.add_table(rows=len(capped), cols=max(1, width))
        table.style = "Table Grid"
        header = capped[0]
        for index in range(width):
            table.cell(0, index).text = "" if index >= len(header) or header[index] is None else str(header[index])
        for row_index, row in enumerate(capped[1:], start=1):
            for col_index in range(width):
                value = row[col_index] if col_index < len(row) else ""
                table.cell(row_index, col_index).text = "" if value is None else str(value)
    buffer = io.BytesIO()
    document.save(buffer)
    return [Output(f"{_stem(files[0].filename)}.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", buffer.getvalue())]


def _tool_excel_to_csv(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)
    from openpyxl import load_workbook

    try:
        workbook = load_workbook(io.BytesIO(files[0].data), data_only=True, read_only=True)
    except Exception as exc:  # noqa: BLE001
        raise _err("The Excel workbook could not be opened.") from exc
    requested = str(options.get("sheet") or "").strip()
    if requested and requested not in workbook.sheetnames:
        raise _err(f"Sheet {requested!r} does not exist. Sheets: {', '.join(workbook.sheetnames)}.")
    sheet = workbook[requested] if requested else workbook.worksheets[0]
    outputs: list[Output] = []
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    for index, row in enumerate(sheet.iter_rows(values_only=True)):
        if index >= 200_000:
            break
        writer.writerow(["" if value is None else value for value in row])
    name = f"{_stem(files[0].filename)}-{sheet.title}.csv" if len(workbook.sheetnames) > 1 else f"{_stem(files[0].filename)}.csv"
    outputs.append(Output(name, "text/csv", buffer.getvalue().encode("utf-8-sig")))
    return outputs


def _tool_epub_to_pdf(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)
    result = _extract(files[0].filename, files[0].data, "epub")
    content = _content_from_result(result, title=_friendly_name(_stem(files[0].filename)), fmt="epub", source_name=files[0].filename)
    return [Output(f"{_stem(files[0].filename)}.pdf", "application/pdf", _render_pdf_from_content(content))]


def _tool_text_to_pdf(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)
    title = str(options.get("title") or _friendly_name(_stem(files[0].filename)))
    text = _text(files[0].data)
    if not text.strip():
        raise _err("The text file is empty.")
    content = _sections_from_paragraphs(text, title)
    return [Output(f"{_stem(files[0].filename)}.pdf", "application/pdf", _render_pdf_from_content(content))]


def _tool_markdown_to_pdf(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)
    result = _extract(files[0].filename, files[0].data, "md")
    content = _content_from_result(result, title=_friendly_name(_stem(files[0].filename)), fmt="md", source_name=files[0].filename)
    return [Output(f"{_stem(files[0].filename)}.pdf", "application/pdf", _render_pdf_from_content(content))]


def _static_html_fragment(raw: str) -> str:
    """Retain local text formatting without loading resources from a document or email."""
    from bs4 import BeautifulSoup, Comment

    soup = BeautifulSoup(raw, "lxml")
    allowed = set(
        "h1 h2 h3 h4 h5 h6 p br div span b strong i em u s hr small sub sup "
        "ul ol li dl dt dd blockquote pre code table thead tbody tfoot tr th td caption".split()
    )
    for tag in soup(["head", "script", "style", "iframe", "object", "embed", "svg", "template"]):
        tag.decompose()
    for comment in soup.find_all(string=lambda value: isinstance(value, Comment)):
        comment.extract()
    for tag in soup.find_all(True):
        if tag.name in allowed:
            tag.attrs.clear()
        else:
            tag.unwrap()
    return soup.decode_contents()


def _tool_html_to_pdf(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)
    fragment = _static_html_fragment(_text(files[0].data))
    safe_html = (
        """<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" """
        """content="default-src 'none'">""" + fragment
    )
    pdf = _html_to_pdf(safe_html)
    return [Output(f"{_stem(files[0].filename)}.pdf", "application/pdf", pdf)]


def _safe_zip_members(archive: zipfile.ZipFile) -> list[zipfile.ZipInfo]:
    members: list[zipfile.ZipInfo] = []
    total = 0
    names = archive.namelist()
    if len(names) > 2000:
        raise _err("The ZIP contains too many entries (limit 2000).", code=ErrorCode.ARCHIVE_SECURITY_REJECTION)
    for info in archive.infolist():
        normalized = info.filename.replace("\\", "/")
        if normalized.startswith("/") or ".." in normalized.split("/") or (len(normalized) > 1 and normalized[1] == ":"):
            raise _err("The ZIP contains an unsafe path.", code=ErrorCode.ARCHIVE_SECURITY_REJECTION)
        if info.is_dir():
            continue
        total += max(info.file_size, 0)
        if total > MAX_TOTAL_BYTES:
            raise _err("The ZIP expands beyond the allowed limit.", code=ErrorCode.ARCHIVE_SECURITY_REJECTION)
        members.append(info)
    return members


def _tool_zip_extract(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)
    selected = [item.strip() for item in str(options.get("members") or "").split(",") if item.strip()]
    try:
        archive = zipfile.ZipFile(io.BytesIO(files[0].data))
    except zipfile.BadZipFile as exc:
        raise _err("The ZIP file is invalid.") from exc
    with archive:
        members = _safe_zip_members(archive)
        if not members:
            raise _err("The ZIP has no files.")
        if selected:
            wanted = set(selected)
            members = [info for info in members if info.filename in wanted or Path(info.filename).name in wanted]
            if not members:
                raise _err("None of the selected files exist in this ZIP.")
        outputs = [Output(Path(info.filename).name, "application/octet-stream", archive.read(info)) for info in members]
    if len(outputs) == 1:
        return outputs
    return [_zip_outputs(outputs, f"{_stem(files[0].filename)}-extracted.zip")]


def _tool_zip_create(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1)
    _check_total(files)
    name = str(options.get("name") or "archive").strip() or "archive"
    if not name.lower().endswith(".zip"):
        name += ".zip"
    return [_zip_outputs([Output(Path(item.filename).name, "application/octet-stream", item.data) for item in files], name)]


def _sniff_kind(data: bytes, filename: str) -> str:
    ext = _ext(filename)
    head = data[:64]
    if head.startswith(b"%PDF-"):
        return "PDF document"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "PNG image"
    if head.startswith(b"\xff\xd8\xff"):
        return "JPEG image"
    if head.startswith(b"GIF87a") or head.startswith(b"GIF89a"):
        return "GIF image"
    if head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        return "WebP image"
    if head.startswith(b"BM"):
        return "BMP image"
    if head.startswith(b"PK\x03\x04"):
        return "ZIP container"
    if head.startswith(b"\x1f\x8b"):
        return "GZip archive"
    if head.startswith(b"7z\xbc\xaf\x27\x1c"):
        return "7-Zip archive"
    if head.startswith(b"Rar!"):
        return "RAR archive"
    if head.startswith(b"{\\rtf"):
        return "RTF document"
    if head.startswith(b"fLaC"):
        return "FLAC audio"
    if head.startswith(b"OggS"):
        return "OGG media"
    if head.startswith(b"ID3") or head[:2] in {b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"}:
        return "MP3 audio"
    if head.startswith(b"\x1aE\xdf\xa3"):
        return "WebM/Matroska media"
    if len(head) >= 12 and head[4:8] == b"ftyp":
        return "MP4/HEIF container"
    if ext == ".svg" or data.lstrip()[:200].lower().startswith(b"<svg"):
        return "SVG image"
    if ext in {".heic", ".heif"}:
        return "HEIC/HEIF image"
    stripped = data.lstrip()
    if stripped.startswith(b"{") or stripped.startswith(b"["):
        return "JSON data"
    if stripped.startswith(b"<!doctype html") or stripped.startswith(b"<html"):
        return "HTML document"
    if stripped.startswith(b"<?xml"):
        return "XML document"
    if b"\x00" not in data[:4096]:
        return "Text document"
    return "Binary file"


def _tool_file_inspector(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)
    data = files[0].data
    report: dict[str, Any] = {
        "filename": files[0].filename,
        "size_bytes": len(data),
        "kind": _sniff_kind(data, files[0].filename),
        "sha256": hashlib.sha256(data).hexdigest(),
        "sha1": hashlib.sha1(data).hexdigest(),
        "md5": hashlib.md5(data).hexdigest(),
        "first_64_bytes_hex": data[:64].hex(),
    }
    if data.startswith(b"%PDF-"):
        try:
            with _open_pdf(data) as doc:
                report["pdf_pages"] = len(doc)
                report["pdf_metadata"] = {k: str(v) for k, v in (doc.metadata or {}).items() if v}
        except Exception:  # noqa: BLE001
            report["pdf_error"] = "Could not parse PDF details."
    if data.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                report["zip_entries"] = len(archive.infolist())
                report["zip_preview"] = [info.filename for info in archive.infolist()[:20]]
        except (zipfile.BadZipFile, OSError):
            pass
    try:
        image = _open_image(data, files[0].filename)
        report["image"] = {"width": image.width, "height": image.height, "mode": image.mode, "format": image.format}
    except DynamismError:
        pass
    report["text_preview"] = _text(data[:4000])[:1500]
    buffer = json.dumps(report, indent=2, ensure_ascii=False)
    return [Output(f"{_stem(files[0].filename)}-inspection.json", "application/json", buffer.encode("utf-8"))]


def _tool_file_hash(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)
    data = files[0].data
    lines = [
        f"File: {files[0].filename}",
        f"Size: {len(data)} bytes",
        f"SHA-256: {hashlib.sha256(data).hexdigest()}",
        f"SHA-512: {hashlib.sha512(data).hexdigest()}",
        f"SHA-1: {hashlib.sha1(data).hexdigest()}",
        f"MD5: {hashlib.md5(data).hexdigest()}",
    ]
    return [Output(f"{_stem(files[0].filename)}-hash.txt", "text/plain", ("\n".join(lines) + "\n").encode("utf-8"))]


def _tool_file_compare(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 2, 2)
    a, b = files[0].data, files[1].data
    first_diff = None
    for index, (left, right) in enumerate(zip(a, b, strict=False)):
        if left != right:
            first_diff = index
            break
    if first_diff is None and len(a) != len(b):
        first_diff = min(len(a), len(b))
    report = {
        "left": {"filename": files[0].filename, "size_bytes": len(a), "sha256": hashlib.sha256(a).hexdigest()},
        "right": {"filename": files[1].filename, "size_bytes": len(b), "sha256": hashlib.sha256(b).hexdigest()},
        "identical": a == b,
        "first_different_byte_offset": first_diff,
    }
    return [Output("file-comparison.json", "application/json", json.dumps(report, indent=2).encode("utf-8"))]


def _tool_batch_rename(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1)
    pattern = str(options.get("pattern") or "file-{index}")
    start = _option_int(options, "start", 1) or 1
    outputs: list[Output] = []
    used: set[str] = set()
    for offset, item in enumerate(files):
        stem = _stem(item.filename)
        ext = _ext(item.filename).lstrip(".")
        name = pattern.format(name=stem, index=start + offset, ext=ext)
        name = re.sub(r"[^A-Za-z0-9._ -]+", "_", name).strip(" ._") or f"file-{start + offset}"
        if ext and not name.lower().endswith(f".{ext}"):
            name = f"{name}.{ext}"
        candidate = name
        counter = 2
        while candidate.lower() in used:
            base, dot, suffix = name.rpartition(".")
            candidate = f"{base}-{counter}.{suffix}" if dot else f"{name}-{counter}"
            counter += 1
        used.add(candidate.lower())
        outputs.append(Output(candidate, "application/octet-stream", item.data))
    return [_zip_outputs(outputs, "renamed-files.zip")]


def _tool_duplicate_finder(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1)
    groups: dict[str, list[dict[str, Any]]] = {}
    for item in files:
        digest = hashlib.sha256(item.data).hexdigest()
        groups.setdefault(digest, []).append({"filename": item.filename, "size_bytes": len(item.data)})
    duplicates = [{"sha256": digest, "files": entries} for digest, entries in groups.items() if len(entries) > 1]
    report = {
        "total_files": len(files),
        "unique_files": len(groups),
        "duplicate_groups": len(duplicates),
        "duplicates": duplicates,
    }
    return [Output("duplicate-report.json", "application/json", json.dumps(report, indent=2).encode("utf-8"))]


def _email_to_outputs(*, headers: dict[str, str], body_text: str, body_html: str, attachments: list[tuple[str, bytes]]) -> list[Output]:
    safe_body = ""
    if body_html:
        safe_body = _static_html_fragment(body_html)
    elif body_text:
        safe_body = "<pre>" + html_lib.escape(body_text) + "</pre>"
    esc = html_lib.escape
    header_rows = "".join(f"<tr><th>{esc(k)}</th><td>{esc(v)}</td></tr>" for k, v in headers.items() if v)
    subject = headers.get("Subject") or headers.get("subject") or "Email message"
    page = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>{esc(subject)}</title>
<style>body{{font-family:system-ui,Arial,sans-serif;max-width:900px;margin:2rem auto;padding:0 1rem;line-height:1.5;color:#172033}}table{{border-collapse:collapse;width:100%;margin-bottom:1rem}}th,td{{border:1px solid #d9e2f0;padding:.35rem .5rem;text-align:left;vertical-align:top}}th{{background:#f2f6fc;width:140px}}.body{{border:1px solid #d9e2f0;border-radius:8px;padding:1rem;background:#fff}}</style>
</head><body><h1>{esc(subject)}</h1><table>{header_rows}</table><div class="body">{safe_body}</div></body></html>"""
    outputs = [Output("email.html", "text/html", page.encode("utf-8"))]
    if attachments:
        outputs.append(_zip_outputs([Output(name, "application/octet-stream", data) for name, data in attachments], "email-attachments.zip"))
    report = {
        "headers": headers,
        "text_length": len(body_text),
        "html_length": len(body_html),
        "attachments": [{"filename": name, "size_bytes": len(data)} for name, data in attachments],
    }
    outputs.append(Output("email-summary.json", "application/json", json.dumps(report, indent=2).encode("utf-8")))
    return outputs


def _tool_eml_viewer(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)
    import email
    from email import policy

    message = email.message_from_bytes(files[0].data, policy=policy.default)
    headers = {
        "From": str(message.get("From") or ""),
        "To": str(message.get("To") or ""),
        "Cc": str(message.get("Cc") or ""),
        "Date": str(message.get("Date") or ""),
        "Subject": str(message.get("Subject") or ""),
        "Message-ID": str(message.get("Message-ID") or ""),
    }
    body_text = ""
    body_html = ""
    attachments: list[tuple[str, bytes]] = []
    for part in message.walk() if message.is_multipart() else [message]:
        if part.is_multipart():
            continue
        disposition = part.get_content_disposition()
        content_type = part.get_content_type()
        if disposition == "attachment" or part.get_filename():
            filename = part.get_filename() or "attachment"
            data = part.get_payload(decode=True) or b""
            attachments.append((Path(filename).name, data))
        elif content_type == "text/plain":
            body_text += str(part.get_content())
        elif content_type == "text/html":
            body_html += str(part.get_content())
    return _email_to_outputs(headers=headers, body_text=body_text, body_html=body_html, attachments=attachments)


def _tool_msg_viewer(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)
    try:
        import extract_msg
    except Exception as exc:  # noqa: BLE001
        raise _err("Outlook MSG support is not installed on this machine.", status=503, code=ErrorCode.CAPABILITY_UNAVAILABLE) from exc
    with tempfile.TemporaryDirectory(prefix="dyn_msg_") as directory:
        path = Path(directory) / "message.msg"
        path.write_bytes(files[0].data)
        try:
            message = extract_msg.Message(str(path))
        except Exception as exc:  # noqa: BLE001
            raise _err("The Outlook MSG file could not be opened.") from exc
        headers = {
            "From": str(message.sender or ""),
            "To": str(message.to or ""),
            "Cc": str(message.cc or ""),
            "Date": str(message.date or ""),
            "Subject": str(message.subject or ""),
        }
        body_text = str(message.body or "")
        body_html = str(message.htmlBody or "")
        if isinstance(message.htmlBody, bytes):
            body_html = message.htmlBody.decode("utf-8", errors="replace")
        attachments = []
        for attachment in message.attachments or []:
            if isinstance(attachment, tuple) and len(attachment) == 2:
                name, data = attachment
                attachments.append((Path(str(name)).name, data if isinstance(data, bytes) else bytes(data)))
            elif hasattr(attachment, "data"):
                data = attachment.data
                name = getattr(attachment, "longFilename", None) or getattr(attachment, "shortFilename", None) or "attachment"
                if isinstance(data, bytes):
                    attachments.append((Path(str(name)).name, data))
        message.close()
    return _email_to_outputs(headers=headers, body_text=body_text, body_html=body_html, attachments=attachments)


def _tool_office_metadata_remover(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    from defusedxml import ElementTree as ET

    _require(files, 1)
    _check_total(files)
    outputs: list[Output] = []
    for item in files:
        ext = _ext(item.filename)
        if ext not in {".docx", ".xlsx", ".pptx"}:
            raise _err("Choose a .docx, .xlsx or .pptx file.")
        try:
            source = zipfile.ZipFile(io.BytesIO(item.data))
        except zipfile.BadZipFile as exc:
            raise _err(f"{item.filename} is not a valid Office file.") from exc
        buffer = io.BytesIO()
        with source, zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as target:
            for info in source.infolist():
                name = info.filename
                lower = name.lower()
                if lower in {"docprops/core.xml", "docprops/app.xml", "docprops/custom.xml"} or lower.startswith("docprops/thumbnail"):
                    if lower == "docprops/core.xml":
                        target.writestr(
                            name,
                            b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                            b'<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
                            b'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
                            b'xmlns:dcmitype="http://purl.org/dc/dcmitype/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
                            b'<dc:creator>DYNAMISM</dc:creator><cp:lastModifiedBy>DYNAMISM</cp:lastModifiedBy></cp:coreProperties>',
                        )
                    elif lower == "docprops/app.xml":
                        target.writestr(
                            name,
                            b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                            b'<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties" '
                            b'xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes"><Application>DYNAMISM</Application></Properties>',
                        )
                    continue
                if lower.startswith("docprops/thumbnail"):
                    continue
                if lower == "_rels/.rels":
                    payload = source.read(name)
                    try:
                        root = ET.fromstring(payload)
                        for rel in list(root):
                            target_name = str(rel.get("Target") or "").lower()
                            rel_type = str(rel.get("Type") or "").lower()
                            if "thumbnail" in target_name or "custom-properties" in rel_type:
                                root.remove(rel)
                        payload = ET.tostring(root, encoding="utf-8", xml_declaration=True)
                    except Exception:  # noqa: BLE001 - leave the relationship file unchanged if it is unusual
                        pass
                    target.writestr(info, payload)
                    continue
                target.writestr(info, source.read(name))
        outputs.append(Output(f"{_stem(item.filename)}-clean{ext}", "application/octet-stream", buffer.getvalue()))
    if len(outputs) == 1:
        return outputs
    return [_zip_outputs(outputs, "office-metadata-cleaned.zip")]


def _tool_parquet_viewer(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)
    try:
        import pyarrow.parquet as pq
    except Exception as exc:  # noqa: BLE001
        raise _err("Parquet support is not installed on this machine.", status=503, code=ErrorCode.CAPABILITY_UNAVAILABLE) from exc
    try:
        table = pq.read_table(io.BytesIO(files[0].data))
    except Exception as exc:  # noqa: BLE001
        raise _err("The Parquet file could not be read.") from exc
    limit = max(1, min(500, _option_int(options, "rows", 100) or 100))
    rows = table.slice(0, limit).to_pylist()
    report = {
        "filename": files[0].filename,
        "rows": table.num_rows,
        "columns": table.num_columns,
        "schema": [{"name": field.name, "type": str(field.type)} for field in table.schema],
        "preview_limit": limit,
        "preview": rows,
    }
    return [Output(f"{_stem(files[0].filename)}-parquet.json", "application/json", json.dumps(report, indent=2, default=str).encode("utf-8"))]


def _tool_har_analyzer(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1, 1)
    try:
        data = json.loads(_text(files[0].data))
        entries = data["log"]["entries"]
        if not isinstance(entries, list):
            raise ValueError
    except (ValueError, KeyError, TypeError) as exc:
        raise _err("The HAR file is not valid JSON in HAR format.") from exc
    statuses: dict[str, int] = {}
    domains: dict[str, int] = {}
    total_size = 0
    normalized = []
    for entry in entries:
        request = entry.get("request") or {}
        response = entry.get("response") or {}
        content = response.get("content") or {}
        url = str(request.get("url") or "")
        try:
            from urllib.parse import urlparse

            host = urlparse(url).hostname or "(unknown)"
        except Exception:  # noqa: BLE001
            host = "(unknown)"
        domains[host] = domains.get(host, 0) + 1
        status = str(response.get("status") or 0)
        statuses[status] = statuses.get(status, 0) + 1
        size = int(content.get("size") or 0)
        total_size += size
        normalized.append(
            {
                "url": url,
                "method": request.get("method") or "",
                "status": response.get("status"),
                "time_ms": entry.get("time"),
                "size_bytes": size,
                "mime_type": content.get("mimeType") or "",
            }
        )
    slowest = sorted(normalized, key=lambda item: float(item.get("time_ms") or 0), reverse=True)[:10]
    largest = sorted(normalized, key=lambda item: int(item.get("size_bytes") or 0), reverse=True)[:10]
    report = {
        "requests": len(entries),
        "total_size_bytes": total_size,
        "status_counts": statuses,
        "top_domains": sorted(domains.items(), key=lambda pair: pair[1], reverse=True)[:15],
        "slowest": slowest,
        "largest": largest,
    }
    return [Output(f"{_stem(files[0].filename)}-har-report.json", "application/json", json.dumps(report, indent=2).encode("utf-8"))]


def _tool_file_type_detector(files: list[Uploaded], options: dict[str, Any]) -> list[Output]:
    _require(files, 1)
    reports = []
    for item in files:
        reports.append(
            {
                "filename": item.filename,
                "extension": _ext(item.filename),
                "size_bytes": len(item.data),
                "detected_type": _sniff_kind(item.data, item.filename),
                "sha256": hashlib.sha256(item.data).hexdigest(),
                "first_16_bytes_hex": item.data[:16].hex(),
            }
        )
    return [Output("file-types.json", "application/json", json.dumps(reports, indent=2).encode("utf-8"))]


# --------------------------------------------------------------------------- tool catalog
def _opt(key: str, label: str, kind: str = "text", default: Any = "", choices: list[str] | None = None, **extra: Any) -> dict[str, Any]:
    item = {"key": key, "label": label, "type": kind, "default": default}
    if choices:
        item["choices"] = choices
    item.update(extra)
    return item


TOOLS: list[dict[str, Any]] = [
    # PDF
    {"id": "pdf-merge", "name": "Merge PDF", "description": "Combine multiple PDFs in any order.", "category": "pdf", "accept": ".pdf", "multiple": True, "icon": "merge", "options": []},
    {"id": "pdf-split", "name": "Split PDF", "description": "Split by ranges or into one file per page.", "category": "pdf", "accept": ".pdf", "multiple": False, "icon": "split", "options": [_opt("pages", "Page ranges (blank = every page)", "text", "", placeholder="1-3,5")]},
    {"id": "pdf-compress", "name": "Compress PDF", "description": "Rewrite and compress PDF streams locally.", "category": "pdf", "accept": ".pdf", "multiple": False, "icon": "compress", "options": []},
    {"id": "pdf-compress-target", "name": "Compress PDF to target size", "description": "Shrink a PDF toward a target size in KB.", "category": "pdf", "accept": ".pdf", "multiple": False, "icon": "compress", "options": [_opt("target_kb", "Target size (KB)", "number", 500, min=20, max=50000)]},
    {"id": "pdf-extract-pages", "name": "Extract PDF pages", "description": "Keep only the pages or ranges you choose.", "category": "pdf", "accept": ".pdf", "multiple": False, "icon": "extract", "options": [_opt("pages", "Pages to keep", "text", "1", placeholder="1-3,5")]},
    {"id": "pdf-delete-pages", "name": "Delete PDF pages", "description": "Remove unwanted pages from a PDF.", "category": "pdf", "accept": ".pdf", "multiple": False, "icon": "delete", "options": [_opt("pages", "Pages to delete", "text", "1", placeholder="2,4-5")]},
    {"id": "pdf-reorder-pages", "name": "Reorder PDF pages", "description": "Put pages in a new order.", "category": "pdf", "accept": ".pdf", "multiple": False, "icon": "reorder", "options": [_opt("pages", "New page order", "text", "1", placeholder="3,1,2")]},
    {"id": "pdf-rotate-pages", "name": "Rotate PDF pages", "description": "Rotate all or selected pages.", "category": "pdf", "accept": ".pdf", "multiple": False, "icon": "rotate", "options": [_opt("angle", "Angle", "select", "90", ["90", "180", "270"]), _opt("pages", "Pages (blank = all)", "text", "", placeholder="1-2")]},
    {"id": "pdf-to-images", "name": "PDF to images", "description": "Render pages to PNG or JPEG images.", "category": "pdf", "accept": ".pdf", "multiple": False, "icon": "image", "options": [_opt("format", "Image format", "select", "png", ["png", "jpg", "webp"]), _opt("dpi", "DPI", "number", 150, min=48, max=300)]},
    {"id": "pdf-to-text", "name": "PDF to text", "description": "Extract the text layer from every page.", "category": "pdf", "accept": ".pdf", "multiple": False, "icon": "text", "options": []},
    {"id": "pdf-to-word", "name": "PDF to Word", "description": "Create an editable .docx from PDF text.", "category": "pdf", "accept": ".pdf", "multiple": False, "icon": "word", "options": []},
    {"id": "pdf-to-excel", "name": "PDF to Excel", "description": "Extract tables and text rows into .xlsx.", "category": "pdf", "accept": ".pdf", "multiple": False, "icon": "excel", "options": []},
    {"id": "pdf-to-html", "name": "PDF to HTML", "description": "Turn the PDF text into clean semantic HTML.", "category": "pdf", "accept": ".pdf", "multiple": False, "icon": "html", "options": []},
    {"id": "images-to-pdf", "name": "Images to PDF", "description": "Combine images into one PDF.", "category": "pdf", "accept": "image/*,.heic,.heif", "multiple": True, "icon": "pdf", "options": []},
    {"id": "word-to-pdf", "name": "Word to PDF", "description": "Convert .docx documents to PDF.", "category": "pdf", "accept": ".docx", "multiple": False, "icon": "pdf", "options": []},
    {"id": "excel-to-pdf", "name": "Excel to PDF", "description": "Convert .xlsx workbooks to PDF.", "category": "pdf", "accept": ".xlsx", "multiple": False, "icon": "pdf", "options": []},
    {"id": "powerpoint-to-pdf", "name": "PowerPoint to PDF", "description": "Convert .pptx slides to PDF.", "category": "pdf", "accept": ".pptx", "multiple": False, "icon": "pdf", "options": []},
    {"id": "ocr-pdf", "name": "OCR PDF and images", "description": "Read text from scans and images with local OCR.", "category": "pdf", "accept": ".pdf,image/*", "multiple": False, "icon": "ocr", "options": [_opt("format", "Output", "select", "txt", ["txt", "markdown", "searchable-pdf"])]},
    # Images
    {"id": "image-convert", "name": "Image Converter", "description": "Convert between PNG, JPG, WebP, AVIF, BMP, TIFF and GIF.", "category": "images", "accept": "image/*,.heic,.heif,.svg", "multiple": False, "icon": "image", "options": [_opt("format", "Output format", "select", "png", ["png", "jpg", "webp", "avif", "bmp", "tiff", "gif"]), _opt("quality", "Quality", "range", 85, min=10, max=100)]},
    {"id": "batch-image-convert", "name": "Batch image converter", "description": "Convert many images to one format and download a ZIP.", "category": "images", "accept": "image/*,.heic,.heif,.svg", "multiple": True, "icon": "images", "options": [_opt("format", "Output format", "select", "png", ["png", "jpg", "webp", "avif"]), _opt("quality", "Quality", "range", 85, min=10, max=100)]},
    {"id": "image-compress", "name": "Image compressor", "description": "Make an image smaller with quality control.", "category": "images", "accept": "image/*", "multiple": False, "icon": "compress", "options": [_opt("format", "Output format", "select", "jpg", ["jpg", "webp"]), _opt("quality", "Quality", "range", 75, min=10, max=100)]},
    {"id": "batch-image-compress", "name": "Batch image compressor", "description": "Compress many images and download a ZIP.", "category": "images", "accept": "image/*", "multiple": True, "icon": "compress", "options": [_opt("format", "Output format", "select", "jpg", ["jpg", "webp"]), _opt("quality", "Quality", "range", 75, min=10, max=100)]},
    {"id": "image-resize", "name": "Image resizer", "description": "Resize by pixels or percentage.", "category": "images", "accept": "image/*,.svg", "multiple": False, "icon": "resize", "options": [_opt("width", "Width (px)", "number", "", min=1, max=12000), _opt("height", "Height (px)", "number", "", min=1, max=12000), _opt("percent", "Or percent (%)", "number", "", min=1, max=1000)]},
    {"id": "batch-image-resize", "name": "Batch image resizer", "description": "Resize many images with the same settings.", "category": "images", "accept": "image/*", "multiple": True, "icon": "resize", "options": [_opt("width", "Width (px)", "number", "", min=1, max=12000), _opt("height", "Height (px)", "number", "", min=1, max=12000), _opt("percent", "Or percent (%)", "number", "", min=1, max=1000)]},
    {"id": "image-crop", "name": "Image cropper", "description": "Center-crop to a common aspect ratio.", "category": "images", "accept": "image/*", "multiple": False, "icon": "crop", "options": [_opt("ratio", "Aspect ratio", "select", "1:1", ["1:1", "4:3", "3:4", "16:9", "9:16", "original"])]},
    {"id": "image-rotate", "name": "Image rotator and flipper", "description": "Rotate, flip or mirror an image.", "category": "images", "accept": "image/*", "multiple": False, "icon": "rotate", "options": [_opt("angle", "Rotation", "select", "90", ["0", "90", "180", "270"]), _opt("flip", "Flip", "select", "none", ["none", "horizontal", "vertical"])]},
    {"id": "heic-to-jpg", "name": "HEIC to JPG", "description": "Convert iPhone HEIC/HEIF photos to JPG, PNG or WebP.", "category": "images", "accept": ".heic,.heif,image/*", "multiple": True, "icon": "image", "options": [_opt("format", "Output format", "select", "jpg", ["jpg", "png", "webp"]), _opt("quality", "Quality", "range", 90, min=10, max=100)]},
    {"id": "svg-to-png", "name": "SVG to PNG", "description": "Rasterize an SVG at any width.", "category": "images", "accept": ".svg", "multiple": False, "icon": "image", "options": [_opt("width", "Width (px)", "number", 1024, min=16, max=8000)]},
    {"id": "image-to-ico", "name": "Image to ICO", "description": "Make a multi-size favicon .ico file.", "category": "images", "accept": "image/*,.png", "multiple": False, "icon": "image", "options": []},
    {"id": "extract-pdf-images", "name": "Extract PDF images", "description": "Save every image embedded inside a PDF.", "category": "images", "accept": ".pdf", "multiple": False, "icon": "extract", "options": []},
    {"id": "pdf-to-long-image", "name": "PDF to long image", "description": "Stitch PDF pages into one tall PNG, JPG or WebP.", "category": "images", "accept": ".pdf", "multiple": False, "icon": "image", "options": [_opt("format", "Image format", "select", "png", ["png", "jpg", "webp"]), _opt("dpi", "DPI", "number", 120, min=48, max=200)]},
    {"id": "contact-sheet", "name": "Contact sheet", "description": "Lay many images in a captioned grid.", "category": "images", "accept": "image/*", "multiple": True, "icon": "grid", "options": [_opt("columns", "Columns", "number", 4, min=1, max=12), _opt("size", "Cell size (px)", "number", 320, min=80, max=800), _opt("format", "Image format", "select", "png", ["png", "jpg"])]},
    # Office and files
    {"id": "word-to-markdown", "name": "Word to Markdown", "description": "Convert .docx to clean Markdown with headings and tables.", "category": "office", "accept": ".docx", "multiple": False, "icon": "markdown", "options": []},
    {"id": "word-to-excel", "name": "Word to Excel", "description": "Extract Word tables and paragraphs into .xlsx.", "category": "office", "accept": ".docx", "multiple": False, "icon": "excel", "options": []},
    {"id": "excel-to-word", "name": "Excel to Word", "description": "Turn worksheets into formatted Word tables.", "category": "office", "accept": ".xlsx", "multiple": False, "icon": "word", "options": []},
    {"id": "excel-to-csv", "name": "Excel to CSV", "description": "Export a worksheet to UTF-8 CSV.", "category": "office", "accept": ".xlsx", "multiple": False, "icon": "csv", "options": [_opt("sheet", "Sheet name (blank = first)", "text", "")]},
    {"id": "epub-to-pdf", "name": "EPUB to PDF", "description": "Convert a DRM-free EPUB book to PDF.", "category": "office", "accept": ".epub", "multiple": False, "icon": "pdf", "options": []},
    {"id": "text-to-pdf", "name": "Text to PDF", "description": "Turn plain text into a paginated PDF.", "category": "office", "accept": ".txt", "multiple": False, "icon": "pdf", "options": [_opt("title", "Document title (optional)", "text", "")]},
    {"id": "markdown-to-pdf", "name": "Markdown to PDF", "description": "Render Markdown as a styled PDF.", "category": "office", "accept": ".md,.markdown", "multiple": False, "icon": "pdf", "options": []},
    {"id": "html-to-pdf", "name": "HTML to PDF", "description": "Print sanitized HTML to PDF locally.", "category": "office", "accept": ".html,.htm", "multiple": False, "icon": "pdf", "options": []},
    {"id": "zip-extract", "name": "ZIP extractor", "description": "Safely extract selected files from a ZIP.", "category": "office", "accept": ".zip", "multiple": False, "icon": "archive", "options": [_opt("members", "File names (blank = all)", "text", "", placeholder="report.pdf, data.csv")]},
    {"id": "zip-create", "name": "ZIP creator", "description": "Bundle files into one ZIP archive.", "category": "office", "accept": "*/*", "multiple": True, "icon": "archive", "options": [_opt("name", "ZIP file name", "text", "archive.zip")]},
    {"id": "file-inspector", "name": "File inspector", "description": "Inspect type, signature, hashes and metadata.", "category": "office", "accept": "*/*", "multiple": False, "icon": "search", "options": []},
    {"id": "file-hash", "name": "File hash and checksum", "description": "Get SHA-256, SHA-512, SHA-1 and MD5 hashes.", "category": "office", "accept": "*/*", "multiple": False, "icon": "hash", "options": []},
    {"id": "file-compare", "name": "File compare", "description": "Check whether two files are byte-for-byte identical.", "category": "office", "accept": "*/*", "multiple": True, "icon": "compare", "options": []},
    {"id": "batch-rename", "name": "Batch rename", "description": "Rename many files with a pattern and download a ZIP.", "category": "office", "accept": "*/*", "multiple": True, "icon": "rename", "options": [_opt("pattern", "Pattern ({name}, {index}, {ext})", "text", "file-{index}"), _opt("start", "Start number", "number", 1, min=0, max=100000)]},
    {"id": "duplicate-finder", "name": "Duplicate file finder", "description": "Find identical files by SHA-256 hash.", "category": "office", "accept": "*/*", "multiple": True, "icon": "duplicate", "options": []},
    {"id": "eml-viewer", "name": "EML email viewer", "description": "Open an .eml file, preview it and extract attachments.", "category": "office", "accept": ".eml", "multiple": False, "icon": "email", "options": []},
    {"id": "msg-viewer", "name": "Outlook MSG viewer", "description": "Read an .msg email and extract attachments.", "category": "office", "accept": ".msg", "multiple": False, "icon": "email", "options": []},
    {"id": "office-metadata-remover", "name": "Office metadata remover", "description": "Remove author, company, timestamps and thumbnails from Office files.", "category": "office", "accept": ".docx,.xlsx,.pptx", "multiple": True, "icon": "shield", "options": []},
    {"id": "parquet-viewer", "name": "Apache Parquet viewer", "description": "Inspect schema and rows of a .parquet file.", "category": "office", "accept": ".parquet", "multiple": False, "icon": "table", "options": [_opt("rows", "Preview rows", "number", 100, min=1, max=500)]},
    {"id": "har-analyzer", "name": "HAR network analyzer", "description": "Summarize requests, statuses, slowest and largest resources.", "category": "office", "accept": ".har,.json", "multiple": False, "icon": "chart", "options": []},
    {"id": "heic-to-pdf", "name": "HEIC to PDF", "description": "Convert iPhone photos and images into one PDF.", "category": "office", "accept": ".heic,.heif,image/*", "multiple": True, "icon": "pdf", "options": []},
    {"id": "file-type-detector", "name": "File type detector", "description": "Identify files by their bytes, not just their names.", "category": "office", "accept": "*/*", "multiple": True, "icon": "search", "options": []},
]

_HANDLERS: dict[str, Callable[[list[Uploaded], dict[str, Any]], list[Output]]] = {
    "pdf-merge": _tool_pdf_merge,
    "pdf-split": _tool_pdf_split,
    "pdf-compress": _tool_pdf_compress,
    "pdf-compress-target": _tool_pdf_compress_target,
    "pdf-extract-pages": _tool_pdf_extract_pages,
    "pdf-delete-pages": _tool_pdf_delete_pages,
    "pdf-reorder-pages": _tool_pdf_reorder_pages,
    "pdf-rotate-pages": _tool_pdf_rotate_pages,
    "pdf-to-images": _tool_pdf_to_images,
    "pdf-to-text": _tool_pdf_to_text,
    "pdf-to-word": _tool_pdf_to_word,
    "pdf-to-excel": _tool_pdf_to_excel,
    "pdf-to-html": _tool_pdf_to_html,
    "images-to-pdf": _images_to_pdf,
    "word-to-pdf": lambda files, options: _office_to_pdf(files, "docx"),
    "excel-to-pdf": lambda files, options: _office_to_pdf(files, "xlsx"),
    "powerpoint-to-pdf": lambda files, options: _office_to_pdf(files, "pptx"),
    "ocr-pdf": _tool_ocr_pdf,
    "image-convert": _tool_image_convert,
    "batch-image-convert": _tool_batch_image_convert,
    "image-compress": _tool_image_compress,
    "batch-image-compress": _tool_batch_image_compress,
    "image-resize": _tool_image_resize,
    "batch-image-resize": _tool_batch_image_resize,
    "image-crop": _tool_image_crop,
    "image-rotate": _tool_image_rotate,
    "heic-to-jpg": _tool_heic_to_jpg,
    "svg-to-png": _tool_svg_to_png,
    "image-to-ico": _tool_image_to_ico,
    "extract-pdf-images": _tool_pdf_extract_images,
    "pdf-to-long-image": _tool_pdf_to_long_image,
    "contact-sheet": _tool_contact_sheet,
    "word-to-markdown": _tool_word_to_markdown,
    "word-to-excel": _tool_word_to_excel,
    "excel-to-word": _tool_excel_to_word,
    "excel-to-csv": _tool_excel_to_csv,
    "epub-to-pdf": _tool_epub_to_pdf,
    "text-to-pdf": _tool_text_to_pdf,
    "markdown-to-pdf": _tool_markdown_to_pdf,
    "html-to-pdf": _tool_html_to_pdf,
    "zip-extract": _tool_zip_extract,
    "zip-create": _tool_zip_create,
    "file-inspector": _tool_file_inspector,
    "file-hash": _tool_file_hash,
    "file-compare": _tool_file_compare,
    "batch-rename": _tool_batch_rename,
    "duplicate-finder": _tool_duplicate_finder,
    "eml-viewer": _tool_eml_viewer,
    "msg-viewer": _tool_msg_viewer,
    "office-metadata-remover": _tool_office_metadata_remover,
    "parquet-viewer": _tool_parquet_viewer,
    "har-analyzer": _tool_har_analyzer,
    "heic-to-pdf": _tool_heic_to_pdf,
    "file-type-detector": _tool_file_type_detector,
}


def _office_to_pdf(files: list[Uploaded], fmt: str) -> list[Output]:
    _require(files, 1, 1)
    result = _extract(files[0].filename, files[0].data, fmt)
    content = _content_from_result(result, title=_friendly_name(_stem(files[0].filename)), fmt=fmt, source_name=files[0].filename)
    return [Output(f"{_stem(files[0].filename)}.pdf", "application/pdf", _render_pdf_from_content(content))]


def catalog_payload() -> dict[str, Any]:
    categories: dict[str, int] = {}
    for tool in TOOLS:
        categories[tool["category"]] = categories.get(tool["category"], 0) + 1
    return {
        "phase": 1,
        "name": "File conversion hub",
        "count": len(TOOLS),
        "categories": [{"id": key, "count": value} for key, value in categories.items()],
        "tools": TOOLS,
        "note": "All tools run locally. Files are processed in memory and never stored by the hub.",
    }


def run_tool(tool_id: str, files: list[Uploaded], options: dict[str, Any] | None = None) -> dict[str, Any]:
    handler = _HANDLERS.get(tool_id)
    if handler is None:
        raise DynamismError(ErrorCode.NOT_FOUND, 404, "Tool not found", f"No conversion tool named {tool_id!r}.")
    if len(files) > MAX_FILES:
        raise _err(f"Add no more than {MAX_FILES} files at once.")
    _check_total(files)
    for item in files:
        if not item.filename:
            raise _err("One uploaded file has no name.")
        if not item.data:
            raise _err(f"{item.filename} is empty.")
    try:
        outputs = handler(files, options or {})
    except DynamismError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise _err(f"The conversion failed: {type(exc).__name__}") from exc
    if not outputs:
        raise _err("The conversion produced no output.")
    return {
        "tool_id": tool_id,
        "status": "COMPLETED",
        "count": len(outputs),
        "outputs": [output.as_dict() for output in outputs],
        "note": "Converted locally. Review before sharing.",
    }
