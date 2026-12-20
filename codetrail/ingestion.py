from __future__ import annotations

import re
import shutil
import zipfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from codetrail.storage import DEFAULT_DATA_DIR


class IngestionError(ValueError):
    pass


@dataclass(frozen=True)
class IngestResult:
    source: str
    root: Path
    kind: str


_GITHUB_RE = re.compile(
    r"^https://github\.com/(?P<owner>[A-Za-z0-9_.-]+)/(?P<repo>[A-Za-z0-9_.-]+?)(?:\.git)?/?$"
)


def ingest_repository(
    source: str, destination_root: Path | str | None = None
) -> Path:
    result = ingest_repository_details(source, destination_root=destination_root)
    return result.root


def ingest_repository_details(
    source: str, destination_root: Path | str | None = None
) -> IngestResult:
    source = source.strip()
    if not source:
        raise IngestionError("Source is required")

    # Local path or zip
    local = Path(source)
    if local.exists():
        if local.is_dir():
            return IngestResult(source=source, root=local.resolve(), kind="local")
        if local.is_file() and local.suffix.lower() == ".zip":
            dest = _resolve_destination(destination_root, _safe_name(local.stem))
            extracted = _extract_zip_safely(local, dest)
            return IngestResult(source=source, root=extracted, kind="zip")
        raise IngestionError(f"Unsupported local source: {source}")

    parsed = urlparse(source)
    if parsed.scheme in {"http", "https"}:
        if parsed.scheme != "https":
            raise IngestionError("Only https URLs are supported")
        m = _GITHUB_RE.match(source)
        if not m:
            raise IngestionError(
                "Only GitHub repository URLs are supported (https://github.com/owner/repo)"
            )
        owner = m.group("owner")
        repo = m.group("repo")
        dest = _resolve_destination(destination_root, _safe_name(f"{owner}-{repo}"))
        cloned = _clone_github_repo(source, dest)
        return IngestResult(source=source, root=cloned, kind="github")

    raise IngestionError(f"Source not found or unsupported: {source}")


def _resolve_destination(destination_root: Path | str | None, name: str) -> Path:
    if destination_root is None:
        base = Path.cwd() / DEFAULT_DATA_DIR / "sources"
        base.mkdir(parents=True, exist_ok=True)
        dest = (base / name).resolve()
    else:
        base = Path(destination_root)
        base.mkdir(parents=True, exist_ok=True)
        # Place extracted/cloned repo directly under provided destination root.
        dest = (base / name).resolve()
    base_resolved = base.resolve()
    if base_resolved not in dest.parents and dest != base_resolved:
        raise IngestionError("Invalid destination path")
    if dest.exists():
        if dest.is_dir():
            return dest
        raise IngestionError(f"Destination exists and is not a directory: {dest}")
    return dest


