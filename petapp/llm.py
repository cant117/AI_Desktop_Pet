"""AI 服務連線：支援 OpenAI 相容格式與 Claude 原生格式，含串流與工具呼叫。

對話內容使用中立格式：
  {"role": "user" | "assistant", "content": 文字 或 [區塊, ...]}
  區塊為 {"type": "text", "text": ...} 或 {"type": "image", "data": base64 JPEG}
"""

import json
from urllib.parse import urlparse

import requests

from .config import decrypt_key, direct_local, is_local
from .errors import Cancelled, LLMError
from .local_ai import is_builtin, server

ANTHROPIC_VERSION = "2026-10-21"
CONNECT_TIMEOUT = 10
READ_TIMEOUT = 90
LOCAL_READ_TIMEOUT = 240  # 本機模型第一次載入可能要一兩分鐘
MAX_TOOL_ROUNDS = 4
# 會先思考的模型，思考過程也算在輸出上限內，所以要多留空間
THINKING_HEADROOM = 2048

# 記住各模型不接受的參數，之後就不必每次都先失敗一次
_quirks: dict = {}


def _friendly_error(status: int, detail: str) -> str:
  hints = {
      401: "API 金鑰無效或未填寫",
      402: "帳戶餘額不足",
      403: "這把金鑰沒有使用權限",
      404: "找不到這個模型或網址，請檢查模型名稱與 Base URL",
      429: "請求太頻繁或額度已用完，請稍後再試",
  }
  hint = hints.get(status)
  if hint is None:
    hint = "AI 服務暫時無法使用" if status >= 500 else "AI 服務拒絕了這次請求"
  detail = " ".join(detail.split())[:200]
  return f"{hint}（{status}）" + (f"：{detail}" if detail else "")


def _error_detail(response) -> str:
  try:
    body = response.json()
  except ValueError:
    return response.text[:300]
  if isinstance(body, list) and body:
    body = body[0]
  error = body.get("error", body) if isinstance(body, dict) else body
  if isinstance(error, dict):
    return str(error.get("message") or error)
  return str(error)


