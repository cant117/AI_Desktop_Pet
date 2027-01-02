"""每個角色各自的記憶、關係與日記。"""

from datetime import date, datetime
import json
import os
import shutil
import tempfile

from .bond import new_bond
from .companion import STAGES
from .config import MEMORY_FILE, STATE_FILE, read_json, write_json, write_text_atomic
from .memory import DEFAULT_MEMORY, clean_memory
from .stories import LETTERS, clean_progress


def _is_day(text: str) -> bool:
  try:
    return date.fromisoformat(text).isoformat() == text
  except (TypeError, ValueError):
    return False


def _valid_turn(turn) -> bool:
  if not (isinstance(turn, list) and len(turn) == 3 and all(isinstance(x, str) for x in turn)):
    return False
  try:
    return datetime.fromisoformat(turn[0]).year > 1
  except ValueError:
    return False


def _valid_bond(bond) -> bool:
  def number(x):
    return type(x) in (int, float) and -1e15 < x < 1e15

  if not isinstance(bond, dict):
    return False
  cooldowns = bond.get("cooldowns", {})
  return (all(number(bond.get(k, 0)) and 0 <= bond.get(k, 0) <= 100 for k in ("affinity", "mood", "gained"))
          and isinstance(cooldowns, dict) and all(number(x) for x in cooldowns.values())
          and isinstance(bond.get("seen", ""), str))


def _valid_store(data) -> bool:
  """舊版可以缺欄位。主要資料格式錯誤時不能把清理過的空值存回去。"""
  if not isinstance(data, dict):
    return False
  for state in data.values():
    if not isinstance(state, dict) or not _valid_bond(state.get("bond", {})):
      return False
    memory, journal, pending = state.get("memory", {}), state.get("journal", {}), state.get("pending", [])
    if not isinstance(memory, dict) or any(
        not isinstance(items, list) or any(not isinstance(x, str) for x in items)
        for items in memory.values()
    ):
      return False
    if not isinstance(journal, dict) or any(not _is_day(k) or not isinstance(v, str) for k, v in journal.items()):
      return False
    if not isinstance(pending, list) or not all(map(_valid_turn, pending)):
      return False
  return True


