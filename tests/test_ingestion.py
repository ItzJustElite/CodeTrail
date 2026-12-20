from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from codetrail.ingestion import IngestionError, ingest_repository


def test_ingest_local_directory(tmp_path: Path) -> None:
    src = tmp_path / "proj"
    src.mkdir()
    (src / "main.py").write_text("print('hi')\n", encoding="utf-8")
    out = ingest_repository(str(src))
    assert out == src.resolve()


def test_ingest_zip_extracts_safely(tmp_path: Path) -> None:
    zip_path = tmp_path / "sample.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("sample/app.py", "def hello():\n    return 'ok'\n")
        zf.writestr("sample/README.md", "hi\n")
    dest_root = tmp_path / "dest"
    out = ingest_repository(str(zip_path), destination_root=dest_root)
    assert out.exists()
    assert (out / "app.py").exists()
    assert out.parent == dest_root.resolve()


def test_ingest_zip_rejects_path_traversal(tmp_path: Path) -> None:
    zip_path = tmp_path / "bad.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("../evil.py", "print('x')\n")
    with pytest.raises(IngestionError):
        ingest_repository(str(zip_path), destination_root=tmp_path / "dest")


def test_ingest_zip_rejects_symlink(tmp_path: Path) -> None:
    zip_path = tmp_path / "symlink.zip"
    info = zipfile.ZipInfo("link.txt")
    # symlink file type with 0777 perms
    info.create_system = 3  # unix
    info.external_attr = (0o120777 & 0xFFFF) << 16
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr(info, "target.txt")
    with pytest.raises(IngestionError):
        ingest_repository(str(zip_path), destination_root=tmp_path / "dest")
