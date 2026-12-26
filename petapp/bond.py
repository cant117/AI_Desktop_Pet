"""好感度與心情。全部在本機計算，不需要呼叫 AI。"""

from datetime import datetime

LEVELS = [
    (0, "陌生", "還不太熟，會保持一點距離"),
    (20, "熟悉", "像朋友一樣自然相處"),
    (45, "親近", "會主動關心主人，偶爾撒嬌"),
    (70, "信賴", "很依賴主人，願意說心裡話"),
    (90, "形影不離", "非常珍惜主人，語氣親暱"),
]

# 互動 -> (好感, 心情, 冷卻秒數)
EFFECTS = {
    "chat": (1, 3, 0),
    "head": (1, 6, 30),
    "poke": (0, -2, 0),
    "annoy": (-1, -12, 0),
    "cry": (0, -5, 0),
    "greet": (1, 5, 3600),
    "focus": (2, 5, 0),
}
DAILY_CAP = 15  # 每天最多增加的好感，避免一直點就滿
CALM = 60  # 心情會慢慢回到這個值
RECOVER_PER_HOUR = 10


def new_bond() -> dict:
  return {
      "affinity": 20.0,
      "mood": 60.0,
      "seen": "",
      "day": "",
      "gained": 0.0,
      "cooldowns": {},
  }


def _clamp(value: float) -> float:
  return max(0.0, min(100.0, value))


class Bond:

  def __init__(self, data: dict):
    self.data = data
    for key, value in new_bond().items():
      data.setdefault(key, value)

  @property
  def affinity(self) -> int:
    return round(self.data["affinity"])

  @property
  def mood(self) -> int:
    return round(self.data["mood"])

  @property
  def level(self) -> tuple:
    return [entry for entry in LEVELS if self.data["affinity"] >= entry[0]][-1]

  @property
  def mood_label(self) -> str:
    if self.mood >= 75:
      return "非常開心"
    if self.mood >= 50:
      return "心情不錯"
    if self.mood >= 30:
      return "有點悶"
    return "鬧彆扭"

  @property
  def is_sulking(self) -> bool:
    return self.mood < 30

  def settle(self, now: datetime = None) -> None:
    """依經過的時間調整：心情慢慢平復，太久沒理他會失落。"""
    now = now or datetime.now()
    data = self.data
    try:
      hours = (now - datetime.fromisoformat(data["seen"])).total_seconds() / 3600
    except ValueError:
      hours = 0
    data["seen"] = now.isoformat(timespec="seconds")
    if hours >= 48:  # 隔一天沒聊很正常，兩天以上才會失落
      days = int(hours // 24) - 1
      data["affinity"] = _clamp(data["affinity"] - min(5, days))
      data["mood"] = max(15.0, CALM - 15.0 * days)
    elif hours > 0:
      step = hours * RECOVER_PER_HOUR
      gap = CALM - data["mood"]
      data["mood"] += max(-step, min(step, gap))

  def react(self, kind: str, now: datetime = None):
    """套用一次互動。升級時回傳新的關係名稱，否則回傳 None。"""
    now = now or datetime.now()
    self.settle(now)
    affinity, mood, cooldown = EFFECTS[kind]
    data = self.data
    before = self.level
    if cooldown:
      last = data["cooldowns"].get(kind, 0)
      if 0 <= now.timestamp() - last < cooldown:
        return None
      data["cooldowns"][kind] = now.timestamp()
    today = now.date().isoformat()
    if data["day"] != today:
      data["day"], data["gained"] = today, 0.0
    if affinity > 0:
      affinity = max(0.0, min(affinity, DAILY_CAP - data["gained"]))
      data["gained"] += affinity
    data["affinity"] = _clamp(data["affinity"] + affinity)
    data["mood"] = _clamp(data["mood"] + mood)
    return self.level[1] if self.level[0] > before[0] else None

  def prompt(self, stages: dict = None) -> str:
    """stages 是角色在各個關係階段的態度，沒寫的階段用通用的。"""
    _, name, attitude = self.level
    attitude = ((stages or {}).get(name) or attitude).rstrip("。")
    return (
        f"【目前關係】：對主人的好感是「{name}」（{self.affinity}/100），{attitude}。"
        f"現在{self.mood_label}。請在不違背人設的前提下，讓語氣自然反映關係與心情，"
        "不要直接說出數字。"
    )