class StateStore:

  def __init__(self, path: str = STATE_FILE):
    self.path = os.fspath(path)
    self.backup = self.path + ".bak"
    self._saved = None
    self._stamp = self._file_stamp()
    loaded = read_json(path, None)
    self.needs_recovery = (self._stamp is not None or os.path.exists(self.backup)) and not _valid_store(loaded)
    self._data = {
        folder: state
        for folder, state in (loaded if isinstance(loaded, dict) else {}).items()
        if isinstance(state, dict)
    }

  def _file_stamp(self):
    try:
      info = os.stat(self.path)
      return info.st_ino, info.st_mtime_ns, info.st_size
    except FileNotFoundError:
      return None

  def _check_unchanged(self):
    if self._file_stamp() != self._stamp:
      raise OSError("記憶檔已在程式外變更，為避免覆蓋，請先備份再重新開啟程式。")

  def recovery_data(self):
    data = read_json(self.backup, None)
    return data if _valid_store(data) else None

  def recover(self) -> str:
    """僅在本人同意後使用，原檔另外保留，任何一步失敗都不能用空白資料啟動。"""
    data = self.recovery_data()
    if not self.needs_recovery or data is None:
      raise OSError("無法使用記憶備份。")
    self._check_unchanged()
    original = ""
    if self._stamp is not None:
      with open(self.path, "rb") as source, tempfile.NamedTemporaryFile(
          dir=os.path.dirname(self.path), prefix="character_data.damaged-", suffix=".bak", delete=False
      ) as target:
        shutil.copyfileobj(source, target)
        original = target.name
    self._check_unchanged()
    write_json(self.path, data)
    self._stamp = self._file_stamp()
    self._data = data
    self.needs_recovery = False
    return original

  def get(self, folder: str) -> dict:
    state = self._data.setdefault(folder, {})
    try:
      state["memory"] = clean_memory(state.get("memory"))
    except ValueError:
      state["memory"] = {field: [] for field in DEFAULT_MEMORY}
    stats = state.get("memory_stats")
    current = {item for group in state["memory"].values() for item in group}
    state["memory_stats"] = {
        item: info for item, info in (stats if isinstance(stats, dict) else {}).items()
        if item in current and isinstance(info, dict) and _is_day(info.get("day"))
        and isinstance(info.get("count"), int) and info["count"] > 0
    }
    if not _valid_bond(state.get("bond")):
      state["bond"] = new_bond()
    journal = state.get("journal")
    state["journal"] = {
        day: text
        for day, text in (journal if isinstance(journal, dict) else {}).items()
        if isinstance(text, str) and _is_day(day)
    }
    pending = state.get("pending")  # 還沒寫進日記的對話：[時間, 主人說的, 角色說的]
    state["pending"] = [
        turn
        for turn in (pending if isinstance(pending, list) else [])
        if _valid_turn(turn)
    ]
    if not isinstance(state.get("met"), str) or not _is_day(state["met"]):
      # 舊版沒有記認識的日子，用第一篇日記代替
      state["met"] = min(state["journal"], default=date.today().isoformat())
    cares = state.get("cares")  # 放在心上的事：{事情: 已經提到哪個階段}
    state["cares"] = {
        note: stage
        for note, stage in (cares if isinstance(cares, dict) else {}).items()
        if isinstance(stage, str) and stage in STAGES
    }
    curious = state.get("curious")  # 想多認識主人：{"day": 日期, "count": 那天問了幾次, "asked": {要問的事: 日期}}
    if not (isinstance(curious, dict) and _is_day(curious.get("day")) and isinstance(curious.get("count"), int)
            and isinstance(curious.get("asked"), dict)):
      curious = {"day": date.today().isoformat(), "count": 0, "asked": {}}
    curious["asked"] = {k: v for k, v in curious["asked"].items() if isinstance(k, str) and _is_day(v)}
    state["curious"] = curious
    if not isinstance(state.get("celebrated"), str):
      state["celebrated"] = ""  # 最近一次慶祝重要日子的日期
    state["story"] = clean_progress(state.get("story"))
    letters = state.get("letters")  # 已經寫過心裡話的關係階段
    state["letters"] = [x for x in letters if isinstance(x, str) and x in LETTERS] if isinstance(letters, list) else []
    return state

  def adopt_legacy_memory(self, folder: str, path: str = MEMORY_FILE) -> None:
    """把舊版共用的 memory.json 交給目前的角色。"""
    if folder in self._data or not os.path.exists(path):
      return
    try:
      memory = clean_memory(read_json(path, None))
    except ValueError:  # 舊版遇到空白檔案時，用的是這份預設記憶
      memory = {field: list(items) for field, items in DEFAULT_MEMORY.items()}
    self._data[folder] = {"memory": memory}

  def forget(self, folder: str) -> None:
    self._data.pop(folder, None)

  def save(self) -> None:
    if self.needs_recovery:
      raise OSError("原本的記憶檔無法完整讀取，已保留原檔並暫停寫入。請確認檔案完整後重新開啟程式。")
    self._check_unchanged()
    # 設定滑桿和視窗位置也會觸發存檔，記憶沒變就不用重寫兩份日記。
    content = json.dumps(self._data, ensure_ascii=False, indent=2)
    if content == self._saved and os.path.isfile(self.backup):
      return
    self._saved = None
    write_text_atomic(self.path, content)
    self._stamp = self._file_stamp()
    # 鏡像最新內容，避免把已刪除的日記或印象長期留在上一版備份。
    try:
      write_text_atomic(self.backup, content)
      self._saved = content
    except OSError as exc:
      raise OSError("主檔已儲存，但備份尚未更新，可能仍含舊資料。請檢查可用空間與權限。") from exc
