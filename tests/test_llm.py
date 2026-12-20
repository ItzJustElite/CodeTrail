from codetrail.llm import OllamaConfig, build_explain_prompt


def test_ollama_config_from_env(monkeypatch) -> None:
    monkeypatch.setenv("CODETRAIL_OLLAMA_BASE_URL", "http://example:11434/")
    monkeypatch.setenv("CODETRAIL_OLLAMA_MODEL", "qwen2.5-coder")
    monkeypatch.setenv("CODETRAIL_OLLAMA_TIMEOUT", "15")

    cfg = OllamaConfig.from_env()

    assert cfg.base_url == "http://example:11434"
    assert cfg.model == "qwen2.5-coder"
    assert cfg.timeout_s == 15.0


def test_build_explain_prompt_contains_evidence_and_question() -> None:
    prompt = build_explain_prompt(
        question="What does foo do?",
        evidence="Target: foo() at a.py:1-2",
    )
    assert "What does foo do?" in prompt
    assert "Target: foo() at a.py:1-2" in prompt
    assert "plain language" in prompt
    assert "Not enough evidence" in prompt
