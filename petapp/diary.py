"""角色的日記：把對話寫成日記，聊天時再翻出相關的那幾段。

搜尋完全在本機進行，不需要額外的模型。
"""

from collections import Counter
from datetime import date, datetime, timedelta
import math
import re

DAY_STARTS_AT = 5  # 凌晨五點前都算前一天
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


_OTHER = re.compile(
    r"朋友|同學|同事|室友|老師|老闆|家人|爸爸|媽媽|哥哥|姊姊|姐姐|弟弟|妹妹|"
    r"(?<=我)[爸媽哥姊姐弟妹]|(?<![吉其])[他她]們?|[你妳]"
)
_NEGATIVE = re.compile(r"不再|不太|不想|不愛|不喜歡|不喝|不吃|不玩|不是|不會|沒有|沒在|討厭|戒掉?|取消")
_QUESTION = re.compile(r"[?？]|[嗎呢]$|假如|如果|假設|例如|是不是|喜不喜歡|記不記得|你記得|要是")
_NUMBER = re.compile(r"\d+(?:\.\d+)?|[零〇一二兩三四五六七八九十百千]+(?=[月日號歲隻個點年])")
_PAST = re.compile(r"曾經|以前|小時候|過去|原本")


def _numbers_match(claim: str, spoken: str) -> bool:
  # 即使數字都出現過，「12 隻貓和 2 隻狗」也不能變成「2 隻貓」。
  values = _NUMBER.findall(claim)
  if not values:
    return True
  numbers = _NUMBER.findall(spoken)
  if not any(numbers[i:i + len(values)] == values for i in range(len(numbers))):
    return False
  for match in _NUMBER.finditer(claim):
    unit = re.match(r"(?:隻|台|位|本|個|杯)[\u3400-\u9fff]|歲|年|月|點", claim[match.end():])
    if unit and not re.search(r"(?<![\d零〇一二兩三四五六七八九十百千])" + re.escape(match[0] + unit[0]), spoken):
      return False
  return True


def statements(said: str):
  """分句核對，避免把不同人的話或同一批對話的數字湊成新事實。"""
  for sentence in re.split(r"[。！!；;\n]|(?<=[?？])", said):
    if _QUESTION.search(sentence.strip()):
      continue
    actor = ""
    for part in re.split(r"[，,]|但是|但(?=我)|可是|不過", sentence):
      part = part.strip()
      if not part:
        continue
      other = _OTHER.search(part)
      if other:
        actor = other[0]
      elif part.startswith(("我", "主人")):
        actor = ""
      yield part, actor


def is_grounded(claim: str, said: str, *, correction=False) -> bool:
  claim = re.sub(r"\s", "", claim.lower())
  words = [w for w, weight in _tokens(claim).items() if weight >= 1 and not w[0].isdigit()]
  if not words or _QUESTION.search(claim):
    return False
  for part, actor in statements(said):
    spoken = re.sub(r"\s", "", part.lower())
    if (actor and actor not in claim) or any(w not in spoken for w in _OTHER.findall(claim)):
      continue
    if not correction and bool(_NEGATIVE.search(claim)) != bool(_NEGATIVE.search(spoken)):
      continue
    if not correction and _PAST.search(spoken) and not _PAST.search(claim):
      continue
    if not _numbers_match(claim, spoken):
      continue
    if any(word.isascii() and word not in _tokens(spoken) for word in words):
      continue
    if not correction and words[-1] not in spoken and re.search(r"(?:叫|地點|住在|在|名字|喜歡|愛喝|愛吃)", claim):
      continue
    if sum(word in spoken for word in words) >= len(words) * 0.6:
      return True
  return False


_TOPICS = (
    ("作品", "建模", "模型", "blender", "畫作", "專案"),
    ("寵物", "貓咪", "狗狗", "毛孩", "倉鼠"),
    ("面試", "應徵", "求職"),
    ("考試", "期中考", "期末考", "測驗"),
    ("心情", "緊張", "難過", "焦慮", "開心", "擔心", "壓力"),
)
_FOLLOW = re.compile(r"^(?:那[他她它這個件次天時]|然後|後來|結果呢|接著|接下來|所以呢|剛[才剛]|繼續)|那個.*呢")


def query_words(text: str) -> dict:
  words = _tokens(text)
  for group in _TOPICS:
    if any(word in text.lower() for word in group):
      for word in group:
        for token, weight in _tokens(word).items():
          if weight >= 1:
            words.setdefault(token, 0.55)
  return words


