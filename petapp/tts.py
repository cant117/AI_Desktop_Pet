"""雲端配音服務：搜尋音色、匯入音色、把文字變成聲音。

每種服務都有三件事：search 找音色、resolve 由 ID 或網址找到音色、synthesize 合成。
音色資料統一為 {"voice", "name", "detail", "sample"}；ElevenLabs 音色庫另有 "owner"。
"""

import asyncio
from concurrent.futures import ThreadPoolExecutor
import re
import threading
from urllib.parse import parse_qs, quote, urlparse
import wave

import edge_tts
import requests

from . import local_voice, sovits, voicevox
from .config import LOCAL_SERVICE, LOCAL_VOICE, decrypt_key, direct_local, is_local, new_id
from .errors import LLMError

PROVIDERS = {
    "fish": {
        "label": "Fish Audio（音色最多，有免費模型）",
        "name": "Fish Audio",
        "base_url": "https://api.fish.audio",
        "models": ["s3-pro-free", "s3-pro", "s2.1-pro"],
    },
    "elevenlabs": {
        "label": "ElevenLabs",
        "name": "ElevenLabs",
        "base_url": "https://api.elevenlabs.io",
        "models": ["eleven_flash_v2_5", "eleven_v4_turbo", "eleven_v4", "eleven_multilingual_v2"],
    },
    "minimax": {
        "label": "MiniMax",
        "name": "MiniMax",
        "base_url": "https://api.minimax.io",
        "models": ["speech-2.8-turbo", "speech-2.8-hd", "speech-2.6-turbo"],
    },
    "siliconflow": {
        "label": "SiliconFlow 硅基流動",
        "name": "SiliconFlow",
        "base_url": "https://api.siliconflow.cn/v1",
        "models": ["FunAudioLLM/CosyVoice2-0.5B"],
    },
    "gptsovits": {
        "label": "GPT-SoVITS（自己電腦上架好的）",
        "name": "GPT-SoVITS",
        "base_url": "http://127.0.0.1:9880",
        "models": [],
    },
    "openai": {
        "label": "其他（OpenAI 相容格式，含本機服務）",
        "name": "自訂配音",
        "base_url": "",
        "models": [],
    },
}
EDGE = "edge"  # 微軟免費音色，不需要新增服務
EDGE_NAME = "微軟（免費）"

SAMPLED = ("gptsovits", LOCAL_VOICE)  # 這兩種在自己的電腦上，照著一段錄音配音
ON_THIS_PC = SAMPLED + ("voicevox",)  # 在自己電腦上配音，失敗時不能沒說一聲就改傳給微軟
LANGUAGES = {"zh": "中文", "en": "英文", "ja": "日文", "ko": "韓文", "yue": "粵語"}

MAX_AUDIO = 20 * 1024 * 1024
TIMEOUT = (10, 60)
SILICONFLOW_VOICES = {
    "anna": "沉穩女聲", "bella": "激情女聲", "claire": "溫柔女聲", "diana": "歡快女聲",
    "alex": "沉穩男聲", "benjamin": "低沉男聲", "charles": "磁性男聲", "david": "歡快男聲",
}
# 推薦的中文角色音色。都是上傳者用文字描述設計出來的聲音，不是複製真人
FISH_PICKS = {
    "c681a1f17b0c41beb5aebda74a945e1b": "傲嬌貓娘",
    "ea437b6605914c81807f17d87f9fe742": "傲嬌大小姐",
    "f955c24eedf74ea9bc83a7396f85e353": "愛搞笑的台灣女生",
    "ddbd9f75ac43428ab5b759efe5509389": "有點嗲的台灣女生",
    "f97cb0419cd54a97848bd8143316fd92": "慵懶的睡前陪伴",
    "fe1a671f15bc45dd809f69cb8b001140": "愛吐槽的疲憊上班族",
}
FISH_SOURCES = {"voice_design": "原創設計", "licensed": "已授權", "pvc": "本人上傳"}
ADULT_TAGS = {"sexy", "seductive", "arousing", "alluring"}
TAGS = {
    "female": "女聲", "male": "男聲", "young": "年輕", "middle-aged": "中年", "old": "年長",
    "character-voice": "角色感", "anime": "動漫", "conversational": "聊天", "narration": "旁白",
    "warm": "溫暖", "soft": "柔和", "gentle": "溫柔", "sweet": "甜美", "bright": "明亮",
    "calm": "平靜", "playful": "俏皮", "energetic": "有活力", "cheerful": "開朗",
    "expressive": "情緒豐富", "smooth": "滑順", "clear": "清晰", "husky": "沙啞",
    "breathy": "氣音", "deep": "低沉", "confident": "自信", "friendly": "親切",
    "professional": "專業", "educational": "教學", "entertainment": "娛樂",
    "social-media": "短影音", "relaxed": "放鬆",
}
FEWEST = 1.0  # 每秒連一個字都不到，就不可能是錄音的完整內容
GENDERS = {"female": "女聲", "male": "男聲", "neutral": "中性"}


