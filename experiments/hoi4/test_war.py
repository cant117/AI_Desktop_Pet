"""不用開遊戲的測試。執行：python -X utf8 -m unittest test_war"""

import json
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent.parent), str(HERE.parent / "minecraft"), str(HERE)]

from PyQt6.QtCore import QCoreApplication, Qt

from petapp.config import Config
from petapp.memory import ReminderStore
from petapp.state import StateStore
import game
import war_brain
import war_game
import small_talk
import war_orders as orders
import war_talk


def country(tag, **more):
  return {"tag": tag, "name": tag, "mil": 20, "civ": 21, "dock": 5, "div": 40, "pp": 80, "surrender": 0.0, "states": 30,
          "manpower": 500, "stability": 0.6, "planes": 700, "faction": False, "leader": False, "subject": False, "ruling": "", **more}


def situation(**more):
  return {"date": "1936 年 1 月 5 日", "me": country("GER"), "her": country("ITA"), "foes": {}, "my_foes": {}, "near": {}, "my_near": {}, "guards": {}, "friends": set(),
          "attacking": set(), "holding": False, "making": "air", "relation": "ally", **more}


def foe(div, **more):
  return {"name": "", "div": div, "surrender": 0.0, "fallen": False, **more}


class OrdersTest(unittest.TestCase):

  def test_game_alive(self):
    with mock.patch.object(war_game.psutil, "Process") as process, mock.patch.object(war_game, "running") as running:
      process.return_value.name.return_value = "HOI4.exe"
      self.assertTrue(war_game._game_alive(27))
      process.assert_called_once_with(27)
      process.return_value.name.return_value = "其他.exe"
      self.assertFalse(war_game._game_alive(27))
      process.side_effect = war_game.psutil.NoSuchProcess(27)
      self.assertFalse(war_game._game_alive(27))
      running.assert_not_called()
      process.side_effect = war_game.psutil.AccessDenied(27)
      running.return_value = {27}
      self.assertTrue(war_game._game_alive(27))
      running.assert_called_once_with("hoi4.exe")

  def test_understood(self):
    for text, expected in {
        "幫我打法國": [("attack", {"target": "FRA"})],
        "你去打希臘和土耳其": [("attack", {"target": "GRE"}), ("attack", {"target": "TUR"})],
        "可以幫我打英國嗎": [("attack", {"target": "ENG"})],
        "對南斯拉夫宣戰": [("war", {"target": "YUG"})],
        "先守住": [("hold", {})], "別打了": [("hold", {})], "不要打法國": [("hold", {"target": "FRA"})],
        "全力進攻": [("attack", {})], "來幫我": [("help", {})], "跟我結盟吧": [("ally", {})],
        "多做一點飛機": [("make", {"kind": "air"})], "多生產坦克": [("make", {"kind": "tank"})], "蓋工廠": [("make", {"kind": "factory"})],
        "給我一千把步槍": [("give", {"kind": "infantry_equipment", "amount": 1000})],
        "送我一點大砲": [("give", {"kind": "artillery_equipment", "amount": 100})],
        "我先打波蘭，你去打法國": [("attack", {"target": "FRA"})], "你自己決定": [("free", {})],
    }.items():
      self.assertEqual(orders.parse(text), expected, text)
      self.assertTrue(orders.wants_game(text), text)

  def test_just_talking(self):
    for text in ("我要打法國", "你覺得我該先打誰", "今天天氣真好", "法國投降了耶", "你現在有幾個師", "好多飛機喔", "義大利麵好好吃",
                 "我打算明天去打工", "要不要打法國", "你為什麼要打希臘"):
      self.assertEqual(orders.parse(text), [], text)
      self.assertFalse(orders.wants_game(text), text)

  def test_yes_and_no(self):
    for text in ("好", "好啊", "可以，去吧", "同意", "嗯好", "好啊打吧", "好的", "沒問題", "是的"):
      self.assertTrue(orders.YES.fullmatch(text), text)
    for text in ("好無聊", "不好", "不要", "先不要", "等一下再說", "是喔", "好像不太好", "好難", "可以不要嗎"):
      self.assertFalse(orders.YES.fullmatch(text), text)

  def test_misheard(self):
    for heard, meant in {"多坐一點飛機": "多做一點飛機", "可以幫我打波瀾嗎": "可以幫我打波蘭嗎", "你去打西了": "你去打希臘", "代工廠": "蓋工廠"}.items():
      self.assertEqual(orders.correct(heard), meant)
    for text in ("我坐飛機去日本", "今天天氣很好", "西瓜好吃", "好啊"):
      self.assertEqual(orders.parse(orders.correct(text)), orders.parse(text))

  def test_tools(self):
    pick = lambda **arguments: orders.from_tool("game_country", arguments)
    self.assertEqual(pick(action="進攻", country="法國"), [("attack", {"target": "FRA"})])
    self.assertEqual(pick(action="宣戰", country="火星"), [])
    self.assertEqual(pick(action="宣戰", country="希臘"), [("war", {"target": "GRE", "sure": False})])
    self.assertEqual(pick(action="生產飛機"), [("make", {"kind": "air"})])
    self.assertEqual(pick(action="投降"), [])

  def test_ideas(self):
    first = lambda state: orders.ideas(state)[0]
    self.assertEqual(first(situation(foes={"YUG": foe(100)}))[0], ("hold", {}))
    self.assertEqual(first(situation(foes={"YUG": foe(10), "GRE": foe(5)}))[0], ("attack", {"target": "GRE"}))
    self.assertEqual(orders.ideas(situation(foes={"YUG": foe(10)}, attacking={"YUG"})), [])
    step, _, ask = first(situation(my_foes={"POL": foe(30)}))
    self.assertEqual((step, ask), (("help", {}), True))
    step, _, ask = first(situation(near={"YUG": {"name": "", "div": 5}, "FRA": {"name": "", "div": 90}}))
    self.assertEqual((step[1]["target"], ask), ("YUG", True))
    guarded = situation(near={"YUG": {"name": "", "div": 5}}, guards={"YUG": {"FRA": {"name": "", "div": 74}}})
    self.assertEqual(orders.ideas(guarded), [])
    guarded["my_near"] = guarded["near"]
    self.assertIn("保護他們的國家加起來有 74 個師", orders.advice(guarded))
    peaceful = situation(near={"YUG": {"name": "", "div": 5}})
    peaceful["her"]["ruling"] = "democratic"
    self.assertEqual(orders.ideas(peaceful), [])


