"""玩鋼鐵雄心 IV 時可以聊的事。有數字的話題都照實際戰況先算好，小模型自己編常常出錯。"""

import re

import war_orders as orders

_GROWTH = (("mil", "軍工廠", "座"), ("civ", "民用工廠", "座"), ("div", "陸軍", "個師"), ("planes", "飛機", "架"), ("states", "領土", "個省區"))

# 和戰況無關，什麼時候都能聊
_PLAYFUL = [
    ("nickname", "幫你最喜歡的一支部隊取一個可愛的隊名，告訴主人"),
    ("snack", "說說你想發什麼點心給你國家的士兵，問主人想發什麼"),
    ("mascot", "幫你的國家想一個可愛的吉祥物，也幫主人的國家想一個"),
    ("map", "盯著地圖看，說說你覺得哪個國家的形狀像什麼東西"),
    ("ask_plan", "好奇主人接下來打算做什麼，問問看"),
    ("ask_style", "問主人比較喜歡穩穩發展，還是早點開打，再說說你自己喜歡哪種"),
    ("ask_unit", "問主人最喜歡坦克、飛機還是軍艦，再說說你自己喜歡哪個"),
    ("bored", "等部隊慢慢走有點無聊，跟主人撒嬌聊天"),
]
_SEASONS = {12: "冬天", 1: "冬天", 2: "冬天", 3: "春天", 4: "春天", 5: "春天", 6: "夏天", 7: "夏天", 8: "夏天", 9: "秋天", 10: "秋天", 11: "秋天"}


def _growth(now: dict, before: dict) -> str:
  return "、".join(f"{label}從 {before[key]} {unit}變成 {now[key]} {unit}" for key, label, unit in _GROWTH if now[key] > before[key])


def topics(state: dict, before: dict) -> list:
  """before 是上次聊到成長時的戰況。"""
  her, me = state["her"], state["me"]
  found = list(_PLAYFUL)
  if grown := _growth(her, before["her"]):
    found += [("her_growth", f"從{before['date']}到現在，你國家的{grown}，跟主人炫耀一下")] * 2  # 有真的進展比較值得聊
  if grown := _growth(me, before["me"]):
    found += [("me_growth", f"從{before['date']}到現在，主人國家的{grown}，稱讚他或跟他鬧一下")] * 2
  if her["div"] != me["div"]:
    more = her["div"] > me["div"]
    found.append(("compare", f"你有 {her['div']} 個師，主人有 {me['div']} 個師，{'你' if more else '主人'}比較多，拿這件事跟主人鬧著玩"))
  near = {t: n for t, n in state["near"].items() if n["div"]}
  if near:
    strongest = max(near, key=lambda t: near[t]["div"])
    found.append(("neighbor", f"你隔壁的{orders.name_of(strongest, near[strongest]['name'])}有 {near[strongest]['div']} 個師，你有點在意，跟主人說說"))
  found.append(("advice", f"主動給主人一個建議：{orders.advice(state)}"))
  if state["making"]:
    found.append(("making", f"你的國家正在優先生產{orders.MAKES[state['making']][0]}，說說你為什麼期待"))
  found.append(("relation", {
      "none": "你們兩國還沒有結盟，撒嬌問主人會不會欺負你的國家",
      "ally": "你們兩國是盟友，說說一起合作的心情",
      "enemy": "你們兩國正在打仗，不服氣地跟主人鬥嘴，但不要真的生氣",
  }[state["relation"]]))
  standing = [t for t in state["foes"] if not state["foes"][t]["fallen"]]
  if standing:
    target = max(standing, key=lambda t: state["foes"][t]["surrender"])
    enemy = state["foes"][target]
    found += [("front", f"你正在跟{orders.name_of(target, enemy['name'])}打仗，對方離投降有 {enemy['surrender']:.0%}，說說前線讓你緊張或得意的地方")] * 2
  if her["stability"] < 0.5:
    found.append(("stability", f"你國家的穩定度只有 {her['stability']:.0%}，抱怨一下當領導人好難"))
  month = re.search(r"(\d+) 月", state["date"])
  if month and int(month[1]) in _SEASONS:
    found.append(("season", f"遊戲裡現在是{_SEASONS[int(month[1])]}，聊聊部隊在這個季節會怎麼過"))
  return found
