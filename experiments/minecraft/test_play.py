"""不用開遊戲的測試。執行：python -X utf8 -m unittest test_play"""

import math
import os
from pathlib import Path
import random
import struct
import sys
import tempfile
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent.parent), str(HERE)]

from PyQt6.QtCore import QCoreApplication, QObject, Qt, pyqtSignal

from petapp.config import Config
from petapp.memory import ReminderStore
from petapp.state import StateStore
import game
import mic
import orders
import small_talk


class OrdersTest(unittest.TestCase):

  def test_understood(self):
    wood = lambda n: {"kind": "木頭", "amount": n}
    for text, expected in {
        "過來": [("come", {})], "跟我來": [("follow", {})], "等我一下": [("stay", {})],
        "不要跟著我": [("stay", {})], "不要砍了": [("follow", {})], "別打怪": [("guard", {"on": False})],
        "保護我": [("guard", {"on": True})], "幫我砍樹": [("gather", wood(0))],
        "砍10個木頭給我": [("gather", wood(10)), ("give", wood(10))],
        "去砍三棵樹然後過來": [("gather", wood(15)), ("come", {})],
        "可以幫我挖鐵礦嗎": [("gather", {"kind": "鐵礦", "amount": 0})],
        "幫我做一把鎬子": [("craft", {"kind": "鎬子", "amount": 1}), ("give", {"kind": "鎬子", "amount": 1})],
        "挖一組石頭再做一把劍": [("gather", {"kind": "石頭", "amount": 64}), ("craft", {"kind": "劍", "amount": 1})],
        "東西都給我": [("give", {"kind": "全部", "amount": 0})], "給我": [("give", {"kind": "全部", "amount": 0})],
    }.items():
      self.assertEqual(orders.parse(text), expected, text)

  def test_just_chatting(self):
    for text in ("你會砍樹嗎", "我去砍樹了", "你在做什麼", "今天好累", "跟我說個笑話", "你打得好棒",
                 "等一下我去上廁所", "給我抱抱", "給我一些小麥", "好漂亮的木頭", "我剛剛挖到鑽石了", "幫我蓋房子"):
      self.assertEqual(orders.parse(text), [], text)

  def test_model_mistakes_are_dropped(self):
    self.assertEqual(orders.from_tool("game_gather", {"kind": "橡木原木", "amount": "三"}), [("gather", {"kind": "木頭", "amount": 0})])
    self.assertEqual(orders.from_tool("game_gather", {"kind": "龍蛋"}), [])
    self.assertEqual(orders.from_tool("game_move", {"how": "飛"}), [])
    self.assertEqual(orders.from_tool("open_browser", {}), [])


def sound(seconds, loud, noise=40):
  """一段聲音：loud 是說話的音量，0 代表只有環境音。"""
  rng = random.Random(1)
  return b"".join(
      struct.pack("<h", int(loud * math.sin(i * 0.12) + rng.gauss(0, noise))) for i in range(int(seconds * mic.RATE)))


def frames(raw):
  size = mic.FRAME * 2
  return [raw[i : i + size] for i in range(0, len(raw) - size + 1, size)]


class FakeMicrophone:

  def __init__(self, raw, headphones=True):
    self.headphones, self._frames = headphones, frames(raw)

  def read(self):
    if not self._frames:
      raise OSError("沒有聲音了")
    return self._frames.pop(0)

  def close(self):
    pass


