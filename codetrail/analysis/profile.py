from __future__ import annotations

import ast
import json
import re
import tomllib
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from codetrail.analysis.scan import SKIP_DIRS


class ProjectProfile(BaseModel):
    languages: list[str] = Field(default_factory=list)
    frameworks: list[str] = Field(default_factory=list)
    entrypoints: list[str] = Field(default_factory=list)
    modules: list[str] = Field(default_factory=list)


_PY_FRAMEWORK_PACKAGES = {
    "fastapi": "fastapi",
    "flask": "flask",
    "django": "django",
    "pytest": "pytest",
    "typer": "typer",
    "pydantic": "pydantic",
    "sqlalchemy": "sqlalchemy",
    "celery": "celery",
}
_JS_FRAMEWORK_PACKAGES = {
    "react": "react",
    "next": "nextjs",
    "express": "express",
    "vue": "vue",
    "svelte": "svelte",
    "@nestjs/core": "nestjs",
}
_ENTRYPOINT_FILE_NAMES = {
    "__main__.py",
    "main.py",
    "app.py",
    "manage.py",
    "wsgi.py",
    "asgi.py",
    "cli.py",
    "server.py",
}
_ENTRYPOINT_FUNC_NAMES = {"main"}


def detect_profile(root: Path | str) -> ProjectProfile:
    root_path = Path(root).resolve()
    languages = _detect_languages(root_path)
    modules = _detect_modules(root_path) if "python" in languages else []
    frameworks = _detect_frameworks(root_path, modules)
    entrypoints = _detect_entrypoints(root_path, modules)
    return ProjectProfile(
        languages=sorted(languages),
        frameworks=sorted(frameworks),
        entrypoints=sorted(entrypoints),
        modules=modules,
    )


def _iter_files(root: Path):
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        parts = set(path.relative_to(root).parts)
        if parts & SKIP_DIRS:
            continue
        yield path


def _detect_languages(root: Path) -> set[str]:
    suffix_map = {
        ".py": "python",
        ".js": "javascript",
        ".jsx": "javascript",
        ".ts": "typescript",
        ".tsx": "typescript",
    }
    found: set[str] = set()
    for path in _iter_files(root):
        lang = suffix_map.get(path.suffix.lower())
        if lang:
            found.add(lang)
    return found


def _detect_modules(root: Path) -> list[str]:
    modules: list[str] = []
    for path in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        if path.name in SKIP_DIRS or path.name.startswith("."):
            continue
        if path.is_file() and path.suffix == ".py":
            if path.name == "__init__.py":
                continue
            modules.append(path.stem)
        elif path.is_dir() and (path / "__init__.py").exists():
            modules.append(path.name)
    # keep stable unique order
    seen: set[str] = set()
    out: list[str] = []
    for mod in modules:
        if mod not in seen:
            seen.add(mod)
            out.append(mod)
    return out


def _detect_frameworks(root: Path, modules: list[str]) -> set[str]:
    frameworks: set[str] = set()
    dep_names = _dependency_names(root)
    for dep, label in _PY_FRAMEWORK_PACKAGES.items():
        if dep in dep_names:
            frameworks.add(label)
    for dep, label in _JS_FRAMEWORK_PACKAGES.items():
        if dep in dep_names:
            frameworks.add(label)

    # lightweight import-based fallback (Python)
    known_imports = {
        "fastapi": "fastapi",
        "flask": "flask",
        "django": "django",
        "pytest": "pytest",
        "typer": "typer",
    }
    for path in _iter_files(root):
        if path.suffix != ".py":
            continue
        # avoid parsing huge/non-source files unnecessarily
        try:
            if path.stat().st_size > 200_000:
                continue
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for mod, label in known_imports.items():
            if re.search(rf"^\s*(?:from|import)\s+{re.escape(mod)}\b", text, re.MULTILINE):
                frameworks.add(label)
        if "fastapi" in frameworks and "flask" in frameworks and "django" in frameworks:
            break

    # common config hints
    if (root / "manage.py").exists() and _file_mentions(root / "manage.py", "django"):
        frameworks.add("django")
    if (root / "next.config.js").exists() or (root / "next.config.ts").exists():
        frameworks.add("nextjs")
    if (root / "package.json").exists():
        # package dep scan already handled; this keeps detection cheap.
        pass
    if "tests" in modules or (root / "tests").exists():
        # don't force pytest unless indicated by deps/imports; ignore.
        pass
    return frameworks


