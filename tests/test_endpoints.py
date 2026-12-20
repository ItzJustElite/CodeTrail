from __future__ import annotations

from pathlib import Path

from codetrail.analysis.python_extractor import extract_python_file


def _write(p: Path, content: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")


def test_extract_fastapi_and_flask_endpoints(tmp_path: Path) -> None:
    _write(
        tmp_path / "api.py",
        """
from fastapi import APIRouter, FastAPI
from flask import Flask

app = FastAPI()
router = APIRouter()
flask_app = Flask(__name__)

@app.get("/health")
def health():
    return {"ok": True}

@router.post("/items")
async def create_item():
    return {}

@flask_app.route("/legacy", methods=["GET", "POST"])
def legacy():
    return "ok"
""".lstrip(),
    )

    result = extract_python_file(tmp_path, tmp_path / "api.py")
    endpoints = [n for n in result.nodes if n.type == "endpoint"]
    names = sorted(n.name for n in endpoints)
    assert "GET /health" in names
    assert "POST /items" in names
    assert "GET /legacy" in names
    assert "POST /legacy" in names

    handles = [e for e in result.edges if e.type == "handles"]
    assert len(handles) >= 4
    assert all(e.evidence == "static" and e.confidence == 1.0 for e in handles)

    # no duplicate endpoint node ids
    ids = [n.id for n in endpoints]
    assert len(ids) == len(set(ids))
