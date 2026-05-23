from __future__ import annotations

import shutil
from pathlib import Path
from typing import BinaryIO

from infrastructure.object_storage.base import ObjectStorage


class LocalFSAdapter(ObjectStorage):
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def put_bytes(self, key: str, payload: bytes) -> None:
        path = self.resolve_key_path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)

    def get_bytes(self, key: str) -> bytes:
        path = self.resolve_key_path(key)
        return path.read_bytes()

    def open_stream(self, key: str) -> BinaryIO:
        path = self.resolve_key_path(key)
        return path.open("rb")

    def exists(self, key: str) -> bool:
        path = self.resolve_key_path(key)
        return path.exists()

    def delete_object(self, key: str) -> bool:
        path = self.resolve_key_path(key)
        if not path.exists() or not path.is_file():
            return False
        path.unlink()
        return True

    def delete_prefix(self, prefix: str) -> int:
        path = self.resolve_key_path(prefix)
        if not path.exists():
            return 0
        if path.is_file():
            path.unlink()
            return 1

        count = sum(1 for item in path.rglob("*") if item.is_file())
        shutil.rmtree(path)
        return count

    def resolve_key_path(self, key: str) -> Path:
        cleaned = key.lstrip("/").replace("\\", "/")
        path = (self.root / cleaned).resolve()
        if self.root not in path.parents and path != self.root:
            raise ValueError(f"Unsafe object key: {key}")
        return path
