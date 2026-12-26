"""Live2D 角色：尋找、匯入、補齊表情與動作設定。

很多從 VTube Studio 匯出的模型，在 model3.json 裡沒有登記表情檔，
嘴型參數也是空的。這裡在記憶體中補上，不會更動模型原始檔案。

表情與動作統一用「效果」字串表示："exp:表情名稱" 或 "motion:動作群組"。
"""

import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from urllib.parse import quote
import zipfile

from .config import BUILTIN_CHARACTER, MODEL_DIR
from .persona import DEFAULT_CARD

MODEL_SUFFIX = ".model3.json"
MOODS = {
    "shy": "害羞",
    "angry": "生氣",
    "sad": "難過",
    "shock": "驚訝",
    "happy": "開心",
}

# 依檔名關鍵字把表情或動作對應到情緒（簡繁英皆可）
MOOD_KEYWORDS = {
    "shy": ("脸红", "臉紅", "害羞", "blush", "shy", "love"),
    "angry": ("生气", "生氣", "angry", "怒"),
    "sad": ("哭", "cry", "sad", "泪", "淚"),
    "shock": ("惊", "驚", "shock", "surprise"),
    "happy": ("开心", "開心", "笑", "happy", "smile", "love"),
}

BUILTIN = BUILTIN_CHARACTER
BUILTIN_NAME = DEFAULT_CARD["name"]

DEFAULT_VIEW = {"zoom": 100, "x": 0, "y": 0}

# 匯入時只複製模型會用到的檔案類型
MODEL_FILES = {
    ".json", ".moc3", ".png", ".jpg", ".jpeg", ".webp",
    ".wav", ".mp3", ".ogg", ".txt", ".md",
}
MAX_IMPORT_BYTES = 1024 ** 3
MAX_IMPORT_FILES = 5000
SEARCH_DEPTH = 5


class ModelError(Exception):
  """可以直接顯示給使用者看的模型問題。"""


def _load(path):
  with open(path, "r", encoding="utf-8-sig") as f:
    return json.load(f)


def _model_file(folder: str):
  names = sorted(f for f in os.listdir(folder) if f.endswith(MODEL_SUFFIX))
  return names[0] if names else None


def list_models(web_dir: str = MODEL_DIR) -> dict:
  """回傳 {資料夾名稱: 模型名稱}。"""
  models = {}
  for entry in sorted(os.listdir(web_dir)):
    folder = os.path.join(web_dir, entry)
    if os.path.isdir(folder) and not entry.startswith("."):
      filename = _model_file(folder)
      if filename:
        models[entry] = filename[: -len(MODEL_SUFFIX)]
  return models


def list_characters() -> dict:
  return {**list_models(), BUILTIN: BUILTIN_NAME}


# ----------------- 檢查與匯入 -----------------
def _inside(folder: str, relative) -> bool:
  """檔案存在，而且沒有用 ../ 指到模型資料夾外面。"""
  if not isinstance(relative, str) or not relative:
    return False
  root = os.path.realpath(folder)
  path = os.path.realpath(os.path.join(folder, relative))
  return path.startswith(root + os.sep) and os.path.isfile(path)


def check_model(folder: str) -> None:
  """缺少必要檔案時丟出 ModelError。"""
  filename = _model_file(folder)
  if not filename:
    raise ModelError("找不到 .model3.json")
  try:
    references = _load(os.path.join(folder, filename))["FileReferences"]
    moc, textures = references["Moc"], list(references["Textures"])
  except (OSError, ValueError, KeyError, TypeError) as e:
    raise ModelError(f"「{filename}」的內容不完整，可能已損壞") from e
  missing = [str(f) for f in [moc] + textures if not _inside(folder, f)]
  if missing or not textures:
    listed = "、".join(missing[:3]) or "貼圖"
    raise ModelError(f"模型缺少檔案：{listed}")
  with open(os.path.join(folder, moc), "rb") as f:
    if f.read(4) != b"MOC3":
      raise ModelError(f"「{moc}」不是有效的 Live2D 模型檔")


