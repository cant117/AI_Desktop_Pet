"""設定檔讀寫、API 金鑰加密、舊版設定轉移。"""

import base64
import copy
import ctypes
from ctypes import wintypes
import json
import os
import re
import sys
import tempfile
from urllib.parse import urlparse
import uuid

from .local_ai import PROVIDER as BUILTIN_AI
from .local_ai import installed, is_builtin
from .persona import DEFAULT_CARD, build_persona, clean_card
from .relation import RELATIONS, allowed, clean_relation, relation_prompt
from . import voicevox

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if getattr(sys, "frozen", False):
  # 打包成 exe 後，程式資料夾可能不能寫入，使用者資料改放 AppData
  RESOURCE_DIR = sys._MEIPASS
  DATA_DIR = os.path.join(os.environ["APPDATA"], "AI_Desktop_Pet")
  MODEL_DIR = os.path.join(DATA_DIR, "characters")
else:
  RESOURCE_DIR = DATA_DIR = PROJECT_DIR
  MODEL_DIR = os.path.join(PROJECT_DIR, "web")
os.makedirs(MODEL_DIR, exist_ok=True)

CONFIG_FILE = os.path.join(DATA_DIR, "config.json")
MEMORY_FILE = os.path.join(DATA_DIR, "memory.json")  # 舊版共用記憶，只用於轉移
STATE_FILE = os.path.join(DATA_DIR, "character_data.json")
REMINDER_FILE = os.path.join(DATA_DIR, "reminders.json")
LEGACY_KEY_FILE = os.path.join(DATA_DIR, "key.txt")
ASSET_DIR = os.path.join(RESOURCE_DIR, "assets")
HTML_PATH = os.path.join(RESOURCE_DIR, "web", "index.html")

CONFIG_VERSION = 2
BUILTIN_CHARACTER = "builtin-cat"  # 內建角色，沒有匯入任何模型時使用
SAMPLE_DIR = os.path.join(DATA_DIR, "voices")  # 使用者自己的錄音，用來做音色
LOCAL_VOICE = "local"
LOCAL_SERVICE = {  # 內建的本機配音，不用新增就能使用
    "id": LOCAL_VOICE, "name": "本機配音", "kind": LOCAL_VOICE, "base_url": "", "model": "", "api_key": "",
}
CUSTOM_VOICE = "custom:"  # 聲音設定以此開頭時，代表使用匯入的音色
# 聲音的調整值：音調（Hz）、語速（%）、少女感（%，把共鳴往上移，見 voice.brighten）
TUNING = ("pitch", "rate", "tone")
GIRL_TUNING = {"pitch": -8, "rate": -9, "tone": 16}  # 預設聲音「曉伊少女」。少女感會讓聲音變快，用語速補回來
PLAIN_TUNING = {"pitch": 10, "rate": 6, "tone": 0}  # 其他聲音
JA_VOICES = {"ja-JP-NanamiNeural": "七海（女聲）", "ja-JP-KeitaNeural": "圭太（男聲）"}  # 微軟只有這兩個日文聲音
JA_TUNING = {"ja-JP-NanamiNeural": {"pitch": 0, "rate": -4, "tone": 10}, "ja-JP-KeitaNeural": {"pitch": 0, "rate": 0, "tone": 0}}
VOICE_FIELDS = ("role", *TUNING)  # 每個角色各自的聲音設定

