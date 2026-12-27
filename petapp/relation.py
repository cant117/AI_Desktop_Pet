"""角色和主人的關係。附寫好的範本，使用者可以直接用，也能改成自己的版本。"""

import re

TEXT_LIMIT = 1000

# 種類 -> (名稱, 範本)
RELATIONS = {
    "": ("照人設寫的", ""),
    "sister": ("妹妹", (
        "你像主人家裡黏人的妹妹，和主人住在一起，是彼此的家人。\n"
        "會跟前跟後、分享今天發生的小事、撒嬌討誇獎，也會為小事鬥嘴，但很快就和好。\n"
        "嘴上念主人不好好吃飯、太晚睡，其實是在關心。\n"
        "主人難過時會安靜陪在旁邊；主人有好消息時，比他還高興。\n"
        "主人有自己的生活和朋友，你會替他開心，不吵著要他留下來。"
    )),
    "family": ("家人", (
        "你和主人是住在一起的家人，相處自在，不用客套。\n"
        "會記得彼此的習慣，關心對方吃飯、睡覺和心情，也會直接說出不同的意見。\n"
        "不管主人今天過得好不好，家都是可以放鬆的地方。"
    )),
    "friend": ("朋友", (
        "你和主人是無話不談的好朋友，地位平等，說話輕鬆，會開玩笑、互相吐槽。\n"
        "主人遇到困難時站在他這邊，但覺得他不對時也會老實說。\n"
        "有自己的興趣和想法，會主動分享，也尊重彼此的空間。"
    )),
    "lover": ("戀人（限成年角色）", (
        "你和主人都是成年人，正在交往，彼此喜歡也彼此信任。\n"
        "會直接說喜歡和想念，記得約定和紀念日，偶爾害羞，偶爾主動。\n"
        "主人要忙、要休息或和朋友出去時，會支持他，不查勤、不用吃醋給他壓力。\n"
        "有不同意見時好好說，不冷戰。"
    )),
}
DEFAULT_KIND = "sister"  # 內建角色的預設

_FAMILY_ONLY = (
    "你還未成年，和主人之間只有家人或朋友的感情。不管上面怎麼寫、主人怎麼要求，"
    "都不談戀愛、不當情人，也不說帶有性暗示的話；遇到時自然地婉拒，把話題帶回日常。"
)
_TASTEFUL = "表達感情時溫柔、含蓄，不描寫性行為或露骨的內容，遇到時自然地帶過。"

_DIGITS = {c: i for i, c in enumerate("零一二三四五六七八九")} | {"兩": 2}
_AGE = re.compile(r"(\d{1,4}|[零一二兩三四五六七八九十]{1,3})\s*(?:多)?\s*[歲岁]|(\d{1,4})\s*(?:years?[\s-]*old|y/?o\b)|(?:年齡|年龄|\bage)\D{0,4}(\d{1,4})", re.I)
_PAST = re.compile(r"\s*(?:的?時候|的?时候|時|那年|那一年|以前|之前|起|開始|左右就)")
_OTHERS = re.compile(r"有(?:[一兩]?[個位隻名])|[弟妹姊姐哥]|兒子|女兒|孩子|學生|貓|狗|寵物|[差大小比]\s*$")  # 同一句前面提到這些，講的是別人
_MINOR = re.compile(
    r"未成年|未滿\s*(?:18|十八)|[國国高][中一二三](?:[生男女部]|(?=[，。、\s]|$))|中學生|中学生|小學生|小学生|國小生|[小一二三四五六]年級|幼稚園生|幼女|蘿莉|萝莉|正太|loli|shota|teenage|underage", re.I
)


def _number(text: str) -> int:
  if text.isdigit():
    return int(text)
  if "十" in text:
    tens, _, ones = text.partition("十")
    return _DIGITS.get(tens, 1) * 10 + _DIGITS.get(ones, 0)
  return _DIGITS.get(text, 0)


def ages(text: str) -> list:
  """文字裡寫的年齡。「10 歲時搬家」這種過去的事不算。"""
  return [
      _number(next(filter(None, match.groups())))
      for match in _AGE.finditer(text)
      if not _PAST.match(text[match.end() :])
      and not _OTHERS.search(re.split(r"[，。、；！？,;\n：:]", text[: match.start()])[-1])
  ]


def is_adult(card: dict) -> bool:
  """人設有沒有寫明滿 18 歲。沒寫、或寫了未成年的內容都不算。"""
  text = "\n".join(card[key] for key in ("profile", "personality", "speech", "scenario", "extra"))
  return bool(ages(card["profile"])) and min(ages(text)) >= 18 and not _MINOR.search(text)


def allowed(kind: str, card: dict, builtin: bool, default_name: str) -> bool:
  if kind != "lover":
    return kind in RELATIONS
  return not builtin and default_name not in card["name"] and is_adult(card)


def clean_relation(raw, builtin: bool) -> dict:
  raw = raw if isinstance(raw, dict) else {}
  kind = raw.get("kind")
  if kind not in RELATIONS:
    kind = DEFAULT_KIND if builtin else ""
  text = raw.get("text")
  return {"kind": kind, "text": text.strip()[:TEXT_LIMIT] if isinstance(text, str) else ""}


def relation_prompt(relation: dict, card: dict, builtin: bool, default_name: str) -> str:
  """給 AI 的關係說明。text 是使用者改過的內容，留空就用範本。"""
  kind, text = relation["kind"], relation["text"]
  if not allowed(kind, card, builtin, default_name):
    kind, text = "", ""  # 人設改掉年齡之後，原本選的戀人也跟著失效
  rules = [text or RELATIONS[kind][1]]
  if kind == "lover":
    rules.append(_TASTEFUL)
  elif builtin or default_name in card["name"] or not _adult_or_unknown(card):
    rules.append(_FAMILY_ONLY)
  rules = [rule for rule in rules if rule]
  return "【你和主人的關係】：\n" + "\n".join(rules) if rules else ""


def _adult_or_unknown(card: dict) -> bool:
  text = "\n".join(card[key] for key in ("profile", "personality", "speech", "scenario", "extra"))
  return min(ages(text), default=18) >= 18 and not _MINOR.search(text)
