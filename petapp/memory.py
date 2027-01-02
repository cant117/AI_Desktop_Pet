"""長期記憶的整理，以及提醒事項。"""

from datetime import date, datetime, time, timedelta
import json
import re
import threading
import uuid

from .companion import parse_birthday, planned_event
from .config import REMINDER_FILE, read_json, write_json
from .diary import (
    _QUESTION, _features, day_label, fact_key, is_event, is_grounded, is_over, match_score,
    mentioned_days, pin_dates, query_words, statements, transcript,
    verified_entry,
)

MEMORY_FIELDS = {  # 欄位 -> (名稱, 每次最多提供幾項給模型)，不限制儲存筆數
    "profile": ("重要的事", 15),
    "habits": ("習慣與偏好", 15),
    "games": ("常玩遊戲與活動", 10),
    "notes": ("近期備忘與心情", 6),
}

DEFAULT_MEMORY = {field: [] for field in MEMORY_FIELDS}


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


_IMPORTANT = re.compile(r"生日|名字|我叫|叫我|姓名|過敏|家人|父母|爸|媽|哥|姐|姊|弟|妹|寵物|禁忌|務必|一定要記")
_MOOD = re.compile(r"緊張|擔心|難過|開心|焦慮|失落|沮喪|壓力|煩惱|心情|好累|好轉|好多了|放心了")


def select_memory(data: dict, today: date, query="", stats=None, cares=None, *, related_only=False) -> dict:
  """儲存和提示分開，相關性優先，反覆確認、近期和重要資訊加權。"""
  stats, cares = stats or {}, cares or {}
  wanted = query_words(query)
  if related_only and not wanted:
    return {field: [] for field in MEMORY_FIELDS}
  span = mentioned_days(query, today) if related_only else None
  recent = bool(re.search("最近|這幾天|前幾天", query))
  selected = {}
  seen = set()
  for field, (_, limit) in MEMORY_FIELDS.items():
    ranked = []
    items = data.get(field, [])
    order = range(len(items))
    if related_only:
      order = sorted(order, key=lambda i: (stats.get(items[i], {}).get("day", ""), i), reverse=True)
    for index in order:
      item = items[index]
      info = stats.get(item, {})
      if related_only:
        key = fact_key(item) or item
        if key in seen:
          continue
        seen.add(key)
      hits = match_score(wanted, _features(item), query) if wanted else 0
      if related_only and not hits:
        continue
      last = date.fromisoformat(info["day"]) if info else None
      if span and not recent and not (last and span[0] <= last <= span[1]):
        continue  # 沒有日期根據，不能拿現在的印象回答指定那天的事。
      age = max(0, (today - last).days) if last else None
      score = hits * 20 + 5 * bool(_IMPORTANT.search(item)) + min(4, info.get("count", 0))
      if age is not None:
        score += 3 / (1 + age / 7)
      if field == "notes":
        if cares.get(item) == "done":
          continue
        # 追問最近的感受時可回看一週，排版時會標明是哪一天。
        mood_days = 7 if related_only and recent else 3
        if age is not None and age > mood_days and _MOOD.search(item) and item not in cares:
          continue
        if is_over(item, today):
          score -= 8
          if age is not None and age > 7 and not hits:
            continue
        elif item in cares:
          score += 4
      ranked.append((score, index, item))
    remaining = {"profile": 380, "habits": 300, "games": 200, "notes": 260}[field]
    selected[field] = []
    for _, _, item in sorted(ranked, reverse=True):
      if len(selected[field]) >= (min(limit, 3) if related_only else limit):
        break
      if len(item) <= remaining:
        selected[field].append(item)
        remaining -= len(item)
  return selected


def note_facts(data: dict, query: str, stats: dict) -> list:
  """小本子直接照欄位順序列完。超過總字數才排序，不套用固定提示的各欄上限。"""
  items = list(dict.fromkeys(s for field in MEMORY_FIELDS for s in data.get(field, ()) if s.strip()))
  left = 600
  if sum(map(len, items)) > left:
    wanted = query_words(query)

    def rank(item):
      info = stats.get(item, {})
      return (match_score(wanted, _features(item), query), bool(_IMPORTANT.search(item)),
              info.get("day", ""), info.get("count", 0))

    # 同分時讓各欄的前幾項優先。
    order = {s: i for field in MEMORY_FIELDS for i, s in enumerate(data.get(field, ()))}
    items.sort(key=lambda s: (rank(s), -order[s]), reverse=True)
  facts = []
  for item in items:
    if len(item) <= left:
      facts.append((stats.get(item, {}).get("day", ""), item))
      left -= len(item)
  return facts


