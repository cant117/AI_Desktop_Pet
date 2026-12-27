"""角色的日記：把對話寫成日記，聊天時再翻出相關的那幾段。

搜尋完全在本機進行，不需要額外的模型。
"""

from collections import Counter
from datetime import date, datetime, timedelta
import math
import re

DAY_STARTS_AT = 5  # 凌晨五點前都算前一天
DAY_CHARS = 6000  # 一天的日記最多這麼長，超過時捨棄最早的段落
RECENT_CHARS = 400  # 固定放進提示詞的最近日記
RECALL_CHARS = 700  # 每次翻日記最多帶出的內容
RECALL_PARTS = 4
PENDING_TURNS = 40  # 一直連不上 AI 時，最多保留這麼多輪還沒寫的對話
EVENT = "（系統事件："

WEEKDAYS = "一二三四五六日"


def logical_day(now: datetime) -> date:
  return (now - timedelta(hours=DAY_STARTS_AT)).date()


def day_label(day: date) -> str:
  return f"{day.month}月{day.day}日"


# ----------------- 日期 -----------------
_NUMBERS = {c: i for i, c in enumerate("零一二三四五六七八九十")} | {"兩": 2}
_NEAR = {"大前天": -3, "前天": -2, "昨天": -1, "昨晚": -1, "明天": 1, "明晚": 1, "後天": 2, "大後天": 3}
_NEAR_DAY = re.compile("(?:" + "|".join(sorted(_NEAR, key=len, reverse=True)) + ")")
_WEEK_DAY = re.compile(r"(上上|上|這|本|下下|下)個?(?:週|周|星期|禮拜)([一二三四五六日天])")
_WEEKS = {"上上": -2, "上": -1, "這": 0, "本": 0, "下": 1, "下下": 2}
_DATE = re.compile(r"(\d{1,2})\s*(?:月|/)\s*(\d{1,2})(?:\s*[日號])?(?![\d/])")
_DAYS_AGO = re.compile(r"(\d{1,3}|[一二兩三四五六七八九十])\s*天前")


def _week_day(match, today: date) -> date:
  monday = today - timedelta(days=today.weekday())
  weekday = WEEKDAYS.index(match[2].replace("天", "日"))
  return monday + timedelta(days=7 * _WEEKS[match[1]] + weekday)


def pin_dates(text: str, today: date) -> str:
  """「明天」過幾天就看不懂了，在後面補上真正的日期。"""
  text = re.sub(r"(\d{1,2})\s*月\s*(\d{1,2})\s*日", r"\1月\2日", text)

  def pin(match, day):
    if re.match(r"\s*[（(]?\d+(?:月|/)", match.string[match.end() :]):
      return match[0]  # 已經寫了日期
    return f"{match[0]}（{day_label(day)}）"

  text = _NEAR_DAY.sub(lambda m: pin(m, today + timedelta(days=_NEAR[m[0]])), text)
  return _WEEK_DAY.sub(lambda m: pin(m, _week_day(m, today)), text)


def is_over(text: str, today: date) -> bool:
  """寫明的日期是不是都過了，例如「12月19日看演唱會」。"""
  days = []
  for month, day in re.findall(r"(\d{1,2})月(\d{1,2})日", text):
    try:
      days.append(date(today.year, int(month), int(day)))
    except ValueError:
      continue
  # 差距超過半年的比較可能是明年的事，或是生日這類每年都有的日子
  return bool(days) and all(0 < (today - day).days < 180 for day in days)


def mentioned_days(text: str, today: date):
  """回傳話裡提到的過去日期範圍 (開始, 結束)，沒有提到就是 None。"""
  days = [today + timedelta(days=_NEAR[w]) for w in _NEAR_DAY.findall(text)]
  days += [_week_day(m, today) for m in _WEEK_DAY.finditer(text)]
  for m in _DAYS_AGO.finditer(text):
    days.append(today - timedelta(days=int(_NUMBERS.get(m[1], 0) or m[1])))
  for m in _DATE.finditer(text):
    for year in (today.year, today.year - 1):
      try:
        day = date(year, int(m[1]), int(m[2]))
      except ValueError:
        continue
      if day <= today:
        days.append(day)
        break
  days = [day for day in days if day <= today]
  if days:
    return min(days), max(days)
  monday = today - timedelta(days=today.weekday())
  if re.search(r"上個?(?:週|周|星期|禮拜)", text):
    return monday - timedelta(days=7), monday - timedelta(days=1)
  if re.search(r"上個?月", text):
    end = today.replace(day=1) - timedelta(days=1)
    return end.replace(day=1), end
  if re.search(r"前幾天|這幾天|最近", text):
    return today - timedelta(days=7), today
  return None


