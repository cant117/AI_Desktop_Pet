"""AI 服務連線：支援 OpenAI 相容格式、Claude 與 Ollama 原生格式，含串流與工具呼叫。

對話內容使用中立格式：
  {"role": "user" | "assistant", "content": 文字 或 [區塊, ...]}
  區塊為 {"type": "text", "text": ...} 或 {"type": "image", "data": base64 JPEG}

Ollama 走原生介面：相容介面不能指定對話長度，預設只有 4096，超過時會默默丟掉人設和記憶。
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
OLLAMA_PORT = 11434
OLLAMA_CONTEXTS = (8192, 16384, 32768)  # 挑裝得下的最小值，越大越吃顯示卡記憶體
OLLAMA_KEEP_ALIVE = "15m"  # 聊天中間停一下，不用重新載入模型
RECALL_TIMEOUT = 4
JAPANESE = (
    "把使用者給的一句台詞翻成自然、口語的日文，保留說話者的語氣。「主人」翻成「ご主人様」。"
    "原文有「喵」的地方才加「にゃ」，沒有就不要加。人名照中文發音寫成片假名，例如「曉妤」寫成「シャオユー」，"
    "不要換成別的名字。只輸出日文，不要加引號、說明、括號或羅馬拼音。"
)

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


def is_ollama(profile) -> bool:
  if not profile or profile.get("kind", "openai") != "openai":
    return False
  url = profile.get("base_url", "").strip()
  try:
    return is_local(url) and urlparse(url).port == OLLAMA_PORT
  except ValueError:
    return False


def runs_locally(profile) -> bool:
  """模型在這台電腦上執行：提示的開頭不變就不用重讀，也需要先載入。"""
  return is_builtin(profile) or is_ollama(profile)


class LLMClient:

  def __init__(self, profile: dict):
    self.kind = "ollama" if is_ollama(profile) else profile.get("kind", "openai")
    self.model = profile.get("model", "").strip()
    self.extra = dict(profile.get("extra") or {})
    self.api_key = decrypt_key(profile.get("api_key", ""))
    self.base_url = self._normalize_url(profile.get("base_url", ""))
    self._builtin = self.model if is_builtin(profile) else ""
    self._local = runs_locally(profile)
    self._cancelled = False
    self._response = None
    self._short = False

  def _normalize_url(self, url: str) -> str:
    url = direct_local(url.strip().rstrip("/"))
    for suffix in ("/chat/completions", "/messages"):
      if url.endswith(suffix):
        url = url[: -len(suffix)]
    if self.kind == "anthropic" and url and not url.endswith("/v1"):
      url += "/v1"
    if self.kind == "ollama":
      url = url.removesuffix("/v1")
    return url

  @property
  def _chat_path(self) -> str:
    return {"anthropic": "/messages", "ollama": "/api/chat"}.get(self.kind, "/chat/completions")

  def cancel(self) -> None:
    self._cancelled = True
    response = self._response
    if response is not None:
      response.close()

  # ----------------- 對外介面 -----------------
  def list_models(self) -> list:
    self._check_ready(need_model=False)
    response = self._http("GET", "/v1/models" if self.kind == "ollama" else "/models")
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

  def pick_tools(self, system: str, text: str, tools: list) -> list:
    """只問這句話該用哪些工具，回傳 [(名稱, 參數), ...]。"""
    self._check_ready()
    wire = [{"role": "user", "content": text}]
    turn = self._complete(system, wire, 200, 0, tools, True, None)
    return [(call["name"], _parse_args(call["args"])) for call in turn["calls"]]

  def match_chat_context(self, system: str, messages: list, max_tokens: int, tools) -> None:
    """短請求也沿用正式聊天預估的上下文大小，避免 Ollama 來回調整配置。"""
    if self.kind == "ollama":
      chat = self._ollama_payload(system, messages, max_tokens, 0, tools)
      self.extra["options"] = {**(self.extra.get("options") or {}), "num_ctx": chat["options"]["num_ctx"]}

  def keywords(self, query: str) -> str:
    system = "把問題改寫成日記可能出現的六到十個繁體中文關鍵詞，包含同義詞、下位詞、相關動作。只列詞，用頓號分隔，不回答問題。"
    return self._short_request(system, query[:240], 40)

  def pick_diary(self, query: str, listing: str) -> str:
    if not self._local:
      raise LLMError("只允許本機模型挑選日記")
    system = (
        "你負責從日記清單裡找出和問題有關的項目。問題裡的「我」就是日記裡的主人。"
        "用詞不一定相同，要看意思，例如問「交通工具」，「買了機車」就有關。"
        "只輸出最有關的編號，最多 3 個，用逗號分隔。完全沒有相關的就輸出 0。"
    )
    return self._short_request(system, f"日記清單：\n{listing}\n\n問題：{query}\n有關的編號：", 16)

  def to_japanese(self, text: str, name: str = "") -> str:
    """把一句台詞翻成日文，給日文語音用。主回覆還在寫的時候也會呼叫，所以用一般的等待時間。"""
    self._check_ready()
    # 只說「說話的人叫曉妤」的話，模型會在沒提到名字的句子前面加上「シャオユー、」
    system = JAPANESE + (f"說話的人叫「{name}」，原文有這個名字才翻出來，沒有就不要加。" if name else "")
    wire = [{"role": "user", "content": text[:200]}]
    return self._request(self._build_payload(system, wire, 160, 0.3, None, False), None)["text"]

  def _short_request(self, system: str, text: str, limit: int) -> str:
    self._check_ready()
    wire = [{"role": "user", "content": text}]
    body = self._build_payload(system, wire, limit, 0, None, False)
    if self.kind == "ollama":
      body["options"].update(num_predict=limit, temperature=0)
    else:
      body.update(max_tokens=limit, temperature=0)
    self._short = True
    try:
      return self._request(body, None)["text"]
    finally:
      self._short = False

  def warm_up(self, system: str, tools: list) -> None:
    """讓本機的模型先載入並讀完固定的提示，之後第一句話才不用等。"""
    wire = [{"role": "user", "content": "嗨"}]
    response = self._http(
        "POST", self._chat_path, self._build_payload(system, wire, 1, 0, tools, True)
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
          timeout=RECALL_TIMEOUT if self._short else (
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
    elif self.kind == "ollama":
      return self._ollama_payload(
          system, wire, max_tokens, temperature, tools if allow_tools else None
      )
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

  def _ollama_payload(self, system, wire, max_tokens, temperature, tools) -> dict:
    messages = [{"role": "system", "content": system}] + wire
    # 中文大約一個字一個 token，圖片另外估
    size = max_tokens + len(json.dumps(tools or [], ensure_ascii=False)) // 3 + sum(
        len(m.get("content") or "") + 1500 * len(m.get("images") or []) for m in messages
    )
    extra = dict(self.extra)
    effort = extra.pop("reasoning_effort", None)
    payload = {
        "model": self.model,
        "messages": messages,
        "stream": True,
        "keep_alive": OLLAMA_KEEP_ALIVE,
        **extra,
        "options": {
            "num_ctx": next((c for c in OLLAMA_CONTEXTS if c >= size), OLLAMA_CONTEXTS[-1]),
            "num_predict": max_tokens,
            "temperature": temperature,
            "top_p": 0.8,  # Ollama 的預設值比較寬，小模型容易混進外文
            "top_k": 20,
            **(extra.get("options") or {}),
        },
    }
    if effort:
      payload.setdefault("think", False if effort == "none" else effort)
    if tools:
      payload["tools"] = [{"type": "function", "function": t} for t in tools]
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
    self._limit = payload.get("max_tokens")
    shown = []

    def show(text):
      shown.append(True)
      if on_text:
        on_text(text)

    for _ in range(1 if self._short else 5):
      body = self._apply_quirks(payload)
      response = self._http("POST", self._chat_path, body)
      self._response = response
      try:
        if response.status_code == 200:
          if self.kind == "anthropic":
            return self._read_anthropic(response, on_text and show)
          if self.kind == "ollama":
            return self._read_ollama(response, on_text and show)
          return self._read_openai(response, on_text and show)
        detail = _error_detail(response)
        if not self._short and response.status_code in (400, 422) and self._learn_quirk(detail, body):
          continue
        raise LLMError(_friendly_error(response.status_code, detail))
      except LLMError as e:
        if "repeat limit" not in str(e):
          raise
        # Ollama 發現模型一直重複同一個字就會中斷，重新寫一次通常就好了
      except (OSError, AttributeError, KeyError, TypeError, ValueError) as e:
        # cancel() 從另一個執行緒關閉連線時，讀取端會丟出各種例外
        if self._cancelled:
          raise Cancelled() from e
        if isinstance(e, OSError):  # requests 的例外都屬於 OSError
          if self._builtin and server.crashed() and not shown:
            continue  # 還沒說出任何字，重新啟動後再回答一次
          raise LLMError("回覆到一半時連線中斷") from e
        raise LLMError("AI 服務回傳了看不懂的內容") from e
      finally:
        self._response = None
        response.close()
        if self._builtin:
          server.touch()
    raise LLMError("模型一直沒辦法好好回答，請再試一次或換一個模型")

  # ----------------- 解析串流 -----------------
  def _events(self, response):
    for raw in response.iter_lines(chunk_size=1):
      if self._cancelled:
        raise Cancelled()
      if self.kind == "ollama":
        data = raw.strip()  # 每行就是一個 JSON，沒有 data: 開頭
      elif raw.startswith(b"data:"):
        data = raw[5:].strip()
      else:
        continue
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

  def _read_ollama(self, response, on_text) -> dict:
    text, calls, finish, received = "", [], None, False
    for event in self._events(response):
      received = True
      message = event.get("message") or {}
      if message.get("content"):
        text += message["content"]
        if on_text:
          on_text(text)
      for part in message.get("tool_calls") or []:
        function = part.get("function") or {}
        if function.get("name"):
          arguments = json.dumps(function.get("arguments") or {}, ensure_ascii=False)
          calls.append({"raw": part, "name": function["name"], "args": arguments})
      finish = event.get("done_reason") or finish
    if not received:
      raise LLMError("Ollama 沒有回傳內容，請檢查 Base URL")
    return {"text": text, "calls": calls, "truncated": finish == "length", "blocks": None}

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
    if self.kind == "ollama":
      return {
          "role": message["role"],
          "content": "\n".join(p["text"] for p in content if p["type"] == "text"),
          "images": [p["data"] for p in content if p["type"] == "image"],
      }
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
    if self.kind == "ollama":
      return [{
          "role": "assistant",
          "content": turn["text"],
          "tool_calls": [call["raw"] for call, _ in results],
      }] + [
          {"role": "tool", "tool_name": call["name"], "content": result}
          for call, result in results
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
