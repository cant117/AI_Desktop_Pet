"""把主人的話變成遊戲裡的動作。意思明顯的直接判斷，其他的交給 AI 選。"""

import re

KINDS = {  # 遊戲裡的說法 -> 主人可能的講法
    "木頭": r"木頭|原木|木材|樹|木(?!板|棒|鎬|斧|劍)", "煤礦": r"煤", "鐵礦": r"鐵(?!鎬|斧|劍)", "銅礦": r"銅",
    "金礦": r"金礦|黃金|金子", "紅石": r"紅石", "青金石": r"青金石", "鑽石": r"鑽(?!石?[鎬斧劍])",
    "礫石": r"礫石|沙礫", "石頭": r"石頭|鵝卵石|圓石|石材", "泥土": r"泥土|土", "沙子": r"沙",
}
CRAFTS = {"鎬子": r"鎬|十字鎬|稿子", "斧頭": r"斧", "劍": r"劍", "鏟子": r"鏟", "火把": r"火把|火炬", "工作台": r"工作[台臺]", "木板": r"木板"}

_NUMBER = re.compile(r"(\d+|[一二兩三四五六七八九十]+) ?(個|塊|棵|把|根|顆|支|組|格|張)")
_DIGITS = {c: i for i, c in enumerate("零一二三四五六七八九")} | {"兩": 2}
_QUESTION = re.compile(r"為什麼|怎麼|什麼|哪|誰|多少|幾|是不是|有沒有|[嗎呢？?]")
_REQUEST = re.compile(r"幫|陪|可以.*[嗎？?]|能不能|可不可以|要不要一起")
_VERB = re.compile(r"砍|挖|採|撿|拿|給|過來|回來|跟|停|等|做|合成|打|保護|收集|找|丟|弄|去|放|殺|蓋|種|釣|煮|烤|別|不要")
_MINE = re.compile(r"^我(?!們)(?!.*(?:給我|幫我|跟我|跟著我|我這))")  # 「我去挖礦了」是主人自己要做的事

TOOLS = [
    {
        "name": "game_gather",
        "description": "在 Minecraft 裡去採集材料，例如砍樹、挖石頭、挖礦",
        "parameters": {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": list(KINDS)},
                "amount": {"type": "integer", "description": "要幾個，主人沒說就不要填"},
            },
            "required": ["kind"],
        },
    },
    {
        "name": "game_craft",
        "description": "在 Minecraft 裡做工具或物品",
        "parameters": {
            "type": "object",
            "properties": {"kind": {"type": "string", "enum": list(CRAFTS)}, "amount": {"type": "integer"}},
            "required": ["kind"],
        },
    },
    {
        "name": "game_give",
        "description": "把身上的東西拿給主人",
        "parameters": {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "description": "東西的名稱，全部都給就填「全部」"},
                "amount": {"type": "integer"},
            },
            "required": ["kind"],
        },
    },
    {
        "name": "game_move",
        "description": "移動：跟著主人走、到主人身邊、停在原地等",
        "parameters": {
            "type": "object",
            "properties": {"how": {"type": "string", "enum": ["跟著", "過來", "停下"]}},
            "required": ["how"],
        },
    },
    {
        "name": "game_guard",
        "description": "要不要主動打靠近的怪物",
        "parameters": {"type": "object", "properties": {"on": {"type": "boolean"}}, "required": ["on"]},
    },
]
PICKER = (
    "你和主人正在一起玩 Minecraft。你負責判斷主人這句話是不是要你在遊戲裡做事。"
    "是的話呼叫對應的工具。主人只是在聊天、說他自己要做什麼、或要你做工具裡沒有的事，就只回答「不用」。"
)


def _find(table: dict, text: str) -> str:
  return next((name for name, pattern in table.items() if re.search(pattern, text)), "")


def _amount(text: str) -> int:
  found = _NUMBER.search(text)
  if not found:
    return 0
  word, unit = found.groups()
  if word.isdigit():
    number = int(word)
  elif "十" in word:
    tens, _, ones = word.partition("十")
    number = _DIGITS.get(tens, 1) * 10 + _DIGITS.get(ones, 0)
  else:
    number = _DIGITS.get(word[-1], 0)
  return min(64, number * {"組": 64, "棵": 5}.get(unit, 1))  # 一棵樹大約五塊原木