# 她還不知道主人哪方面的事：(欄位, 知道的話會出現的詞, 要問的事)。詞是空的代表那欄有兩項以上就算知道。
CURIOUS = (
    ("profile", ("學校", "工作", "上班", "讀", "系", "公司", "大學", "高中", "學生", "老師"), "主人在讀書還是在工作、做什麼"),
    ("games", (), "主人平常喜歡玩什麼遊戲，或空閒時都做什麼"),
    ("habits", (), "主人喜歡吃什麼、有什麼小習慣"),
    ("profile", ("貓", "狗", "寵物", "家人", "爸", "媽", "哥", "姊", "姐", "弟", "妹"), "主人家裡有誰、有沒有養寵物"),
)
CURIOUS_PER_DAY = 2  # 一天最多好奇幾次，太常問會像在填問卷
CURIOUS_GAP = 6  # 至少隔幾句才再問
CURIOUS_AGAIN_DAYS = 7  # 問過還是不知道，隔幾天才再問同一件事


def curious_topic(memory: dict, asked: dict, today: date) -> str:
  """回傳還不知道、最近也沒問過的事，沒有就是空字串。asked 是 {要問的事: 問的日期}。"""
  for field, words, topic in CURIOUS:
    items = memory.get(field, [])
    known = any(w in item for item in items for w in words) if words else len(items) >= 2
    last = asked.get(topic)
    if not known and not (last and (today - date.fromisoformat(last)).days < CURIOUS_AGAIN_DAYS):
      return topic
  return ""


def memory_prompt(data: dict, today: date = None, stats=None, cares=None) -> str:
  data = select_memory(data, today or date.today(), stats=stats, cares=cares)
  return format_memory(data, today, stats)


def format_memory(data: dict, today: date, stats: dict) -> str:
  """選過的印象直接排版，避免重算排序或把空欄位也送給模型。"""
  if not any(data.values()):
    return ""
  data = data.copy()
  if today:
    notes = []
    for note in data["notes"]:
      if is_over(note, today):
        notes.append(f"{note}（已經過了）")
      elif stats and note in stats and _MOOD.search(note):
        notes.append(f"{day_label(date.fromisoformat(stats[note]['day']))}當時：{note}")
      else:
        notes.append(note)
    data["notes"] = notes

  lines = [f"- {MEMORY_FIELDS[k][0]}：{'；'.join(items)}" for k, items in data.items() if items]
  return (
      "【對主人的長期印象與記憶本】：\n"
      + "\n".join(lines) +
      "\n（與話題有關才提起。以主人最新的更正為準，舊日記只代表當時。心情可能已變，"
      "主人傾訴時先聽他說，沒有把握就詢問，別把朋友或你自己的事當成主人的。）"
  )


