"""把角色的大腦接到 Minecraft 裡的身體（bot.js）。

petapp 完全沒有改動，這裡用子類別加上遊戲的部分，正式版不會受影響。
"""

import itertools
import json
import os
from pathlib import Path
from datetime import datetime
import random
import subprocess
import threading
import time

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from petapp import brain as brain_module
from petapp.brain import Brain
from petapp.diary import add_entry, is_event, logical_day
from petapp.text import for_history, with_mood
from petapp.tools import ToolRunner
from petapp.workers import ChatWorker

import mic
import orders
from places import asset
import setup_tools
import small_talk

HOME = setup_tools.MINECRAFT
PORT = 25599
ANSWER_SECONDS = 5
CONTINUE_SECONDS = 5  # 他還沒回答就接著講，算同一段話
KILL_TALK_SECONDS = 90  # 打怪很頻繁，不用每一隻都說
NOTE_SECONDS = 300  # 玩這麼久才寫進日記

SKILLS = "採木頭、石頭、沙土和礦物，做木製或石製的工具、火把、工作台和木板，拿東西給主人，跟著主人走，打靠近的怪物"
WARNINGS = {"creeper": "小心，有苦力怕靠過來了！", "weak": "我快撐不住了，先退開吃點東西！"}


class Session(QObject):
  """管理 bot.js。訊息在背景執行緒讀取，用訊號轉回主執行緒。"""

  received = pyqtSignal(dict)

  def __init__(self, env: dict = None):
    super().__init__()
    self._env = env or {}
    self._process = None
    self._ids = itertools.count(1)
    self._waiting = {}

  @property
  def alive(self) -> bool:
    return bool(self._process) and self._process.poll() is None

  def start(self, name: str) -> None:
    log = open(HOME / "bot.log", "w", encoding="utf-8")
    try:
      process = self._process = subprocess.Popen(
          [setup_tools.find_node() or "node", str(asset("minecraft", "bot.js"))],
          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, encoding="utf-8",
          env={**os.environ, "XIAOYU_MC": str(HOME), "XIAOYU_MC_PORT": str(PORT), "XIAOYU_MC_NAME": name,
               "XIAOYU_JAVA": setup_tools.find_java() or "java", **self._env},
          creationflags=subprocess.CREATE_NO_WINDOW,
      )
    finally:
      log.close()
    threading.Thread(target=self._read, args=(process,), daemon=True).start()

  def _read(self, process) -> None:
    for line in process.stdout:
      try:
        message = json.loads(line)
      except ValueError:
        continue
      if message.get("event") == "answer":
        waiting = self._waiting.pop(message["id"], None)
        if waiting:
          waiting[1].append(message)
          waiting[0].set()
      else:
        self.received.emit(message)
    self.received.emit({"event": "closed"})

  def _write(self, message: dict) -> bool:
    try:
      self._process.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
      self._process.stdin.flush()
      return True
    except (AttributeError, OSError, ValueError):
      return False

  def say(self, text: str) -> None:
    self._write({"type": "say", "text": text})

  def hint(self, text: str) -> None:
    """在主人的畫面下方短暫顯示一行字，不佔聊天欄。"""
    self._write({"type": "hint", "text": text})

  def order(self, steps: list) -> dict:
    """在聊天的背景執行緒呼叫，只等身體回答「開始做了」，不等做完。"""
    key, done, answer = next(self._ids), threading.Event(), []
    self._waiting[key] = (done, answer)
    sent = self._write({"type": "orders", "id": key, "orders": [{"name": n, "args": a} for n, a in steps]})
    if not sent or not done.wait(ANSWER_SECONDS):
      self._waiting.pop(key, None)
      return {"ok": False, "text": "遊戲沒有回應，沒有做成"}
    return answer[0]

  def stop(self) -> None:
    """世界會自己存檔再關閉，不用等它。"""
    if not self._write({"type": "quit"}) and self._process:
      try:
        self._process.stdin.close()
      except OSError:
        pass


class GameRunner(ToolRunner):
  """rules：聽懂指令的規則，每個遊戲各有一份。"""

  def __init__(self, session, rules, *arguments):
    super().__init__(*arguments)
    self.session = session
    self.rules = rules

  def definitions(self) -> list:
    return super().definitions() + self.rules.TOOLS

  def __call__(self, name: str, arguments: dict) -> str:
    if not name.startswith("game_"):
      return super().__call__(name, arguments)
    return self.play(self.rules.from_tool(name, arguments))

  def play(self, steps: list) -> str:
    if not steps:
      return "還不會做這件事"
    answer = self.session.order(steps)
    return answer["text"] if answer["ok"] else f"沒有做成：{answer['text']}"


