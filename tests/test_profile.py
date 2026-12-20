from __future__ import annotations

from pathlib import Path

from codetrail.analysis.profile import detect_profile


def _write(p: Path, content: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")


def test_detect_profile_languages_frameworks_modules_entrypoints(tmp_path: Path) -> None:
    _write(
        tmp_path / "pyproject.toml",
        """
[project]
name = "demo"
version = "0.1.0"
dependencies = ["fastapi>=0.1.0", "pydantic>=2.0"]
""".lstrip(),
    )
    _write(
        tmp_path / "app.py",
        """
from fastapi import FastAPI

app = FastAPI()

@app.get("/ping")
def ping():
    return {"ok": True}

def main():
    return "run"
""".lstrip(),
    )
    _write(tmp_path / "pkg" / "__init__.py", "")
    _write(tmp_path / "pkg" / "util.py", "def helper():\n    return 1\n")
    _write(tmp_path / "web" / "index.ts", "export const x = 1;\n")

    profile = detect_profile(tmp_path)

    assert "python" in profile.languages
    assert "typescript" in profile.languages
    assert "fastapi" in profile.frameworks
    assert "pydantic" in profile.frameworks
    assert "app" in profile.modules
    assert "pkg" in profile.modules
    assert "app.py" in profile.entrypoints
    assert "app.py::main" in profile.entrypoints
