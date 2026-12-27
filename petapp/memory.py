"""長期記憶的整理，以及提醒事項。"""

from datetime import date, datetime, time, timedelta
import json
import re
import threading
import uuid

from .config import REMINDER_FILE, read_json, write_json
from .diary import day_label, is_event, is_grounded, is_over, pin_dates, transcript

MEMORY_FIELDS = {  # 欄位 -> (名稱, 自動整理時最多保留幾項)
    "profile": ("重要的事", 15),
    "habits": ("習慣與偏好", 15),
    "games": ("常玩遊戲與活動", 10),
    "notes": ("近期備忘與心情", 6),
}

DEFAULT_MEMORY = {
    "profile": [],
    "habits": ["喜歡摸小貓的頭", "偶爾熬夜摸魚"],
    "games": [],
    "notes": ["主人目前還沒有告訴我更多秘密喵~"],
}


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


def memory_prompt(data: dict, today: date = None) -> str:
  if today:
    data = {**data, "notes": [
        f"{note}（已經過了）" if is_over(note, today) else note for note in data.get("notes", [])
    ]}

  def join(field, separator, fallback):
    return separator.join(data.get(field, [])) or fallback

  return (
      "【對主人的長期印象與記憶本】：\n"
      f"- 關於主人：{join('profile', '；', '尚不明確')}\n"
      f"- 主人的習慣偏好：{join('habits', '、', '尚不明確')}\n"
      f"- 常玩遊戲與活動：{join('games', '、', '尚無常玩遊戲記錄')}\n"
      f"- 近期互動與心情備忘：{join('notes', '；', '暫無特殊備忘')}\n"
      "（提示：在合適的聊天時機，自然融入你對主人的這些長期記憶，顯得你一直默默在關注主人。）"
  )


def diary_prompt(name: str, persona: str, memory: dict, turns: list, day: date) -> tuple:
  """回傳 (系統提示, 訊息)，請角色把這段對話寫成日記並更新印象。"""
  weekday = "一二三四五六日"[day.weekday()]
  return (
      f"你是「{name}」，正在寫自己的日記。你的個性：\n{persona[:600]}\n\n只輸出 JSON，不要輸出其他文字。",
      f"今天是 {day_label(day)}（星期{weekday}）。\n\n"
      f"你目前記得的事：\n{json.dumps(memory, ensure_ascii=False)}\n\n"
      f"接下來發生的事：\n{transcript(turns, day)}\n\n"
      "請整理成 JSON：\n"
      "diary：用「我」的口吻寫 1～4 句日記，稱呼對方「主人」，代稱用「他」。主人說的具體內容都要寫清楚，"
      "例如名字、日期、地點、數字、作品和心情，日期照括號裡的寫。只寫真的發生過的事，"
      "你自己說的話可能有錯，不要當成主人的事。\n"
      "add：主人親口說的新資訊，每項一句短句，只放以後還用得到的，沒有就留空。"
      "profile 放名字、生日、家人、寵物、工作或學校；habits 放喜歡、討厭和習慣；"
      "games 放常玩的遊戲和活動；notes 放近期的計畫和煩惱。\n"
      "remove：目前記得的事裡，被主人更正而不再正確的項目，原文照抄，沒有就留空。\n"
      '格式：{"diary": "", "add": {"profile": [], "habits": [], "games": [], "notes": []}, "remove": []}',
  )


def parse_diary(raw: str) -> tuple:
  """回傳 (日記, 新增的印象, 要移除的印象)。"""
  match = re.search(r"\{[\s\S]*\}", raw)
  try:
    loaded = json.loads(match[0] if match else "", strict=False)
  except ValueError:
    # 小模型偶爾會把後面的格式寫壞，至少把日記本文救回來
    text = re.search(r'"diary"\s*:\s*"((?:[^"\\]|\\.)*)"', raw)
    if not text:
      raise ValueError("模型沒有照格式回覆") from None
    loaded = {"diary": re.sub(r"\\(.)", lambda m: "\n" if m[1] == "n" else m[1], text[1])}
  diary = loaded.get("diary")
  if not isinstance(diary, str) or not diary.strip():
    raise ValueError("模型沒有寫出日記")
  add = loaded.get("add")
  add = {k: _flat(v) for k, v in add.items()} if isinstance(add, dict) else {}
  remove = loaded.get("remove")
  return (
      diary.strip()[:800],
      clean_memory(add),
      [str(x).strip() for x in remove] if isinstance(remove, list) else [],
  )


def _flat(items) -> list:
  """小模型有時會把 ["喜歡奶茶"] 寫成 [{"喜歡": "奶茶"}] 或 "喜歡奶茶"。"""
  if isinstance(items, str):
    return [items]
  if isinstance(items, dict):
    return [f"{k}：{v}" for k, v in items.items() if isinstance(v, (str, int)) and str(v)]
  if isinstance(items, list):
    return [text for item in items for text in (_flat(item) if isinstance(item, (str, dict)) else [])]
  return []


_CORRECTION = re.compile(r"不是|不再|不用|其實|搞錯|記錯|更正|改成|改了|換成|沒有再|戒|取消|不.{1,6}了|分手|離職|搬")


def check_changes(turns: list, day: date, diary: str, add: dict, remove: list) -> tuple:
  """小模型會編造或亂刪，只留下主人真的說過的，並補上日期。"""
  said = "\n".join(pin_dates(text, day) for _, text, _ in turns if not is_event(text))
  add = {
      field: [pin_dates(item, day) for item in items if is_grounded(item, said)]
      for field, items in add.items()
  }
  if _CORRECTION.search(said):
    remove = [item for item in remove if is_grounded(item, said)]
  else:
    remove = []
  return pin_dates(diary, day), add, remove


def merge_memory(memory: dict, add: dict, remove: list) -> dict:
  """只增減有變動的項目，模型漏寫舊記憶時才不會弄丟。"""
  known = {_plain(item) for items in memory.values() for item in items}
  result = {}
  for field, (_, limit) in MEMORY_FIELDS.items():
    items = [item for item in memory.get(field, []) if item not in remove]
    for new in add.get(field, []):
      plain = _plain(new)
      if not plain or plain in known:
        continue
      known.add(plain)
      # 「喜歡奶茶」之後說「喜歡奶茶，半糖」，留比較完整的那一項
      items = [item for item in items if _plain(item) not in plain] + [new[:80]]
    # 使用者自己寫的可能超過上限，只有新增時才捨棄最舊的
    keep = max(limit, len(memory.get(field, [])))
    result[field] = items[-keep:]
  return result


def _plain(text: str) -> str:
  return re.sub(r"[\W_]|主人|喵", "", text).lower()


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
  elif repeat in ("", "weekly") and weekday:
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
