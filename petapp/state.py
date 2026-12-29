"""每個角色各自的記憶、關係與日記。"""

from datetime import date
import os

from .bond import new_bond
from .companion import STAGES
from .config import MEMORY_FILE, STATE_FILE, read_json, write_json
from .memory import DEFAULT_MEMORY, clean_memory
from .stories import LETTERS, clean_progress


def _is_day(text: str) -> bool:
  try:
    return date.fromisoformat(text).isoformat() == text
  except ValueError:
    return False


class StateStore:

  def __init__(self, path: str = STATE_FILE):
    self.path = path
    loaded = read_json(path, None)
    # 同步中或損壞的存檔可能暫時讀不到，不能用空白記憶覆蓋原檔。
    self._unreadable = os.path.exists(path) and (
        not isinstance(loaded, dict) or any(not isinstance(state, dict) for state in loaded.values())
    )
    self._data = {
        folder: state
        for folder, state in (loaded if isinstance(loaded, dict) else {}).items()
        if isinstance(state, dict)
    }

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
    if not isinstance(state.get("bond"), dict):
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
        if isinstance(turn, list) and len(turn) == 3 and all(isinstance(x, str) for x in turn)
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
    if not isinstance(state.get("celebrated"), str):
      state["celebrated"] = ""  # 最近一次慶祝重要日子的日期
    state["story"] = clean_progress(state.get("story"))
    letters = state.get("letters")  # 已經寫過心裡話的關係階段
    state["letters"] = [x for x in letters if x in LETTERS] if isinstance(letters, list) else []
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
    if self._unreadable:
      raise OSError("原本的記憶檔無法完整讀取，已保留原檔並暫停寫入。請確認檔案完整後重新開啟程式。")
    write_json(self.path, self._data)