# ----------------- 搜尋 -----------------
_TOKEN = re.compile(r"\d{1,2}月\d{1,2}日|[a-z0-9]+|[\u3400-\u9fff]+")
_COMMON = set("的了嗎呢吧啊呀喔哦喵是我你妳您他她它牠們在有和與就都也很不沒說要想跟到會去來個這那什麼還記得過嘛一天人主")
_COMMON_WORDS = {
    "主人", "今天", "知道", "怎麼", "哪裡", "哪個", "時候", "可以", "覺得", "因為", "所以",
    "之前", "以前", "上次", "日記", "現在", "已經", "真的", "喜歡", "告訴", "幫我", "提醒",
}
_ASKS_MEMORY = re.compile(r"記得|記不記|忘了|忘記|上次|之前|以前|那天|那次|[說提聊講]過|日記|叫什麼|哪一?天|幾號|生日.*嗎|什麼時候")
_ASKS_BIRTHDAY = re.compile(r"我的?生日.*(?:哪|幾|什麼時候|嗎|[?？])|(?:記得|知道).*我的?生日")


def _tokens(text: str) -> dict:
  """回傳 {詞: 權重}。中文沒有空格，用相鄰兩個字當作詞，單字只當輔助。"""
  found = {}
  for run in _TOKEN.findall(text.lower()):
    if re.match(r"[a-z0-9]", run):
      if len(run) > 1:
        found[run] = 1.5
      continue
    for char in run:
      if char not in _COMMON:
        found.setdefault(char, 0.3)
    for i in range(len(run) - 1):
      pair = run[i : i + 2]
      if pair not in _COMMON_WORDS and not _COMMON.issuperset(pair):
        found[pair] = 1.0
  return found


def is_grounded(claim: str, said: str) -> bool:
  """claim 的內容是不是真的出現在主人說過的話裡，用來擋掉模型編造的事。"""
  spoken = re.sub(r"\s", "", said.lower())
  numbers = re.findall(r"\d+", claim)
  words = [w for w, weight in _tokens(claim).items() if weight >= 1 and not w[0].isdigit()]
  if any(number not in spoken for number in numbers) or not (words or numbers):
    return False
  return sum(word in spoken for word in words) >= len(words) * 0.4


def _parts(journal: dict) -> list:
  return [
      (day, part) for day in sorted(journal) for part in journal[day].split("\n") if part.strip()
  ]


def search(journal: dict, query: str, loose: bool = False) -> list:
  """依相關程度回傳 [(日期, 段落)]。loose 時只有單字相符也算。"""
  parts = _parts(journal)
  tokens = [_tokens(part) for _, part in parts]
  seen = Counter(token for found in tokens for token in found)
  wanted = _tokens(query)
  scored = []
  for (day, part), found in zip(parts, tokens):
    hits = wanted.keys() & found.keys()
    if not any(wanted[token] >= 1 for token in hits) and not (loose and hits):
      continue
    score = sum(wanted[t] * math.log(1 + len(parts) / seen[t]) for t in hits)
    scored.append((score, day, part))
  scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
  best = scored[0][0] if scored else 0
  return [(day, part) for score, day, part in scored if score >= best * 0.35]


def _clip(parts: list, limit: int) -> list:
  """依順序取到字數上限為止，至少留一段。"""
  kept, used = [], 0
  for day, part in parts:
    if kept and used + len(part) > limit:
      break
    kept.append((day, part[:limit]))
    used += len(part)
  return kept


def _with_neighbours(journal: dict, found: list) -> list:
  """同一天的前後段通常在講同一件事，有空間就一起帶上。"""
  parts, result = _parts(journal), list(found)
  for item in found:
    at = parts.index(item)
    for other in parts[max(0, at - 1) : at + 2]:
      if other[0] == item[0] and other not in result:
        result.append(other)
  return result


def _render(parts: list) -> str:
  days = {}
  for day, part in sorted(parts, key=lambda item: item[0]):
    days.setdefault(day, []).append(part)
  return "\n".join(
      f"{day_label(date.fromisoformat(day))}：{' '.join(texts)}" for day, texts in days.items()
  )


