"""LLM access through any OpenAI compatible endpoint.

Defaults point at a local Ollama server, so the project runs at no cost:

    CONTRAPARTE_LLM_BASE_URL=http://localhost:11434/v1
    CONTRAPARTE_LLM_MODEL=qwen3:4b
    CONTRAPARTE_LLM_API_KEY=ollama

Any other OpenAI compatible router (llama.cpp server, vLLM, OpenRouter, LiteLLM) works
by changing those three variables. When LANGFUSE_PUBLIC_KEY is set, calls are traced to
Langfuse through its OpenAI wrapper; otherwise nothing leaves the machine but the call.
"""

from __future__ import annotations

import json
import os
import re
from typing import Protocol


class LLM(Protocol):
    def json(self, system: str, user: str, *, name: str = "") -> dict: ...

    def text(self, system: str, user: str, *, name: str = "") -> str: ...


def _client():
    if os.getenv("LANGFUSE_PUBLIC_KEY"):
        from langfuse.openai import OpenAI  # traced drop-in
    else:
        from openai import OpenAI
    return OpenAI(
        base_url=os.getenv("CONTRAPARTE_LLM_BASE_URL", "http://localhost:11434/v1"),
        api_key=os.getenv("CONTRAPARTE_LLM_API_KEY", "ollama"),
        timeout=float(os.getenv("CONTRAPARTE_LLM_TIMEOUT", "120")),
    )


_THINK = re.compile(r"<think>.*?</think>", re.S)


def extract_json(text: str) -> dict:
    """Parse the first JSON object in a model answer (models add prose or think tags)."""
    text = _THINK.sub("", text or "").strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    start = text.find("{")
    while start != -1:
        depth = 0
        for i in range(start, len(text)):
            if text[i] == "{":
                depth += 1
            elif text[i] == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[start:i + 1])
                    except json.JSONDecodeError:
                        break
        start = text.find("{", start + 1)
    raise ValueError("no JSON object in model answer")


class OpenAICompatible:
    def __init__(self, model: str | None = None, temperature: float = 0.0):
        self.client = _client()
        self.model = model or os.getenv("CONTRAPARTE_LLM_MODEL", "qwen3:4b")
        self.temperature = temperature

    def _call(self, system: str, user: str, name: str, json_mode: bool) -> str:
        if os.getenv("CONTRAPARTE_LLM_NO_THINK"):
            user = user + "\n/no_think"  # Qwen3 soft switch: skip the reasoning trace
        kwargs = dict(model=self.model, temperature=self.temperature,
                      messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        if os.getenv("LANGFUSE_PUBLIC_KEY") and name:
            kwargs["name"] = name
        r = self.client.chat.completions.create(**kwargs)
        return r.choices[0].message.content or ""

    def json(self, system: str, user: str, *, name: str = "") -> dict:
        return extract_json(self._call(system, user, name, json_mode=True))

    def text(self, system: str, user: str, *, name: str = "") -> str:
        return _THINK.sub("", self._call(system, user, name, json_mode=False)).strip()
