from __future__ import annotations

import json
from pathlib import Path

from codetrail.cli import main


def _write(p: Path, content: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")


def test_cli_profile_and_pr_impact_json(tmp_path: Path, capsys) -> None:
    _write(
        tmp_path / "app.py",
        """
from fastapi import FastAPI

app = FastAPI()

@app.get("/ping")
def ping():
    return helper()

def helper():
    return 1
""".lstrip(),
    )
    _write(
        tmp_path / "tests" / "test_app.py",
        "from app import helper\n\n\ndef test_helper():\n    assert helper() == 1\n",
    )

    assert main(["analyze", str(tmp_path), "--format", "json"]) == 0
    capsys.readouterr()

    assert main(["profile", str(tmp_path), "--format", "json"]) == 0
    profile_out = json.loads(capsys.readouterr().out)
    assert profile_out["profile"]["languages"]
    assert "fastapi" in profile_out["profile"]["frameworks"]

    # pr-impact reads git diff; without git repo it should fail clearly.
    rc = main(["pr-impact", str(tmp_path), "--format", "json"])
    err_out = capsys.readouterr().out
    assert rc == 2
    assert "Failed to read git diff" in err_out
