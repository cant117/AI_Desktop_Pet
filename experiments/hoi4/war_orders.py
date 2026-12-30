"""鋼鐵雄心 IV：聽懂主人的命令，還有她自己會想到的主意。

命令是 (名稱, 參數)：war 宣戰、attack 進攻、hold 防守、make 生產重點、ally 結盟、
help 加入主人的戰爭、give 送裝備、free 取消命令。
"""

import random
import re

# 代號: (顯示的名稱, 其他說法或常聽錯的字)
COUNTRIES = {
    "GER": ("德國", "德意志"), "ITA": ("義大利", "意大利|義國"), "JAP": ("日本", "日軍"),
    "ENG": ("英國", "不列顛|大英"), "FRA": ("法國", "法蘭西"), "USA": ("美國", "美利堅"),
    "SOV": ("蘇聯", "蘇維埃|俄羅斯|俄國"), "CHI": ("中國", "中華民國|國民政府"), "PRC": ("中共", "共產中國"),
    "POL": ("波蘭", ""), "CZE": ("捷克斯洛伐克", "捷克"), "AUS": ("奧地利", ""), "HUN": ("匈牙利", ""),
    "ROM": ("羅馬尼亞", ""), "BUL": ("保加利亞", ""), "YUG": ("南斯拉夫", "南斯拉伕"), "GRE": ("希臘", ""),
    "TUR": ("土耳其", ""), "ALB": ("阿爾巴尼亞", ""), "SPR": ("西班牙", ""), "POR": ("葡萄牙", ""),
    "BEL": ("比利時", ""), "HOL": ("荷蘭", ""), "LUX": ("盧森堡", ""), "SWI": ("瑞士", ""),
    "DEN": ("丹麥", ""), "NOR": ("挪威", ""), "SWE": ("瑞典", ""), "FIN": ("芬蘭", ""),
    "EST": ("愛沙尼亞", ""), "LAT": ("拉脫維亞", ""), "LIT": ("立陶宛", ""), "IRE": ("愛爾蘭", ""),
    "CAN": ("加拿大", ""), "AST": ("澳洲", "澳大利亞"), "NZL": ("紐西蘭", "新西蘭"), "SAF": ("南非", ""),
    "RAJ": ("印度", "英屬印度"), "ETH": ("衣索比亞", "埃塞俄比亞"), "EGY": ("埃及", ""), "IRQ": ("伊拉克", ""),
    "PER": ("伊朗", "波斯"), "AFG": ("阿富汗", ""), "SAU": ("沙烏地阿拉伯", "沙特"), "SIA": ("泰國", "暹羅"),
    "MAN": ("滿洲國", "滿洲"), "MEN": ("蒙疆", ""), "MON": ("蒙古", ""), "SIK": ("新疆", ""),
    "MEX": ("墨西哥", ""), "BRA": ("巴西", ""), "ARG": ("阿根廷", ""), "CHL": ("智利", ""),
    "VIC": ("維琪法國", "維希法國"), "SLO": ("斯洛伐克", ""), "CRO": ("克羅埃西亞", "克羅地亞"),
}
HERS = ("ITA", "JAP", "HUN", "ROM", "GER", "ENG", "FRA", "USA", "SOV", "CHI", "POL", "TUR", "SPR", "FIN")  # 選單上的國家
_NAMES = sorted(
    ((alias, tag) for tag, (name, more) in COUNTRIES.items() for alias in (name, *filter(None, more.split("|")))),
    key=lambda pair: -len(pair[0]),
)
_COUNTRY = re.compile("|".join(re.escape(alias) for alias, _ in _NAMES))
_TAGS = dict(_NAMES)

MAKES = {
    "air": ("飛機", r"飛機|戰機|戰鬥機|轟炸機|空軍"),
    "tank": ("坦克", r"坦克|戰車|裝甲|摩托化"),
    "navy": ("軍艦", r"軍艦|戰艦|船|潛艇|海軍|船塢"),
    "factory": ("工廠", r"工廠|工業|建設"),
    "army": ("步兵和火砲", r"步兵|陸軍|步槍|槍|大砲|火砲|砲|炮|師"),
}
GIFTS = {
    "artillery_equipment": ("火砲", r"大砲|火砲|砲|炮", 100),
    "infantry_equipment": ("步槍", r"步槍|槍|裝備|武器", 500),
}

