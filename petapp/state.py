"""每個角色各自的記憶、關係與日記。"""

import os

from .bond import new_bond
from .config import MEMORY_FILE, STATE_FILE, read_json, write_json
from .memory import DEFAULT_MEMORY, clean_memory

JOURNAL_DAYS = 7


class StateStore:

  def __init__(self, path: str = STATE_FILE):
    self.path = path
    loaded = read_json(path, {})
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
    if not isinstance(state.get("bond"), dict):
      state["bond"] = new_bond()
    if not isinstance(state.get("journal"), dict):
      state["journal"] = {}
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

  def write_journal(self, state: dict, day: str, text: str) -> None:
    journal = state["journal"]
    journal[day] = text[:300]
    for old in sorted(journal)[:-JOURNAL_DAYS]:
      del journal[old]

  def forget(self, folder: str) -> None:
    self._data.pop(folder, None)

  def save(self) -> None:
    write_json(self.path, self._data)