def _find_model_folders(root: str) -> list:
  found, has_old_model = [], False
  base_depth = os.path.normpath(root).count(os.sep)
  for folder, children, files in os.walk(root):
    if any(f.endswith(MODEL_SUFFIX) for f in files):
      found.append(folder)
      children.clear()  # 子資料夾屬於這個模型
      continue
    has_old_model |= any(f.endswith((".model.json", ".moc")) for f in files)
    if os.path.normpath(folder).count(os.sep) - base_depth >= SEARCH_DEPTH:
      children.clear()
  if not found:
    if has_old_model:
      raise ModelError("這是舊版 Cubism 2 模型，只支援 Cubism 3 以上（.model3.json）")
    raise ModelError("裡面找不到 Live2D 模型（需要有 .model3.json 檔案）")
  return found


def _free_folder_name(name: str, web_dir: str) -> str:
  name = re.sub(r'[<>:"/\\|?*#%\x00-\x1f]', "_", name).strip(" .")[:60] or "model"
  taken = {entry.lower() for entry in os.listdir(web_dir)}
  candidate, number = name, 2
  while candidate.lower() in taken:
    candidate, number = f"{name}_{number}", number + 1
  return candidate


def _copy_model(source: str, web_dir: str) -> str:
  check_model(source)
  files, total = [], 0
  for folder, _, names in os.walk(source):
    for name in names:
      if os.path.splitext(name)[1].lower() in MODEL_FILES:
        path = os.path.join(folder, name)
        files.append(path)
        total += os.path.getsize(path)
  if len(files) > MAX_IMPORT_FILES or total > MAX_IMPORT_BYTES:
    raise ModelError("這個資料夾太大了，請只選擇模型本身的資料夾")

  # 先複製到暫存資料夾，全部成功才改成正式名稱
  staging = tempfile.mkdtemp(prefix=".import_", dir=web_dir)
  try:
    for path in files:
      target = os.path.join(staging, os.path.relpath(path, source))
      os.makedirs(os.path.dirname(target), exist_ok=True)
      shutil.copyfile(path, target)
    model_name = _model_file(source)[: -len(MODEL_SUFFIX)]
    name = _free_folder_name(model_name, web_dir)
    os.rename(staging, os.path.join(web_dir, name))
    return name
  except BaseException:
    shutil.rmtree(staging, ignore_errors=True)
    raise


def _extract_zip(archive: zipfile.ZipFile, target: str, encoding: str) -> None:
  for info in archive.infolist():
    name = info.filename
    if not info.flag_bits & 0x800:  # 沒有標示 UTF-8 的檔名要自己解碼
      name = name.encode("cp437").decode(encoding)
    parts = [p for p in re.split(r"[/\\]", name) if p not in ("", ".")]
    if not parts or ".." in parts or ":" in name:
      continue
    if info.is_dir() or os.path.splitext(name)[1].lower() not in MODEL_FILES:
      if not name.lower().endswith(".moc"):
        continue
    path = os.path.join(target, *parts)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with archive.open(info) as source, open(path, "wb") as output:
      shutil.copyfileobj(source, output)


def _import_zip(path: str, web_dir: str) -> list:
  try:
    with zipfile.ZipFile(path) as archive:
      infos = archive.infolist()
      if (
          len(infos) > MAX_IMPORT_FILES
          or sum(i.file_size for i in infos) > MAX_IMPORT_BYTES
      ):
        raise ModelError("壓縮檔內容太大，請只壓縮模型本身的資料夾")
      if any(i.flag_bits & 0x1 for i in infos):
        raise ModelError("壓縮檔有密碼，請先自行解壓縮再匯入資料夾")
      problem = None
      # 中文模型的 ZIP 常用各地編碼，逐一嘗試到檔名和模型設定對得起來
      for encoding in ("utf-8", "gbk", "big5", "shift_jis", "cp437"):
        with tempfile.TemporaryDirectory(prefix="ai_pet_") as folder:
          try:
            _extract_zip(archive, folder, encoding)
            return _import_folder(folder, web_dir)
          except UnicodeError:
            continue
          except ModelError as e:
            problem = problem or e
      raise problem or ModelError("看不懂壓縮檔裡的檔名，請先解壓縮再匯入資料夾")
  except (zipfile.BadZipFile, NotImplementedError, EOFError) as e:
    raise ModelError("這個 ZIP 檔已損壞或格式不支援") from e


