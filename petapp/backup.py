"""備份和搬家：把設定、記憶、日記、提醒和自己的錄音存成一個 ZIP，在新電腦還原。

API 金鑰用 Windows 帳號加密，換了電腦也解不開，所以不放進備份，備份檔也比較不怕外流。
內建大腦、本機配音和語音輸入可以重新下載，不放進去。
"""

from dataclasses import dataclass
from datetime import datetime
import json
import os
import shutil
import tempfile
import zipfile

from . import APP_NAME, VERSION
from .config import CONFIG_VERSION, DATA_DIR, MODEL_DIR, Config, write_json
from .state import _valid_store
from .updates import is_newer

FORMAT = 1
MANIFEST = "backup.json"
FILES = ("config.json", "character_data.json", "reminders.json")
VOICES = "voices"
MODELS = "characters"
BEFORE = "還原前的資料"  # 還原前先把現在的資料留一份在這裡
MAX_BYTES = 4 * 1024**3
MAX_ITEMS = 20000
PACKED = {".json", ".txt", ".wav"}  # 這些壓得小，其他（貼圖、模型）已經壓縮過了


class BackupError(Exception):
  """可以直接顯示給使用者看的問題。"""


@dataclass
class Summary:
  created: str
  version: str
  characters: int  # 有記憶的角色數
  diary_days: int
  voices: int
  models: list  # 備份裡的 Live2D 角色資料夾
  keys_removed: int


def models_size(models: str = MODEL_DIR) -> int:
  total = 0
  for name in _model_folders(models):
    for root, _, files in os.walk(os.path.join(models, name)):
      total += sum(os.path.getsize(os.path.join(root, f)) for f in files)
  return total


def _model_folders(models: str) -> list:
  # 開發時模型和網頁放在一起，只有子資料夾是角色
  try:
    return sorted(n for n in os.listdir(models) if os.path.isdir(os.path.join(models, n)) and not n.startswith("."))
  except OSError:
    return []


def _strip_keys(data, removed: list, owner: str = ""):
  """把加密過的金鑰換成空字串，記下是哪個服務的。"""
  if isinstance(data, dict):
    result = {}
    for key, value in data.items():
      if isinstance(value, str) and value.startswith("dpapi:"):
        removed.append(data.get("id") or owner or key)
        value = ""
      result[key] = _strip_keys(value, removed, data.get("id", owner))
    return result
  if isinstance(data, list):
    return [_strip_keys(x, removed, owner) for x in data]
  return data


def export(path: str, with_models: bool, folder: str = DATA_DIR, models: str = MODEL_DIR) -> int:
  """寫出備份，回傳拿掉的金鑰數。先寫到暫存檔，中途失敗不會留下壞掉的備份。"""
  config = _read(os.path.join(folder, "config.json"))
  if not isinstance(config, dict):
    raise BackupError("找不到設定檔，請先打開控制面板改一項設定再備份")
  removed = []
  config = _strip_keys(config, removed)
  manifest = {
      "app": APP_NAME, "format": FORMAT, "version": VERSION,
      "created": datetime.now().isoformat(timespec="seconds"), "keys_removed": removed,
  }
  temp = path + ".part"
  try:
    with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED) as archive:
      archive.writestr(MANIFEST, json.dumps(manifest, ensure_ascii=False, indent=2))
      archive.writestr("config.json", json.dumps(config, ensure_ascii=False, indent=2))
      for name in FILES[1:]:
        if os.path.isfile(os.path.join(folder, name)):
          archive.write(os.path.join(folder, name), name)
      voices = os.path.join(folder, VOICES)
      for name in sorted(os.listdir(voices)) if os.path.isdir(voices) else []:
        if os.path.isfile(os.path.join(voices, name)):
          archive.write(os.path.join(voices, name), f"{VOICES}/{name}")
      for model in _model_folders(models) if with_models else []:
        for root, _, files in os.walk(os.path.join(models, model)):
          for name in files:
            full = os.path.join(root, name)
            inside = f"{MODELS}/" + os.path.relpath(full, models).replace(os.sep, "/")
            kind = zipfile.ZIP_DEFLATED if os.path.splitext(name)[1].lower() in PACKED else zipfile.ZIP_STORED
            archive.write(full, inside, compress_type=kind)
    os.replace(temp, path)
  except BaseException:
    if os.path.exists(temp):
      os.remove(temp)
    raise
  return len(removed)