class MicTest(unittest.TestCase):

  def test_volume_and_noise_window(self):
    self.assertEqual(mic.loudness(b""), 0)
    segmenter = mic.Segmenter()
    for i in range(mic.LISTEN_BACK * 3):
      samples = [32767, -32768, 0] if i % 9 == 0 else [30000, 30000 - i % 7, 30000]
      raw = struct.pack("<hhh", *samples)
      mean = sum(samples) / len(samples)
      expected = math.sqrt(sum((s - mean) ** 2 for s in samples) / len(samples))
      self.assertAlmostEqual(mic.loudness(raw), expected)
      segmenter.feed(raw)
      self.assertEqual(segmenter._levels, sorted(segmenter._recent))

  def cut(self, raw):
    segmenter = mic.Segmenter()
    return [len(s) / 2 / mic.RATE for s in map(segmenter.feed, frames(raw)) if s]

  def test_sentences_are_cut_one_by_one(self):
    talk = sound(1, 3000)
    found = self.cut(sound(1, 0) + talk + sound(1.2, 0) + talk + sound(0.4, 0) + talk + sound(1.2, 0))
    self.assertEqual(len(found), 2)  # 中間停 0.4 秒的算同一句
    self.assertGreater(found[1], 2.3)

  def test_keyboard_and_steady_noise_are_ignored(self):
    clicks = b"".join(sound(0.05, 8000) + sound(1, 0) for _ in range(6))
    self.assertEqual(self.cut(sound(1, 0) + clicks), [])
    # 電風扇打開：環境突然變吵，之後不能一直當成有人在說話，也要還聽得到人聲
    fan = sound(20, 0, noise=700)
    self.assertLessEqual(len(self.cut(sound(2, 0) + fan)), 1)
    self.assertGreaterEqual(len(self.cut(fan + sound(1, 6000, noise=700) + sound(1.5, 0, noise=700))), 1)

  def listen(self, raw, speaking=False, headphones=True):
    worker = mic.OpenMic(lambda: speaking, lambda: FakeMicrophone(raw, headphones), lambda: lambda raw: "過來")
    heard, cut_in = [], []
    worker.heard.connect(lambda found: heard.append(found), Qt.ConnectionType.DirectConnection)
    worker.interrupted.connect(lambda: cut_in.append(1), Qt.ConnectionType.DirectConnection)
    worker.run()
    time.sleep(0.1)
    return len(heard), len(cut_in)

  def test_talking_over_him(self):
    raw = sound(0.6, 0) + sound(1, 3000) + sound(1.2, 0)
    self.assertEqual(self.listen(raw), (1, 0))
    self.assertEqual(self.listen(raw, speaking=True), (1, 1))  # 戴耳機可以直接打斷他
    self.assertEqual(self.listen(raw, speaking=True, headphones=False), (0, 0))  # 喇叭會收到他自己的聲音

  def test_muted_headset_is_noticed(self):
    for raw, expected in ((bytes(16 * mic.RATE * 2), 1), (sound(1, 3000) + sound(15, 0), 0)):
      worker = mic.OpenMic(lambda: False, lambda: FakeMicrophone(raw), lambda: lambda raw: "")
      silent = []
      worker.silent.connect(lambda: silent.append(1), Qt.ConnectionType.DirectConnection)
      worker.run()
      self.assertEqual(len(silent), expected)

  def test_one_failure_does_not_stop_listening(self):
    answers = iter([OSError("斷線"), "過來"])

    def recognize(raw):
      answer = next(answers)
      if isinstance(answer, Exception):
        raise answer
      return answer

    raw = sound(0.6, 0) + (sound(1, 3000) + sound(1.2, 0)) * 2
    worker = mic.OpenMic(lambda: False, lambda: FakeMicrophone(raw), lambda: recognize)
    heard = []
    worker.heard.connect(heard.append, Qt.ConnectionType.DirectConnection)
    worker.run()
    time.sleep(0.1)
    self.assertEqual(len(heard), 1)

  def test_noise_is_not_an_answer(self):
    raw = sound(0.6, 0) + (sound(1, 3000) + sound(1.2, 0)) * 4
    answers = iter(["嗯", "", "停", "嗯嗯好"])
    worker = mic.OpenMic(lambda: False, lambda: FakeMicrophone(raw), lambda: lambda raw: next(answers))
    heard = []
    worker.heard.connect(heard.append, Qt.ConnectionType.DirectConnection)
    worker.run()
    time.sleep(0.1)
    self.assertEqual(heard, ["停", "嗯嗯好"])

  def test_missing_model_is_reported(self):
    def load():
      raise ImportError("sherpa_onnx")

    worker = mic.OpenMic(lambda: False, lambda: FakeMicrophone(sound(30, 0)), load)
    failed = []
    worker.failed.connect(failed.append, Qt.ConnectionType.DirectConnection)
    worker.run()
    time.sleep(0.1)
    self.assertIn("speech", failed[0])

  def test_corrections(self):
    for heard, meant in {"幫我看樹": "幫我砍樹", "幫我開十個木頭": "幫我砍十個木頭", "做一把稿子給我": "做一把鎬子給我",
                         "花五個石頭然後給我": "挖五個石頭然後給我", "哇煤礦": "挖煤礦", "別打過": "別打怪"}.items():
      self.assertEqual(mic.correct(heard), meant)
    for text in ("今天去看書了", "哇好漂亮", "打開門看看", "這朵花好美", "我沒打過這個"):
      self.assertEqual(mic.correct(text), text)
    self.assertEqual(mic.traditional("今天天气好好回来我这里"), "今天天氣好好回來我這裡")
    self.assertEqual(mic.traditional("在台湾挖铁矿"), "在台灣挖鐵礦")
    self.assertEqual(mic.traditional("你在干什么然后给我几个面包"), "你在幹什麼然後給我幾個麵包")
    self.assertEqual(mic.traditional("皇后在后面"), "皇后在後面")
    self.assertTrue(mic.is_echo("主人我做好了請收下", "主人，我做好了，請收下這把木劍喵～"))
    self.assertFalse(mic.is_echo("幫我做一把木劍", "主人，我做好了，請收下這把木劍喵～"))