YES = re.compile(
    r"(?:嗯+|恩|對|欸|喔)?[，,]?(?:好+|可以|沒問題|同意|當然|去吧|上吧|打吧|來吧|開打|動手|就這樣|就這麼辦|行|OK|ok|贊成|批准|沒錯|是的|對)"
    r"(?:[啊呀喔哦的吧了啦]|一點|主意)*(?:[，,。！! ]*(?:去吧|上吧|打吧|開打吧?|動手吧?|去做吧?|就這樣吧?|去打吧?|宣戰吧?|我同意|交給你了?))?[。！!～~]*"
)
NO = re.compile(r"(?:嗯+|喔)?[，,]?(?:不行|不要|不用|不可以|不好|先不要|先別|別打|別急|等等|等一下|算了|再等等|還不行|不同意|不准|反對).{0,8}")

_QUESTION = re.compile(r"[?？嗎呢]|為什麼|怎麼|什麼|哪|誰|幾|多少|要不要|會不會|是不是|有沒有|如何|該不該|應該|好不好$")
_POLITE = re.compile(r"(?:可以|能不能|可不可以|能|要不要).{0,3}(?:幫|來|給|送|一起|跟我)|幫我.*(?:好嗎|可以嗎|好不好)")
# 主人說自己要做的事，不是叫她做
_MINE = re.compile(r"^(?:那|等等|等一下|現在|接下來|然後)?我(?:們)?(?:自己)?(?:要|想|在|先|正在|準備|打算|剛|已經|會|去|來)(?!.*(?:你|妳|幫我))")
_NEVER = re.compile(r"打(?:算|電話|字|開|擾|招呼|遊戲|電動|瞌睡|掃|工|包|折|聽)")
_HOLD = re.compile(r"守住|防守|守著|先守|死守|駐守|守好|停止進攻|停止攻擊|停火|停下來|撤退|(?:不要|別|先別|不用)(?:再)?(?:打|進攻|攻擊|推進|衝)")
_WAR = re.compile(r"宣戰|開戰")
_ATTACK = re.compile(r"進攻|攻打|攻擊|出兵|拿下|攻下|推進|入侵|突擊|總攻|反攻|滅掉|消滅|衝")
_HIT = re.compile(r"打")
_HELP = re.compile(r"(?:來|過來)(?:幫|支援)我|幫我打仗|參戰|支援我|加入(?:我的?)?(?:這場)?戰爭|跟我一起打|一起參戰|來幫忙")
_ALLY = re.compile(r"結盟|同盟|盟友|(?:加入|進)我的?陣營|組隊")
_MAKE = re.compile(r"做|造|生產|蓋|練|建|發展|優先|多一點|多點|專心|全力|主力")
_GIVE = re.compile(r"(?:給|送|分|支援|借)(?:一點|一些|點|些)?我|送.{0,8}(?:過來|給我)|分.{0,8}給我")
_FREE = re.compile(r"取消命令|自由發揮|你自己決定|照你的意思|自己看著辦|恢復正常|隨便你打")
_PRODUCE = re.compile(r"^[蓋造]|(?:多|全力|專心|優先|先|趕快|快|幫我|去|開始|主力|改)")
_AMOUNT = re.compile(r"(\d+|[一二兩三四五六七八九十]+)?(百|千|萬)?(?:把|門|支|個|件)")
_DIGITS = {c: i for i, c in enumerate("零一二三四五六七八九")} | {"兩": 2, "十": 10}

PICKER = (
    "你和主人正在一起玩策略遊戲鋼鐵雄心 IV，兩個人各帶一個國家。你負責判斷主人這句話是不是要你的國家去做事。"
    "是的話呼叫工具。主人只是在聊天、問問題、說他自己要做什麼、或要你做工具裡沒有的事，就只回答「不用」。"
)
_ACTIONS = {
    "宣戰": "war", "進攻": "attack", "防守": "hold", "結盟": "ally", "參戰": "help", "送裝備": "give", "自由發揮": "free",
    "生產飛機": "air", "生產坦克": "tank", "生產軍艦": "navy", "生產工廠": "factory", "生產步兵": "army",
}
TOOLS = [{
    "type": "function",
    "function": {
        "name": "game_country",
        "description": "讓你在遊戲裡帶領的國家執行主人的命令",
        "parameters": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": list(_ACTIONS)},
                "country": {"type": "string", "description": "目標國家的中文名稱，沒有指定就留空"},
            },
            "required": ["action"],
        },
    },
}]


def name_of(tag: str, shown: str = "") -> str:
  """常見的國家用固定的名稱，其他的用遊戲裡顯示的。"""
  return COUNTRIES[tag][0] if tag in COUNTRIES else shown or tag


