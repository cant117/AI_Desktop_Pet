"""長期記憶的整理，以及提醒事項。"""

from datetime import date, datetime, time, timedelta
import json
import re
import threading
import uuid

from .config import REMINDER_FILE, read_json, write_json

MEMORY_FIELDS = {
    "habits": ("習慣與偏好", 4),
    "games": ("常玩遊戲與活動", 4),
    "notes": ("近期備忘與心情", 3),
}

DEFAULT_MEMORY = {
    "habits": ["喜歡摸小貓的頭", "偶爾熬夜摸魚"],
    "games": [],
    "notes": ["主人目前還沒有告訴我更多秘密喵~"],
}

EXTRACT_SYSTEM = "你是一個記憶提煉助理，只輸出純 JSON。"


def clean_memory(data) -> dict:
  if not isinstance(data, dict):
    raise ValueError("記憶格式不正確")
  result = {}
  for field in MEMORY_FIELDS:
    items = data.get(field) or []
    if not isinstance(items, list):
      raise ValueError("記憶格式不正確")
    result[field] = [str(x).strip() for x in items if str(x).strip()]
  return result


def memory_prompt(data: dict) -> str:
  def join(field, separator, fallback):
    return separator.join(data.get(field, [])) or fallback

  return (
      "【對主人的長期印象與記憶本】：\n"
      f"- 主人的習慣偏好：{join('habits', '、', '尚不明確')}\n"
      f"- 常玩遊戲與活動：{join('games', '、', '尚無常玩遊戲記錄')}\n"
      f"- 近期互動與心情備忘：{join('notes', '；', '暫無特殊備忘')}\n"
      "（提示：在合適的聊天時機，自然融入你對主人的這些長期記憶，顯得你一直默默在關注主人。）"
  )


def extract_prompt(memory: dict, history: list, today: str = "") -> str:
  return (
      f"現有主人記憶資料庫：\n{json.dumps(memory, ensure_ascii=False)}\n\n"
      f"今天稍早的摘要：{today or '（還沒有）'}\n\n"
      f"最近的對話與活動紀錄：\n{json.dumps(history, ensure_ascii=False)}\n\n"
      "請根據上述紀錄，更新對主人的印象記憶。提取重點，保持精煉，"
      "仍然正確的舊記憶要保留。系統事件不是主人說的話，不要當成主人的喜好。\n"
      "today 請用一兩句話總結今天和主人聊過的事，要合併稍早的摘要。\n"
      "請僅以標準 JSON 格式回傳，格式如下：\n"
      '{"habits": ["最多4項"], "games": ["最多4項"], "notes": ["最多3項"], "today": "摘要"}'
  )


def parse_extracted(raw: str) -> tuple:
  """回傳 (記憶, 今日摘要)。"""
  match = re.search(r"\{[\s\S]*\}", raw)
  if not match:
    raise ValueError("模型沒有回傳 JSON")
  loaded = json.loads(match.group(0))
  data = clean_memory(loaded)
  if not any(data.values()):
    raise ValueError("模型回傳了空的記憶")  # 不要讓一次壞回覆洗掉整本記憶
  today = loaded.get("today")
  return (
      {k: v[: MEMORY_FIELDS[k][1]] for k, v in data.items()},
      today.strip() if isinstance(today, str) else "",
  )


# ----------------- 提醒事項 -----------------
REPEATS = {"": "一次", "daily": "每天", "weekdays": "平日", "weekly": "每週"}


def _advance(due: datetime, repeat: str) -> datetime:
  due += timedelta(days=7 if repeat == "weekly" else 1)
  while repeat == "weekdays" and due.weekday() >= 5:
    due += timedelta(days=1)
  return due


def first_due(clock: str, repeat: str = "", weekday: int = None, now: datetime = None):
  """由 "HH:MM" 算出下一次的時間。weekday 為 1（週一）到 7（週日）。"""
  now = now or datetime.now()
  try:
    due = datetime.combine(now.date(), time.fromisoformat(clock.strip()))
  except ValueError as e:
    raise ValueError("時間格式要像 08:30") from e
  if due <= now:
    due += timedelta(days=1)
  if repeat == "weekdays":
    while due.weekday() >= 5:
      due += timedelta(days=1)
  elif repeat == "weekly" and weekday:
    if not 1 <= weekday <= 7:
      raise ValueError("星期要是 1 到 7")
    due += timedelta(days=(weekday - due.isoweekday()) % 7)
  return due


class ReminderStore:
  """工具在背景執行緒新增提醒、主視窗定時取出，因此需要鎖。"""

  def __init__(self, path: str = REMINDER_FILE):
    self.path = path
    self._lock = threading.Lock()
    self._items = []
    loaded = read_json(path, [])
    for item in loaded if isinstance(loaded, list) else []:
      try:
        datetime.fromisoformat(item["due"])
        repeat = item.get("repeat", "")
        self._items.append({
            **{k: str(item[k]) for k in ("id", "text", "due")},
            "repeat": repeat if repeat in REPEATS else "",
        })
      except (AttributeError, KeyError, TypeError, ValueError):
        continue

  def items(self) -> list:
    with self._lock:
      return sorted((dict(i) for i in self._items), key=lambda i: i["due"])

  def today(self) -> list:
    prefix = date.today().isoformat()
    return [i for i in self.items() if i["due"].startswith(prefix)]

  def add(self, text: str, minutes: float) -> datetime:
    if not 0 < minutes <= 60 * 24 * 365:
      raise ValueError("提醒時間必須在一年以內")
    return self.add_at(text, datetime.now() + timedelta(minutes=minutes))

  def add_at(self, text: str, due: datetime, repeat: str = "") -> datetime:
    text = text.strip()
    if not text:
      raise ValueError("提醒內容是空的")
    if repeat not in REPEATS:
      raise ValueError("不支援這種重複方式")
    with self._lock:
      self._items.append({
          "id": uuid.uuid4().hex[:8],
          "text": text[:200],
          "due": due.isoformat(timespec="seconds"),
          "repeat": repeat,
      })
      write_json(self.path, self._items)
    return due

  def remove(self, reminder_id: str) -> None:
    with self._lock:
      self._items = [i for i in self._items if i["id"] != reminder_id]
      write_json(self.path, self._items)

  def pop_due(self, now: datetime = None) -> list:
    now = now or datetime.now()
    due, kept = [], []
    with self._lock:
      for item in self._items:
        when = datetime.fromisoformat(item["due"])
        if when > now:
          kept.append(item)
          continue
        due.append(dict(item))
        if item["repeat"]:
          # 關機好幾天也只提醒一次，直接排到下一個未來的時間
          while when <= now:
            when = _advance(when, item["repeat"])
          kept.append({**item, "due": when.isoformat(timespec="seconds")})
      if due:
        self._items = kept
        write_json(self.path, self._items)
    return due