def _read(path: str):
  try:
    with open(path, encoding="utf-8-sig") as f:
      return json.load(f)
  except FileNotFoundError:
    return None
  except (OSError, ValueError) as e:
    raise BackupError(f"讀不到 {os.path.basename(path)}：{e}") from e


def _safe_name(name: str) -> str:
  """只接受備份該有的路徑，擋掉 ../ 和絕對路徑。"""
  parts = name.replace("\\", "/").split("/")
  if not name or name.startswith("/") or ":" in name or any(p in ("", ".", "..") for p in parts):
    return ""
  if len(parts) == 1 and (name in FILES or name == MANIFEST):
    return name
  if parts[0] == VOICES and len(parts) == 2:
    return name
  if parts[0] == MODELS and len(parts) >= 3:
    return name
  return ""


def _load_json(archive: zipfile.ZipFile, name: str):
  try:
    return json.loads(archive.read(name).decode("utf-8-sig"))
  except KeyError:
    return None
  except (ValueError, UnicodeDecodeError) as e:
    raise BackupError(f"備份裡的 {name} 壞掉了") from e


def inspect(path: str) -> Summary:
  """檢查備份能不能用。有問題會丟出 BackupError，不會改動任何檔案。"""
  try:
    with zipfile.ZipFile(path) as archive:
      items = archive.infolist()
      if len(items) > MAX_ITEMS or sum(i.file_size for i in items) > MAX_BYTES:
        raise BackupError("這個檔案太大了，不像是曉妤日記的備份")
      bad = [i.filename for i in items if not i.is_dir() and not _safe_name(i.filename)]
      if bad:
        raise BackupError(f"備份裡有不該出現的檔案：{bad[0]}")
      manifest = _load_json(archive, MANIFEST)
      if not isinstance(manifest, dict) or manifest.get("app") != APP_NAME:
        raise BackupError("這不是曉妤日記的備份")
      if manifest.get("format") != FORMAT or is_newer(str(manifest.get("version")), VERSION):
        raise BackupError(f"這份備份來自比較新的版本 v{manifest.get('version')}，請先更新曉妤日記")
      config, states = _load_json(archive, "config.json"), _load_json(archive, "character_data.json")
      _check_config(config)
      if states is not None and not _valid_store(states):
        raise BackupError("備份裡的記憶格式不對，沒有還原")
      reminders = _load_json(archive, "reminders.json")
      if reminders is not None and not isinstance(reminders, list):
        raise BackupError("備份裡的提醒格式不對，沒有還原")
      archive.testzip()
  except (zipfile.BadZipFile, OSError) as e:
    raise BackupError(f"打不開這個檔案：{e}") from e
  states = states or {}
  names = [i.filename for i in items]
  return Summary(
      created=str(manifest.get("created", ""))[:16].replace("T", " "),
      version=str(manifest.get("version", "")),
      characters=len(states),
      diary_days=sum(len(s.get("journal", {})) for s in states.values()),
      voices=sum(n.startswith(f"{VOICES}/") for n in names),
      models=sorted({n.split("/")[1] for n in names if n.startswith(f"{MODELS}/")}),
      keys_removed=len(manifest.get("keys_removed", [])),
  )


def _check_config(config) -> None:
  if config is None:
    raise BackupError("備份裡沒有設定檔")
  with tempfile.TemporaryDirectory() as temp:
    path = os.path.join(temp, "config.json")
    write_json(path, config)
    try:
      if not isinstance(config, dict) or config.get("version", 1) > CONFIG_VERSION:
        raise OSError
      Config(path, legacy_key_file=os.path.join(temp, "none"))
    except (OSError, AttributeError, TypeError, KeyError, ValueError) as e:
      raise BackupError("備份裡的設定檔格式不對，沒有還原") from e