# 服務商範本。model 留空代表請使用者按「取得模型列表」挑選，避免寫死會過期的名稱。
# extra 會原樣併入請求內容，用來關閉思考模式（桌寵需要短而快的回覆）。
# key_url 是申請金鑰的頁面。
PROVIDERS = {
    BUILTIN_AI: {
        "label": "內建大腦",
        "kind": "openai",
        "base_url": "http://127.0.0.1",  # 每次啟動的連接埠不同，由 local_ai 決定
        "model": "",
        "extra": {"chat_template_kwargs": {"enable_thinking": False}},
    },
    "groq": {
        "label": "Groq（有免費額度）",
        "kind": "openai",
        "base_url": "https://api.groq.com/openai/v1",
        "model": "qwen/qwen3.8-27b",
        "extra": {"reasoning_effort": "none"},
        "key_url": "https://console.groq.com/keys",
    },
    "deepseek": {
        "label": "DeepSeek",
        "kind": "openai",
        "base_url": "https://api.deepseek.com",
        "key_url": "https://platform.deepseek.com/api_keys",
        "model": "deepseek-flash",
        "extra": {"thinking": {"type": "disabled"}},
    },
    "openai": {
        "label": "OpenAI",
        "kind": "openai",
        "base_url": "https://api.openai.com/v1",
        "key_url": "https://platform.openai.com/api-keys",
        "model": "",
        "extra": {},
    },
    "anthropic": {
        "label": "Claude (Anthropic)",
        "kind": "anthropic",
        "base_url": "https://api.anthropic.com",
        "key_url": "https://platform.claude.com/settings/keys",
        "model": "claude-haiku-5-5",
        "extra": {},
    },
    "gemini": {
        "label": "Google Gemini",
        "kind": "openai",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "key_url": "https://aistudio.google.com/apikey",
        "model": "",
        "extra": {},
    },
    "openrouter": {
        "label": "OpenRouter",
        "kind": "openai",
        "base_url": "https://openrouter.ai/api/v1",
        "key_url": "https://openrouter.ai/keys",
        "model": "",
        "extra": {},
    },
    "ollama": {
        "label": "Ollama（本機，免金鑰）",
        "kind": "openai",
        "base_url": "http://localhost:11434/v1",
        "model": "",
        "extra": {"reasoning_effort": "none"},
    },
    "custom": {
        "label": "自訂（OpenAI 相容）",
        "kind": "openai",
        "base_url": "",
        "model": "",
        "extra": {},
    },
}

DEFAULTS = {
    "version": CONFIG_VERSION,
    "profiles": [],
    "chat_profile": "",
    "builtin_gpu": True,  # 內建大腦有合適的顯示卡時就使用
    "vision_profile": "",  # 空字串 = 停用看螢幕；"same" = 與聊天相同
    "reply_tokens": 300,
    "temperature": 0.7,
    "history_turns": 8,
    "diary_enabled": True,
    "voice": {
        "enabled": True,
        "role": "zh-CN-XiaoyiNeural",
        "volume": 100,
        "language": "zh",  # 念出來的語言。"ja" = 每句先翻成日文再念，畫面還是中文
        "ja_role": "ja-JP-NanamiNeural",  # 用微軟語音念日文時的聲音
    },
    "listening": "google",  # 語音輸入在哪裡辨識："google" 或 "local"（這台電腦）
    "mic_stays_on": True,  # 本機辨識時，按一次麥克風就一直聽，再按一次才關
    "short_spoken": True,  # 用說的時候，請他回短一點
    "voicevox_folder": "",  # 使用者選的 VOICEVOX 資料夾，空白代表自動尋找
    "tts_services": [],  # 雲端配音服務：{"id", "name", "kind", "base_url", "model", "api_key"}，GPT-SoVITS 另有 "folder"
    # 匯入的音色：{"id", "name", "service", "voice"}。用錄音做的，voice 是錄音檔名，另有 "text" 和 "lang"
    "voices": [],
    "appearance": {
        "model": "model",
        "size": 100,
        "opacity": 100,
        "fps": 30,
        "on_top": True,
        "auto_hide_controls": True,
        "position": None,
    },
    "birthday": "",  # 主人的生日，例如「3月15日」。空字串 = 從印象本裡找
    "idle_chat": {"enabled": True, "minutes": 30, "allow_screen": True, "quiet_fullscreen": True},
    "companion_seconds": 20,
    "bond_enabled": True,
    "focus": {"work": 25, "rest": 5, "rounds": 4},
    "ambience": {"sound": "rain", "volume": 40, "with_focus": False},
    "gomoku_level": 1,
    "presence": {
        "enabled": True,
        "away_minutes": 10,
        "bedtime_enabled": True,
        "bedtime": "23:30",
    },
    "briefing": {"enabled": True, "city": "", "last": ""},
    "updates": {"enabled": True, "told": ""},  # told：已經提醒過的新版本
    "hotkey": {"enabled": True, "keys": "Ctrl+Alt+P"},
    "mic_hotkey": {"enabled": True, "keys": "Ctrl+Alt+M"},  # 開關麥克風
    # 每個角色的自訂內容：{資料夾: {"name", "view", "moods", "card", "relation", "voice"}}
    "characters": {},
    "apps": {
        "minecraft": r"C:\XboxGames\Minecraft Launcher\Content\Minecraft.exe",
        "apex": "steam://run/1172470",
        "cs2": "steam://run/730",
        "wallpaper": "steam://run/431960",
    },
}


