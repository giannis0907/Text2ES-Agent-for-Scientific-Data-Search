from __future__ import annotations

import json
import mimetypes
import re
from pathlib import Path
from typing import Any
from uuid import UUID


UUID_LIKE = re.compile(
    r"^[0-9a-fA-F]{8}-"
    r"[0-9a-fA-F]{4}-"
    r"[1-5][0-9a-fA-F]{3}-"
    r"[89abAB][0-9a-fA-F]{3}-"
    r"[0-9a-fA-F]{12}$"
)

IMAGE_EXTENSIONS = {
    ".bmp",
    ".gif",
    ".jpeg",
    ".jpg",
    ".png",
    ".svg",
    ".tif",
    ".tiff",
    ".webp",
}


def load_json_file(path: Path, *, encoding: str = "utf-8") -> Any:
    with path.open("r", encoding=encoding) as file_obj:
        return json.load(file_obj)


def load_json_with_encodings(path: Path, encodings: list[str]) -> tuple[Any, str]:
    last_error: Exception | None = None
    for encoding in encodings:
        try:
            with path.open("r", encoding=encoding) as file_obj:
                return json.load(file_obj), encoding
        except Exception as exc:  # noqa: BLE001
            last_error = exc
    raise RuntimeError(f"Failed to decode {path} with encodings={encodings}") from last_error


def normalize_keywords(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(item) for item in value if str(item).strip()]
    if isinstance(value, str):
        if not value.strip():
            return []
        if "," in value:
            return [item.strip() for item in value.split(",") if item.strip()]
        if ";" in value:
            return [item.strip() for item in value.split(";") if item.strip()]
        return [value]
    return [str(value)]


def normalize_to_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float, bool)):
        return str(value)
    return json.dumps(value, ensure_ascii=False)


def extract_uuid_strings(value: Any) -> set[str]:
    found: set[str] = set()
    _walk_uuid(value, found)
    return found


def _walk_uuid(value: Any, found: set[str]) -> None:
    if isinstance(value, dict):
        for nested in value.values():
            _walk_uuid(nested, found)
        return
    if isinstance(value, list):
        for nested in value:
            _walk_uuid(nested, found)
        return
    if isinstance(value, str) and UUID_LIKE.match(value):
        try:
            found.add(str(UUID(value)))
        except ValueError:
            return


def flatten_text(value: Any) -> str:
    chunks: list[str] = []
    _walk_text(value, chunks)
    return " ".join(chunk for chunk in chunks if chunk.strip())


def _walk_text(value: Any, chunks: list[str]) -> None:
    if value is None:
        return
    if isinstance(value, str):
        chunks.append(value)
        return
    if isinstance(value, (int, float, bool)):
        chunks.append(str(value))
        return
    if isinstance(value, dict):
        for nested in value.values():
            _walk_text(nested, chunks)
        return
    if isinstance(value, list):
        for nested in value:
            _walk_text(nested, chunks)
        return


def infer_is_image_from_path(path_text: str) -> bool:
    suffix = Path(path_text).suffix.lower()
    if suffix in IMAGE_EXTENSIONS:
        return True
    guessed_type, _ = mimetypes.guess_type(path_text)
    return bool(guessed_type and guessed_type.startswith("image/"))


def guess_mime_type(path_text: str) -> str | None:
    guessed_type, _ = mimetypes.guess_type(path_text)
    return guessed_type


def infer_image_type_from_path(path_text: str) -> str | None:
    suffix = Path(path_text).suffix.lower().lstrip(".")
    if suffix in {item.lstrip(".") for item in IMAGE_EXTENSIONS}:
        return suffix
    guessed_type = guess_mime_type(path_text)
    if guessed_type and guessed_type.startswith("image/"):
        return guessed_type.split("/", 1)[1]
    return None


def safe_rel_media_path(path_text: str) -> str:
    cleaned = path_text.strip().replace("\\", "/")
    while cleaned.startswith("/"):
        cleaned = cleaned[1:]
    return cleaned
