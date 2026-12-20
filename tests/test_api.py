from pathlib import Path

from fastapi.testclient import TestClient

from codetrail.api.main import app


def _write(p: Path, content: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")


def test_api_analyze_impact_tests_and_explain_evidence_only(tmp_path: Path) -> None:
    _write(
        tmp_path / "pkg" / "a.py",
        """
def target():
    return 1

def caller():
    return target()
""".lstrip(),
    )
    _write(
        tmp_path / "tests" / "test_a.py",
        """
from pkg.a import target

def test_target():
    assert target() == 1
""".lstrip(),
    )

    client = TestClient(app)

    r = client.post("/analyze", json={"path": str(tmp_path)})
    assert r.status_code == 200
    data = r.json()
    assert data["stats"]["node_count"] > 0

    r = client.get("/graph", params={"path": str(tmp_path)})
    assert r.status_code == 200
    assert "stats" in r.json()

    r = client.get("/impact", params={"path": str(tmp_path), "target": "target"})
    assert r.status_code == 200
    impact = r.json()
    assert impact["target"]["name"] == "target"
    assert any(
        a["tier"] in {"direct", "transitive", "potential"} for a in impact["impact"]["affected"]
    )
    assert any(node_id.endswith("::caller") for node_id in impact["impact"]["untested"])

    r = client.get("/tests", params={"path": str(tmp_path), "target": "target"})
    assert r.status_code == 200
    tests = r.json()["tests"]
    assert any("test" in t["node_id"] for t in tests)

    r = client.post(
        "/explain",
        json={
            "path": str(tmp_path),
            "symbol": "target",
            "evidence_only": True,
            "question": "What is it?",
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert "evidence" in body
    assert "Target:" in body["evidence"]
    assert "answer" not in body


def test_api_ingests_local_repository(tmp_path: Path) -> None:
    client = TestClient(app)
    response = client.post("/ingest", json={"source": str(tmp_path)})

    assert response.status_code == 200
    assert response.json()["kind"] == "local"
    assert Path(response.json()["root"]) == tmp_path.resolve()