# 語音常聽錯的字，只在玩這個遊戲時換
_MISHEARD = [
    (re.compile(r"[選先萱宣]站"), "宣戰"),
    (re.compile(r"(?:易|意|一|義|亦)大(?:利|力)"), "義大利"),
    (re.compile(r"(?:南|難)斯拉(?:夫|伕|福)"), "南斯拉夫"),
    (re.compile(r"數聯|書聯|輸聯"), "蘇聯"),
    (re.compile(r"(?<=[給送分])我(?=不強)不強"), "我步槍"),
    (re.compile(r"坦[客刻可]"), "坦克"),
    (re.compile(r"(?<=多)[坐作座](?=.{0,3}(?:飛機|戰機|戰鬥機|坦克|戰車|步槍|大砲|軍艦|工廠))"), "做"),
    (re.compile(r"波[瀾藍攔]"), "波蘭"),
    (re.compile(r"[西希][臘拉蠟](?!雅)|(?<=打)西了$"), "希臘"),
    (re.compile(r"^[代在該]工廠$"), "蓋工廠"),
]


def correct(text: str) -> str:
  for pattern, right in _MISHEARD:
    text = pattern.sub(right, text)
  return text


def find_countries(text: str) -> list:
  return list(dict.fromkeys(_TAGS[found] for found in _COUNTRY.findall(text)))


def is_question(text: str) -> bool:
  return bool(_QUESTION.search(text))


def _amount(text: str, default: int) -> int:
  found = _AMOUNT.search(text)
  if not found or not (found[1] or found[2]):
    return default
  word = found[1] or "一"
  if word.isdigit():
    number = int(word)
  elif "十" in word:
    tens, _, ones = word.partition("十")
    number = _DIGITS.get(tens, 1) * 10 + _DIGITS.get(ones, 0)
  else:
    number = _DIGITS.get(word[-1], 1)
  return max(1, min(5000, number * {"百": 100, "千": 1000, "萬": 10000}.get(found[2], 1)))


def _is_order(text: str) -> bool:
  if _POLITE.search(text):
    return True
  return not _QUESTION.search(text) and not _MINE.search(text)


def parse(text: str) -> list:
  if text.startswith("我") and "，" not in text[:2]:
    text = re.sub(r"^我(?!們).*?(?=[你妳](?:先|去|來|幫|守|打|負責))", "", text)  # 「我先打波蘭，你守住北邊」只有後半是命令
  if not _is_order(text) or _NEVER.search(text):
    return []
  countries = find_countries(text)
  steps = []
  if _FREE.search(text):
    return [("free", {})]
  if _GIVE.search(text):
    for kind, (_, pattern, default) in GIFTS.items():
      if re.search(pattern, text):
        return [("give", {"kind": kind, "amount": _amount(text, default)})]
  if _ALLY.search(text):
    steps.append(("ally", {}))
  if _HOLD.search(text):
    # 「守住法國」多半是指守住自己在那裡的防線，所以對那個國家採守勢
    return steps + ([("hold", {"target": tag}) for tag in countries] or [("hold", {})])
  if _WAR.search(text) and countries:
    return steps + [("war", {"target": tag}) for tag in countries[:3]]
  if countries and (_ATTACK.search(text) or _HIT.search(text)):
    return steps + [("attack", {"target": tag}) for tag in countries[:3]]
  if _HELP.search(text):
    return steps + [("help", {})]
  if _ATTACK.search(text):
    return steps + [("attack", {})]
  if _MAKE.search(text) and _PRODUCE.search(text):
    for kind, (_, pattern) in MAKES.items():
      if re.search(pattern, text):
        return steps + [("make", {"kind": kind})]
  return steps


def wants_game(text: str) -> bool:
  """聽得出是命令，或像是命令但說法比較特別（再交給 AI 判斷）。"""
  if parse(text):
    return True
  if not _is_order(text) or _NEVER.search(text):
    return False
  words = find_countries(text) or re.search(r"戰|攻|兵|軍|守|盟|敵|前線|生產|工廠|坦克|飛機", text)
  return bool(words and re.search(r"幫|去|把|叫|讓|給我|先|全力|快|你|開始|派", text))


def from_tool(name: str, arguments: dict) -> list:
  """AI 選的工具換成命令。模型給的內容不一定合規，不認得的就不做。"""
  action = _ACTIONS.get(str(arguments.get("action") or ""))
  target = next(iter(find_countries(str(arguments.get("country") or ""))), "")
  if name != "game_country" or not action:
    return []
  if action in MAKES:
    return [("make", {"kind": action})]
  if action == "war":
    return [("war", {"target": target, "sure": False})] if target else []
  if action in ("attack", "hold"):
    return [(action, {"target": target} if target else {})]
  if action == "give":
    return [("give", {"kind": "infantry_equipment", "amount": 500})]
  return [(action, {})]