class TTSError(Exception):
  """可以直接顯示給使用者看的錯誤。"""


def new_service(kind: str) -> dict:
  preset = PROVIDERS[kind]
  return {
      "id": new_id(),
      "name": preset["name"],
      "kind": kind,
      "base_url": preset["base_url"],
      "model": next(iter(preset["models"]), ""),
      "api_key": "",
  }


def service_name(services: list, service_id: str) -> str:
  if service_id == EDGE:
    return EDGE_NAME
  if service_id == LOCAL_VOICE:
    return LOCAL_SERVICE["name"]
  return next((s["name"] for s in services if s["id"] == service_id), "")


# ----------------- 連線 -----------------
def _reason(response) -> str:
  try:
    body = response.json()
  except ValueError:
    return ""
  if not isinstance(body, dict):
    return ""
  detail = body.get("detail") or body.get("error") or body.get("message") or ""
  if isinstance(detail, dict):
    detail = detail.get("message") or detail.get("status") or ""
  if body.get("Exception"):  # GPT-SoVITS 把真正的原因放在這裡
    detail = f"{detail}：{body['Exception']}"
  return str(detail)[:160]


def _request(service: dict, method: str, path: str, **kwargs):
  base = direct_local(service["base_url"].strip().rstrip("/"))
  if not base.startswith(("https://", "http://")):
    raise TTSError("Base URL 要以 https:// 開頭")
  headers = kwargs.pop("headers", {})
  key = decrypt_key(service["api_key"])
  if key:
    if service["kind"] == "elevenlabs":
      headers["xi-api-key"] = key
    else:
      headers["Authorization"] = f"Bearer {key}"
  try:
    # 不跟隨轉址，避免金鑰被帶到別的網站
    response = requests.request(
        method, base + path, headers=headers, timeout=TIMEOUT, allow_redirects=False, **kwargs
    )
  except requests.Timeout as e:
    raise TTSError(f"{service['name']} 太久沒有回應") from e
  except requests.RequestException as e:
    if service["kind"] == "gptsovits":
      raise TTSError("GPT-SoVITS 中斷了，顯示卡的記憶體可能不夠。下一句會再試一次") from e
    hint = "，請確認本機服務已啟動" if is_local(base) else "，請檢查網路與 Base URL"
    raise TTSError(f"連不上 {service['name']}{hint}") from e
  if response.status_code == 200:
    return response
  hints = {
      401: "API 金鑰無效或未填寫",
      402: "餘額不足，或這個方案不能使用這個音色",
      403: "這把金鑰沒有使用權限",
      404: "找不到這個音色或網址",
      429: "請求太頻繁或額度已用完",
  }
  if service["kind"] == "gptsovits":
    hints = {404: "網址不對，要啟動的是 api_v2.py", 400: "合成失敗"}
  hint = hints.get(response.status_code, f"服務回傳錯誤 {response.status_code}")
  reason = _reason(response)
  if "prompt_text cannot be empty" in reason:
    raise TTSError("你的 GPT-SoVITS 用的是 v3 或 v4 模型，一定要填錄音說了什麼。請到「語音」按「修改內容」，一字不漏打出來")
  raise TTSError(f"{service['name']}：{hint}" + (f"（{reason}）" if reason else ""))