def asks_fact(text: str) -> bool:
  """問某一件事時，不要整篇日記和其他話題一起塞給小模型。"""
  return bool(re.search(r"記得|記不記|忘了|忘記|誰|幾隻|幾號|叫什麼|什麼時候|是什麼|哪一?天|幾歲", text))


def _focus(parts: list, query: str) -> list:
  wanted = {w for w, weight in query_words(query).items() if weight >= 0.5}
  focused = []
  for day, part in parts:
    clauses = re.split(r"(?<=[。！？])|(?<=」)；", part)
    related = [clause for clause in clauses if wanted & _tokens(clause).keys()]
    if related:
      focused.append((day, " ".join(related)))
  return focused or parts


def context(text: str, history: list, pending: list, earlier: list, today: date) -> tuple:
  """只摘錄主人說過的重點。日記尚未寫好就重開程式也能接話。"""
  recent = [m["content"] for m in history if m["role"] == "user" and not is_event(m["content"])]
  quotes = list(earlier)
  for when, said, _ in pending:
    if is_event(said) or said in recent:
      continue
    try:
      day = logical_day(datetime.fromisoformat(when))
    except ValueError:
      continue
    if 0 <= (today - day).days <= 3:
      quotes.append((day, said))
  previous = recent or [said for _, said in quotes]
  query = text
  if _FOLLOW.search(text) and previous:
    topic = next((s for s in reversed(previous[-4:]) if not _FOLLOW.search(s)), previous[-1])
    query += " " + topic[:80]
  wanted = {w for w, weight in query_words(query).items() if weight >= 0.5}
  # 「木板要拿來做什麼」一類追問，材料在最近幾輪，目的可能在更早的計畫裡。
  asks_plan = re.search(r"(?:做|拿來|用來|打算|計畫|準備).*什麼|用什麼|為什麼", text)
  ranked = []
  for index, (day, said) in enumerate(quotes):
    if said in recent or (today - day).days > 3:
      continue
    snippet = re.split(r"[。！!？?\n]", said.strip())[0][:64]
    if not snippet or snippet in ("好", "嗯", "好的", "謝謝", "知道了"):
      continue
    hits = len(wanted & _tokens(snippet).keys())
    plan = asks_plan and re.search(r"想做|打算|準備|計畫|想要|為了|要做", snippet)
    if hits or plan or _FOLLOW.search(text) or re.search(r"聊了什麼|說了什麼|剛才|剛剛", text):
      ranked.append((hits, index, f"{day_label(day)}「{snippet}」"))
  selected = list(dict.fromkeys(item for _, _, item in sorted(ranked, reverse=True)))[:3]
  summary = "、".join(reversed(selected))
  return query, f"（先前對話摘要，以下只是主人當時的原話摘錄：{summary}）\n" if summary else ""


def _parts(journal: dict) -> list:
  return [
      (day, part) for day in sorted(journal) for part in journal[day].split("\n") if part.strip()
  ]


def search(journal: dict, query: str, loose: bool = False) -> list:
  """依相關程度回傳 [(日期, 段落)]。loose 時只有單字相符也算。"""
  parts = _parts(journal)
  wanted = query_words(query)
  if not wanted:
    return []
  # 長日記只計算查詢詞的出現次數，不為每一段建立完整詞表。
  chinese = {w for w in wanted if not w[0].isascii()}
  other = wanted.keys() - chinese
  seen = Counter()
  matches = []
  for day, part in parts:
    lower = part.lower()
    hits = {w for w in chinese if w in lower}
    if other:
      hits.update(other.intersection(_TOKEN.findall(lower)))
    if hits:
      seen.update(hits)
      matches.append((day, part, hits))
  scored = []
  for day, part, hits in matches:
    if not any(wanted[token] >= 0.5 for token in hits) and not (loose and hits):
      continue
    score = sum(wanted[t] * math.log(1 + len(parts) / seen[t]) for t in hits)
    score /= 1 + max(0, len(part) - 80) / 500
    scored.append((score, day, part))
  scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
  best = scored[0][0] if scored else 0
  return [(day, part) for score, day, part in scored if score >= best * 0.35]


