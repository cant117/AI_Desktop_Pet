"""查 GitHub 上有沒有新版本。

只讀公開的發布資訊，不會自動下載或安裝，要不要更新由使用者決定。
"""

import re

import requests

from . import VERSION
from .errors import LLMError

API = "https://api.github.com/repos/cant117/Xiaoyu_Diary/releases/latest"  # 不含預先發行的版本
PAGE = "https://github.com/cant117/Xiaoyu_Diary/releases/latest"


def _number(version) -> tuple:
  found = re.fullmatch(r"v?(\d{1,4})\.(\d{1,4})\.(\d{1,4})", version) if isinstance(version, str) else None
  return tuple(map(int, found.groups())) if found else ()


def is_newer(version: str, current: str = VERSION) -> bool:
  return _number(version) > _number(current)


def find_update() -> str:
  """回傳比現在新的版本號，例如 1.8.0。已經是最新版時回傳空字串。"""
  try:
    response = requests.get(API, timeout=(5, 10), headers={"Accept": "application/vnd.github+json"})
    if response.status_code in (403, 429):
      raise LLMError("GitHub 暫時不給查，請晚點再試")
    response.raise_for_status()
    tag = response.json()["tag_name"]
  except requests.exceptions.RequestException as e:
    raise LLMError("連不上 GitHub，請檢查網路") from e
  except (ValueError, KeyError, TypeError) as e:
    raise LLMError("看不懂 GitHub 回傳的內容") from e
  return ".".join(map(str, _number(tag))) if is_newer(tag) else ""