LINES = """[1936.01.05.09]: [21:00:00][1936.01.05.09]: XY|day
[21:00:00][1936.01.05.09]: XY|c|me|GER|德国|30|35|10|50|20.5|0|40|900|0.7|1000
[21:00:00][1936.01.05.09]: XY|is|me|leader
[21:00:00][1936.01.05.09]: XY|c|her|ITA|意大利|20|21|8|46|66.1|0.02|35|500|0.6|709
[21:00:00][1936.01.05.09]: XY|is|her|make_air
[21:00:00][1936.01.05.09]: XY|foe|her|ETH|埃塞俄比亚|20|0.4
[21:00:00][1936.01.05.09]: XY|attacking|ETH
[21:00:00][1936.01.05.09]: XY|rel|ally
[21:00:00][1936.01.05.09]: XY|near|YUG|南斯拉夫|22
[21:00:00][1936.01.05.09]: XY|mynear|POL|波兰|40
[21:00:00][1936.01.05.09]: XY|guard|YUG|FRA|法兰西第三共和国|74
[21:00:00][1936.01.05.09]: XY|end
"""


class QuietSession(war_game.WarSession):
  """不開遊戲，由測試自己寫紀錄檔。"""

  def start(self, tag):
    self.her, self._pid = tag, 1
    self._watching += 1
    self._write()
    threading.Thread(target=self._watch, args=(self._watching,), daemon=True).start()


