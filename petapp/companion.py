"""陪伴：記掛主人的事、重要的日子，還有主人說想傷害自己時的處理。

這裡只做判斷，不碰視窗也不呼叫 AI。
"""

from datetime import date, timedelta
import re

from .diary import day_label

# ----------------- 求助 -----------------
HELP = (
    "如果你現在很難受，可以找人說說話：\n"
    "・1925 安心專線（24 小時，免費）\n"
    "・1995 生命線（24 小時）\n"
    "・有立即危險請打 119 或 110\n"
    "不在台灣的話，請聯絡當地的求助專線。"
)
_CRISIS = re.compile(
    r"(?<!不)想(?:要|去)?死(?![你妳您他她它])|不想(?:再)?活|活不下去|不如死|死了算了|死掉算了"
    r"|(?:想|要|打算|準備)(?:去)?(?:自殺|自殘|輕生|割腕|跳樓|燒炭)|傷害我?自己"
    r"|(?:結束|了結)(?:我|自己|掉|這)?的?(?:生命|性命|一生|自己)"
    r"|想(?:要)?(?:永遠)?(?:從這個?世界(?:上)?)?消失(?:在這個?世界|算了|就好)|活著.{0,4}(?:沒意義|沒意思|沒有意義|好痛苦)"
)
_CRISIS_WORDS = re.compile(r"自殺|自殘|自傷|輕生|割腕|燒炭")
_FICTION = re.compile(r"遊戲|隊友|角色|電影|影集|小說|漫畫|動畫|劇情|新聞|敵人|魔王|boss", re.I)
SERIOUS = (
    "\n（重要：主人可能正在難受，甚至想傷害自己。這次不撒嬌、不開玩笑、不寫動作，用「你」和短句直接說話。"
    "先說你聽到了、謝謝主人願意說出來，溫柔地問他現在安不安全、身邊有沒有人；"
    "請他聯絡信任的人，或打 1925 安心專線。不責備、不講大道理，不說你能代替專業的人。3～4 句。）"
)
STILL_SERIOUS = (
    "\n（主人剛才說過想傷害自己的話。繼續認真、溫柔地聽他說，用「你」和短句直接說話，不撒嬌、不寫動作，不急著轉移話題。"
    "他還是很難受的話，再請他聯絡信任的人或打 1925。）"
)


def in_crisis(text: str) -> bool:
  """主人是不是在說想傷害自己。寧可多關心一次，也不要漏掉。"""
  text = re.sub(r"\s", "", text)
  return bool(_CRISIS.search(text) or (_CRISIS_WORDS.search(text) and not _FICTION.search(text)))


# ----------------- 記掛的事 -----------------
STAGES = ("", "before", "today", "after")  # 每件事最多提這三次
FOLLOW_DAYS = 3
_DAY = re.compile(r"(\d{1,2})\s*[月/]\s*(\d{1,2})(?!\d)")


def _dates(text: str, today: date) -> list:
  """文字裡的日期，年份取離今天最近的那一年。"""
  days = []
  for month, day in _DAY.findall(text):
    near = []
    for year in (today.year - 1, today.year, today.year + 1):
      try:
        near.append(date(year, int(month), int(day)))
      except ValueError:
        continue
    if near:
      days.append(min(near, key=lambda d: abs((d - today).days)))
  return days


def track(cares: dict, notes: list, today: date) -> None:
  """把印象本裡還沒到的事放在心上；主人刪掉的就跟著放下。"""
  for note in [note for note in cares if note not in notes]:
    del cares[note]
  for note in notes:
    days = _dates(note, today)
    if note not in cares and "生日" not in note and days and max(days) >= today:
      cares[note] = ""


def _stage(note: str, today: date) -> str:
  days = _dates(note, today)
  if not days:
    return ""
  first, last = min(days), max(days)
  if first - today == timedelta(days=1):
    return "before"
  if first <= today <= last:
    return "today"
  if 0 < (today - last).days <= FOLLOW_DAYS:
    return "after"
  return ""


def due_cares(cares: dict, today: date) -> list:
  """現在該關心的事：[(事情, 階段)]，已經提過的不會再出現。"""
  found = [(note, _stage(note, today)) for note in cares]
  return [(note, stage) for note, stage in found if STAGES.index(stage) > STAGES.index(cares[note])]


