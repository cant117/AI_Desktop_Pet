"""讓角色在鋼鐵雄心 IV 帶領一個國家，自己看戰況、想主意，也聽主人的。

聊天、麥克風和 Minecraft 陪玩共用，這裡只處理這個遊戲不一樣的地方。
"""

import re
import time

from game import GameBrain
from petapp.diary import is_event

import war_game
import war_orders as orders
import war_talk

NEWS_SECONDS = 10  # 遊戲跑得很快，隔一會才說一次
THINK_SECONDS = 90  # 多久想一次自己的主意
REMAKE_SECONDS = 480  # 多久可以換一次生產重點
REFUSED_SECONDS = 900  # 主人拒絕過的事，這段時間不再提

_ADVICE = re.compile(r"(?:該|應該|先|要|可以|適合|建議).{0,4}(?:打|攻)(?:誰|哪)|打誰|怎麼辦|有什麼建議|下一步")
_STATUS = re.compile(r"狀況|戰況|情況|局勢|打得怎|怎麼樣|還好嗎|撐得住")

# 只在講遊戲的句子，不用記住
_WAR_TALK = re.compile(
    r"宣戰|開戰|參戰|內戰|停戰|投降|進攻|防守|防線|前線|結盟|同盟|陣營|盟友|盟國|個師|師數|坦克|戰機|軍艦|步槍|火砲|大砲"
    r"|軍工廠|民用工廠|省區|政治點數|戰況|戰局|局勢")
_FIGHT = re.compile(r"[打攻守]|佔領|滅")

MAJORS = {"GER", "ITA", "JAP", "ENG", "FRA", "USA", "SOV", "CHI", "POL"}


class Rules:
  """聽懂命令的規則，加上「主人同意了剛才的提議」。"""

  TOOLS, PICKER, from_tool = orders.TOOLS, orders.PICKER, staticmethod(orders.from_tool)

  def __init__(self, session):
    self._session = session

  def _agreed(self, text: str) -> bool:
    proposal = self._session.proposal
    return bool(proposal and time.monotonic() - proposal[1] < war_game.PROPOSAL_SECONDS and orders.YES.fullmatch(text.strip()))

  def wants_game(self, text: str) -> bool:
    return self._agreed(text) or orders.wants_game(text)

  def parse(self, text: str) -> list:
    if self._agreed(text):
      steps, self._session.proposal = self._session.proposal[0], None
      return steps
    return orders.parse(text)