def _import_folder(path: str, web_dir: str) -> list:
  folders = _find_model_folders(path)
  for folder in folders:
    check_model(folder)  # 先全部檢查，避免只匯入一半
  return [_copy_model(folder, web_dir) for folder in folders]


def import_models(path: str, web_dir: str = MODEL_DIR) -> list:
  """匯入資料夾、ZIP 或 .model3.json，回傳新增的資料夾名稱。"""
  path = os.path.abspath(path)
  try:
    if path.endswith(MODEL_SUFFIX):
      path = os.path.dirname(path)
    if os.path.isdir(path):
      root = os.path.realpath(web_dir)
      real = os.path.realpath(path)
      if real == root or real.startswith(root + os.sep):
        raise ModelError("這個模型已經在角色清單裡了")
      return _import_folder(path, web_dir)
    if path.lower().endswith(".zip"):
      return _import_zip(path, web_dir)
  except OSError as e:
    raise ModelError(f"檔案讀寫失敗：{e.strerror or e}") from e
  raise ModelError("請選擇模型資料夾或 ZIP 檔（RAR、7z 請先解壓縮）")


# ----------------- 產生模型描述 -----------------
def _find_files(folder: str, suffix: str) -> list:
  found = []
  for root, _, files in os.walk(folder):
    for filename in sorted(files):
      if filename.endswith(suffix):
        relative = os.path.relpath(os.path.join(root, filename), folder)
        found.append((filename[: -len(suffix)], relative.replace("\\", "/")))
  return found


def _vtube_info(folder: str) -> dict:
  for _, relative in _find_files(folder, ".vtube.json"):
    try:
      data = _load(os.path.join(folder, relative))
    except (OSError, ValueError):
      continue
    if isinstance(data, dict):
      return data
  return {}


def _parameter_ids(folder: str) -> set:
  for _, relative in _find_files(folder, ".cdi3.json"):
    try:
      return {p["Id"] for p in _load(os.path.join(folder, relative))["Parameters"]}
    except (OSError, ValueError, KeyError, TypeError):
      continue
  return set()


def _drop_missing(folder: str, references: dict) -> None:
  """拿掉指向不存在檔案的選用項目，不讓一個缺檔害整個模型載入失敗。"""
  for key in ("Physics", "Pose", "UserData", "DisplayInfo"):
    if key in references and not _inside(folder, references[key]):
      del references[key]
  references["Expressions"] = [
      e
      for e in references.get("Expressions") or []
      if e.get("Name") and _inside(folder, e.get("File"))
  ]
  motions = {}
  for group, items in (references.get("Motions") or {}).items():
    kept = [m for m in items if _inside(folder, m.get("File"))]
    for motion in kept:
      if "Sound" in motion:
        del motion["Sound"]  # 模型自帶語音會和朗讀重疊
    if kept:
      motions[group] = kept
  references["Motions"] = motions


def _escape_paths(references: dict) -> None:
  """檔名可能含有 # 或 % 等在網址裡有特殊意義的字元。"""
  for key in ("Moc", "Physics", "Pose", "UserData", "DisplayInfo"):
    if key in references:
      references[key] = quote(references[key])
  references["Textures"] = [quote(t) for t in references["Textures"]]
  items = list(references["Expressions"])
  for group in references["Motions"].values():
    items.extend(group)
  for item in items:
    item["File"] = quote(item["File"])