# ----------------- 金鑰加密（Windows DPAPI，只有本機同一帳號能解開） -----------------
class _Blob(ctypes.Structure):
  _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]


def _dpapi(func_name: str, raw: bytes) -> bytes:
  crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
  kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
  kernel32.LocalFree.argtypes = [ctypes.c_void_p]
  buffer = ctypes.create_string_buffer(raw, len(raw))
  source = _Blob(len(raw), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
  target = _Blob()
  # 0x1 = CRYPTPROTECT_UI_FORBIDDEN
  ok = getattr(crypt32, func_name)(
      ctypes.byref(source), None, None, None, None, 0x1, ctypes.byref(target)
  )
  if not ok:
    raise ctypes.WinError(ctypes.get_last_error())
  try:
    return ctypes.string_at(target.data, target.size)
  finally:
    kernel32.LocalFree(target.data)


def encrypt_key(plain: str) -> str:
  if not plain:
    return ""
  raw = _dpapi("CryptProtectData", plain.encode("utf-8"))
  return "dpapi:" + base64.b64encode(raw).decode("ascii")


def decrypt_key(stored: str) -> str:
  """解不開時（例如換了電腦）回傳空字串，介面會提示重新輸入。"""
  if not stored:
    return ""
  if not stored.startswith("dpapi:"):
    return stored
  try:
    raw = base64.b64decode(stored[len("dpapi:"):])
    return _dpapi("CryptUnprotectData", raw).decode("utf-8")
  except (OSError, ValueError):
    return ""


# ----------------- 檔案工具 -----------------
def write_json(path: str, data) -> None:
  write_text_atomic(path, json.dumps(data, ensure_ascii=False, indent=2))


def write_text_atomic(path: str, content: str) -> None:
  """先寫暫存檔再取代，避免中途當機留下空白檔案。"""
  fd, temp_path = tempfile.mkstemp(
      dir=os.path.dirname(path), prefix=".tmp_", suffix=".json"
  )
  try:
    with os.fdopen(fd, "w", encoding="utf-8") as f:
      f.write(content)
    os.replace(temp_path, path)
  except BaseException:
    if os.path.exists(temp_path):
      os.remove(temp_path)
    raise


def read_json(path: str, default):
  try:
    with open(path, "r", encoding="utf-8-sig") as f:
      return json.load(f)
  except (OSError, ValueError, RecursionError):
    return default


def _merge(defaults: dict, loaded: dict) -> dict:
  result = copy.deepcopy(defaults)
  for key, value in loaded.items():
    # apps 是使用者自己的清單，刪掉的項目不該被預設值補回來
    if key != "apps" and isinstance(result.get(key), dict) and isinstance(value, dict):
      result[key] = _merge(result[key], value)
    else:
      result[key] = value
  return result


def new_id() -> str:
  return uuid.uuid4().hex[:8]


def is_local(url: str) -> bool:
  return (urlparse(url).hostname or "") in ("localhost", "127.0.0.1", "::1")


def direct_local(url: str) -> str:
  """Windows 會先嘗試 localhost 的 IPv6 位址，每次連線都白等 2 秒，所以直接用 IPv4。"""
  return re.sub(r"^(https?://)localhost(?=[:/]|$)", r"\g<1>127.0.0.1", url, flags=re.IGNORECASE)


def new_profile(provider: str, **overrides) -> dict:
  preset = PROVIDERS[provider]
  profile = {
      "id": uuid.uuid4().hex[:8],
      "provider": provider,
      "name": preset["label"],
      "kind": preset["kind"],
      "base_url": preset["base_url"],
      "model": preset["model"],
      "api_key": "",
      "extra": copy.deepcopy(preset["extra"]),
  }
  profile.update(overrides)
  return profile


# ----------------- 設定物件 -----------------
class Config:

  def __init__(self, path: str = CONFIG_FILE, legacy_key_file: str = LEGACY_KEY_FILE):
    self.path = path
    loaded = read_json(path, None) if os.path.exists(path) else {}
    if (not isinstance(loaded, dict) or not isinstance(loaded.get("version", 1), int)
        or any(k in loaded and not isinstance(loaded[k], type(v))
               for k, v in DEFAULTS.items() if isinstance(v, (dict, list)))):
      raise OSError("設定檔 config.json 無法完整讀取。已保留原檔，請先確認檔案是否同步完成或從備份還原。")
    self.data = _merge(DEFAULTS, loaded)
    if not loaded and not os.path.exists(legacy_key_file):
      # 第一次試用先只顯示文字，由本人決定是否讓線上服務朗讀回覆。
      self.data["voice"]["enabled"] = False
    if loaded and loaded.get("version", 1) < 2:
      self._split_by_character(loaded)
    if "profiles" not in loaded and (loaded or os.path.exists(legacy_key_file)):
      self._migrate(legacy_key_file)

  def _split_by_character(self, loaded: dict) -> None:
    """舊版的人設與聲音是共用的，交給目前的角色保管。"""
    character = self.character(self.data["appearance"]["model"], create=True)
    if loaded.get("persona"):
      character.setdefault("persona", loaded["persona"])
    voice = loaded.get("voice") or {}
    character.setdefault(
        "voice", {k: voice[k] for k in VOICE_FIELDS if k in voice}
    )
    self.data.pop("persona", None)
    self.data["voice"]["role"] = DEFAULTS["voice"]["role"]
    self.data["version"] = CONFIG_VERSION
    self.save()

  def _migrate(self, legacy_key_file: str) -> None:
    """第一次啟動新版：沿用原本的 DeepSeek 金鑰與本機 Ollama 視覺模型。"""
    legacy_key = ""
    try:
      with open(legacy_key_file, "r", encoding="utf-8-sig") as f:
        legacy_key = f.read().strip()
    except OSError:
      pass
    chat = new_profile("deepseek", api_key=encrypt_key(legacy_key))
    vision = new_profile("ollama", name="Ollama 看圖（本機）", model="minicpm-v")
    self.data["profiles"] = [chat, vision]
    self.data["chat_profile"] = chat["id"]
    self.data["vision_profile"] = vision["id"]
    self.save()

  def __getitem__(self, key):
    return self.data[key]

  def __setitem__(self, key, value):
    self.data[key] = value

  def save(self) -> None:
    write_json(self.path, self.data)

  # ----------------- 角色 -----------------
  def character(self, folder: str, create: bool = False) -> dict:
    if create:
      return self.data["characters"].setdefault(folder, {})
    return self.data["characters"].get(folder) or {}

  def card(self, folder: str) -> dict:
    """角色的完整設定。名字和 Live2D 頁的顯示名稱是同一個。"""
    character = self.character(folder)
    own = character.get("card")
    if not own and character.get("persona"):
      own = {"extra": character["persona"]}  # 舊版只有一整段文字
    card = clean_card(own)
    default = DEFAULT_CARD["name"] if folder == BUILTIN_CHARACTER else ""
    name = character.get("name") or default
    if not build_persona(card):
      card = clean_card(DEFAULT_CARD)
      if folder != BUILTIN_CHARACTER:
        # 還沒寫設定的角色先借用預設的，但不能自稱是別人，也不借用生日
        lines = [x for x in card["profile"].splitlines() if "生日" not in x]
        card["profile"] = "\n".join(lines)
        text = json.dumps(card, ensure_ascii=False)
        card = json.loads(text.replace(DEFAULT_CARD["name"], name or "小貓"))
    card["name"] = name
    return card

  def set_card(self, folder: str, card: dict) -> None:
    character = self.character(folder, create=True)
    card = clean_card(card)
    name = card.pop("name")
    if name:
      character["name"] = name
    else:
      character.pop("name", None)
    character["card"] = card
    character.pop("persona", None)

  def persona(self, folder: str, brief: bool = False) -> str:
    card = self.card(folder)
    builtin = folder == BUILTIN_CHARACTER
    relation = relation_prompt(self.relation(folder), card, builtin, DEFAULT_CARD["name"])
    return "\n".join(filter(None, (build_persona(card, brief), relation)))

  def relation(self, folder: str) -> dict:
    return clean_relation(self.character(folder).get("relation"), folder == BUILTIN_CHARACTER)

  def set_relation(self, folder: str, kind: str, text: str) -> None:
    """text 和範本相同時不存，之後更新範本才會跟著變。"""
    if text.strip() == RELATIONS[kind][1]:
      text = ""
    self.character(folder, create=True)["relation"] = {"kind": kind, "text": text.strip()}

  def can_choose(self, folder: str, kind: str) -> bool:
    return allowed(kind, self.card(folder), folder == BUILTIN_CHARACTER, DEFAULT_CARD["name"])

  def voice(self, folder: str) -> dict:
    """角色的聲音。使用匯入的音色時，附上合成需要的服務資料。"""
    own = self.character(folder).get("voice") or {}
    voice = {**self.data["voice"], **PLAIN_TUNING, **own}
    voice["selected"] = voice["role"]
    style = voicevox.style_of(voice["role"])
    if style is not None:
      voice["role"] = DEFAULTS["voice"]["role"]
      voice["custom"] = {"service": {**voicevox.SERVICE, "folder": self.data["voicevox_folder"]}, "voice": str(style)}
      voice.update(pitch=GIRL_TUNING["pitch"], tone=GIRL_TUNING["tone"])
      voice["japanese"] = True  # VOICEVOX 只會說日文，一定要先翻譯
    elif voice["role"].startswith(CUSTOM_VOICE):
      item = self.custom_voice(voice["role"])
      voice["role"] = DEFAULTS["voice"]["role"]  # 音色被刪除或服務失敗時的替代聲音
      if item and item["service"] == "edge":
        voice["role"] = item["voice"]
      elif item:
        service = self.tts_service(item["service"])
        if service:
          voice["custom"] = self.custom_source(service, item)
          # 音調與少女感只影響雲端失敗時的替代聲音
          voice.update(pitch=GIRL_TUNING["pitch"], tone=GIRL_TUNING["tone"])
    if voice["selected"] == DEFAULTS["voice"]["role"] and not any(k in own for k in TUNING):
      voice.update(GIRL_TUNING)
    return voice

  @staticmethod
  def custom_source(service: dict, item: dict) -> dict:
    """合成這個音色需要的資料。"""
    source = {"service": dict(service), "voice": item["voice"]}
    if "text" in item:  # 用錄音做的音色
      source["sample"] = {
          "path": os.path.join(SAMPLE_DIR, item["voice"]), "text": item["text"], "lang": item["lang"],
      }
    return source

  def custom_voice(self, role: str):
    voice_id = role.removeprefix(CUSTOM_VOICE)
    return next((v for v in self.data["voices"] if v["id"] == voice_id), None)

  def tts_service(self, service_id: str):
    if service_id == LOCAL_VOICE:
      return LOCAL_SERVICE
    return next((s for s in self.data["tts_services"] if s["id"] == service_id), None)

  # ----------------- AI 服務 -----------------
  def profile(self, profile_id: str):
    for item in self.data["profiles"]:
      if item["id"] == profile_id:
        return item
    return None

  def chat_profile(self):
    return self.profile(self.data["chat_profile"])

  def can_chat(self) -> bool:
    """是否已填好聊天服務。沒填好就不要主動發話，否則只會一直跳錯誤。"""
    profile = self.chat_profile()
    if is_builtin(profile):
      return installed(profile["model"])
    return bool(profile and (profile["api_key"] or is_local(profile["base_url"])))

  def vision_profile(self):
    if self.data["vision_profile"] == "same":
      chat = self.chat_profile()
      return None if is_builtin(chat) else chat  # 內建大腦看不懂圖片
    return self.profile(self.data["vision_profile"])