class GameChatWorker(ChatWorker):

  def _use_tools_first(self) -> None:
    runner, text = self._runner, self._tool_request
    if not isinstance(runner, GameRunner) or not runner.rules.wants_game(text):
      return super()._use_tools_first()
    rules = runner.rules
    steps = rules.parse(text)
    if not steps:
      for name, arguments in self._client.pick_tools(rules.PICKER, text, rules.TOOLS):
        steps += rules.from_tool(name, arguments)
    self._run_tool = lambda name, arguments: "剛才已經處理過了，不用再做一次"
    if steps:
      self._prompt += (
          f"\n（你已經在遊戲裡動手了，結果是：{runner.play(steps)}。"
          "用一句話告訴主人，還沒做完就不要說做好了，沒有做成就老實說。最後加一個神情標記。）"
      )
    else:
      self._prompt += "\n（你這次沒有在遊戲裡做任何動作。如果主人是要你做事，就老實說這個還不會，不要假裝去做了。）"


class GameBrain(Brain):
  title = "Minecraft"
  rules = orders
  game_changed = pyqtSignal(str)  # "" 沒在玩、"opening" 正在開世界、"playing" 在世界裡

  def __init__(self, config, reminders=None, states=None, session=None):
    super().__init__(config, reminders, states)
    brain_module.ChatWorker = GameChatWorker
    self.session = session or Session()
    self.session.received.connect(self._on_game)
    self.game = ""
    self.world = {}
    self._facts = []  # 等著要說的事
    self._orders = set()  # 主人說過的遊戲命令
    self._played_since, self._noted = 0.0, True
    self._last_kill = 0.0
    self._news = QTimer(self, interval=700)
    self._news.timeout.connect(self._tell_news)
    self._news.start()
    self.replied.connect(lambda text, mood: self._say_in_game(text))
    self.mic = None
    self._spoken = ""  # 他最近說的話，用來認出麥克風收到的回音
    self._heard = ("", 0.0)
    self.replied.connect(lambda text, mood: setattr(self, "_spoken", text))
    self.notice.connect(lambda text: setattr(self, "_spoken", text))
    self.failed.connect(self._say_in_game)
    self.talk = small_talk.SmallTalk(Path(config.path).with_name("game_chat.json"))
    self.replied.connect(lambda text, mood: self.talk.touch())
    self.user_said.connect(lambda text: self.talk.touch())

  # ----------------- 進出 -----------------
  def enter_game(self) -> None:
    if self.game:
      return
    if self.session.alive:
      self.notice.emit("上次的世界還在存檔，等幾秒再試一次")
      return
    if self.companion_on:
      self.set_companion(False)
    self._facts.clear()
    try:
      # 遊戲裡的名字只能用英文和數字
      self.session.start("Xiaoyu" if self._is_default_card else "Companion")
    except OSError:
      self.failed.emit("沒辦法進遊戲，需要的檔案不完整，請刪掉 Xiaoyu_Experiment 裡的 minecraft\\node_modules 再試一次")
      return
    self._set_game("opening")
    self.notice.emit("我去打開世界，第一次可能要等一分鐘...")

  def leave_game(self) -> None:
    self.close_mic()
    if self.game:
      self._set_game("")
      self.session.stop()
      self.notice.emit("我從 Minecraft 回來了，世界正在存檔")

  def _set_game(self, state: str) -> None:
    self.game, self.world = state, {}
    if state == "playing":
      self.talk.begin()
      self._played_since, self._noted = time.monotonic(), False
      if not self.is_writing:  # 以前的版本會存戰況，還沒寫進日記的就不要了
        self.state["pending"][:] = [turn for turn in self.state["pending"] if not turn[1].startswith(small_talk.NEWS)]
    elif not state:
      self._noted = True
      self._forget_game()
    self.game_changed.emit(state)

  @property
  def playing(self) -> bool:
    return self.game == "playing"

  def close(self) -> bool:
    self._news.stop()
    self.close_mic(quiet=True)
    if self.session.alive:
      self.session.stop()
    return super().close()

  # ----------------- 遊戲裡發生的事 -----------------
  def _on_game(self, message: dict) -> None:
    event, text = message["event"], message.get("text", "")
    if not self.game:
      return  # 已經按了離開，剩下的訊息不用理
    if event == "ready":
      self._set_game("playing")
      if not message["owner"]:
        self.notice.emit(f"我進到世界裡了！在 Minecraft 1.21.1 選「多人遊戲」→「直接連線」，輸入 127.0.0.1:{message['port']} 來找我")
    elif event == "status":
      self.world = message
    elif event == "chat":
      self.send(text)
    elif event in ("stopped", "closed"):
      self.close_mic(quiet=True)
      self._set_game("")
      self.failed.emit(f"沒辦法待在 Minecraft 裡：{text or '遊戲的連線中斷了'}")
    elif event == "left":
      self.world = {}
    elif event in WARNINGS:
      self._warn(WARNINGS[event])
    elif event == "done":
      if not message["quiet"] or not message["ok"]:
        self._fact(f"主人剛才要你{message['label']}，{'做完了' if message['ok'] else '但是沒有做成'}，結果是：{text}")
    elif event == "owner_joined":
      self._fact("主人剛剛進到遊戲世界裡，你已經在裡面等他了")
    elif event == "owner_left":
      self.world = {}
    elif event == "owner_died":
      self._fact("主人的角色剛剛死掉了，會重新出生，東西沒有掉")
    elif event == "died":
      self._fact("你自己的角色剛剛死掉了，重新出生後會回到主人身邊")
    elif event == "advancement":
      self._fact(f"主人剛剛達成了遊戲成就「{text}」")
    elif event == "night":
      self._fact("天剛剛黑了，外面會開始出現怪物，提醒主人小心或去睡覺")
    elif event == "killed" and time.monotonic() - self._last_kill > KILL_TALK_SECONDS:
      self._last_kill = time.monotonic()
      if random.random() < 0.6:
        self._fact(f"你剛剛打倒了靠近的{text}")

  def _warn(self, text: str) -> None:
    """來不及等 AI 想的事，直接講。"""
    self.notice.emit(text)
    self._say_in_game(text)
    if not self.is_thinking:
      self.speak(text)

  def _fact(self, text: str) -> None:
    self._facts = (self._facts + [text])[-3:]

  def _tell_news(self) -> None:
    if self.playing:
      self._note_play()
    if not self.playing or self.is_thinking or self.speech.busy:
      return
    if self.mic and self.mic.talking:
      return  # 主人正在講話，先不要插嘴
    if not self._facts:
      self._chat_idly()
      return
    if self._serious:
      self._facts.clear()  # 主人心情很差的時候，不插遊戲的話題
      return
    facts, self._facts = "；".join(self._facts), []
    self._ask(f"（系統事件：玩 {self.title} 時，{facts}。請用一句話自然地跟主人說，不要編造沒發生的事。）", "", tools=False)

  def _chat_idly(self) -> None:
    """安靜了一陣子，看著遊戲隨便聊聊。"""
    if self._serious or not self.talk.due:
      return
    topics = self._game_topics()
    if topics:
      self.talk.touch()
      self._ask(small_talk.prompt(self.talk.pick(topics)[1]), "", tools=False)

  def _game_topics(self) -> list:
    return small_talk.minecraft_topics(self.world)

  # ----------------- 遊戲的事不進記憶 -----------------
  def _about_game(self, clause: str) -> bool:
    return self.rules.wants_game(clause)

  def _is_game_turn(self, said: str) -> bool:
    return said.startswith(small_talk.NEWS) or said in self._orders

  def _remember(self, prompt: str, reply: str, mood: str = "") -> None:
    event = prompt.startswith((small_talk.NEWS, small_talk.START))
    if not event and (not self.playing or is_event(prompt)):
      return super()._remember(prompt, reply, mood)
    rest = "" if event else small_talk.personal(prompt, self._about_game)
    if rest:
      super()._remember(rest, reply, mood)
      self.earlier[:] = [item for item in self.earlier if item[1] not in self._orders]
      if self.config["diary_enabled"]:
        self.state["pending"][-1][2] = small_talk.personal(reply, self._about_game)[:600]
      return
    if not self.playing:
      return
    # 只留在眼前的對話裡，才接得上話。不寫進日記，離開遊戲就忘掉
    if not event:
      self._orders.add(prompt[:160])
      prompt = prompt[:160]
      self._last_turn = time.monotonic()
    self.history += [{"role": "user", "content": prompt}, {"role": "assistant", "content": with_mood(for_history(reply), mood)}]
    small_talk.trim(self.history, lambda said: said.startswith(small_talk.START), small_talk.KEEP)
    small_talk.trim(self.history, self._is_game_turn, small_talk.KEEP_GAME)

  def _forget_game(self) -> None:
    for history in self._histories.values():
      small_talk.trim(history, lambda said: said.startswith(small_talk.START) or self._is_game_turn(said), 0)
    self._orders.clear()

  def _note_play(self) -> None:
    """玩了一陣子才算，日記裡每天每個遊戲只寫一句。"""
    if self._noted or not self.world or self.is_writing or time.monotonic() - self._played_since < NOTE_SECONDS:
      return  # 正在寫日記就等一下
    self._noted = True
    now = datetime.now()
    day, text = logical_day(now).isoformat(), f"和主人一起玩了{self.title}"
    if self.config["diary_enabled"] and text not in self.journal.get(day, ""):
      self.memory_edit_finishing.emit()
      add_entry(self.journal, day, now.strftime("%H:%M"), f"今天{text}。")
      self.save_soon()
      self.memory_changed.emit()

  def _say_in_game(self, text: str) -> None:
    if self.playing:
      self.session.say(text)

  # ----------------- 一直開著的麥克風 -----------------
  def toggle_mic(self) -> None:
    self.close_mic() if self.mic else self.open_mic()

  def open_mic(self) -> None:
    if self.mic or self._listener:
      return
    worker = self.mic = mic.OpenMic(lambda: self.speech.busy)
    worker.heard.connect(self._on_heard)
    worker.interrupted.connect(self.speech.stop_speaking)
    worker.failed.connect(self._on_mic_failed)
    worker.silent.connect(lambda: self._mic_notice("麥克風好像完全沒有聲音，看看是不是按到靜音了"))
    worker.finished.connect(lambda: self._on_mic_closed(worker))
    self.launch(worker)
    self.listening_changed.emit(True)
    self._mic_notice("麥克風開著，直接跟我說話就好")

  def watch_updates(self) -> None:
    """正式版的更新提醒不適用於實驗版。"""

  def close_mic(self, quiet: bool = False) -> None:
    if self.mic:
      self.mic.cancel()
      self.mic = None
      self.listening_changed.emit(False)
      if not quiet:
        self._mic_notice("麥克風關掉了")

  def _mic_notice(self, text: str) -> None:
    self.notice.emit(text)
    if self.playing:
      self.session.hint(text)

  def _on_mic_failed(self, text: str) -> None:
    self.failed.emit(text)

  def _on_mic_closed(self, worker) -> None:
    if worker is self.mic:  # 裝置中斷，不是主人關的
      self.mic = None
      self.listening_changed.emit(False)

  def _on_heard(self, text: str) -> None:
    if not self.mic:
      return
    if self.playing:
      text = self._correct(text)
    if mic.is_echo(text, self._spoken):
      return
    if self.playing:
      self.session.hint(f"聽到：{text}")
    if mic.CLOSE.fullmatch(text):
      self.close_mic()
      return
    before, at = self._heard
    now = time.monotonic()
    if before and self.is_thinking and now - at < CONTINUE_SECONDS:
      text = f"{before}，{text}"  # 講到一半停頓了一下，合起來才聽得懂
    self._heard = (text, now)
    self.send(text)

  def _correct(self, text: str) -> str:
    return mic.correct(text)

  # ----------------- 聊天 -----------------
  def _situation(self) -> str:
    world = self.world
    if not world:
      return "（你正在 Minecraft 的世界裡，主人還沒進來。）"
    lines = [
        "現在是" + ("晚上" if world["night"] else "白天") + ("，在下雨" if world["rain"] else ""),
        f"你的生命 {world['health']}/20、飽食度 {world['food']}/20",
        "你身上有：" + ("、".join(f"{name} {n} 個" for name, n in list(world["items"].items())[:15]) or "沒有東西"),
        f"你{world['doing']}",
    ]
    if world["place"]:
      lines.append(f"這裡的地形是{world['place']}")
    if not world["owner"]:
      lines.append("主人還沒進到世界裡")
    elif world["distance"] is None or world["distance"] > 30:
      lines.append("主人在離你很遠的地方")
    if world["monsters"]:
      lines.append("附近看得到：" + "、".join(f"{name} {n} 隻" for name, n in world["monsters"].items()))
    return (
        "（你和主人正在一起玩 Minecraft，你在遊戲世界裡有自己的角色。" + "；".join(lines) + "。"
        f"你在遊戲裡會做的事：{SKILLS}。蓋房子、種田等其他的事還不會。"
        "主人沒問就不用報告這些狀況，也不要說沒有發生的事。回答兩句以內。）"
    )

  def _ask(self, prompt, hint, tools=True, **extra) -> None:
    if self.playing and not extra.get("help_text") and not self._serious:
      request = extra.setdefault("remember", prompt)
      if tools and not is_event(request) and self.rules.wants_game(request):
        extra["tool_request"] = request
      prompt = f"{self._situation()}\n{prompt}"
    super()._ask(prompt, hint, tools=tools, **extra)

  def _tool_runner(self, request: str = "") -> ToolRunner:
    if not self.playing:
      return super()._tool_runner(request)
    return GameRunner(
        self.session, self.rules, self.config["apps"], self.config.vision_profile(), self.reminders,
        self._focus_requested.emit, request,
    )
