"""OpenAI-compatible / Ollama LLM client, schema generator, and atomic history compaction."""

from __future__ import annotations

import inspect
import json
import re
import threading
import typing
import urllib.parse
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, get_type_hints

import httpx

from .config import MeridianConfig

THINK_RE = re.compile(r"<think>.*?</think>", re.S)


def _trust_env_for(url: str) -> bool:
    """Bypass OS HTTP(S)_PROXY env vars when talking to local loopback endpoints."""
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    return host not in ("localhost", "127.0.0.1", "::1")


def _py_type_to_json(tp: Any) -> dict[str, Any]:
    origin = typing.get_origin(tp)
    if origin is typing.Union:
        args = [a for a in typing.get_args(tp) if a is not type(None)]
        return _py_type_to_json(args[0]) if args else {"type": "string"}
    if tp is int:
        return {"type": "integer"}
    if tp is float:
        return {"type": "number"}
    if tp is bool:
        return {"type": "boolean"}
    if origin is list:
        return {"type": "array", "items": {"type": "string"}}
    return {"type": "string"}


def function_to_tool_schema(fn: Callable[..., Any]) -> dict[str, Any]:
    """Build an OpenAI-compatible JSON tool schema from a Python function signature and docstring."""
    sig = inspect.signature(fn)
    try:
        hints = get_type_hints(fn)
    except Exception:
        hints = {}
    properties: dict[str, Any] = {}
    required: list[str] = []
    for name, param in sig.parameters.items():
        tp = hints.get(name, str)
        properties[name] = _py_type_to_json(tp)
        if param.default is inspect.Parameter.empty:
            required.append(name)
    doc = inspect.getdoc(fn) or f"Execute {fn.__name__}."
    return {
        "type": "function",
        "function": {
            "name": fn.__name__,
            "description": doc.splitlines()[0][:512],
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
            },
        },
    }


def _msg_chars(msg: dict[str, Any]) -> int:
    total = len(str(msg.get("content") or ""))
    if msg.get("tool_calls"):
        total += len(json.dumps(msg["tool_calls"], default=str))
    return total