def _keep_keys(config: dict, current) -> None:
  """同一台電腦還原時，沿用現在的金鑰。"""
  mine = {}
  if isinstance(current, dict):
    for group in ("profiles", "tts_services"):
      for item in current.get(group, []):
        if isinstance(item, dict) and item.get("api_key"):
          mine[item.get("id")] = item["api_key"]
  for group in ("profiles", "tts_services"):
    for item in config.get(group, []):
      if isinstance(item, dict) and not item.get("api_key") and item.get("id") in mine:
        item["api_key"] = mine[item["id"]]


def restore(path: str, folder: str = DATA_DIR, models: str = MODEL_DIR) -> str:
  """程式關掉之後才呼叫。回傳舊資料存放的資料夾。任何一步失敗都會放回原本的資料。"""
  inspect(path)
  before = os.path.join(folder, BEFORE, datetime.now().strftime("%Y%m%d-%H%M%S"))
  os.makedirs(before)
  saved = [n for n in (*FILES, "character_data.json.bak") if os.path.isfile(os.path.join(folder, n))]
  for name in saved:
    shutil.copy2(os.path.join(folder, name), os.path.join(before, name))
  voices = os.path.join(folder, VOICES)
  if os.path.isdir(voices):
    shutil.copytree(voices, os.path.join(before, VOICES))
  try:
    with zipfile.ZipFile(path) as archive:
      config = _load_json(archive, "config.json")
      _keep_keys(config, _read(os.path.join(folder, "config.json")) if "config.json" in saved else None)
      write_json(os.path.join(folder, "config.json"), config)
      states = _load_json(archive, "character_data.json")
      for name in ("character_data.json", "character_data.json.bak"):
        target = os.path.join(folder, name)
        if states is None:
          if os.path.exists(target):
            os.remove(target)
        else:
          write_json(target, states)
      reminders = _load_json(archive, "reminders.json")
      target = os.path.join(folder, "reminders.json")
      if reminders is None:
        if os.path.exists(target):
          os.remove(target)
      else:
        write_json(target, reminders)
      if os.path.isdir(voices):
        shutil.rmtree(voices)
      for item in archive.infolist():
        name = _safe_name(item.filename)
        if item.is_dir() or not name.startswith((f"{VOICES}/", f"{MODELS}/")):
          continue
        # 角色資料夾只加入或覆蓋，不刪掉這台電腦原本就有的
        parts = name.split("/")
        target = os.path.join(folder, *parts) if parts[0] == VOICES else os.path.join(models, *parts[1:])
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with archive.open(item) as source, open(target, "wb") as out:
          shutil.copyfileobj(source, out)
  except BaseException:
    for name in FILES + ("character_data.json.bak",):
      target = os.path.join(folder, name)
      if name in saved:
        shutil.copy2(os.path.join(before, name), target)
      elif os.path.exists(target):
        os.remove(target)
    if os.path.isdir(voices):
      shutil.rmtree(voices)
    if os.path.isdir(os.path.join(before, VOICES)):
      shutil.copytree(os.path.join(before, VOICES), voices)
    raise
  return before


def missing_keys(folder: str = DATA_DIR) -> list:
  """還原後還沒有金鑰、又不是本機的服務名稱。"""
  from .config import is_local
  from .local_ai import is_builtin

  config = _read(os.path.join(folder, "config.json")) or {}
  names = []
  for item in config.get("profiles", []):
    if isinstance(item, dict) and not item.get("api_key") and not is_builtin(item) and not is_local(item.get("base_url", "")):
      names.append(item.get("name", ""))
  for item in config.get("tts_services", []):
    if isinstance(item, dict) and not item.get("api_key") and item.get("base_url") and not is_local(item["base_url"]):
      names.append(item.get("name", ""))
  return names
