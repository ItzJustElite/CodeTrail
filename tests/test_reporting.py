from codetrail.reporting import source_reference


def test_source_reference_links_to_github_commit(monkeypatch) -> None:
    monkeypatch.setenv(
        "CODETRAIL_GITHUB_SOURCE_BASE",
        "https://github.com/acme/project/blob/abc123",
    )

    reference = source_reference("src/my module.py", 12, 16)

    assert reference == (
        "[`src/my module.py:12-16`]"
        "(https://github.com/acme/project/blob/abc123/src/my%20module.py#L12)"
    )


def test_source_reference_stays_plain_outside_github_actions(monkeypatch) -> None:
    monkeypatch.delenv("CODETRAIL_GITHUB_SOURCE_BASE", raising=False)

    assert source_reference("src/app.py", 4) == "`src/app.py:4`"