def diary_prompt(name: str, persona: str, memory: dict, turns: list, day: date) -> tuple:
  """回傳 (系統提示, 訊息)，請角色把這段對話寫成日記並更新印象。"""
  weekday = "一二三四五六日"[day.weekday()]
  topic = " ".join(s for _, s, _ in turns if not is_event(s))
  memory = select_memory(memory, day, topic)
  return (
      f"你是「{name}」，正在寫自己的日記。你的個性：\n{persona[:600]}\n\n只輸出 JSON，不要輸出其他文字。",
      f"今天是 {day_label(day)}（星期{weekday}）。\n\n"
      f"你目前記得的事：\n{json.dumps(memory, ensure_ascii=False)}\n\n"
      f"接下來發生的事：\n{transcript(turns, day)}\n\n"
      "請整理成 JSON：\n"
      "diary：用「我」的口吻寫 1～4 句日記，稱呼對方「主人」，代稱用「他」。主人說的具體內容都要寫清楚，"
      "例如名字、日期、地點、數字、作品和心情，日期照括號裡的寫。只寫真的發生過的事，"
      "每件事各寫一句，不加推測、建議或未提到的情緒。你自己說的話可能有錯，不要當成主人的事。\n"
      "add：主人親口說的新資訊，寧可多記也不要漏，每項一句短句，寫清楚是誰的事（例如「主人的貓叫麻糬」），一項只寫一件事，沒有就留空。"
      "profile 放名字、生日、年紀、學校科系年級、工作、住的地方，以及家人、朋友、寵物的名字、種類和關係；"
      "habits 放喜歡和討厭的東西、不敢或不能吃的、作息、習慣和正在學的技能或軟體；"
      "games 放常玩的遊戲、常用的角色、常做的活動和正在追的作品；"
      "notes 放近期的計畫、擔心的事、心情和原因，心情要連原因一起寫（例如「下週三面試，很緊張」）。"
      "保留原本的主詞、否定和數字，提問、假設及轉述都不算主人的偏好。\n"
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


_CORRECTION = re.compile(r"不是|不再|不用|搞錯|記錯|更正|改成|改了|換成|沒有再|戒|取消|不.{1,6}了|分手|離職|搬")
_BIRTHDAY = re.compile(r"(?:我|主人)?的?生日(?:其實)?(?:是|在|：|:)?\s*\d{1,2}\s*[月/]\s*\d{1,2}[日號]?")
_PREFERENCE = re.compile(
    r"^(?:主人|我)?(?:現在|目前|最近)?(?:已經)?(?:最|很)?"
    r"(不再喜歡|不喜歡|討厭|喜歡|不再|不愛|愛|戒掉|戒|改|常|不(?=[喝吃玩]))(喝|吃|玩)?"
    r"([^，。！？、；,!?]{1,18}?)了?$"
)


_PET = re.compile(
    r"(?:我|我家|家裡)的?(貓咪|貓|狗狗|狗|兔子|倉鼠|鸚鵡|烏龜|刺蝟)(?:叫做?|名字叫)?"
    r"(?![很超好也都會是在今有不真還最已就又才])([\u4e00-\u9fff]{1,4}?)(?=[會是很都也好超在今又]|$)"
)
_RELATION = re.compile(
    r"(?![他她這那])([\u4e00-\u9fffA-Za-z]{1,4})是我的?"
    r"((?:高中|國中|國小|大學|研究所|公司|以前的)?(?:好朋友|朋友|同學|室友|同事|學長|學姊|學姐|學弟|學妹|表哥|表姊|表姐|表弟|表妹|堂哥|堂姊|堂姐|堂弟|堂妹))"
)


def _people(part: str) -> tuple:
  """寵物的名字和朋友是誰很重要，小模型卻常漏掉或弄丟名字，用原話直接記。
  回傳 (要記的句子, 名字, 關係)，沒有就是空字串。"""
  text = part.strip("。！!～~ ")
  pet = _PET.search(text)
  if pet and not _QUESTION.search(text):
    return f"主人的{pet[1]}叫{pet[2]}", pet[2], pet[1][0]
  relation = _RELATION.fullmatch(text)
  if relation:
    return f"{relation[1]}是主人的{relation[2]}", relation[1], relation[2][-2:]
  return "", "", ""


def _preference(text: str):
  """只比對簡單、主詞明確的偏好，不把「咖啡」和「咖啡牛奶」當成同一件事。"""
  match = _PREFERENCE.fullmatch(text.strip("。！ "))
  if not match:
    return None
  verb, action, subject = match.groups()
  if verb == "改" and not action:
    return None
  return subject.lower(), verb in ("不再喜歡", "不喜歡", "討厭", "不再", "不愛", "戒掉", "戒", "不")


def check_changes(turns: list, day: date, diary: str, add: dict, remove: list) -> tuple:
  """小模型會編造或亂刪，只留下主人真的說過的，並補上日期。"""
  said = "\n".join(pin_dates(text, day) for _, text, _ in turns if not is_event(text))
  add = {field: [pin_dates(item, day) for item in _grounded_parts(items, said)] for field, items in add.items()}
  # 小模型有時把同一個有日期的行程也放進永久資料，結果取消後仍會被提起。
  for field in ("profile", "habits", "games"):
    for item in list(add.get(field, [])):
      dated_plan = re.search(r"\d+[月/]\d+日?.{0,6}(?:要|打算|預計|準備)", item)
      event = planned_event(item, day, [])
      if event or (dated_plan and "生日" not in item):
        add[field].remove(item)
        if not event or planned_event(item, day, add.get("notes", [])):
          add.setdefault("notes", []).append(item)
  corrections = []
  for part, actor in statements(said):
    fact, name, kind = _people(part)
    if fact and not any(name in item and kind in item for items in add.values() for item in items):
      add.setdefault("profile", []).append(fact)
    if actor:
      continue
    if _CORRECTION.search(part):
      corrections.append(part)
    # 明確說出的偏好和感受即使模型漏寫也能保留。
    if len(part) > 60 or re.search(r"以前|曾經|小時候|或是|還是|聽說|過去|原本", part):
      continue
    if part.startswith("我") and _BIRTHDAY.fullmatch(part) and parse_birthday(part):
      profile = add.setdefault("profile", [])
      profile[:] = [item for item in profile if not _BIRTHDAY.fullmatch(item)]
      profile.append(part)
    elif part.startswith(("我", "現在戒", "改喝", "改吃", "改玩")):
      pref = _preference(part)
      if pref:
        habits = add.setdefault("habits", [])
        habits[:] = [item for item in habits if not ((other := _preference(item)) and other[0] == pref[0])]
        habits.append(part.removeprefix("我"))
    if planned_event(part, day, add.get("notes", [])):
      add.setdefault("notes", []).append(part)
    if _MOOD.search(part) and part.startswith(("我", "有點", "真的", "好", "很")):
      if not any(part in note for note in add.get("notes", [])):
        # 只記「好緊張」以後看不懂，整句比較短時連原因一起記
        whole = next((s.strip() for s in re.split(r"[。！!；;\n?？]", said) if part in s), part)
        note = whole if len(whole) <= 40 and not _QUESTION.search(whole) else part
        note = "主人" + note[1:] if note.startswith("我") else note  # 角色讀到「我」會當成自己的事
        notes = add.setdefault("notes", [])
        same = next((i for i, other in enumerate(notes) if _similar(note, other)), None)
        moods = [re.sub("^[好很]", "", m) for m in _MOOD.findall(note)]
        if same is None:
          notes.append(note)
        elif not all(m in notes[same] for m in moods):
          notes[same] = note  # 模型只寫了事情、漏了心情，用原話的整句
  remove = [item for item in remove if any(is_grounded(item, part, correction=True) for part in corrections)]
  return verified_entry(pin_dates(diary, day), turns, day), add, remove


def _grounded_parts(items: list, said: str) -> list:
  """小模型常把好幾件事寫成一句，只要一件對不上就整句被丟掉。對不上時拆開，留下對得上的部分。"""
  kept = []
  for item in items:
    if len(item) > 80 or item.startswith(("是", "的")):  # 沒有主詞，不知道在說誰
      continue
    if is_grounded(item, said):
      kept.append(item)
      continue
    parts = [p.strip() for p in re.split(r"[，,；;]", item)]
    if len(parts) > 1:
      # 「玩了三場」這種碎片沒有意義，至少要有兩個詞
      kept += [p for p in parts if len(_features(p)) >= 2 and not p.startswith(("是", "的")) and is_grounded(p, said)]
  return kept


def _similar(a: str, b: str) -> bool:
  """兩句心情講的是同一件事：詞重疊一半以上。"""
  x, y = set(_features(a)), set(_features(b))
  return bool(x and y) and len(x & y) >= 0.5 * min(len(x), len(y))


def merge_memory(memory: dict, add: dict, remove: list) -> dict:
  """只增減有變動的項目，模型漏寫舊記憶時才不會弄丟。"""
  result = {}
  known = {_plain(item) for items in memory.values() for item in items if item not in remove}
  for field in MEMORY_FIELDS:
    items = [item for item in memory.get(field, []) if item not in remove]
    for new in add.get(field, []):
      plain = _plain(new)
      if not plain:
        continue
      preference = _preference(new) if field == "habits" else None
      if preference:
        opposite = (preference[0], not preference[1])
        items = [item for item in items if _preference(item) != opposite]
      if field == "profile" and new.startswith("我") and _BIRTHDAY.fullmatch(new) and parse_birthday(new):
        # 複合資料、家人與寵物的生日都不能整筆覆寫。
        items = [item for item in items if not _BIRTHDAY.fullmatch(item) or parse_birthday(item) == parse_birthday(new)]
      if plain in known:
        continue
      known.add(plain)
      # 只有原文完整保留、後面補充細節才合併，避免誤刪同名的舊資料。
      items = [item for item in items if not (new.startswith(item) and new[len(item):].startswith(("叫", "，", "（")))]
      items.append(new)
    result[field] = items
  return result


def update_stats(state: dict, add: dict, day: date) -> None:
  """只保留仍在編輯器裡的記憶統計，手動刪除時一起清除。"""
  current = {item for group in state["memory"].values() for item in group}
  stats = {item: info for item, info in state.get("memory_stats", {}).items() if item in current}
  for item in {item for group in add.values() for item in group} & current:
    stats[item] = {"day": day.isoformat(), "count": stats.get(item, {}).get("count", 0) + 1}
  state["memory_stats"] = stats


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