def _dependency_names(root: Path) -> set[str]:
    names: set[str] = set()
    names |= _deps_from_pyproject(root / "pyproject.toml")
    names |= _deps_from_requirements(root / "requirements.txt")
    names |= _deps_from_requirements(root / "requirements-dev.txt")
    names |= _deps_from_package_json(root / "package.json")
    return names


def _deps_from_pyproject(path: Path) -> set[str]:
    if not path.exists():
        return set()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return set()
    out: set[str] = set()
    project = data.get("project", {}) if isinstance(data, dict) else {}
    for dep in project.get("dependencies", []) or []:
        name = _normalize_dep_name(str(dep))
        if name:
            out.add(name)
    for group in (project.get("optional-dependencies", {}) or {}).values():
        for dep in group or []:
            name = _normalize_dep_name(str(dep))
            if name:
                out.add(name)
    tool = data.get("tool", {}) if isinstance(data, dict) else {}
    poetry = tool.get("poetry", {}) if isinstance(tool, dict) else {}
    for section in ("dependencies", "dev-dependencies"):
        deps = poetry.get(section, {})
        if isinstance(deps, dict):
            for dep in deps.keys():
                name = _normalize_dep_name(str(dep))
                if name and name != "python":
                    out.add(name)
    return out


def _deps_from_requirements(path: Path) -> set[str]:
    if not path.exists():
        return set()
    out: set[str] = set()
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return out
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or line.startswith("-"):
            continue
        name = _normalize_dep_name(line)
        if name:
            out.add(name)
    return out


def _deps_from_package_json(path: Path) -> set[str]:
    if not path.exists():
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return set()
    out: set[str] = set()
    if not isinstance(data, dict):
        return out
    for section in ("dependencies", "devDependencies", "peerDependencies"):
        deps = data.get(section, {})
        if isinstance(deps, dict):
            out.update(str(k).lower() for k in deps.keys())
    return out


def _normalize_dep_name(raw: str) -> str:
    # Strip extras/version specifiers/markers; keep simple package name.
    raw = raw.strip().strip('"').strip("'")
    raw = raw.split(";", 1)[0]
    raw = raw.split("[", 1)[0]
    m = re.match(r"([A-Za-z0-9_.\-]+)", raw)
    if not m:
        return ""
    return m.group(1).lower().replace("_", "-")


def _detect_entrypoints(root: Path, modules: list[str]) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()

    def add(rel: str) -> None:
        rel = rel.replace("\\", "/")
        if rel not in seen:
            seen.add(rel)
            found.append(rel)

    # Known file names at root and one level deep (common src layouts).
    for path in _iter_files(root):
        rel = path.relative_to(root).as_posix()
        if path.suffix != ".py":
            continue
        if path.name in _ENTRYPOINT_FILE_NAMES:
            # prioritize root/common locations but include others too
            add(rel)
        elif path.name == "__init__.py":
            # package entry not an executable entrypoint by itself
            continue

    # functions named main in small/common modules
    for path in _iter_files(root):
        if path.suffix != ".py":
            continue
        rel = path.relative_to(root).as_posix()
        try:
            if path.stat().st_size > 200_000:
                continue
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source)
        except Exception:
            continue
        for stmt in tree.body:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if stmt.name in _ENTRYPOINT_FUNC_NAMES:
                    add(f"{rel}::{stmt.name}")
            # also detect `if __name__ == "__main__":` blocks
            if isinstance(stmt, ast.If) and _is_main_guard(stmt):
                add(f"{rel}::__main__")

    # keep predictable order: root-ish paths first, then others
    def sort_key(item: str) -> tuple[int, str]:
        path = item.split("::", 1)[0]
        depth = path.count("/")
        return (depth, item.lower())

    found.sort(key=sort_key)
    return found


def _is_main_guard(node: ast.If) -> bool:
    test = node.test
    if not isinstance(test, ast.Compare):
        return False
    left = test.left
    if not (isinstance(left, ast.Name) and left.id == "__name__"):
        return False
    for op, comp in zip(test.ops, test.comparators, strict=False):
        if isinstance(op, ast.Eq) and isinstance(comp, ast.Constant) and comp.value == "__main__":
            return True
    return False


def _file_mentions(path: Path, needle: str) -> bool:
    try:
        return needle.lower() in path.read_text(encoding="utf-8").lower()
    except Exception:
        return False


def profile_to_dict(profile: ProjectProfile) -> dict[str, Any]:
    return profile.model_dump()