def _json(service: dict, method: str, path: str, **kwargs) -> dict:
  try:
    data = _request(service, method, path, **kwargs).json()
  except ValueError as e:
    raise TTSError(f"{service['name']} 回傳了看不懂的內容，請檢查 Base URL") from e
  if service["kind"] == "minimax":  # MiniMax 出錯時 HTTP 狀態仍是 200
    status = data.get("base_resp") or {}
    code = status.get("status_code", 0)
    if code:
      hints = {1002: "請求太頻繁", 1004: "API 金鑰無效", 1008: "餘額不足", 1039: "請求太頻繁"}
      raise TTSError(f"MiniMax：{hints.get(code) or status.get('status_msg') or code}")
  return data


def _need_key(service: dict) -> None:
  if not decrypt_key(service["api_key"]) and not is_local(service["base_url"]):
    raise TTSError(f"請先填寫 {service['name']} 的 API 金鑰")


# ----------------- 合成 -----------------
def parallel_limit(service: dict) -> int:
  """同時合成幾句。Fish Audio 免費帳號可以同時 5 個請求，其他服務保守一點。"""
  if service["kind"] in ON_THIS_PC:
    return 1  # 自己的電腦一次念一句最快
  return 4 if service["kind"] == "fish" else 2


def supports_speed(service: dict) -> bool:
  """Fish Audio 的免費模型不能調語速，帶著語速參數會被拒絕（錯誤 400）。本機配音的模型也沒有語速。"""
  return service["kind"] != LOCAL_VOICE and not (
      service["kind"] == "fish" and service["model"].endswith("-free")
  )


def synthesize(service: dict, voice: str, text: str, rate: int, sample: dict = None) -> bytes:
  """rate 是語速的百分比變化，例如 10 代表快 10%。sample 是用錄音做的音色才有的錄音資料。"""
  if service["kind"] == "voicevox":
    try:
      return voicevox.synthesize(int(voice), text, 1 + rate / 100, service.get("folder", ""))
    except LLMError as e:
      raise TTSError(str(e)) from e
  if service["kind"] in SAMPLED:
    if not sample:
      raise TTSError("這個音色沒有錄音，請用「用錄音做音色」重新加入")
    return _from_sample(service, sample, text, max(0.5, min(2.0, 1 + rate / 100)))
  _need_key(service)
  kind, model = service["kind"], service["model"]
  speed = 1 + rate / 100

  def limit(low, high):
    return round(max(low, min(high, speed)), 2)

  if kind == "fish":
    body = {"text": text, "reference_id": voice, "format": "mp3"}
    if supports_speed(service):
      body["prosody"] = {"speed": limit(0.5, 2.0)}
    audio = _request(service, "POST", "/v1/tts", headers={"model": model}, json=body).content
  elif kind == "elevenlabs":
    audio = _request(
        service, "POST", f"/v1/text-to-speech/{quote(voice, safe='')}",
        params={"output_format": "mp3_44100_128"},
        json={"text": text, "model_id": model, "voice_settings": {"speed": limit(0.7, 1.2)}},
    ).content
  elif kind == "minimax":
    data = _json(service, "POST", "/v1/t2a_v2", json={
        "model": model,
        "text": text,
        "stream": False,
        "output_format": "hex",
        "language_boost": "auto",
        "voice_setting": {"voice_id": voice, "speed": limit(0.5, 2.0), "vol": 1, "pitch": 0},
        "audio_setting": {"format": "mp3", "sample_rate": 32000, "bitrate": 128000, "channel": 1},
    })
    try:
      audio = bytes.fromhex((data.get("data") or {}).get("audio") or "")
    except ValueError as e:
      raise TTSError("MiniMax 回傳的聲音內容損壞") from e
  else:
    audio = _request(service, "POST", "/audio/speech", json={
        "model": model,
        "input": text,
        "voice": voice,
        "response_format": "mp3",
        "speed": limit(0.25, 4.0),
    }).content
  if not audio:
    raise TTSError(f"{service['name']} 沒有回傳聲音")
  return audio


def matches(text: str, seconds: float) -> bool:
  """錄音的文字夠不夠長。只打了幾個字的話，GPT-SoVITS 會發不出完整的聲音。"""
  return len(re.findall(r"\w", text)) >= seconds * FEWEST