def _safe_name(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", name.strip()).strip("-._")
    return cleaned or "source"


def _extract_zip_safely(zip_path: Path, dest: Path) -> Path:
    with zipfile.ZipFile(zip_path) as zf:
        infos = zf.infolist()
        top_levels = _zip_top_levels(infos)

        # If the archive already has a single top-level directory, extract into dest.parent
        # so the result lands at <base>/<top-level>/... and avoid <base>/<name>/<top-level>/...
        extract_root = dest
        if len(top_levels) == 1:
            only = next(iter(top_levels))
            if not only.endswith("/"):
                # single file archive
                extract_root = dest
            else:
                extract_root = dest.parent
        extract_root.mkdir(parents=True, exist_ok=True)
        _validate_zip_entries(infos, extract_root)
        for info in infos:
            _extract_zip_member(zf, info, extract_root)

    # Determine return path.
    entries = [p for p in extract_root.iterdir() if p.name not in {"__MACOSX"}]
    dirs = [p for p in entries if p.is_dir()]
    files = [p for p in entries if p.is_file()]
    if extract_root == dest.parent and len(top_levels) == 1:
        only = next(iter(top_levels)).rstrip("/")
        candidate = (extract_root / only).resolve()
        if candidate.exists():
            return candidate
    if len(dirs) == 1 and not files:
        return dirs[0].resolve()
    return extract_root.resolve()


def _zip_top_levels(infos: list[zipfile.ZipInfo]) -> set[str]:
    tops: set[str] = set()
    for info in infos:
        name = info.filename.replace("\\", "/").lstrip("/")
        if not name:
            continue
        top = name.split("/", 1)[0]
        if name.endswith("/") and "/" not in name[:-1]:
            tops.add(top + "/")
        else:
            # mark as dir-like top when there are nested paths
            if "/" in name:
                tops.add(top + "/")
            else:
                tops.add(top)
    # normalize: if both "x" and "x/" appear, keep "x/"
    normalized: set[str] = set()
    for t in tops:
        if t.endswith("/"):
            normalized.add(t)
        elif (t + "/") not in tops:
            normalized.add(t)
        else:
            normalized.add(t + "/")
    return normalized


def _validate_zip_entries(infos: list[zipfile.ZipInfo], dest: Path) -> None:
    dest_resolved = dest.resolve()
    for info in infos:
        name = info.filename
        if not name or name.endswith("/"):
            # directory entry; still validate path
            pass
        _validate_zip_name(name, dest_resolved)
        # reject symlinks (unix mode in upper 16 bits)
        mode = (info.external_attr >> 16) & 0o177777
        if mode and _is_symlink_mode(mode):
            raise IngestionError(f"Zip contains symlink, which is not allowed: {name}")
        # reject special files
        if mode and _is_special_mode(mode):
            raise IngestionError(f"Zip contains special file type, which is not allowed: {name}")


def _validate_zip_name(name: str, dest_resolved: Path) -> None:
    # Reject absolute paths and drive letters
    if name.startswith("/") or name.startswith("\\"):
        raise IngestionError(f"Unsafe zip path (absolute): {name}")
    if re.match(r"^[A-Za-z]:", name):
        raise IngestionError(f"Unsafe zip path (drive): {name}")
    # Normalize and ensure inside destination
    target = (dest_resolved / name).resolve()
    if dest_resolved not in target.parents and target != dest_resolved:
        raise IngestionError(f"Unsafe zip path (traversal): {name}")


def _is_symlink_mode(mode: int) -> bool:
    return (mode & 0o170000) == 0o120000


def _is_special_mode(mode: int) -> bool:
    kind = mode & 0o170000
    return kind in {0o010000, 0o140000, 0o060000, 0o020000}  # FIFO, socket, device, char device


def _extract_zip_member(zf: zipfile.ZipFile, info: zipfile.ZipInfo, dest: Path) -> None:
    target = (dest / info.filename).resolve()
    if info.is_dir() or info.filename.endswith("/"):
        target.mkdir(parents=True, exist_ok=True)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    # write as regular file only
    with zf.open(info, "r") as src, open(target, "wb") as out:
        shutil.copyfileobj(src, out, length=1024 * 1024)


def _clone_github_repo(url: str, dest: Path) -> Path:
    if dest.exists() and any(dest.iterdir()):
        return dest.resolve()
    git = shutil.which("git")
    if not git:
        raise IngestionError("git is required to ingest GitHub URLs but was not found on PATH")
    cmd = [git, "clone", "--depth", "1", url, str(dest)]
    proc = _run_clone(cmd)
    if proc.returncode != 0:
        # cleanup partial clone
        if dest.exists():
            shutil.rmtree(dest, ignore_errors=True)
        stderr = (proc.stderr or b"").decode("utf-8", errors="replace").strip()
        stdout = (proc.stdout or b"").decode("utf-8", errors="replace").strip()
        msg = stderr or stdout or "git clone failed"
        raise IngestionError(f"Failed to clone repository: {msg}")
    return dest.resolve()


def _run_clone(cmd: list[str]):
    import subprocess

    return subprocess.run(cmd, capture_output=True, check=False)
