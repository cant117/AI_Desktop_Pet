"""一起玩遊戲時的閒聊：多久聊一次、聊什麼不會重複。各個遊戲自己準備話題。"""

from collections import deque
import ctypes
import json
from pathlib import Path
import random
import re
import time

START = "（系統事件：一起玩遊戲時閒聊"
NEWS = "（系統事件：玩 "  # 遊戲裡剛發生的事
LEVELS = {  # 代號: (選單文字, 安靜多少秒之後開口)
    "chatty": ("愛聊天", (55, 100)),
    "normal": ("普通", (180, 300)),
    "quiet": ("安靜，只說重要的事", None),
}
AWAY_SECONDS = 180  # 這麼久沒碰鍵盤滑鼠，多半不在電腦前
REST_SECONDS = 50 * 60
KEEP = 2  # 對話紀錄只留最近幾次閒聊，才不會把主人說過的話擠掉
KEEP_GAME = 4  # 遊戲消息和命令也一樣


def away_seconds() -> float:
  class Info(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint), ("tick", ctypes.c_uint)]

  info = Info(ctypes.sizeof(Info))
  ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info))
  return ((ctypes.windll.kernel32.GetTickCount() - info.tick) & 0xFFFFFFFF) / 1000


class SmallTalk:

  def __init__(self, path: Path):
    self._path = path
    try:
      level = json.loads(path.read_text(encoding="utf-8")).get("level")
    except (OSError, ValueError, AttributeError):
      level = None
    self.level = level if level in LEVELS else "chatty"
    self._recent = deque(maxlen=6)
    self.last = ""
    self.begin()

  def begin(self) -> None:
    """開始玩一場新的。"""
    self._rested = time.monotonic()
    self._recent.clear()
    self.touch()

  def touch(self) -> None:
    """剛剛有人說話，重新計時。"""
    self._quiet_since = time.monotonic()
    wait = LEVELS[self.level][1]
    self._wait = random.uniform(*wait) if wait else None

  def set_level(self, level: str) -> None:
    self.level = level
    self.touch()
    try:
      self._path.write_text(json.dumps({"level": level}), encoding="utf-8")
    except OSError:
      pass  # 存不了就只有這次有效

  @property
  def due(self) -> bool:
    return self._wait is not None and time.monotonic() - self._quiet_since >= self._wait and away_seconds() < AWAY_SECONDS

  def pick(self, topics: list) -> tuple:
    """topics 是 [(代號, 要聊的事)]，最近聊過的先不選。"""
    now = time.monotonic()
    if now - self._rested >= REST_SECONDS:
      self._rested = now
      return "rest", "主人已經連續玩很久了，關心一下，提醒他喝口水、動一動"
    fresh = [topic for topic in topics if topic[0] not in self._recent] or topics
    choice = random.choice(fresh)
    self._recent.append(choice[0])
    self.last = choice[0]
    return choice


def prompt(topic: str) -> str:
  return (f"{START}。{topic}。像朋友坐在旁邊一起玩那樣，用一兩句話自然地說，"
          "跟前面說過的話不要重複。不要編造沒有寫的數字，也不要說成已經發生的事。）")


def trim(history: list, match, keep: int) -> None:
  """只留最近幾次這種話題，一問一答一起刪。match 判斷是不是這種話題。"""
  asked = [i for i, m in enumerate(history) if m["role"] == "user" and match(str(m["content"]))]
  for i in reversed(asked[:max(0, len(asked) - keep)]):
    del history[i:i + 2]


def personal(text: str, about_game) -> str:
  """拿掉和遊戲有關的句子，剩下的才值得記住。整段都在講遊戲就回傳空字串。"""
  clauses = [clause.strip() for clause in re.split(r"[，。！？,!?；;～~\n]+", text) if clause.strip()]
  kept = [clause for clause in clauses if not about_game(clause)]
  if len(kept) == len(clauses):
    return text
  rest = "，".join(kept)
  return rest if len(rest) >= 4 else ""  # 只剩名字或語助詞


def minecraft_topics(world: dict) -> list:
  if not world or not world.get("owner"):
    return []
  topics = [
      ("plan", "好奇主人接下來想蓋什麼或去哪裡探險，問問看"),
      ("help", "問主人需不需要你去採點什麼，舉一兩個你會採的東西"),
      ("dream", "說說你想在這個世界裡蓋一間什麼樣的小屋，問主人覺得怎麼樣"),
      ("pet", "聊聊如果在遊戲裡養一隻動物，你想養什麼，幫牠取個名字"),
      ("bet", "跟主人打個小賭，看誰先找到鑽石"),
      ("snack", "玩到有點嘴饞，聊聊遊戲裡哪種食物看起來最好吃"),
      ("scared", "偷偷承認你有點怕苦力怕，要主人保護你或你保護他"),
  ]
  if world.get("place"):
    topics.append(("place", f"你們現在在{world['place']}，聊聊你對這裡的感覺"))
  if world.get("rain"):
    topics.append(("rain", "遊戲裡正在下雨，聊聊下雨的心情"))
  if world.get("night"):
    topics.append(("night", "遊戲裡是晚上，聊聊晚上待在外面的感覺"))
  if world.get("items"):
    name, amount = max(world["items"].items(), key=lambda item: item[1])
    topics.append(("items", f"你身上有 {amount} 個{name}，問主人要不要，或說說可以拿來做什麼"))
  if world.get("monsters"):
    topics.append(("monsters", f"附近看得到{'、'.join(world['monsters'])}，小聲提醒主人"))
  return topics