def _spoken_in(sample: dict) -> str:
  """錄音裡說的話。沒填或明顯不完整就不用，讓它只聽聲音。"""
  try:
    with wave.open(sample["path"], "rb") as recorded:
      seconds = recorded.getnframes() / recorded.getframerate()
  except (OSError, EOFError, wave.Error) as e:
    raise TTSError("找不到這個音色的錄音檔，請重新加入") from e
  return sample["text"] if matches(sample["text"], seconds) else ""


def warm(service: dict, sample: dict, voice: str = "") -> None:
  """主人開始打字、或角色開始想回覆時就先準備，第一句才不用多等。"""
  if service["kind"] == LOCAL_VOICE:
    local_voice.engine.warm(sample["path"])
  elif service["kind"] == "voicevox":
    if voice.isdigit() and not _warming.locked():
      threading.Thread(target=_warm_voicevox, args=(service, int(voice)), daemon=True).start()
  elif service.get("folder") and not sovits.runner.running:
    threading.Thread(target=_warm, args=(service, sample), daemon=True).start()


_warming = threading.Lock()


def _warm_voicevox(service: dict, style: int) -> None:
  with _warming:
    try:
      voicevox.prepare(style, service.get("folder", ""))  # 啟動和載入聲音要幾秒，邊打字、邊等 AI 回答邊準備
    except (LLMError, KeyError):
      pass  # 真的要念的時候會再回報


def _warm(service: dict, sample: dict) -> None:
  try:
    _from_sample(service, sample, "嗯。", 1.0)  # 第一次合成要多花幾秒準備
  except TTSError:
    pass  # 真的要念的時候會再回報


def _from_sample(service: dict, sample: dict, text: str, speed: float) -> bytes:
  if service["kind"] == LOCAL_VOICE:
    try:
      return local_voice.engine.synthesize(sample["path"], text)
    except LLMError as e:
      raise TTSError(str(e)) from e
  if not is_local(service["base_url"]):
    raise TTSError("GPT-SoVITS 要和曉妤日記在同一台電腦，才讀得到你的錄音")
  spoken = _spoken_in(sample)
  try:
    url = sovits.runner.ensure(service.get("folder", ""), direct_local(service["base_url"].strip().rstrip("/")))
  except LLMError as e:
    raise TTSError(str(e)) from e
  foreign = re.search(r"[\u3040-\u30ff\uac00-\ud7af]", text)
  return _request({**service, "base_url": url}, "POST", "/tts", json={
      "text": text,
      "text_lang": "auto" if foreign else "zh",  # zh 是中英混合
      "ref_audio_path": sample["path"],
      "prompt_text": spoken,
      "prompt_lang": sample["lang"],
      "text_split_method": "cut0",  # 送來時已經切成一句一句
      "speed_factor": round(speed, 2),
      "media_type": "wav",
  }).content


def download_sample(url: str) -> bytes:
  """下載音色庫提供的試聽檔，不會用到金鑰。"""
  if not url.startswith("https://"):
    raise TTSError("這個音色沒有可以試聽的聲音")
  try:
    with requests.get(url, timeout=(10, 20), stream=True) as response:
      response.raise_for_status()
      audio = b""
      for chunk in response.iter_content(65536):
        audio += chunk
        if len(audio) > MAX_AUDIO:
          raise TTSError("試聽檔太大了")
      return audio
  except requests.RequestException as e:
    raise TTSError("試聽檔下載失敗") from e


# ----------------- 搜尋音色 -----------------
def _voice(voice, name, *details, sample="", **extra) -> dict:
  return {
      "voice": str(voice),
      "name": str(name or voice)[:60],
      "detail": "・".join(str(d) for d in details if d)[:120],
      "sample": sample or "",
      **extra,
  }


def _matches(item: dict, keyword: str) -> bool:
  text = f"{item['name']} {item['detail']} {item['voice']}".lower()
  return all(word in text for word in keyword.lower().split())