def care_text(note: str, stage: str) -> str:
  return {
      "before": f"主人明天有這件事：「{note}」。問問準備得怎麼樣，替他加油",
      "today": f"主人今天有這件事：「{note}」。替他加油",
      "after": f"主人之前提過：「{note}」，日子已經過了，你還不知道結果。問問他後來怎麼樣",
  }[stage]


# ----------------- 重要的日子 -----------------
_FESTIVALS = {(1, 1): "元旦", (10, 31): "萬聖節", (12, 24): "平安夜", (12, 25): "聖誕節", (12, 31): "今年的最後一天"}
# 農曆節日的國曆日期：春節、元宵、端午、中秋
_LUNAR = {
    2026: "0217 0303 0619 0925", 2027: "0206 0220 0609 0915", 2028: "0126 0209 0528 1003",
    2029: "0213 0227 0616 0922", 2030: "0203 0217 0605 0912", 2031: "0123 0206 0624 1001",
    2032: "0211 0225 0612 0919", 2033: "0131 0214 0601 0908", 2034: "0219 0305 0620 0927",
    2035: "0208 0222 0610 0916", 2036: "0128 0211 0530 1004",
}
_MILESTONES = (7, 30, 50, 100, 200, 300, 500, 1000)
_SOMEONE_ELSE = re.compile(
    r"[爸媽爹娘姊姐妹哥弟爺奶公嬤婆伯叔姑姨舅]|朋友|同學|同事|老師|老闆|男友|女友|伴侶|太太|先生|兒子|女兒|孩子|寶寶|貓|狗|寵物"
)


def parse_birthday(text: str):
  """「3月15日」「3/15」-> (3, 15)，看不懂就回傳 None。"""
  match = _DAY.search(text or "")
  if not match:
    return None
  month, day = int(match[1]), int(match[2])
  try:
    date(2028, month, day)  # 閏年，2 月 29 日也可以
  except ValueError:
    return None
  return month, day


def find_birthday(facts: list):
  """從印象裡找出主人的生日。家人和寵物的生日不算。"""
  for fact in facts:
    if "生日" in fact and not _SOMEONE_ELSE.search(fact) and parse_birthday(fact):
      return parse_birthday(fact)
  return None


def own_birthday(profile: str):
  """角色自己的生日，寫在人設的基本資料裡。"""
  line = next((line for line in profile.splitlines() if "生日" in line), "")
  return parse_birthday(line)


def _is(day: date, birthday) -> bool:
  if birthday == (2, 29) and (day.month, day.day) == (2, 28):
    return (day + timedelta(days=1)).month == 3  # 平年在 2 月 28 日過
  return (day.month, day.day) == birthday


def festival(day: date) -> str:
  names = dict(zip(_LUNAR.get(day.year, "").split(), ("農曆新年", "元宵節", "端午節", "中秋節")))
  if f"{day + timedelta(days=1):%m%d}" == next(iter(names), ""):
    return "除夕"
  return names.get(f"{day:%m%d}") or _FESTIVALS.get((day.month, day.day), "")


def special_days(today: date, met: date, birthday=None, own=None, facts: list = ()) -> list:
  """今天有哪些值得一提的事，重要的排前面。"""
  found = []
  if birthday and _is(today, birthday):
    found.append("今天是主人的生日！好好祝他生日快樂")
  for fact in facts:
    if "生日" in fact and _SOMEONE_ELSE.search(fact) and _is(today, parse_birthday(fact)):
      found.append(f"你記得「{fact}」，就是今天，提醒主人別忘了祝福")
  days, years = (today - met).days, today.year - met.year
  if years > 0 and _is(today, (met.month, met.day)):
    found.append(f"你和主人認識滿 {years} 年了（從 {met.year} 年 {day_label(met)} 開始）")
  elif days in _MILESTONES:
    found.append(f"你和主人認識滿 {days} 天了")
  if own and _is(today, own):
    found.append("今天是你自己的生日，開心地告訴主人")
  name = festival(today)
  if name:
    found.append(f"今天是{name}")
  return found