def recent(journal: dict, today: date) -> str:
  """最近幾天的日記，重新開啟桌寵後也接得上話題。"""
  since = (today - timedelta(days=3)).isoformat()
  parts = [item for item in _parts(journal) if item[0] >= since]
  kept = _clip(parts[::-1], RECENT_CHARS)[::-1]
  if not kept:
    return ""
  return f"【你最近寫的日記】：\n{_render(kept)}"


def recall(journal: dict, text: str, today: date) -> str:
  """依主人這句話翻日記，回傳要附在訊息前面的內容。"""
  asking = bool(_ASKS_MEMORY.search(text))
  span = mentioned_days(text, today)
  if span:
    first, last = span[0].isoformat(), span[1].isoformat()
    inside = {day: entry for day, entry in journal.items() if first <= day <= last}
    # 有指定日期時，先放那幾天裡相關的段落，再補其他段落
    found = search(inside, text) if first != last else []
    found += [item for item in _parts(inside) if item not in found]
    # 「上週說的旅行」可能寫在別天，也一起找
    found += [item for item in search(journal, text) if item not in found]
  else:
    query = pin_dates(text, today)
    if re.search(r"今[天晚]", text):  # 之前寫的「12月26日要交報告」，到那天就用得上
      query += f" {day_label(today)}"
    found = _with_neighbours(journal, search(journal, query, loose=asking)[:RECALL_PARTS])
  if found:
    return (
        "（你翻了自己的日記，找到這些內容。和主人這句話有關才自然地提起。"
        f"主人問的事如果裡面沒寫到，就老實說想不起來，不要編造：\n{_render(_clip(found, RECALL_CHARS))}）\n"
    )
  return ""


def _related(text: str, facts: list) -> list:
  """長期印象裡和這句話有關的事。"""
  words = {word for word, weight in _tokens(text).items() if weight >= 1}
  return [fact for fact in facts if words & _tokens(fact).keys()]


def unsure(text: str, found: str, facts: list, talked: str, today: date) -> str:
  """主人問起往事、日記裡卻沒有時的提醒。要放在主人的話後面，小模型才會記得不要編造。"""
  if found:
    return ""
  if not (_ASKS_MEMORY.search(text) or _ASKS_BIRTHDAY.search(text) or mentioned_days(text, today)):
    return ""
  if re.search(r"[你妳]", text) and not re.search(r"我|記得|忘|昨|前|上次|那[天次]", text):
    return ""  # 問的是角色自己的事，例如「你生日是哪一天」
  related = _related(text, facts)
  if related:
    return f"\n（你記得主人的這些事：{'、'.join(related[:4])}。裡面有答案就直接告訴主人，沒有才說不記得，不要猜。）"
  if _ASKS_BIRTHDAY.search(text) and "生日" not in talked:
    return "\n（你不知道主人的生日是哪一天，你自己的生日不是主人的生日。直接說你不知道，請主人告訴你。）"
  if mentioned_days(text, today):
    return "\n（那天的日記是空的，你不知道主人那天做了什麼。剛才的對話裡沒有提到的話，就直接說你不記得，不要猜。）"
  return "\n（主人問的如果是主人自己的事，剛才的對話裡也沒有提到，就老實說沒有找到、想不起來，不要猜。）"


# ----------------- 寫日記 -----------------
def is_event(text: str) -> bool:
  return text.startswith(EVENT)


def _event_label(text: str) -> str:
  return re.split(r"。|，?請", text[len(EVENT) :])[0].strip("（）")


def transcript(turns: list, day: date) -> str:
  lines = []
  for when, said, reply in turns:
    clock = when[11:16]
    if is_event(said):
      lines.append(f"{clock}（{_event_label(said)}）")
    else:
      lines.append(f"{clock} 主人：{pin_dates(said, day)}")
    lines.append(f"　　　你：{reply[:80]}")
  return "\n".join(lines)


def add_entry(journal: dict, day: str, clock: str, text: str) -> None:
  text = re.sub(r"\s*\n\s*", " ", text).strip()
  parts = [p for p in journal.get(day, "").split("\n") if p.strip()] + [f"[{clock}] {text}"]
  while len(parts) > 1 and sum(map(len, parts)) > DAY_CHARS:
    del parts[0]
  journal[day] = "\n".join(parts)
