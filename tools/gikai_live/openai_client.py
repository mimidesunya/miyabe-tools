"""OpenAI の API（書き起こしと、JSON で答える問い合わせ）を標準ライブラリだけで呼ぶ。

キーは data/config.json の openai.apiKey から読み、表示も保存もしない（tools/hyoka/ai/openai_api.py と同じ）。
混雑（429）と一時的な失敗（5xx・接続の切れ）は、間を空けてやり直す。クレジット切れ（insufficient_quota）は
待っても直らないので、やり直さない。
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

API = "https://api.openai.com/v1"
RETRY_STATUS = {408, 409, 429, 500, 502, 503, 504}


class ApiError(RuntimeError):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


def load_key(config_path: Path) -> str:
    config = json.loads(Path(config_path).read_text(encoding="utf-8"))
    key = str(((config.get("openai") or {}).get("apiKey")) or "").strip()
    if not key:
        raise ValueError(f"OpenAI のキーが無い（{config_path} の openai.apiKey）")
    return key


def request(key: str, path: str, body: bytes, content_type: str, *, timeout: float = 300, retries: int = 4) -> dict:
    headers = {"Authorization": f"Bearer {key}", "Content-Type": content_type}
    delay = 5.0
    for attempt in range(retries + 1):
        req = urllib.request.Request(API + path, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", "replace")[:500]
            if error.code in RETRY_STATUS and attempt < retries and "insufficient_quota" not in detail:
                time.sleep(delay)
                delay = min(delay * 2, 120)
                continue
            raise ApiError(error.code, f"OpenAI POST {path}: HTTP {error.code}: {detail}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
            if attempt < retries:
                time.sleep(delay)
                delay = min(delay * 2, 120)
                continue
            raise ApiError(0, f"OpenAI POST {path}: {error}") from None
    raise RuntimeError("unreachable")


def multipart(fields: list[tuple[str, str]], files: list[tuple[str, str, str, bytes]]) -> tuple[bytes, str]:
    """（本体, Content-Type）。fields は（名前, 値）、files は（名前, ファイル名, 型, 中身）。"""
    boundary = uuid.uuid4().hex
    chunks: list[bytes] = []
    for name, value in fields:
        chunks.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode("utf-8"))
    for name, filename, content_type, content in files:
        chunks.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'
                      f"Content-Type: {content_type}\r\n\r\n".encode("utf-8") + content + b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def transcribe(key: str, audio: bytes, filename: str, content_type: str, *, model: str, prompt: str = "",
               keywords: list[str] | None = None, languages: list[str] | None = None, timeout: float = 300) -> dict:
    """POST /audio/transcriptions。答え（text・usage など）をそのまま返す。"""
    fields = [("model", model), ("response_format", "json")]
    fields += [("languages[]", code) for code in languages or []]
    if prompt:
        fields.append(("prompt", prompt))
    fields += [("keywords[]", word) for word in keywords or []]
    body, content = multipart(fields, [("file", filename, content_type, audio)])
    return request(key, "/audio/transcriptions", body, content, timeout=timeout)


def chat_json(key: str, *, model: str, system: str, user: str, schema: dict, name: str,
              reasoning_effort: str = "low", timeout: float = 600) -> tuple[dict, dict]:
    """Chat Completions に JSON の形を決めて問い、（答え, 使ったトークン）を返す。"""
    body = {
        "model": model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "response_format": {"type": "json_schema", "json_schema": {"name": name, "strict": True, "schema": schema}},
        "reasoning_effort": reasoning_effort,
    }
    data = request(key, "/chat/completions", json.dumps(body, ensure_ascii=False).encode("utf-8"), "application/json",
                   timeout=timeout)
    choice = data["choices"][0]
    if choice.get("finish_reason") not in (None, "stop"):
        raise ApiError(0, f"答えが途中で切れた（{choice.get('finish_reason')}）")
    return json.loads(choice["message"]["content"] or "{}"), data.get("usage") or {}
