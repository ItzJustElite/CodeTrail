from __future__ import annotations

import os
from dataclasses import dataclass

import httpx


@dataclass
class OllamaConfig:
    base_url: str
    model: str
    timeout_s: float = 60.0

    @classmethod
    def from_env(cls) -> OllamaConfig:
        return cls(
            base_url=os.getenv("CODETRAIL_OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/"),
            model=os.getenv("CODETRAIL_OLLAMA_MODEL", "llama3.2"),
            timeout_s=float(os.getenv("CODETRAIL_OLLAMA_TIMEOUT", "60")),
        )


class OllamaError(RuntimeError):
    pass


def explain_with_ollama(prompt: str, *, config: OllamaConfig | None = None) -> str:
    cfg = config or OllamaConfig.from_env()
    url = f"{cfg.base_url}/api/chat"
    payload = {
        "model": cfg.model,
        "stream": False,
        "messages": [
            {
                "role": "system",
                "content": (
                    "You are CodeTrail's explanation assistant. "
                    "Explain in plain language using short, clear sentences. "
                    "Avoid unexplained jargon. "
                    "Use only the evidence provided by the user. "
                    "Do not invent files, functions, relationships, tests, or runtime behavior. "
                    "If evidence is insufficient, say exactly what is missing. "
                    "Cite file paths and line ranges when available. "
                    "Clearly say when a connection is only a possibility."
                ),
            },
            {"role": "user", "content": prompt},
        ],
        "options": {"temperature": 0.1},
    }
    try:
        with httpx.Client(timeout=cfg.timeout_s) as client:
            resp = client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()
    except httpx.ConnectError as e:
        raise OllamaError(
            f"Could not connect to Ollama at {cfg.base_url}. "
            "Make sure Ollama is running (e.g. `ollama serve`) and the model is pulled."
        ) from e
    except httpx.HTTPStatusError as e:
        detail = e.response.text[:300]
        raise OllamaError(f"Ollama request failed ({e.response.status_code}): {detail}") from e
    except httpx.HTTPError as e:
        raise OllamaError(f"Ollama request failed: {e}") from e

    message = data.get("message", {})
    content = message.get("content")
    if not isinstance(content, str) or not content.strip():
        raise OllamaError("Ollama returned an empty response.")
    return content.strip()


def build_explain_prompt(*, question: str, evidence: str) -> str:
    return (
        "Question:\n"
        f"{question}\n\n"
        "Evidence (source of truth):\n"
        f"{evidence}\n\n"
        "Answer in plain language and avoid unexplained jargon. "
        "Use only the evidence above. "
        "If the evidence does not support an answer, say 'Not enough evidence' "
        "and list what's missing."
    )