def _group_atomic_turns(messages: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Group assistant tool_calls with their subsequent tool responses so trimming never orphans tool calls."""
    groups: list[list[dict[str, Any]]] = []
    i = 0
    while i < len(messages):
        msg = messages[i]
        if msg.get("role") == "assistant" and msg.get("tool_calls"):
            group = [msg]
            j = i + 1
            while j < len(messages) and messages[j].get("role") == "tool":
                group.append(messages[j])
                j += 1
            groups.append(group)
            i = j
        else:
            groups.append([msg])
            i += 1
    return groups


def trim_conversation(
    messages: list[dict[str, Any]],
    max_keep: int = 28,
    max_chars: int = 28000,
    clip_single: int = 8000,
) -> list[dict[str, Any]]:
    """Trim older conversation turns while preserving atomic tool_call / tool_response groups."""
    if not messages:
        return []
    groups = _group_atomic_turns(messages)
    kept_groups: list[list[dict[str, Any]]] = []
    msg_count = 0
    char_count = 0

    for group in reversed(groups):
        g_msgs = len(group)
        g_chars = sum(min(_msg_chars(m), clip_single) for m in group)
        if kept_groups and (msg_count + g_msgs > max_keep or char_count + g_chars > max_chars):
            break
        kept_groups.append(group)
        msg_count += g_msgs
        char_count += g_chars

    kept_groups.reverse()
    out: list[dict[str, Any]] = []
    if len(kept_groups) < len(groups):
        out.append({"role": "user", "content": "[Earlier conversation history compacted.]"})

    for group in kept_groups:
        for m in group:
            copy_m = dict(m)
            content = copy_m.get("content")
            if isinstance(content, str) and len(content) > clip_single:
                copy_m["content"] = content[:clip_single] + "\n... [clipped]"
            out.append(copy_m)
    return out


@dataclass
class LLMResponse:
    content: str = ""
    reasoning: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    raw_message: dict[str, Any] = field(default_factory=dict)
    prompt_tokens: int = 0
    completion_tokens: int = 0


class LLMClient:
    """Clean HTTP client for Ollama & OpenAI-compatible chat + embeddings."""

    def __init__(self, config: MeridianConfig):
        self.config = config
        self._embed_warned = False

    def embed_texts(self, texts: list[str]) -> Optional[list[list[float]]]:
        if not self.config.embed_model or not texts:
            return None
        vectors: list[list[float]] = []
        try:
            endpoint_url = self.config.chat_base_url() if (self.config.provider == "openai_compat" and self.config.api_base_url) else self.config.ollama_url
            with httpx.Client(timeout=120.0, trust_env=_trust_env_for(endpoint_url)) as client:
                if self.config.provider == "openai_compat" and self.config.api_base_url:
                    headers = {
                        "Content-Type": "application/json",
                        "Authorization": f"Bearer {self.config.api_key or 'ollama'}",
                    }
                    for i in range(0, len(texts), 16):
                        batch = texts[i : i + 16]
                        resp = client.post(
                            f"{self.config.chat_base_url()}/embeddings",
                            headers=headers,
                            json={"model": self.config.embed_model, "input": batch},
                        )
                        resp.raise_for_status()
                        items = sorted(resp.json().get("data", []), key=lambda x: x.get("index", 0))
                        embs = [it.get("embedding") for it in items if it.get("embedding")]
                        if len(embs) != len(batch):
                            return None
                        vectors.extend(embs)
                    return vectors

                for i in range(0, len(texts), 16):
                    batch = texts[i : i + 16]
                    resp = client.post(
                        f"{self.config.ollama_url}/api/embed",
                        json={"model": self.config.embed_model, "input": batch},
                    )
                    resp.raise_for_status()
                    embs = resp.json().get("embeddings")
                    if not embs or len(embs) != len(batch):
                        return None
                    vectors.extend(embs)
            return vectors
        except Exception:
            self._embed_warned = True
            return None

    def chat(
        self,
        model: str,
        messages: list[dict[str, Any]],
        tools: Optional[list[dict[str, Any]]] = None,
        temperature: float = 0.2,
        max_tokens: int = 4096,
        disable_thinking: bool = False,
        on_token: Optional[Callable[[str], None]] = None,
        stop_event: Optional[threading.Event] = None,
    ) -> LLMResponse:
        url = f"{self.config.chat_base_url()}/chat/completions"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.config.api_key or 'ollama'}",
        }
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": bool(on_token is not None),
        }
        if tools:
            payload["tools"] = tools
        if disable_thinking and self.config.provider == "ollama":
            payload["think"] = False

        if not payload["stream"]:
            with httpx.Client(timeout=300.0, trust_env=_trust_env_for(url)) as client:
                resp = client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()
            msg = data["choices"][0]["message"]
            raw_content = msg.get("content") or ""
            reasoning = (msg.get("reasoning") or msg.get("reasoning_content") or "").strip()
            think_matches = THINK_RE.findall(raw_content)
            if think_matches and not reasoning:
                reasoning = "\n".join(m.strip("<>/think \n") for m in think_matches)
            clean_content = THINK_RE.sub("", raw_content)
            clean_content = re.sub(r"<think>.*\Z", "", clean_content, flags=re.S).strip()
            tcs = msg.get("tool_calls") or []
            usage = data.get("usage") or {}
            return LLMResponse(
                content=clean_content,
                reasoning=reasoning,
                tool_calls=tcs,
                raw_message={
                    "role": "assistant",
                    "content": clean_content,
                    **({"tool_calls": tcs} if tcs else {}),
                },
                prompt_tokens=int(usage.get("prompt_tokens") or 0),
                completion_tokens=int(usage.get("completion_tokens") or 0),
            )

        # Streaming SSE path
        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        tc_map: dict[int, dict[str, Any]] = {}
        stream_prompt_tok = 0
        stream_comp_tok = 0
        with httpx.Client(timeout=300.0, trust_env=_trust_env_for(url)) as client:
            with client.stream("POST", url, headers=headers, json=payload) as resp:
                resp.raise_for_status()
                for line in resp.iter_lines():
                    if stop_event and stop_event.is_set():
                        break
                    if not line or not line.startswith("data:"):
                        continue
                    chunk_str = line[5:].strip()
                    if chunk_str == "[DONE]":
                        break
                    try:
                        chunk = json.loads(chunk_str)
                    except Exception:
                        continue
                    if isinstance(chunk.get("usage"), dict):
                        stream_prompt_tok = int(chunk["usage"].get("prompt_tokens") or stream_prompt_tok)
                        stream_comp_tok = int(chunk["usage"].get("completion_tokens") or stream_comp_tok)
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}
                    if delta.get("reasoning") or delta.get("reasoning_content"):
                        reasoning_parts.append(delta.get("reasoning") or delta.get("reasoning_content"))
                    if delta.get("content"):
                        tok = delta["content"]
                        content_parts.append(tok)
                        if on_token:
                            on_token(tok)
                    for tc_delta in delta.get("tool_calls") or []:
                        idx = int(tc_delta.get("index", 0))
                        entry = tc_map.setdefault(
                            idx,
                            {
                                "id": tc_delta.get("id") or f"call_{idx}",
                                "type": "function",
                                "function": {"name": "", "arguments": ""},
                            },
                        )
                        if tc_delta.get("id"):
                            entry["id"] = tc_delta["id"]
                        fn = tc_delta.get("function") or {}
                        if fn.get("name"):
                            entry["function"]["name"] += fn["name"]
                        if fn.get("arguments"):
                            entry["function"]["arguments"] += fn["arguments"]

        raw_content = "".join(content_parts)
        reasoning = "".join(reasoning_parts).strip()
        think_matches = THINK_RE.findall(raw_content)
        if think_matches and not reasoning:
            reasoning = "\n".join(m.strip("<>/think \n") for m in think_matches)
        clean_content = THINK_RE.sub("", raw_content)
        clean_content = re.sub(r"<think>.*\Z", "", clean_content, flags=re.S).strip()
        tcs = [tc_map[k] for k in sorted(tc_map)]
        return LLMResponse(
            content=clean_content,
            reasoning=reasoning,
            tool_calls=tcs,
            raw_message={
                "role": "assistant",
                "content": clean_content,
                **({"tool_calls": tcs} if tcs else {}),
            },
            prompt_tokens=stream_prompt_tok,
            completion_tokens=stream_comp_tok,
        )

    def describe_image(self, image_bytes: bytes, question: str) -> str:
        import base64

        model = self.config.vision_model
        if not model:
            return "No vision model configured."
        b64 = base64.b64encode(image_bytes).decode("ascii")
        endpoint_url = self.config.chat_base_url() if (self.config.provider == "openai_compat" and self.config.api_base_url) else self.config.ollama_url
        with httpx.Client(timeout=180.0, trust_env=_trust_env_for(endpoint_url)) as client:
            if self.config.provider == "openai_compat" and self.config.api_base_url:
                headers = {
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {self.config.api_key or 'ollama'}",
                }
                resp = client.post(
                    f"{self.config.chat_base_url()}/chat/completions",
                    headers=headers,
                    json={
                        "model": model,
                        "messages": [
                            {
                                "role": "user",
                                "content": [
                                    {"type": "text", "text": question},
                                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
                                ],
                            }
                        ],
                    },
                )
                resp.raise_for_status()
                return (resp.json()["choices"][0]["message"].get("content") or "").strip()

            resp = client.post(
                f"{self.config.ollama_url}/api/chat",
                json={
                    "model": model,
                    "stream": False,
                    "messages": [{"role": "user", "content": question, "images": [b64]}],
                },
            )
            resp.raise_for_status()
            return (resp.json().get("message", {}).get("content") or "").strip()

    def list_local_models(self) -> list[dict[str, Any]]:
        try:
            endpoint_url = self.config.chat_base_url() if (self.config.provider == "openai_compat" and self.config.api_base_url) else self.config.ollama_url
            with httpx.Client(timeout=8.0, trust_env=_trust_env_for(endpoint_url)) as client:
                if self.config.provider == "openai_compat" and self.config.api_base_url:
                    headers = {"Authorization": f"Bearer {self.config.api_key or 'ollama'}"}
                    resp = client.get(f"{self.config.chat_base_url()}/models", headers=headers)
                    resp.raise_for_status()
                    return [{"name": m.get("id", "")} for m in resp.json().get("data", []) if m.get("id")]
                resp = client.get(f"{self.config.ollama_url}/api/tags")
                resp.raise_for_status()
                return resp.json().get("models", [])
        except Exception:
            return []

    def check_health(self) -> dict[str, Any]:
        models = self.list_local_models()
        installed = {m.get("name", "") for m in models if m.get("name")}

        def _has(name: str) -> bool:
            return name in installed or f"{name}:latest" in installed

        reachable = bool(models) or self._ping_endpoint()
        return {
            "provider": self.config.provider,
            "endpoint": self.config.chat_base_url(),
            "ollama_reachable": reachable,
            "reachable": reachable,
            "installed_models": sorted(installed),
            "roles": {
                "director": {"model": self.config.director.model, "installed": _has(self.config.director.model)},
                "engineer": {"model": self.config.engineer.model, "installed": _has(self.config.engineer.model)},
                "reviewer": {"model": self.config.reviewer.model, "installed": _has(self.config.reviewer.model)},
            },
            "embed_model": {"model": self.config.embed_model, "installed": _has(self.config.embed_model)},
            "vision_model": {"model": self.config.vision_model, "installed": _has(self.config.vision_model)},
        }

    def _ping_endpoint(self) -> bool:
        try:
            endpoint_url = self.config.chat_base_url() if (self.config.provider == "openai_compat" and self.config.api_base_url) else self.config.ollama_url
            with httpx.Client(timeout=5.0, trust_env=_trust_env_for(endpoint_url)) as client:
                if self.config.provider == "openai_compat" and self.config.api_base_url:
                    headers = {"Authorization": f"Bearer {self.config.api_key or 'ollama'}"}
                    r = client.get(f"{self.config.chat_base_url()}/models", headers=headers)
                    return r.status_code == 200
                r = client.get(f"{self.config.ollama_url}/api/tags")
                return r.status_code == 200
        except Exception:
            return False