class FakeSession(QObject):
  received = pyqtSignal(dict)
  alive = False

  def __init__(self):
    super().__init__()
    self.said, self.ordered, self.hints = [], [], []

  def start(self, name):
    self.name, self.alive = name, True

  def stop(self):
    self.alive = False

  def say(self, text):
    self.said.append(text)

  def hint(self, text):
    self.hints.append(text)

  def order(self, steps):
    self.ordered.append(steps)
    return {"ok": True, "text": "開始採 5 個木頭，現在還沒做完"}


WORLD = {"event": "status", "owner": "Leo", "distance": 3, "health": 20, "food": 18, "items": {"橡木原木": 4},
         "monsters": {}, "night": False, "rain": False, "place": "森林", "position": [0, 0, 0], "doing": "跟著主人"}


class GameBrainTest(unittest.TestCase):

  @classmethod
  def setUpClass(cls):
    cls.app = QCoreApplication.instance() or QCoreApplication(["test"])

  def setUp(self):
    self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    path = lambda name: os.path.join(self.folder.name, name)
    config = Config(path("config.json"), path("key.txt"))
    config["appearance"]["model"] = "builtin-cat"
    self.session = FakeSession()
    self.brain = game.GameBrain(config, ReminderStore(path("r.json")), StateStore(path("s.json")), self.session)
    self.asked = []
    patch = mock.patch.object(game.Brain, "_ask", lambda _, prompt, hint, tools=True, **extra: self.asked.append((prompt, tools, extra)))
    patch.start()
    self.addCleanup(patch.stop)

  def tearDown(self):
    self.brain.close()
    self.folder.cleanup()

  def enter(self):
    self.brain.enter_game()
    self.session.received.emit({"event": "ready", "name": "Xiaoyu", "port": 1, "owner": "Leo"})
    self.session.received.emit(WORLD)

  def quiet_for(self, seconds, away=0):
    self.brain.talk._quiet_since = time.monotonic() - seconds
    count = len(self.asked)
    with mock.patch.object(small_talk, "away_seconds", lambda: away):
      self.brain._tell_news()
    return self.asked[-1][0] if len(self.asked) > count else ""

  def test_small_talk(self):
    self.assertEqual(self.quiet_for(999), "")  # 沒在玩
    self.enter()
    self.assertEqual(self.quiet_for(20), "")
    self.assertEqual(self.quiet_for(999, away=600), "")  # 主人不在
    self.assertIn("閒聊", self.quiet_for(999))
    self.assertEqual(self.quiet_for(5), "")
    self.brain._serious = 2
    self.assertEqual(self.quiet_for(999), "")
    self.brain._serious = 0
    self.brain.talk.set_level("quiet")
    self.assertEqual(self.quiet_for(9999), "")
    again = small_talk.SmallTalk(self.brain.talk._path)
    self.assertEqual(again.level, "quiet")

  def test_small_talk_does_not_repeat(self):
    self.enter()
    topics = self.brain._game_topics()
    picked = [self.brain.talk.pick(topics)[0] for _ in range(6)]
    self.assertEqual(len(set(picked)), 6)
    self.brain.talk._rested -= small_talk.REST_SECONDS
    self.assertEqual(self.brain.talk.pick(topics)[0], "rest")
    self.assertNotEqual(self.brain.talk.pick(topics)[0], "rest")

  def test_the_game_is_not_remembered(self):
    old = ["2026-12-29T20:00:00", "（系統事件：玩 Minecraft 時，舊的消息。）", "哇"]
    self.brain.state["pending"].append(old)
    self.enter()
    self.brain._remember("我今天考試考得很好", "好棒")
    for i in range(30):
      self.brain._remember(f"（系統事件：玩 Minecraft 時，消息{i}。）", "哇")
      self.brain._remember(small_talk.prompt(f"話題{i}"), "嘿嘿")
      self.brain._remember(f"幫我挖 {i} 個木頭", "好")
    said = [m["content"] for m in self.brain.history if m["role"] == "user"]
    self.assertIn("我今天考試考得很好", said)
    self.assertEqual(len(said), 1 + small_talk.KEEP + small_talk.KEEP_GAME)
    self.assertEqual([turn[1:] for turn in self.brain.state["pending"]], [["我今天考試考得很好", "好棒"]])
    for i in range(12):
      self.brain._remember(f"我第 {i} 次想到明天的事", "嗯嗯")
    self.assertFalse([text for _, text in self.brain.earlier if "木頭" in text])
    self.brain._remember("幫我挖木頭", "好")
    self.brain.leave_game()
    self.assertFalse([m for m in self.brain.history if "木頭" in m["content"] or "系統事件" in m["content"]])
    self.brain._remember("幫我挖木頭", "好")  # 沒在玩的時候照常記住
    self.assertEqual(self.brain.state["pending"][-1][1], "幫我挖木頭")

  def test_diary_says_which_game_once_a_day(self):
    self.enter()
    self.brain._tell_news()
    self.assertEqual(self.brain.journal, {})  # 才剛開始
    for _ in range(3):
      self.brain._played_since, self.brain._noted = -9999, False
      self.brain._tell_news()
    text, = self.brain.journal.values()
    self.assertEqual(text.count("今天和主人一起玩了Minecraft。"), 1)
    self.brain.journal.clear()
    self.brain.config["diary_enabled"] = False
    self.brain._noted = False
    self.brain._tell_news()
    self.assertEqual(self.brain.journal, {})

  def test_outside_the_game_nothing_changes(self):
    self.brain.send("幫我砍樹")
    self.assertNotIn("Minecraft", self.asked[0][0])
    self.assertNotIn("tool_request", self.asked[0][2])
    self.assertNotIsInstance(self.brain._tool_runner(), game.GameRunner)

  def test_chat_in_game(self):
    self.enter()
    self.assertEqual(self.session.name, "Xiaoyu")
    self.session.received.emit({"event": "chat", "text": "幫我砍樹"})
    prompt, _, extra = self.asked[0]
    self.assertIn("橡木原木 4 個", prompt)
    self.assertEqual((extra["remember"], extra["tool_request"]), ("幫我砍樹", "幫我砍樹"))
    self.brain.replied.emit("好喔", "happy")
    self.assertEqual(self.session.said, ["好喔"])

  def test_help_line_is_not_mixed_with_the_game(self):
    self.enter()
    self.brain.send("我想死")
    prompt, tools, extra = self.asked[0]
    self.assertNotIn("Minecraft", prompt)
    self.assertFalse(tools)
    self.assertIn("1925", extra["help_text"])
    self.brain._on_game({"event": "night"})
    self.brain._tell_news()
    self.assertEqual(len(self.asked), 1)

  def test_news_waits_and_is_told_once(self):
    self.enter()
    self.brain._on_game({"event": "done", "ok": False, "label": "採 5 個鐵礦", "text": "附近找不到", "quiet": False})
    self.brain._chat = object()
    self.brain._tell_news()
    self.assertFalse(self.asked)
    self.brain._chat = None
    self.assertTrue(self.brain._news.isActive())
    self.brain._tell_news()
    self.brain._tell_news()
    self.assertEqual(len(self.asked), 1)
    self.assertIn("沒有做成", self.asked[0][0])
    self.assertTrue(self.asked[0][2]["remember"].startswith("（系統事件："))

  def test_open_mic(self):
    self.enter()
    worker = QObject()
    worker.talking, worker.cancel = False, lambda: None
    self.brain.mic = worker
    said = self.brain._on_heard
    said("幫我看樹")
    self.assertEqual(self.asked[-1][2]["remember"], "幫我砍樹")
    self.assertEqual(self.session.hints[-1], "聽到：幫我砍樹")
    self.brain._chat = object()  # 還沒回答就接著講
    said("然後給我")
    self.brain._chat = None
    self.assertEqual(self.asked[-1][2]["remember"], "幫我砍樹，然後給我")
    said("今天好累")
    self.assertEqual(self.asked[-1][2]["remember"], "今天好累")
    worker.talking = True  # 主人正在講話時不插嘴
    self.brain._on_game({"event": "night"})
    count = len(self.asked)
    self.brain._tell_news()
    self.assertEqual(len(self.asked), count)
    said("關掉麥克風")
    self.assertIsNone(self.brain.mic)
    said("過來")
    self.assertEqual(len(self.asked), count)

  def test_leaving_closes_the_mic(self):
    self.enter()
    closed = []
    self.brain.mic = QObject()
    self.brain.mic.cancel = lambda: closed.append(1)
    self.brain.leave_game()
    self.assertEqual((self.brain.mic, closed), (None, [1]))

  def test_leaving(self):
    self.enter()
    self.brain.leave_game()
    self.session.received.emit({"event": "chat", "text": "還在嗎"})
    self.session.received.emit({"event": "closed"})
    self.assertFalse(self.asked)
    self.assertEqual(self.brain.game, "")

  def test_worker_acts_before_answering(self):
    runner = game.GameRunner(self.session, game.orders, {}, None, None)
    worker = game.GameChatWorker({"id": "x", "provider": "ollama", "base_url": "http://127.0.0.1:1", "model": "m", "api_key": ""},
                                 "", [], "砍樹", runner, 10, 0, tool_request="幫我砍樹")
    worker._use_tools_first()
    self.assertEqual(self.session.ordered, [[("gather", {"kind": "木頭", "amount": 0})]])
    self.assertIn("還沒做完", worker._prompt)


if __name__ == "__main__":
  unittest.main()