def _clause(text: str, last: str) -> list:
  """一小段話裡的動作。last 是前面提過的東西，「砍十個木頭然後給我」才知道要給什麼。"""
  negative = re.search(r"不要|別|不用|不准", text)
  if re.fullmatch(r"(?:你|先|快|就|請|曉妤)*(?:停|停下來?|停止|別動|不要動|站住|站著|等我|等我一下|等等我|(?:在|待在|留在)(?:這|那|原地).*)(?:吧|喔|啦|一下)?", text):
    return [("stay", {})]
  if negative:
    if re.search(r"跟", text):
      return [("stay", {})]
    if re.search(r"打|殺", text):
      return [("guard", {"on": False})]
    return [("follow", {})] if re.search(r"砍|挖|採|做|找|撿", text) else []
  if re.search(r"跟著?我(?!說|講|聊|們說)|跟上|跟緊|跟過來", text):
    return [("follow", {})]

  orders, amount, thing = [], _amount(text), _find(KINDS, text)
  crafted = _find(CRAFTS, text) if re.search(r"做|合成|製作|弄|造", text) else ""
  if crafted:
    orders.append(("craft", {"kind": crafted, "amount": amount}))
    if re.search(r"[給幫]我", text):
      orders.append(("give", {"kind": crafted, "amount": amount or 1}))
    return orders
  if thing and re.search(r"砍|挖|採|收集|找|弄", text):
    orders.append(("gather", {"kind": thing, "amount": amount}))
  if re.search(r"(?:給|拿來|交給|丟給|拿給|還)(?:我|$)|拿來|拿過來", text):
    kind = thing or _find(CRAFTS, text) or ("食物" if re.search(r"吃的|食物", text) else "") or last or "全部"
    known = kind != "全部" or re.search(r"全部|東西|^(?:再|就|都|快|先)*(?:[拿交丟]?給我|拿(?:過)?來)(?:吧|喔|啦)?$", text)
    if not known:
      return []  # 提到沒聽過的東西，交給 AI 判斷，不要把身上的全丟出去
    orders.append(("give", {"kind": kind, "amount": amount}))
  if orders:
    return orders
  if re.search(r"過來|回來|來我這|來這[裡邊]|到我(?:這|旁邊|身邊)", text):
    return [("come", {})]
  if re.search(r"保護我|打怪|打(?:殭屍|骷髏|蜘蛛|怪)|殺怪", text):
    return [("guard", {"on": True})]
  return []


def parse(text: str) -> list:
  """回傳 [(動作, 參數), ...]，看不出來就是空的。"""
  if not wants_game(text):
    return []
  orders, last = [], ""
  for part in re.split(r"[，,。；;！!？?~～\s]+|然後|接著|並且|順便|完(?=[再就給拿])|再(?=[給拿做採砍挖])", text):
    if not part or _MINE.search(part):
      continue
    found = _clause(part, last)
    orders += found
    last = next((a["kind"] for _, a in reversed(found) if a.get("kind")), last)
  # 「不要砍了，過來」只要最後的移動
  moves = [i for i, (name, _) in enumerate(orders) if name in ("follow", "stay")]
  return [o for i, o in enumerate(orders) if i not in moves[:-1]]


def wants_game(text: str) -> bool:
  if not _VERB.search(text) or _MINE.search(text):
    return False
  return bool(_REQUEST.search(text)) or not _QUESTION.search(text)


def from_tool(name: str, arguments: dict) -> list:
  """AI 選的工具換成動作。模型給的內容不一定合規，不認得的就不做。"""
  kind = str(arguments.get("kind") or "")
  try:
    amount = max(0, min(64, int(arguments.get("amount") or 0)))
  except (TypeError, ValueError):
    amount = 0
  if name == "game_gather":
    kind = kind if kind in KINDS else _find(KINDS, kind)
    return [("gather", {"kind": kind, "amount": amount})] if kind else []
  if name == "game_craft":
    kind = kind if kind in CRAFTS else _find(CRAFTS, kind)
    return [("craft", {"kind": kind, "amount": amount})] if kind else []
  if name == "game_give":
    return [("give", {"kind": kind[:20] or "全部", "amount": amount})]
  if name == "game_move":
    move = {"跟著": "follow", "過來": "come", "停下": "stay"}.get(arguments.get("how"))
    return [(move, {})] if move else []
  if name == "game_guard":
    return [("guard", {"on": str(arguments.get("on")).lower() != "false"})]
  return []