def search(service, keyword: str) -> list:
  """service 為 None 時搜尋微軟免費音色。"""
  keyword = keyword.strip()
  if service is None:
    return _search_edge(keyword)
  kind = service["kind"]
  if kind == "fish":
    params = {"page_size": 40, "sort_by": "task_count"}
    if keyword:
      items = [_fish_voice(i) for i in _fish_items(service, {**params, "title": keyword})]
    else:
      # 熱門排行有很多未經同意複製的真人聲音，預設只列出來源清楚的
      params.update(language="zh", source=list(FISH_SOURCES)[:2])
      items = _fish_picks(service) + [
          _fish_voice(i) for i in _fish_items(service, params)
          if not ADULT_TAGS & set(i.get("tags") or [])
      ]
    if decrypt_key(service["api_key"]):  # 自己建立或複製的音色排在前面
      mine = _fish_items(service, {"page_size": 40, "self": "true", "title": keyword or None})
      items = [_fish_voice(i, "我的音色") for i in mine] + items
    return _unique(items)
  if kind == "elevenlabs":
    _need_key(service)
    data = _json(service, "GET", "/v2/voices", params={"page_size": 50, "search": keyword or None})
    items = [_eleven_voice(v, "我的音色") for v in data.get("voices") or []]
    params = {"page_size": 50, "sort": "usage_character_count_1y"}
    if keyword:
      params["search"] = keyword
    else:
      params["language"] = "zh"
    data = _json(service, "GET", "/v1/shared-voices", params=params)
    return _unique(items + [_eleven_shared(v) for v in data.get("voices") or []])
  if kind == "minimax":
    _need_key(service)
    items = _minimax_voices(service)
  else:
    _need_key(service)
    items = _openai_voices(service)
  return [i for i in items if _matches(i, keyword)][:200]


def _unique(items: list) -> list:
  return list({item["voice"]: item for item in reversed(items)}.values())[::-1]


def _search_edge(keyword: str) -> list:
  try:
    voices = asyncio.run(edge_tts.list_voices())
  except Exception as e:  # edge-tts 會丟出多種網路例外
    raise TTSError("取得微軟音色失敗，請檢查網路") from e
  items = [
      _voice(
          v["ShortName"],
          v["ShortName"].split("-")[-1].replace("Neural", ""),
          v["Locale"],
          GENDERS.get(v["Gender"].lower()),
          v.get("LocaleName"),
      )
      for v in voices
  ]
  return [i for i in items if _matches(i, keyword or "zh-")]


def _fish_items(service: dict, params: dict) -> list:
  data = _json(service, "GET", "/model", params=params)
  return [
      i for i in data.get("items") or []
      if i.get("type", "tts") == "tts"
      and i.get("state", "trained") == "trained"
      and not i.get("dmca_taken_down")
  ]


def _fish_picks(service: dict) -> list:
  def load(voice):
    try:
      item = _json(service, "GET", f"/model/{voice}")
      return _fish_voice(item, f"推薦：{FISH_PICKS[voice]}")
    except (TTSError, KeyError):  # 上傳者可能已經刪除
      return None

  with ThreadPoolExecutor(3) as pool:
    return [item for item in pool.map(load, FISH_PICKS) if item]


def _fish_voice(item: dict, *details) -> dict:
  sample = next((s["audio"] for s in item.get("samples") or [] if s.get("audio")), "")
  return _voice(
      item["_id"],
      item.get("title"),
      *details,
      FISH_SOURCES.get(item.get("source"), "使用者上傳"),
      (item.get("author") or {}).get("nickname"),
      "/".join(item.get("languages") or []),
      "、".join([TAGS[t] for t in item.get("tags") or [] if t in TAGS][:5]),
      sample=sample,
  )


def _eleven_voice(item: dict, *details) -> dict:
  labels = item.get("labels") or {}
  return _voice(
      item["voice_id"], item.get("name"), *details,
      GENDERS.get(str(labels.get("gender")).lower()),
      labels.get("language"), labels.get("descriptive"),
      sample=item.get("preview_url"),
  )


def _eleven_shared(item: dict) -> dict:
  return _voice(
      item["voice_id"], item.get("name"), "音色庫",
      GENDERS.get(str(item.get("gender")).lower()),
      item.get("language"), item.get("descriptive"),
      "" if item.get("free_users_allowed", True) else "需付費方案",
      sample=item.get("preview_url"),
      owner=item.get("public_owner_id") or "",
  )