class SessionTest(unittest.TestCase):

  def setUp(self):
    self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    self.addCleanup(self.folder.cleanup)  # 先讓後面登記的遊戲工作結束，再清理暫存資料。
    self.home = Path(self.folder.name)
    patch = mock.patch.object(war_game, "running", lambda image: {1})
    patch.start()
    self.addCleanup(patch.stop)
    alive = mock.patch.object(war_game, "_game_alive", return_value=True)
    alive.start()
    self.addCleanup(alive.stop)

  def session(self):
    session = QuietSession(self.home)
    (session.user / "logs").mkdir(parents=True)
    self.log = session.user / "logs" / "game.log"
    self.events = session.user / "mod" / "xiaoyu" / "events" / "xy_events.txt"
    self.seen = []
    session.received.connect(self.seen.append, Qt.ConnectionType.DirectConnection)
    self.addCleanup(session.stop)
    session.start("ITA")
    return session

  def write(self, text):
    with open(self.log, "a", encoding="utf-8") as file:
      file.write(text)

  def wait(self, test):
    end = time.monotonic() + 3
    while not test() and time.monotonic() < end:
      time.sleep(0.02)
    self.assertTrue(test())

  def test_reads_the_war(self):
    session = self.session()
    self.write(LINES[:300])
    self.write(LINES[300:])
    self.wait(lambda: session.state)
    state = session.state
    self.assertEqual((state["her"]["div"], state["me"]["leader"], state["making"], state["relation"]), (46, True, "air", "ally"))
    self.assertEqual((state["date"], state["her"]["name"], state["near"]["YUG"]["name"]), ("1936 年 1 月 5 日", "意大利", "南斯拉夫"))
    self.assertEqual((state["foes"]["ETH"]["div"], state["attacking"], state["near"]["YUG"]["div"], state["my_near"]["POL"]["div"]), (20, {"ETH"}, 22, 40))
    self.assertEqual([m["event"] for m in self.seen], ["ready", "status"])

  def test_partial_line_survives_idle(self):
    session = self.session()
    self.write("其他紀錄\n" + LINES[:LINES.index("XY|end") + 3])
    time.sleep(0.7)
    self.assertIsNone(session.state)
    self.write("end\n")
    self.wait(lambda: session.state)
    self.assertEqual(session.state["her"]["div"], 46)

  def test_orders_wait_for_the_game(self):
    session = self.session()
    self.assertFalse(session.order([("hold", {})])["ok"])  # 還沒開始
    self.write(LINES)
    self.wait(lambda: session.state)
    answers = []
    thread = threading.Thread(target=lambda: answers.append(session.order([("make", {"kind": "tank"}), ("ally", {})])))
    thread.start()
    self.wait(lambda: "xy_make_tank }" in self.events.read_text(encoding="utf-8"))
    self.write("[x]: XY|ok|1\n[x]: XY|no|2|already\n")
    thread.join(3)
    self.assertEqual(answers[0], {"ok": False, "text": "優先生產坦克：已經下令了；和主人結盟：已經是盟友了"})
    self.assertNotIn("global.xy_n < 1", self.events.read_text(encoding="utf-8"))  # 做完就拿掉
    with mock.patch.object(war_game, "ANSWER_SECONDS", 0.1):
      self.assertIn("往前走就會照做", session.order([("free", {})])["text"])
    self.assertIn("global.xy_n < 3", self.events.read_text(encoding="utf-8"))

  def test_war_needs_a_yes(self):
    session = self.session()
    self.write(LINES)
    self.wait(lambda: session.state)
    rules = war_brain.Rules(session)
    self.assertFalse(rules.wants_game("好"))
    self.assertIn("先問主人", session.order(rules.parse("幫我打法國"))["text"])
    self.assertNotIn("保護", session.order(rules.parse("幫我打波蘭"))["text"])
    self.assertIn("南斯拉夫背後有法國保護", session.order(rules.parse("幫我打南斯拉夫"))["text"])
    session.order(rules.parse("幫我打法國"))
    self.assertNotIn("declare_war_on", self.events.read_text(encoding="utf-8"))
    self.assertTrue(rules.wants_game("好啊"))
    self.assertEqual(rules.parse("好啊"), [("war", {"target": "FRA", "sure": True})])
    self.assertFalse(rules.wants_game("好啊"))  # 只算一次

  def test_every_script_is_balanced(self):
    steps = [("war", {"target": "YUG"}), ("attack", {}), ("attack", {"target": "YUG"}), ("hold", {}), ("hold", {"target": "YUG"}), ("ally", {}),
             ("help", {}), ("free", {}), ("give", {"kind": "infantry_equipment", "amount": 5}), *(("make", {"kind": k}) for k in orders.MAKES)]
    text = war_game.events("ITA", 7, [(i + 1, *step) for i, step in enumerate(steps)])
    self.assertEqual(text.count("{"), text.count("}"))
    self.assertEqual(text.count('"') % 2, 0)
    self.assertNotIn("@", text)
    for i, step in enumerate(steps):
      self.assertIn(f"XY|ok|{i + 1}\"", text)
      self.assertTrue(orders.describe(*step))
    flags = set(re.findall(r"set_country_flag = (xy_\w+)", text))
    strategies = (HERE / "模組/common/ai_strategy/xy_ai_strategy.txt").read_text(encoding="utf-8")
    self.assertEqual({flag for flag in flags if flag not in strategies}, set())
    self.assertEqual(strategies.count("{"), strategies.count("}"))
    reasons = set(re.findall(r"XY\|no\|\d+\|(\w+)", text))
    self.assertEqual(reasons - set(war_game.REASONS), set())

  def test_usual_files_are_only_read(self):
    usual, user = self.home / "usual", self.home / "user"
    (usual / "mod").mkdir(parents=True)
    files = {
        "dlc_load.json": json.dumps({"enabled_mods": ["mod/a.mod", "mod/gone.mod", "mod/b.mod"], "disabled_dlcs": ["x"]}),
        "mod/a.mod": 'name="人名"\npath="D:/steam/1"\n', "mod/b.mod": 'name="b"\npath="mod/b"\n',
        "settings.txt": "save_career_to_cloud=yes\nvolume=5\n", "pdx_settings.txt": '"display_mode"={\n\t\tvalue="fullscreen"\n\t}',
    }
    for name, text in files.items():
      (usual / name).write_text(text, encoding="utf-8")
    war_game.prepare(user, usual)
    for name, text in files.items():
      self.assertEqual((usual / name).read_text(encoding="utf-8"), text)
    loaded = json.loads((user / "dlc_load.json").read_text(encoding="utf-8"))
    self.assertEqual(loaded, {"enabled_mods": ["mod/a.mod", "mod/b.mod", "mod/xiaoyu.mod"], "disabled_dlcs": ["x"]})
    self.assertIn(f'path="{usual.as_posix()}/mod/b"', (user / "mod/b.mod").read_text(encoding="utf-8"))
    self.assertIn("cloud=no", (user / "settings.txt").read_text(encoding="utf-8"))
    self.assertIn('value="borderless_fullscreen"', (user / "pdx_settings.txt").read_text(encoding="utf-8"))
    (user / "settings.txt").write_text("volume=9", encoding="utf-8")
    war_game.prepare(user, usual)
    self.assertEqual((user / "settings.txt").read_text(encoding="utf-8"), "volume=9")