class LLMClient:

  def __init__(self, profile: dict):
    self.kind = profile.get("kind", "openai")
    self.model = profile.get("model", "").strip()
    self.extra = dict(profile.get("extra") or {})
    self.api_key = decrypt_key(profile.get("api_key", ""))
    self.base_url = self._normalize_url(profile.get("base_url", ""))
    self._builtin = self.model if is_builtin(profile) else ""
    self._cancelled = False
    self._response = None

  def _normalize_url(self, url: str) -> str:
    url = direct_local(url.strip().rstrip("/"))
    for suffix in ("/chat/completions", "/messages"):
      if url.endswith(suffix):
        url = url[: -len(suffix)]
    if self.kind == "anthropic" and url and not url.endswith("/v1"):
      url += "/v1"
    return url

  def cancel(self) -> None:
    self._cancelled = True
    response = self._response
    if response is not None:
      response.close()

  # ----------------- 對外介面 -----------------
  def list_models(self) -> list:
    self._check_ready(need_model=False)
    response = self._http("GET", "/models")
    if response.status_code != 200:
      raise LLMError(_friendly_error(response.status_code, _error_detail(response)))
    try:
      items = response.json().get("data") or []
      return sorted(str(m["id"]).removeprefix("models/") for m in items)
    except (ValueError, KeyError, TypeError, AttributeError) as e:
      raise LLMError("這個網址回傳的不是模型列表，請檢查 Base URL") from e

  def chat(
      self,
      system: str,
      messages: list,
      max_tokens: int = 300,
      temperature: float = 0.7,
      tools: list = None,
      run_tool=None,
      on_text=None,
  ) -> str:
    """送出對話並回傳最終文字。on_text 會收到目前這一輪累積的文字。"""
    self._check_ready()
    wire = [self._encode_message(m) for m in messages]
    text = ""
    for round_index in range(MAX_TOOL_ROUNDS + 1):
      # 最後一輪不再執行工具，強制收尾，避免模型無限呼叫
      allow_tools = bool(tools and run_tool) and round_index < MAX_TOOL_ROUNDS
      turn = self._complete(
          system, wire, max_tokens, temperature, tools, allow_tools, on_text
      )
      text = turn["text"] or text
      if not turn["calls"] or not allow_tools:
        break
      wire.extend(self._encode_tool_round(turn, run_tool))
    return text

  def warm_up(self, system: str, tools: list) -> None:
    """讓內建大腦先載入並讀完固定的提示，之後第一句話才不用等。"""
    wire = [{"role": "user", "content": "嗨"}]
    response = self._http(
        "POST", "/chat/completions", self._build_payload(system, wire, 1, 0, tools, True)
    )
    self._response = response
    try:
      for _ in response.iter_content(4096):
        pass
    except (OSError, AttributeError, ValueError) as e:
      raise Cancelled() from e
    finally:
      self._response = None
      response.close()

  # ----------------- 請求 -----------------
  def _check_ready(self, need_model: bool = True) -> None:
    if not self.base_url:
      raise LLMError("還沒有填寫 API 網址（Base URL）")
    if urlparse(self.base_url).scheme not in ("http", "https"):
      raise LLMError("API 網址必須以 http:// 或 https:// 開頭")
    if need_model and not self.model:
      raise LLMError("還沒有選擇模型")
    if not self.api_key and not is_local(self.base_url):
      raise LLMError("還沒有設定 API 金鑰")

  def _headers(self) -> dict:
    headers = {"Content-Type": "application/json"}
    if self.kind == "anthropic":
      headers["anthropic-version"] = ANTHROPIC_VERSION
      if self.api_key:
        headers["x-api-key"] = self.api_key
    elif self.api_key:
      headers["Authorization"] = f"Bearer {self.api_key}"
    return headers

  def _http(self, method: str, path: str, payload: dict = None):
    if self._cancelled:
      raise Cancelled()
    if self._builtin:  # 第一次使用時會等模型載入
      self.base_url, self.api_key = server.ensure(self._builtin, lambda: self._cancelled)
    try:
      return requests.request(
          method,
          self.base_url + path,
          headers=self._headers(),
          json=payload,
          stream=payload is not None,
          timeout=(
              CONNECT_TIMEOUT,
              LOCAL_READ_TIMEOUT if is_local(self.base_url) else READ_TIMEOUT,
          ),
          allow_redirects=False,  # 不讓金鑰跟著轉址送到別的主機
      )
    except requests.exceptions.ConnectionError as e:
      if self._builtin:
        raise LLMError("內建大腦中斷了，請再試一次") from e
      if is_local(self.base_url):
        raise LLMError("連不上本機的 AI 服務，請確認 Ollama 已經啟動") from e
      raise LLMError("連不上 AI 服務，請檢查網路與 API 網址") from e
    except requests.exceptions.Timeout as e:
      raise LLMError("AI 服務太久沒有回應") from e
    except (requests.exceptions.RequestException, UnicodeError) as e:
      raise LLMError(f"連線失敗：{type(e).__name__}") from e

  def _build_payload(
      self, system, wire, max_tokens, temperature, tools, allow_tools
  ) -> dict:
    if self.kind == "anthropic":
      payload = {
          "model": self.model,
          "system": system,
          "messages": wire,
          "max_tokens": max_tokens + THINKING_HEADROOM,
          "stream": True,
      }
      if tools:
        payload["tools"] = [
            {
                "name": t["name"],
                "description": t["description"],
                "input_schema": t["parameters"],
            }
            for t in tools
        ]
        if not allow_tools:
          payload["tool_choice"] = {"type": "none"}
    else:
      payload = {
          "model": self.model,
          "messages": [{"role": "system", "content": system}] + wire,
          "max_tokens": max_tokens,
          "temperature": temperature,
          "stream": True,
      }
      if tools:
        payload["tools"] = [{"type": "function", "function": t} for t in tools]
        if not allow_tools:
          payload["tool_choice"] = "none"
    payload.update(self.extra)
    return payload

  def _apply_quirks(self, payload: dict) -> dict:
    quirks = _quirks.get((self.base_url, self.model), set())
    payload = {k: v for k, v in payload.items() if k not in quirks}
    if "tools" in quirks:
      payload.pop("tool_choice", None)
    if "max_tokens" in quirks:
      payload["max_completion_tokens"] = self._limit
    return payload

  def _learn_quirk(self, detail: str, payload: dict) -> bool:
    """從 400 錯誤訊息找出不支援的參數，回傳是否值得重試。"""
    message = detail.lower()
    quirks = _quirks.setdefault((self.base_url, self.model), set())
    candidates = []
    if "max_completion_tokens" in message:
      candidates.append("max_tokens")
    candidates.append("temperature")
    candidates.extend(self.extra)
    if "tool" in message and "support" in message:
      candidates.append("tools")
    for name in candidates:
      if name in payload and name not in quirks:
        if name in ("max_tokens", "tools") or name.lower() in message:
          quirks.add(name)
          return True
    return False

  def _complete(
      self, system, wire, max_tokens, temperature, tools, allow_tools, on_text
  ) -> dict:
    limit = max_tokens
    while True:
      turn = self._request(
          self._build_payload(system, wire, limit, temperature, tools, allow_tools),
          on_text,
      )
      # 思考過程把額度用光、沒有留下任何回覆：放寬上限再試一次
      if turn["truncated"] and not turn["text"].strip() and limit == max_tokens:
        limit = max_tokens + THINKING_HEADROOM
        continue
      if turn["truncated"]:
        turn["calls"] = []  # 被截斷的工具參數不完整，不能執行
        if not turn["text"].strip():
          raise LLMError("模型只有思考、沒有給出回覆，請換模型或調高回覆長度")
      return turn

  def _request(self, payload: dict, on_text) -> dict:
    path = "/messages" if self.kind == "anthropic" else "/chat/completions"
    self._limit = payload.get("max_tokens")
    for _ in range(5):
      body = self._apply_quirks(payload)
      response = self._http("POST", path, body)
      self._response = response
      try:
        if response.status_code == 200:
          if self.kind == "anthropic":
            return self._read_anthropic(response, on_text)
          return self._read_openai(response, on_text)
        detail = _error_detail(response)
        if response.status_code in (400, 422) and self._learn_quirk(detail, body):
          continue
        raise LLMError(_friendly_error(response.status_code, detail))
      except (OSError, AttributeError, KeyError, TypeError, ValueError) as e:
        # cancel() 從另一個執行緒關閉連線時，讀取端會丟出各種例外
        if self._cancelled:
          raise Cancelled() from e
        if isinstance(e, OSError):  # requests 的例外都屬於 OSError
          raise LLMError("回覆到一半時連線中斷") from e
        raise LLMError("AI 服務回傳了看不懂的內容") from e
      finally:
        self._response = None
        response.close()
        if self._builtin:
          server.touch()
    raise LLMError("這個模型不接受目前的參數設定")

  # ----------------- 解析串流 -----------------
  def _events(self, response):
    for raw in response.iter_lines(chunk_size=1):
      if self._cancelled:
        raise Cancelled()
      if not raw.startswith(b"data:"):
        continue
      data = raw[5:].strip()
      if data == b"[DONE]":
        return
      try:
        event = json.loads(data)
      except ValueError:
        continue
      error = event.get("error")
      if error:
        message = error.get("message") if isinstance(error, dict) else error
        raise LLMError(f"AI 服務中途發生錯誤：{str(message)[:200]}")
      yield event

  def _read_openai(self, response, on_text) -> dict:
    text, calls, finish, received = "", {}, None, False
    for event in self._events(response):
      received = True
      for choice in event.get("choices") or []:
        finish = choice.get("finish_reason") or finish
        delta = choice.get("delta") or {}
        if delta.get("content"):
          text += delta["content"]
          if on_text:
            on_text(text)
        for part in delta.get("tool_calls") or []:
          # 有些服務不給 index，改用順序判斷
          index = part.get("index")
          if index is None:
            index = len(calls) if part.get("id") else max(len(calls) - 1, 0)
          call = calls.setdefault(index, {"raw": {}, "args": ""})
          function = part.get("function") or {}
          for key, value in part.items():
            # 保留服務商的附加欄位（例如 Gemini 的簽章），下一輪要原樣送回
            if key not in ("function", "index") and value:
              call["raw"][key] = value
          if function.get("name"):
            call["name"] = function["name"]
          arguments = function.get("arguments")
          if isinstance(arguments, dict):
            arguments = json.dumps(arguments, ensure_ascii=False)
          call["args"] += arguments or ""
    if not received:
      raise LLMError("AI 服務沒有回傳串流內容，請檢查 Base URL")
    ordered = [c for _, c in sorted(calls.items()) if c.get("name")]
    for i, call in enumerate(ordered):
      call["id"] = call["raw"].get("id") or f"call_{i}"
    return {
        "text": text,
        "calls": ordered,
        "truncated": finish == "length",
        "blocks": None,
    }

  def _read_anthropic(self, response, on_text) -> dict:
    blocks, partial, stop, text = {}, {}, None, ""
    for event in self._events(response):
      kind = event.get("type")
      if kind == "content_block_start":
        blocks[event["index"]] = dict(event["content_block"])
        partial[event["index"]] = ""
      elif kind == "content_block_delta":
        block, delta = blocks[event["index"]], event["delta"]
        if delta["type"] == "text_delta":
          block["text"] = block.get("text", "") + delta["text"]
          text += delta["text"]
          if on_text:
            on_text(text)
        elif delta["type"] == "input_json_delta":
          partial[event["index"]] += delta["partial_json"]
        elif delta["type"] == "thinking_delta":
          block["thinking"] = block.get("thinking", "") + delta["thinking"]
        elif delta["type"] == "signature_delta":
          block["signature"] = delta["signature"]
      elif kind == "message_delta":
        stop = event["delta"].get("stop_reason") or stop
    if stop == "refusal" and not text:
      raise LLMError("模型婉拒了這個請求，換個說法試試看")

    calls, ordered = [], []
    for index in sorted(blocks):
      block = blocks[index]
      if block["type"] == "tool_use":
        block["input"] = _parse_args(partial[index])
        calls.append({
            "id": block["id"],
            "name": block["name"],
            "args": partial[index],
        })
      if block["type"] == "text" and not block.get("text"):
        continue  # API 不接受空白文字區塊
      ordered.append(block)
    return {
        "text": text,
        "calls": calls if stop == "tool_use" else [],
        "truncated": stop == "max_tokens",
        "blocks": ordered,
    }

  # ----------------- 格式轉換 -----------------
  def _encode_message(self, message: dict) -> dict:
    content = message["content"]
    if isinstance(content, str):
      return {"role": message["role"], "content": content}
    parts = []
    for part in content:
      if part["type"] == "text":
        parts.append({"type": "text", "text": part["text"]})
      elif self.kind == "anthropic":
        parts.append({
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": "image/jpeg",
                "data": part["data"],
            },
        })
      else:
        parts.append({
            "type": "image_url",
            "image_url": {"url": "data:image/jpeg;base64," + part["data"]},
        })
    return {"role": message["role"], "content": parts}

  def _encode_tool_round(self, turn: dict, run_tool) -> list:
    results = []
    for call in turn["calls"]:
      if self._cancelled:
        raise Cancelled()
      results.append((call, str(run_tool(call["name"], _parse_args(call["args"])))))

    if self.kind == "anthropic":
      # 思考區塊帶有簽章，必須原封不動送回
      return [
          {"role": "assistant", "content": turn["blocks"]},
          {
              "role": "user",
              "content": [
                  {
                      "type": "tool_result",
                      "tool_use_id": call["id"],
                      "content": result,
                  }
                  for call, result in results
              ],
          },
      ]
    assistant = {
        "role": "assistant",
        "content": turn["text"] or None,
        "tool_calls": [
            {
                **call["raw"],
                "id": call["id"],
                "type": "function",
                "function": {
                    "name": call["name"],
                    "arguments": call["args"] or "{}",
                },
            }
            for call, _ in results
        ],
    }
    return [assistant] + [
        {"role": "tool", "tool_call_id": call["id"], "content": result}
        for call, result in results
    ]


def _parse_args(raw: str) -> dict:
  try:
    value = json.loads(raw or "{}")
  except ValueError:
    return {}
  return value if isinstance(value, dict) else {}