class WarBrain(GameBrain):

  def __init__(self, config, reminders=None, states=None, session=None, war=None):
    super().__init__(config, reminders, states, session)
    self.war = war or war_game.WarSession()
    self.war.received.connect(self._on_war)
    self._minecraft = self.session
    self._reset()

  def _reset(self) -> None:
    self._told_at = 0.0
    self._thought_at = time.monotonic()
    self._plans = {}  # 命令編號: (做了什麼, 理由)
    self._refused = {}  # 命令: 什麼時候拒絕的
    self._idea = None  # 說出口之後要等主人同意的命令
    self._why = ""  # 提議的理由，主人可能會問
    self._told_states = None  # 上次提到領土時的省區數
    self._told_mine = None  # 主人的省區數
    self._made_at = 0.0
    self._before = None  # 上次聊到成長時的戰況
    self._told_danger = 0
    self._has_country = True
    self._wars = []

  # ----------------- 進出 -----------------
  @property
  def at_war(self) -> bool:
    return self.session is self.war

  def enter_war(self, tag: str) -> None:
    if self.game:
      return
    if self.companion_on:
      self.set_companion(False)
    self._facts.clear()
    self._reset()
    try:
      self.war.start(tag)
    except OSError as e:
      self.failed.emit(str(e) if not e.errno else "鋼鐵雄心 IV 打不開，請確認 Steam 有開著")
      return
    self.session, self.title, self.rules = self.war, "鋼鐵雄心 IV", Rules(self.war)
    self._set_game("opening")
    text = f"我去打開鋼鐵雄心，大概要一兩分鐘。你選單人遊戲和自己的國家就好，我來帶{orders.name_of(tag)}！"
    free = war_game.free_memory_gb()
    if free < war_game.NEEDED_GB:
      text += f"（電腦的記憶體只剩 {free:.0f} GB，先關掉瀏覽器之類的程式會比較順）"
    self.notice.emit(text)

  def leave_game(self) -> None:
    if not self.at_war:
      return super().leave_game()
    self.close_mic()
    self._back()
    self.war.stop()
    self.notice.emit("我先不帶國家了。遊戲還開著，要關的話記得自己存檔")

  def _back(self) -> None:
    self._set_game("")
    self.session = self._minecraft
    del self.title, self.rules

  def change_country(self, tag: str) -> None:
    if self.at_war and tag != self.war.her:
      self._facts.clear()
      self._reset()
      self._forget_game()
      self.world = {}
      self.war.change_country(tag)
      self.notice.emit(f"好，那我改帶{orders.name_of(tag)}")

  # ----------------- 遊戲裡發生的事 -----------------
  def _on_game(self, message: dict) -> None:
    if not self.at_war:
      super()._on_game(message)

  def _on_war(self, message: dict) -> None:
    if not self.at_war:
      return
    event = message["event"]
    if event == "ready":
      self._set_game("playing")
    elif event == "status":
      self._on_status(message["state"])
    elif event == "war":
      self._on_war_started(message["first"], message["second"])
    elif event == "cap":
      self._on_capitulation(message["first"], message["second"])
    elif event == "result":
      desc, reason = self._plans.pop(message["n"], ("", ""))
      if desc and message["ok"]:
        self._fact(f"你剛剛自己決定{desc}，已經下令了，因為{reason}")
    elif event == "closed":
      self.close_mic(quiet=True)
      self._back()
      self.notice.emit("鋼鐵雄心關掉了，下次再一起玩")

  def _on_status(self, state: dict) -> None:
    first, self.world = not self.world, state
    her, me = state["her"], state["me"]
    if me["tag"] == self.war.her:
      if first:
        self.notice.emit(f"{orders.name_of(me['tag'], me['name'])}被你選走了！從「陪玩」選單幫我換一個國家吧")
      return
    if not her:
      if self._has_country:
        self._has_country = False
        self._fact(f"你帶領的{orders.name_of(self.war.her)}滅亡了，主人可以從「陪玩」選單幫你換一個國家")
      return
    self._has_country = True
    if first:
      self._told_states, self._told_mine, self._before = her["states"], me["states"], state
      self._told_danger = self._danger(her)
      self._fact(f"遊戲開始了，日期是{state['date']}。你帶領{self._name(her)}，主人帶領{self._name(me)}，跟主人打個招呼")
      return
    change = her["states"] - self._told_states
    if abs(change) >= 2 and state["foes"]:
      self._told_states = her["states"]
      self._facts = [fact for fact in self._facts if not (fact.startswith("你的國家剛剛") and "省區" in fact)]
      self._fact(f"你的國家剛剛{'多了' if change > 0 else '丟了'} {abs(change)} 個省區")
    elif not state["foes"]:
      self._told_states = her["states"]
    change = me["states"] - self._told_mine
    if abs(change) >= 2:
      self._told_mine = me["states"]
      self._facts = [fact for fact in self._facts if not fact.startswith("主人的國家剛剛")]
      self._fact(f"主人的國家剛剛{'多了' if change > 0 else '丟了'} {abs(change)} 個省區")
    danger = self._danger(her)
    if danger > self._told_danger:
      self._fact(f"你的國家快撐不住了，離投降已經有 {her['surrender']:.0%}，很需要主人幫忙")
    self._told_danger = danger
    self._consider(state)

  @staticmethod
  def _danger(her: dict) -> int:
    return sum(her["surrender"] > limit for limit in (0.3, 0.6))

  @staticmethod
  def _name(country: dict) -> str:
    return orders.name_of(country["tag"], country["name"])

  def _side(self, tag: str) -> str:
    """跟你們有關的國家才值得說。"""
    if tag == self.war.her:
      return "你"
    return "主人" if self.world and tag == self.world["me"]["tag"] else ""

  def _worth_telling(self, *tags) -> bool:
    return self.talk.level == "chatty" or MAJORS.issuperset(tags)

  def _on_war_started(self, attacker: tuple, defender: tuple) -> None:
    names = []
    for tag, shown in (attacker, defender):
      side = self._side(tag)
      names.append(f"{side}的國家" if side else orders.name_of(tag, shown))
    ours = self._side(attacker[0]) or self._side(defender[0])
    if not self.world or not (ours or self._worth_telling(attacker[0], defender[0])):
      return
    # 結盟時會一次多出好幾場戰爭，合起來說
    self._facts = [fact for fact in self._facts if not fact.startswith("開戰了：")]
    rebel = any(re.fullmatch(r"D\d\d", tag) for tag in (attacker[0], defender[0]))  # 內戰分出來的國家
    country = defender if re.fullmatch(r"D\d\d", attacker[0]) else attacker
    news = f"{orders.name_of(*country)}爆發內戰" if rebel and not ours else f"{names[0]}對{names[1]}開戰"
    self._wars = (self._wars + [news])[-4:]
    self._fact("開戰了：" + "、".join(self._wars))

  def _on_capitulation(self, loser: tuple, winner: tuple) -> None:
    if not self.world:
      return
    side = self._side(loser[0])
    known = self._worth_telling(loser[0]) or loser[0] in self.world["foes"] or loser[0] in self.world["my_foes"] or loser[0] in self.world["friends"]
    if side or known:
      hostile = loser[0] in self.world["foes"] or loser[0] in self.world["my_foes"]
      relation = "你們的敵人" if hostile else "你們的盟友" if loser[0] in self.world["friends"] else ""
      self._fact(f"{side + '的國家' if side else relation + orders.name_of(*loser)}投降了")

  # ----------------- 她自己的主意 -----------------
  def _consider(self, state: dict) -> None:
    now = time.monotonic()
    if now - self._thought_at < THINK_SECONDS or self._facts or self._plans or self._idea or self.war.proposal:
      if self.war.proposal and now - self.war.proposal[1] > war_game.PROPOSAL_SECONDS:
        self.war.proposal = None
      return
    self._thought_at = now
    if state["making"] and now - self._made_at > REMAKE_SECONDS and not self.war.asked_make:
      state = state | {"making": "", "made": state["making"]}
    for step, reason, ask in orders.ideas(state):
      key = (step[0], step[1].get("target", ""))
      if now - self._refused.get(key, -REFUSED_SECONDS) < REFUSED_SECONDS:
        continue
      if ask:
        self._refused[key] = now  # 提過一次就先放著，不會一直問
        self._idea = [step]
        self._why = f"你剛剛提議{orders.describe(*step)}，因為{reason}，還在等主人回答"
        self._fact(f"你想要{orders.describe(*step)}，因為{reason}。還沒有動手，先用問句問主人同不同意")
      else:
        if step[0] == "make":
          self._made_at = now
        n, = self.war.submit([step])
        self._plans[n] = (orders.describe(*step), reason)
      return

  def _tell_news(self) -> None:
    if not self.at_war:
      return super()._tell_news()
    if not self._facts:
      return super()._tell_news()
    if time.monotonic() - self._told_at < NEWS_SECONDS:
      return
    idea = self._idea if any("先用問句問主人" in fact for fact in self._facts) else None
    super()._tell_news()
    if self._facts:
      return  # 現在不方便說，晚點再試
    self._told_at = time.monotonic()
    self._wars.clear()
    self._idea = None
    if idea and not self._serious:
      self.war.proposal = (idea, time.monotonic())

  def _about_game(self, clause: str) -> bool:
    if not self.at_war:
      return super()._about_game(clause)
    return bool(
        orders.wants_game(clause) or orders.YES.fullmatch(clause) or orders.NO.fullmatch(clause)
        or _WAR_TALK.search(clause) or _ADVICE.search(clause) or _FIGHT.search(clause) and orders.find_countries(clause))

  def _game_topics(self) -> list:
    if not self.at_war:
      return super()._game_topics()
    if not self.world or not self.world["her"] or not self._before or self.war.proposal:
      return []  # 等主人回答提議的時候不要岔開話題
    return war_talk.topics(self.world, self._before)

  def _chat_idly(self) -> None:
    before = self.talk.last
    super()._chat_idly()
    if self.at_war and self.talk.last != before and self.talk.last.endswith("_growth"):
      self._before = self.world

  def _on_reply(self, worker, text: str, mood: str) -> None:
    super()._on_reply(worker, text, mood)
    proposal = self.war.proposal if self.at_war else None
    if not proposal or proposal[0][0][0] != "war" or time.monotonic() - proposal[1] > 30:
      return
    names = [orders.name_of(arguments["target"]) for _, arguments in proposal[0]]
    if not all(name in text for name in names):  # 宣戰一定要讓主人知道是跟誰
      self.notice.emit(f"（要讓我對{'和'.join(names)}宣戰嗎？）")

  # ----------------- 聊天 -----------------
  def send(self, text: str, spoken: bool = False) -> None:
    if self.at_war and self.war.proposal and not self.rules.wants_game(text) and not orders.is_question(text):
      self.war.proposal = None  # 拒絕了，或聊到別的事。之後的「好」不能算是同意
    super().send(text, spoken)

  def _ask(self, prompt, hint, tools=True, **extra) -> None:
    request = extra.setdefault("remember", prompt)
    if self.playing and self.at_war and self.world and self.world["her"] and not is_event(request) and not self._serious:
      if self.war.proposal and self._why and orders.is_question(request):
        prompt += f"\n（{self._why}。）"
      elif _ADVICE.search(request):
        prompt += f"\n（你的看法是：{orders.advice(self.world)}。用自己的話告訴主人，國家和數字要照著說。）"
      elif _STATUS.search(request):
        prompt += "\n（主人在問戰況，照上面的資料說你有幾個師、敵人是誰、目前在做什麼。）"
    super()._ask(prompt, hint, tools=tools, **extra)

  def _correct(self, text: str) -> str:
    return orders.correct(text) if self.at_war else super()._correct(text)

  def _situation(self) -> str:
    if not self.at_war:
      return super()._situation()
    state = self.world
    if not state or not state["her"]:
      return f"（你和主人正在玩策略遊戲鋼鐵雄心 IV，你要帶領{orders.name_of(self.war.her)}，但現在還沒有戰況。）"
    her, me = state["her"], state["me"]
    lines = [
        f"遊戲裡的日期是{state['date']}",
        f"你帶領{self._name(her)}，主人帶領{self._name(me)}，" + {
            "ally": "你們是同一個陣營的盟友", "enemy": "你們兩國正在打仗", "none": "你們還沒有結盟"}[state["relation"]],
        f"你有 {her['div']} 個師、軍工廠 {her['mil']} 座、民用工廠 {her['civ']} 座、飛機 {her['planes']} 架、政治點數 {her['pp']}",
        f"主人有 {me['div']} 個師、軍工廠 {me['mil']} 座、民用工廠 {me['civ']} 座、飛機 {me['planes']} 架",
        "你的敵人：" + (self._foes(state["foes"]) or "沒有，現在和平"),
        "主人的敵人：" + (self._foes(state["my_foes"]) or "沒有，現在和平"),
    ]
    if her["surrender"] > 0.05:
      lines.append(f"你離投降已經有 {her['surrender']:.0%}")
    plans = [f"全力進攻{orders.name_of(t, state['foes'].get(t, {}).get('name', ''))}" for t in sorted(state["attacking"]) if t in state["foes"]]
    if state["holding"]:
      plans.append("全線防守")
    if state["making"]:
      plans.append(f"優先生產{orders.MAKES[state['making']][0]}")
    lines.append("你現在的方針：" + ("、".join(plans) or "照參謀的建議行動"))
    return (
        "（你和主人正在一起玩二戰策略遊戲鋼鐵雄心 IV，兩個人各帶一個國家。" + "；".join(lines) + "。"
        "你能做的事：宣戰、進攻或防守某個國家、和主人結盟、加入主人的戰爭、決定優先生產什麼、送步槍或火砲給主人。"
        "這只是遊戲，不要稱讚真實歷史上的獨裁者或暴行。數字只能照上面的說，沒有寫的就說不知道。"
        "主人沒問就不用報告這些狀況。回答兩句以內。）"
    )

  @staticmethod
  def _foes(foes: dict) -> str:
    standing = sorted((t for t in foes if not foes[t]["fallen"]), key=lambda t: -foes[t]["div"])
    text = "、".join(f"{orders.name_of(t, foes[t]['name'])}（{foes[t]['div']} 個師）" for t in standing[:5])
    return text + (f"等 {len(standing)} 國" if len(standing) > 5 else "")