def describe(name: str, arguments: dict) -> str:
  target = name_of(arguments["target"]) if arguments.get("target") else ""
  if name == "make":
    return f"優先生產{MAKES[arguments['kind']][0]}"
  if name == "give":
    return f"送主人 {arguments['amount']} 份{GIFTS[arguments['kind']][0]}"
  return {
      "war": f"對{target}宣戰", "attack": f"全力進攻{target or '所有敵人'}", "hold": f"對{target}採取守勢" if target else "全線防守",
      "ally": "和主人結盟", "help": "加入主人的戰爭", "free": "取消命令，照自己的判斷打",
  }[name]


def guard_warning(state: dict, target: str) -> str:
  guards = {t: guard for t, guard in state["guards"].get(target, {}).items() if t != state["her"]["tag"]}
  if not guards:
    return ""
  strongest = sorted(guards, key=lambda t: -guards[t]["div"])[:3]
  names = "、".join(name_of(t, guards[t]["name"]) for t in strongest)
  return f"要提醒主人，{name_of(target)}背後有{names}保護，開戰的話他們可能會一起打過來"


def _strength(state: dict, target: str, div: int, who: str = "her") -> int:
  """對方加上會一起參戰的國家，總共有多少師。自己也在保護對方時不能算進去。"""
  own = state[who]["tag"]
  return div + sum(guard["div"] for tag, guard in state["guards"].get(target, {}).items() if tag != own)


def advice(state: dict) -> str:
  """主人問該打誰時的看法。先算好，小模型自己比較數字常常出錯。"""
  me = state["me"]
  foes = {t: foe for t, foe in state["my_foes"].items() if not foe["fallen"]}
  options = foes or {t: n for t, n in state["my_near"].items() if t != state["her"]["tag"] and n["div"]}
  if not options:
    return "目前沒有適合打的對象，先增加兵力和工廠"
  target = min(options, key=lambda t: options[t]["div"] if foes else _strength(state, t, options[t]["div"], "me"))
  name, strength = name_of(target, options[target]["name"]), options[target]["div"]
  together = strength if foes else _strength(state, target, strength, "me")
  if strength <= me["div"] * 0.8 < together:
    return f"先不要開戰，最弱的鄰國是{name}，只有 {strength} 個師，但是保護他們的國家加起來有 {together - strength} 個師"
  if strength > me["div"] * 0.8:
    return f"先不要急著進攻，連最弱的{name}都有 {strength} 個師，主人只有 {me['div']} 個師"
  return f"先打{name}，他們只有 {strength} 個師，主人有 {me['div']} 個師" 


# ----------------- 她自己的主意 -----------------
def ideas(state: dict, rng=random) -> list:
  """看目前的狀況想到的事：[(命令, 理由, 要不要先問主人)]，前面的比較要緊。"""
  her, me = state["her"], state["me"]
  foes, mine = state["foes"], state["my_foes"]
  found = []
  if foes:
    strength = sum(foe["div"] for foe in foes.values() if not foe["fallen"])
    weakest = min((t for t in foes if not foes[t]["fallen"]), key=lambda t: foes[t]["div"], default="")
    ratio = her["div"] / max(1, strength)
    if (ratio < 0.6 or her["surrender"] > 0.15) and not state["holding"]:
      found.append((("hold", {}), f"敵人有 {strength} 個師，你只有 {her['div']} 個師，先守住比較安全", False))
    elif weakest and ratio >= 1.2 and weakest not in state["attacking"]:
      found.append((("attack", {"target": weakest}), f"你有 {her['div']} 個師，對方只有 {foes[weakest]['div']} 個師", False))
  others = [t for t in mine if t not in foes and t not in state["friends"] and not mine[t]["fallen"]]
  if others and state["relation"] != "enemy":
    names = "、".join(name_of(t, mine[t]["name"]) for t in others[:3])
    found.append((("help", {}), f"主人正在跟{names}打仗，你想去幫忙", True))
  if state["relation"] == "none" and (me["leader"] or not (me["faction"] or her["faction"])):
    found.append((("ally", {}), "你和主人還不是盟友，結盟之後可以互相照應", True))
  if not foes and her["ruling"] != "democratic" and her["div"] >= 20 and her["pp"] >= 50:
    weak = [t for t, n in state["near"].items() if 0 < n["div"] and _strength(state, t, n["div"]) < her["div"] * 0.5]
    if weak:
      target = rng.choice(sorted(weak))
      found.append((("war", {"target": target, "sure": True}), f"{name_of(target, state['near'][target]['name'])}只有 {state['near'][target]['div']} 個師，你有 {her['div']} 個師", True))
  if not state["making"]:
    kinds = ["air", "army", "tank"] if foes else ["factory", "army", "air"]
    kind = rng.choice([k for k in kinds if k != state.get("made")])
    found.append((("make", {"kind": kind}), "前線需要" if foes else "趁現在還沒打仗先準備", False))
  return found