class FakeWar(war_game.WarSession):

  def __init__(self):
    super().__init__(Path("不會用到"))
    self.submitted = []

  def _write(self):
    pass

  def start(self, tag):
    self.her = tag
    self._watching += 1

  def submit(self, steps):
    self.submitted += steps
    return super().submit(steps)


class WarBrainTest(unittest.TestCase):

  @classmethod
  def setUpClass(cls):
    cls.app = QCoreApplication.instance() or QCoreApplication(["test"])

  def setUp(self):
    self.folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    path = lambda name: os.path.join(self.folder.name, name)
    config = Config(path("config.json"), path("key.txt"))
    config["appearance"]["model"] = "builtin-cat"
    self.war = FakeWar()
    self.brain = war_brain.WarBrain(config, ReminderStore(path("r.json")), StateStore(path("s.json")), war=self.war)
    self.asked, self.notices = [], []
    self.brain.notice.connect(self.notices.append)
    patch = mock.patch.object(game.Brain, "_ask", lambda _, prompt, hint, tools=True, **extra: self.asked.append((prompt, tools, extra)))
    patch.start()
    self.addCleanup(patch.stop)

  def tearDown(self):
    self.brain.close()
    self.folder.cleanup()

  def status(self, state):
    self.war.state = state
    self.war.received.emit({"event": "status", "state": state})

  def enter(self, **more):
    self.brain.enter_war("ITA")
    self.war.received.emit({"event": "ready"})
    self.status(situation(**more))

  def news(self):
    self.brain._told_at = 0
    before = len(self.asked)
    self.brain._tell_news()
    return self.asked[-1][0] if len(self.asked) > before else ""

  def think(self, state):
    self.brain._thought_at = -9999
    self.status(state)

  def test_greeting_and_chat(self):
    self.enter()
    self.assertIn("你帶領義大利，主人帶領德國，跟主人打個招呼", self.news())
    self.brain.send("幫我打法國")
    prompt, _, extra = self.asked[-1]
    self.assertIn("你有 40 個師", prompt)
    self.assertEqual(extra["tool_request"], "幫我打法國")
    self.assertIs(self.brain._tool_runner("x").session, self.war)

  def test_leaving_goes_back_to_normal(self):
    self.enter()
    self.brain.leave_game()
    self.assertEqual((self.brain.game, self.brain.title, self.brain.rules), ("", "Minecraft", game.orders))
    self.assertFalse(self.war.alive)
    self.brain.send("幫我打法國")
    self.assertNotIn("鋼鐵雄心", self.asked[-1][0])
    self.enter()
    self.war.received.emit({"event": "closed"})
    self.assertEqual((self.brain.game, self.brain.at_war), ("", False))

  def test_events(self):
    self.enter()
    self.news()
    say = lambda kind, first, second: self.war.received.emit({"event": kind, "first": (first, first), "second": (second, second)})
    say("war", "ENG", "ITA")
    say("war", "FRA", "ITA")
    self.assertIn("開戰了：英國對你的國家開戰、法國對你的國家開戰", self.news())
    say("war", "SPR", "D01")
    self.assertIn("西班牙爆發內戰", self.news())
    self.brain.talk.level = "normal"
    say("war", "PER", "IRQ")
    self.assertEqual(self.news(), "")
    self.brain.talk.level = "chatty"
    say("war", "PER", "IRQ")
    self.assertIn("伊朗對伊拉克開戰", self.news())
    say("cap", "FRA", "GER")
    self.assertIn("時，法國投降了", self.news())
    self.status(situation(foes={"ENG": foe(40)}, her=country("ITA", states=27, surrender=0.4), holding=True))
    text = self.news()
    self.assertIn("丟了 3 個省區", text)
    self.assertIn("離投降已經有 40%", text)

  def test_her_own_decisions(self):
    self.enter()
    self.news()
    self.think(situation(foes={"YUG": foe(10)}))
    self.assertEqual(self.war.submitted, [("attack", {"target": "YUG"})])
    self.assertEqual(self.news(), "")  # 遊戲還沒回報，先不說
    self.war._answered(1, "ok")
    self.assertIn("你剛剛自己決定全力進攻南斯拉夫", self.news())

  def test_war_is_asked_first(self):
    self.enter()
    self.news()
    weak = situation(near={"YUG": {"name": "", "div": 5}})
    self.think(weak)
    self.assertEqual((self.war.submitted, self.war.proposal), ([], None))
    self.assertIn("先用問句問主人", self.news())
    self.assertEqual(self.war.proposal[0], [("war", {"target": "YUG", "sure": True})])
    self.brain.send("為什麼要打他們？")  # 還在討論，提議保留
    self.assertTrue(self.war.proposal)
    self.brain.send("好啊")
    self.assertEqual(self.asked[-1][2]["tool_request"], "好啊")
    self.war.proposal = ([("war", {"target": "YUG", "sure": True})], time.monotonic())
    self.brain.send("今天好累")
    self.assertIsNone(self.war.proposal)
    self.brain.send("好")
    self.assertNotIn("tool_request", self.asked[-1][2])
    self.think(weak)
    self.assertEqual(self.news(), "")  # 剛提過，不會一直問

  def test_answers_are_worked_out_first(self):
    self.enter(my_near={"POL": {"name": "", "div": 60}, "AUS": {"name": "", "div": 6}})
    self.brain.send("你覺得我該先打誰")
    self.assertIn("先打奧地利，他們只有 6 個師，主人有 40 個師", self.asked[-1][0])
    self.brain.send("戰況怎麼樣")
    self.assertIn("主人在問戰況", self.asked[-1][0])
    self.assertEqual(self.asked[-1][2]["remember"], "戰況怎麼樣")
    self.news()
    self.think(situation(near={"YUG": {"name": "", "div": 5}}))
    self.news()
    self.brain.send("為什麼是他們？")
    self.assertIn("因為南斯拉夫只有 5 個師", self.asked[-1][0])
    self.status(situation(foes={"FRA": foe(40)}))
    self.war.received.emit({"event": "cap", "first": ("FRA", ""), "second": ("GER", "")})
    self.assertIn("你們的敵人法國投降了", self.news())

  def test_small_talk_follows_the_game(self):
    self.enter(near={"POL": {"name": "", "div": 60}})
    self.news()
    self.brain._thought_at = time.monotonic()
    grown = situation(me=country("GER", div=44), her=country("ITA", mil=26, stability=0.3), date="1936 年 8 月 3 日", relation="none")
    self.status(grown)
    found = dict(self.brain._game_topics())
    self.assertIn("軍工廠從 20 座變成 26 座", found["her_growth"])
    self.assertIn("陸軍從 40 個師變成 44 個師", found["me_growth"])
    self.assertIn("30%", found["stability"])
    self.assertIn("夏天", found["season"])
    self.brain.talk._quiet_since -= 999
    with mock.patch.object(small_talk, "away_seconds", lambda: 0), mock.patch.object(small_talk.random, "choice", lambda topics: next(t for t in topics if t[0] == "her_growth")):
      self.brain._tell_news()
    self.assertIn("跟主人炫耀", self.asked[-1][0])
    self.assertNotIn("her_growth", dict(self.brain._game_topics()))  # 聊過就從現在重新算
    self.war.proposal = ([("ally", {})], time.monotonic())
    self.assertEqual(self.brain._game_topics(), [])

  def test_every_situation_has_topics(self):
    for state in (situation(), situation(relation="enemy", foes={"GER": foe(40, surrender=0.3)}), situation(relation="none", making="")):
      self.assertGreater(len({key for key, _ in war_talk.topics(state, state)}), 8)

  def test_production_changes_now_and_then(self):
    self.enter()
    self.news()
    now = time.monotonic()
    self.brain._made_at = now
    self.think(situation())
    self.assertEqual(self.war.submitted, [])
    self.brain._made_at = now - 9999
    self.war.asked_make = True  # 主人指定的不改
    self.think(situation())
    self.assertEqual(self.war.submitted, [])
    self.war.asked_make = False
    self.think(situation())
    self.assertEqual(self.war.submitted[0][0], "make")
    self.assertNotEqual(self.war.submitted[0][1]["kind"], "air")

  def test_owner_gains_land(self):
    self.enter()
    self.news()
    self.status(situation(me=country("GER", states=35)))
    self.assertIn("主人的國家剛剛多了 5 個省區", self.news())

  def test_only_personal_things_are_remembered(self):
    self.enter()
    for text in ("幫我打法國", "好啊", "不要", "我該先打誰", "波蘭有幾個師", "我快把波蘭打下來了", "多做飛機", "全力進攻", "曉妤，先守住"):
      self.brain._remember(text, "好喔")
      self.assertEqual(self.brain.state["pending"], [], text)
    self.brain._remember("我今天考試考了一百分，幫我打法國", "一百分好厲害！我去進攻法國了")
    self.assertEqual(self.brain.state["pending"][-1][1:], ["我今天考試考了一百分", "一百分好厲害"])
    for text in ("我明天要去看醫生", "我老師今天罵我", "我想去日本旅行", "我累了", "我最喜歡吃草莓"):
      self.brain._remember(text, "嗯")
      self.assertEqual(self.brain.state["pending"][-1][1], text)
    self.brain._played_since = -9999
    self.brain._tell_news()
    self.assertIn("一起玩了鋼鐵雄心 IV。", "".join(self.brain.journal.values()))

  def test_target_is_always_named(self):
    self.enter()
    self.war.proposal = ([("war", {"target": "YUG", "sure": True})], time.monotonic())
    with mock.patch.object(game.Brain, "_on_reply"):
      self.brain._on_reply(None, "我們去打南斯拉夫好不好？", "happy")
      count = len(self.notices)
      self.brain._on_reply(None, "我們去冒險好不好？", "happy")
    self.assertEqual(self.notices[count:], ["（要讓我對南斯拉夫宣戰嗎？）"])

  def test_same_country_and_lost_country(self):
    self.enter(me=country("ITA"))
    self.assertIn("被你選走了", self.notices[-1])
    self.brain.change_country("JAP")
    self.status(situation(her=country("JAP")))
    self.assertIn("你帶領日本", self.news())
    self.status(situation(her=None))
    self.status(situation(her=None))
    self.assertIn("你帶領的日本滅亡了", self.news())
    self.assertEqual(self.brain._facts, [])
    self.assertIn("還沒有戰況", self.brain._situation())

  def test_problem_when_starting(self):
    failed = []
    self.brain.failed.connect(failed.append)
    with mock.patch.object(self.war, "start", side_effect=OSError("請先打開 Steam 並登入，再試一次")):
      self.brain.enter_war("ITA")
    self.assertEqual((failed, self.brain.game, self.brain.at_war), (["請先打開 Steam 並登入，再試一次"], "", False))


if __name__ == "__main__":
  unittest.main()