def _clip(parts: list, limit: int) -> list:
  """依順序取到字數上限為止，至少留一段。"""
  kept, used = [], 0
  for day, part in parts:
    if kept and used + len(part) > limit:
      continue
    kept.append((day, part[:limit]))
    used += len(part)
  return kept


def _with_neighbours(journal: dict, found: list) -> list:
  """同一天的前後段通常在講同一件事，有空間就一起帶上。"""
  parts = _parts({day: journal[day] for day, _ in found})
  result = list(found)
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
  parts = _parts({day: entry for day, entry in journal.items() if day >= since})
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
    found = search(inside, text)
    matched = set(found)
    found += [item for item in reversed(_parts(inside)) if item not in matched]
    # 「上週說的旅行」可能寫在別天，也一起找
    if not found and first != last:
      found = search(journal, text)
  else:
    query = pin_dates(text, today)
    if re.search(r"今[天晚]", text):  # 之前寫的「12月26日要交報告」，到那天就用得上
      query += f" {day_label(today)}"
    found = _with_neighbours(journal, search(journal, query, loose=asking)[:RECALL_PARTS])
  if found:
    if asks_fact(text):
      found = _focus(found, text)
    return (
        "（過去和主人聊天的紀錄，僅供回憶，與目前的印象衝突時以最新更正為準。"
        f"只回答有根據的事：\n{_render(_clip(found, RECALL_CHARS))}）\n"
    )
  return ""


def _related(text: str, facts: list) -> list:
  """長期印象裡和這句話有關的事。"""
  words = {word for word, weight in query_words(text).items() if weight >= 0.5}
  return [fact for fact in facts if words & _tokens(fact).keys()]


def unsure(text: str, found: str, facts: list, talked: str, today: date) -> str:
  """主人問起往事、日記裡卻沒有時的提醒。要放在主人的話後面，小模型才會記得不要編造。"""
  if found:
    if "誰" in text and "我" in text and _OTHER.search(text):
      return "\n（主人在比較自己和別人的情況。先根據紀錄回答是哪個人，再分別說明兩人的情況，不要把自己算進來。資料不足就說不確定。）"
    if (_ASKS_MEMORY.search(text) or asks_fact(text)) and "我" in text:
      known = _related(text, facts)
      detail = f"主人的最新資料是「{'、'.join(known[:3])}」。" if known else ""
      return f"\n（{detail}主人在問自己的事。只用一句話回答，不要加入你的喜好或經歷，不確定就說不確定。）"
    return ""
  if not (_ASKS_MEMORY.search(text) or _ASKS_BIRTHDAY.search(text) or mentioned_days(text, today)):
    return ""
  if re.search(r"[你妳]", text) and not re.search(r"我|記得|忘|昨|前|上次|那[天次]", text):
    return ""  # 問的是角色自己的事，例如「你生日是哪一天」
  related = _related(text, facts)
  if related:
    return f"\n（你記得主人的這些事：{'、'.join(related[:4])}。只回答主人問的內容，別補充自己的資料。沒有答案就說不記得，不要猜。）"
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


def verified_entry(text: str, turns: list, day: date) -> str:
  """模型添了沒有根據的情緒或情節時，改用這批對話的原話，避免下次又引用猜測。"""
  quotes = [pin_dates(said, day).strip() for _, said, _ in turns if not is_event(said) and said.strip()]
  if not quotes:
    return text
  evidence = "\n".join(quotes).lower()
  for clause in re.split(r"[，。！？；\n]", text):
    words = {w for w, weight in _tokens(clause).items() if weight >= 1}
    missing = {w for w in words if w not in evidence}
    emotions = re.findall(r"失落|低落|傷心|擔心|生氣|難過|開心|緊張|焦慮|沮喪|害怕|興奮", clause)
    if (len(missing) >= 4 and len(missing) > len(words) * 0.55
        or any(mood not in evidence for mood in emotions)
        or not _numbers_match(clause.replace(" ", ""), evidence.replace(" ", ""))):
      excerpts = [q if len(q) <= 70 else q[:69] + "…" for q in quotes]
      return "；".join(f"主人說「{quote}」" for quote in excerpts)
  return text


def add_entry(journal: dict, day: str, clock: str, text: str) -> None:
  text = re.sub(r"\s*\n\s*", " ", text).strip()
  # 只限制回憶時的篇幅，追加內容不重排或裁掉舊日記。
  previous = journal.get(day, "")
  journal[day] = (previous + "\n" if previous else "") + f"[{clock}] {text}"