def _minimax_voices(service: dict) -> list:
  data = _json(service, "POST", "/v1/get_voice", json={"voice_type": "all"})
  groups = (
      ("voice_cloning", "我的複製音色"), ("voice_generation", "我的設計音色"), ("system_voice", "系統音色"),
  )
  return [
      _voice(v["voice_id"], v.get("voice_name"), label, " ".join(v.get("description") or []))
      for group, label in groups
      for v in data.get(group) or []
  ]


def _openai_voices(service: dict) -> list:
  if service["kind"] == "siliconflow":
    data = _json(service, "GET", "/audio/voice/list")
    mine = [
        _voice(v["uri"], v.get("customName"), "我的音色", v.get("model"))
        for v in data.get("result") or data.get("results") or []
    ]
    model = service["model"]
    return mine + [
        _voice(f"{model}:{voice}", label, voice, "系統音色")
        for voice, label in SILICONFLOW_VOICES.items()
    ]
  try:
    voices = _json(service, "GET", "/audio/voices").get("voices") or []
  except (TTSError, AttributeError) as e:
    raise TTSError("這個服務不提供音色列表，請直接在下方貼上音色名稱或 ID") from e
  return [
      _voice(v) if isinstance(v, str)
      else _voice(v.get("id") or v.get("voice_id") or v.get("name"), v.get("name"))
      for v in voices
  ]


# ----------------- 由 ID 或網址匯入 -----------------
def resolve(service, text: str) -> dict:
  """把使用者貼上的音色 ID 或網頁網址變成音色資料。"""
  text = text.strip()
  if not text:
    raise TTSError("請貼上音色 ID 或網址")
  if len(text) > 500 or any(ord(c) < 32 for c in text):
    raise TTSError("這不像音色 ID 或網址")
  if service is None:
    found = [i for i in _search_edge("-") if i["voice"].lower() == text.lower()]
    if not found:
      raise TTSError("找不到這個微軟音色，格式要像 zh-TW-HsiaoChenNeural")
    return found[0]
  kind = service["kind"]
  link = urlparse(text) if text.startswith(("http://", "https://")) else None
  if kind == "fish":
    match = re.search(r"\b[0-9a-f]{32}\b", text)
    if not match:
      raise TTSError("看不出 Fish Audio 的音色 ID，請複製音色頁面的完整網址")
    try:
      return _fish_voice(_json(service, "GET", f"/model/{match.group(0)}"))
    except KeyError as e:
      raise TTSError("Fish Audio 找不到這個音色") from e
  if kind == "elevenlabs":
    return _resolve_eleven(service, text, link)
  if link:
    raise TTSError(f"{service['name']} 請貼上音色 ID，不是網址")
  return _voice(text, text.split(":")[1] if text.startswith("speech:") else text)


def _resolve_eleven(service: dict, text: str, link) -> dict:
  _need_key(service)
  owner = ""
  if link:
    shared = re.search(r"/share/([0-9a-zA-Z]{20,})/([0-9a-zA-Z]{15,})", link.path)
    if shared:
      owner, voice = shared.groups()
      return _voice(voice, "ElevenLabs 音色", "音色庫", owner=owner)
    voice = (parse_qs(link.query).get("voiceId") or [""])[0]
  else:
    voice = text
  if not re.fullmatch(r"[0-9a-zA-Z]{15,40}", voice):
    raise TTSError("看不出 ElevenLabs 的音色 ID，請複製音色的 Voice ID")
  try:
    return _eleven_voice(_json(service, "GET", f"/v1/voices/{voice}"))
  except TTSError as e:
    raise TTSError(
        f"{e}。如果是音色庫的聲音，請用搜尋找到它再匯入，或先在 ElevenLabs 網站加入 My Voices"
    ) from e


def adopt(service, item: dict) -> dict:
  """匯入前的最後一步。ElevenLabs 音色庫的聲音要先加入自己的帳號才能使用。"""
  if not item.get("owner"):
    return item
  _need_key(service)
  data = _json(
      service, "POST",
      f"/v1/voices/add/{quote(item['owner'], safe='')}/{quote(item['voice'], safe='')}",
      json={"new_name": item["name"]},
  )
  return {**item, "voice": data.get("voice_id") or item["voice"]}