def _mouth(settings: dict, vtube: dict):
  for setting in vtube.get("ParameterSettings") or []:
    if setting.get("Input") == "MouthOpen" and setting.get("OutputLive2D"):
      return setting["OutputLive2D"], float(setting.get("OutputRangeUpper") or 1.0)
  for group in settings.get("Groups") or []:
    if group.get("Name") == "LipSync" and group.get("Ids"):
      return group["Ids"][0], 1.0
  return "ParamMouthOpenY", 1.0


def _eyes(settings: dict, vtube: dict, ids: set) -> list:
  """打瞌睡時要閉上的眼睛參數。"""
  names = [
      s["OutputLive2D"]
      for s in vtube.get("ParameterSettings") or []
      if s.get("Input") in ("EyeOpenLeft", "EyeOpenRight") and s.get("OutputLive2D")
  ]
  for group in settings.get("Groups") or []:
    if group.get("Name") == "EyeBlink":
      names.extend(group.get("Ids") or [])
  names = list(dict.fromkeys(names)) or ["ParamEyeLOpen", "ParamEyeROpen"]
  return [n for n in names if not ids or n in ids]


def _guess_moods(expressions: list, motions: list) -> dict:
  effects = [(n, f"exp:{n}") for n in expressions] + [
      (n, f"motion:{n}") for n in motions
  ]
  moods = {}
  for mood, keywords in MOOD_KEYWORDS.items():
    for keyword in keywords:
      match = next((e for name, e in effects if keyword in name.lower()), None)
      if match:
        moods[mood] = match
        break
  return moods


def build_model(model: str, web_dir: str = MODEL_DIR) -> dict:
  """產生傳給網頁的模型描述。"""
  if model == BUILTIN:
    return {
        "builtin": True,
        "expressions": [],
        "motionGroups": [],
        "moods": {},
        "view": dict(DEFAULT_VIEW),
    }
  folder = os.path.join(web_dir, model)
  check_model(folder)
  filename = _model_file(folder)
  settings = _load(os.path.join(folder, filename))
  references = settings["FileReferences"]
  settings["url"] = Path(os.path.abspath(folder), filename).as_uri()

  _drop_missing(folder, references)
  if not references["Expressions"]:
    references["Expressions"] = [
        {"Name": name, "File": path} for name, path in _find_files(folder, ".exp3.json")
    ]

  vtube = _vtube_info(folder)
  motions = references["Motions"]
  if not motions:
    idle_file = (vtube.get("FileReferences") or {}).get("IdleAnimation") or ""
    for name, path in _find_files(folder, ".motion3.json"):
      is_idle = os.path.basename(path) == idle_file or "idle" in name.lower()
      motions.setdefault("Idle" if is_idle else name, []).append({"File": path})
  _escape_paths(references)

  expressions = [e["Name"] for e in references["Expressions"]]
  groups = [g for g in motions if g != "Idle"]
  ids = _parameter_ids(folder)
  mouth, mouth_max = _mouth(settings, vtube)

  def pick(*candidates):
    return next((c for c in candidates if c in ids), candidates[0])

  return {
      "settings": settings,
      "expressions": expressions,
      "motionGroups": groups,
      "moods": _guess_moods(expressions, groups),
      "view": dict(DEFAULT_VIEW),
      "mouth": mouth,
      "mouthMax": mouth_max,
      "eyes": _eyes(settings, vtube, ids),
      "eyeX": pick("ParamEyeBallX", "EyeBallX"),
      "eyeY": pick("ParamEyeBallY", "EyeBallY"),
  }


def customize(data: dict, custom: dict) -> dict:
  """套用使用者對這個角色的構圖與表情設定。"""
  effects = {f"exp:{n}" for n in data["expressions"]}
  effects |= {f"motion:{n}" for n in data["motionGroups"]}
  moods = {**data["moods"], **(custom.get("moods") or {})}
  return {
      **data,
      "view": {**DEFAULT_VIEW, **(custom.get("view") or {})},
      "moods": {m: e for m, e in moods.items() if e in effects},
  }
