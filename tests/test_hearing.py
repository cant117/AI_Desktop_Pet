"""本機語音輸入與新版提醒。不會連到網路，也不用下載模型。

執行：python -m unittest tests.test_hearing
"""

from array import array
import bz2
import hashlib
import io
import os
import random
import tarfile
import time
import types
import unittest
from unittest import mock

from tests.test_voice import Folder
from tests.test_core import FakeServer

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QMessageBox
import speech_recognition as sr

from petapp import hearing, open_mic, updates, voice
from petapp.brain import Brain
from petapp.config import Config
from petapp.errors import Cancelled, LLMError
from petapp.local_ai import Download
from petapp.memory import ReminderStore
from petapp.panel import ControlPanel, HearingCard
from petapp.state import StateStore

SOUND = array("h", [1000, -1000] * 800).tobytes()


class FakeRecognizer:

  def __init__(self, text="你好 今天 天气"):
    self.text = text
    self.peak = 0

  def create_stream(self):
    stream = types.SimpleNamespace(result=types.SimpleNamespace(text=""))
    stream.accept_waveform = lambda rate, samples: setattr(self, "peak", max(samples))
    return stream

  def decode_stream(self, stream):
    stream.result.text = self.text


class HearingFolder(Folder):

  @classmethod
  def setUpClass(cls):
    cls.app = QApplication.instance() or QApplication(["test"])

  def setUp(self):
    super().setUp()
    self.engine = hearing.Engine()
    for name, value in (("FOLDER", os.path.join(self.folder, "hearing")), ("engine", self.engine)):
      patch = mock.patch.object(hearing, name, value)
      patch.start()
      self.addCleanup(patch.stop)

  def make_installed(self):
    os.makedirs(os.path.join(hearing.FOLDER, "model"))
    for name in (hearing.MODEL, hearing.TOKENS):
      with open(os.path.join(hearing.FOLDER, "model", name), "wb") as f:
        f.write(b"x")

  def make_brain(self):
    path = lambda name: os.path.join(self.folder, name)
    brain = Brain(Config(path("c.json"), path("k.txt")), ReminderStore(path("r.json")), StateStore(path("s.json")))
    self.addCleanup(brain.close)
    return brain

  def wait(self, ready, seconds=5):
    deadline = time.monotonic() + seconds
    while not ready() and time.monotonic() < deadline:
      self.app.processEvents()
      time.sleep(0.01)
    self.assertTrue(ready())


class HearingTest(HearingFolder):

  def test_text(self):
    for heard, right in (
        ("你好 今天 天气 怎么 样", "你好今天天氣怎麼樣"), ("打开 you tube 听歌", "打開you tube聽歌"),
        ("台湾 的 头发 后来 干嘛", "台灣的頭髮後來幹嘛"), ("在 这里 吃 面包", "在這裡吃麵包"), ("皇后 在 城里", "皇后在城裡"),
        ("周末 想 轻松 一下", "週末想輕鬆一下"), ("这只是 一只 猫", "這只是一隻貓"), ("我们 没关系", "我們沒關係"),
        ("跑 了 三公里", "跑了三公里"), ("吃完 拉面 见面", "吃完拉麵見面"), ("头发 剪短 发现 很好看", "頭髮剪短發現很好看"),
        ("游戏里 的 女仆", "遊戲裡的女僕"), ("不准 太后悔", "不准太後悔"), ("茶几 看不准", "茶几看不準"),
    ):
      self.assertEqual(hearing.tidy(heard), right)

  def test_name(self):
    for heard, right in (("小魚你晚餐吃了什麼", "曉妤你晚餐吃了什麼"), ("小雨", "曉妤"), ("小魚乾好吃嗎", "小魚乾好吃嗎"),
                         ("外面下小雨", "外面下小雨"), ("小雨下了一天", "小雨下了一天")):
      self.assertEqual(hearing.called(heard, "曉妤"), right)
    self.assertEqual(hearing.called("小魚你好", "芽衣"), "小魚你好")

  def test_loads_once_and_unloads(self):
    self.make_installed()
    fake = FakeRecognizer()
    with mock.patch.object(hearing, "_load", return_value=fake) as load:
      self.assertEqual(self.engine.recognize(SOUND), "你好今天天氣")
      self.engine.recognize(SOUND)
      load.assert_called_once()
    self.assertAlmostEqual(fake.peak, 8000 / 32768, places=3)  # 小聲的錄音最多放大 8 倍
    self.engine.unload_if_idle()
    self.assertTrue(self.engine.loaded)
    self.engine.unload_if_idle(seconds=-1)
    self.assertFalse(self.engine.loaded)
    self.assertEqual(hearing.Engine().loaded, False)

  def test_silence(self):
    self.make_installed()
    with mock.patch.object(hearing, "_load", return_value=FakeRecognizer("")):
      self.assertEqual(self.engine.recognize(b""), "")
      self.assertEqual(self.engine.recognize(bytes(3200)), "")

  def test_problems(self):
    with self.assertRaisesRegex(hearing.HearingError, "重新下載"):
      self.engine.recognize(SOUND)
    self.make_installed()
    with mock.patch.object(hearing, "_load", side_effect=RuntimeError("bad")):
      with self.assertRaisesRegex(hearing.HearingError, "打不開"):
        self.engine.recognize(SOUND)

  def archive(self, *names):
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w") as packed:
      for name in names:
        item = tarfile.TarInfo(name)
        item.size = 4
        packed.addfile(item, io.BytesIO(b"data"))
    data = bz2.compress(raw.getvalue())
    server = FakeServer((200, data))
    self.addCleanup(server.server.shutdown)
    return Download("model.tar.bz2", f"http://127.0.0.1:{server.server.server_address[1]}/m", len(data), hashlib.sha256(data).hexdigest())

  def test_install(self):
    inside = f"{hearing.NAME}/"
    file = self.archive(inside + hearing.MODEL, inside + hearing.TOKENS, inside + "test_wavs/zh.wav", "../evil.txt")
    seen = []
    with mock.patch.object(hearing, "ARCHIVE", file):
      hearing.install(lambda done, total: seen.append((done, total)))
    self.assertTrue(hearing.installed())
    self.assertEqual(seen[-1], (file.size, file.size))
    self.assertEqual(sorted(os.listdir(os.path.join(hearing.FOLDER, "model"))), [hearing.MODEL, hearing.TOKENS])
    self.assertEqual(os.listdir(hearing.FOLDER), ["model"])
    self.assertFalse(os.path.exists(os.path.join(self.folder, "evil.txt")))
    hearing.remove()
    self.assertFalse(os.path.exists(hearing.FOLDER))

  def test_cancel_while_unpacking(self):
    inside = f"{hearing.NAME}/"
    file = self.archive(inside + hearing.TOKENS, inside + hearing.MODEL)
    part = os.path.join(hearing.FOLDER, file.name + ".part")
    asked = []

    def cancelled():
      asked.append(1)
      return os.path.isdir(os.path.join(hearing.FOLDER, "model.tmp"))

    with mock.patch.object(hearing, "ARCHIVE", file), self.assertRaises(Cancelled):
      hearing.install(cancelled=cancelled)
    self.assertFalse(hearing.installed())
    self.assertTrue(os.path.exists(part))  # 下載好的留著，下次不用重抓
    with mock.patch.object(hearing, "ARCHIVE", file):
      hearing.install()  # 伺服器只準備了一次回應，再連線就會失敗
    self.assertTrue(hearing.installed())

  def test_disk_full(self):
    with mock.patch.object(hearing.shutil, "disk_usage", return_value=types.SimpleNamespace(free=10**6)):
      with self.assertRaisesRegex(LLMError, "空間不夠"):
        hearing.install()


class ListenTest(HearingFolder):

  def listen(self, local, text="你好", google="谷歌"):
    audio = sr.AudioData(SOUND, 16000, 2)
    heard, notices = [], []
    worker = voice.ListenWorker(local)
    worker.recognized.connect(heard.append)
    worker.status.connect(notices.append)
    with (
        mock.patch.object(sr, "Microphone", mock.MagicMock()), mock.patch.object(sr.Recognizer, "adjust_for_ambient_noise"),
        mock.patch.object(sr.Recognizer, "listen", return_value=audio),
        mock.patch.object(sr.Recognizer, "recognize_google", create=True, return_value=google) as online,
        mock.patch.object(hearing, "_load", return_value=FakeRecognizer(text)),
    ):
      worker.run()
      return heard, notices[-1], online.called

  def test_google_by_default(self):
    self.assertEqual(self.listen(False)[::2], (["谷歌"], True))
    self.assertFalse(self.engine.loaded)

  def test_local_never_calls_google(self):
    self.make_installed()
    self.assertEqual(self.listen(True)[::2], (["你好"], False))
    for noise in ("", "嗯", "。"):
      self.engine.unload()
      heard, notice, online = self.listen(True, noise)
      self.assertEqual((heard, online), ([], False))
      self.assertIn("沒聽清楚", notice)

  def test_missing_files_do_not_fall_back(self):
    heard, notice, online = self.listen(True)
    self.assertEqual((heard, online), ([], False))
    self.assertIn("重新下載", notice)


def sound(seconds, volume, noise=0):
  rng = random.Random(1)
  return array("h", [
      int(rng.gauss(0, noise) if noise else 0) + (volume if i // 40 % 2 else -volume) for i in range(int(seconds * hearing.RATE))
  ]).tobytes()


def frames(raw):
  size = open_mic.FRAME * 2
  return [raw[i : i + size] for i in range(0, len(raw) - size + 1, size)]


class FakeMicrophone:

  def __init__(self, raw, headphones=True):
    self.headphones, self._frames, self.closed = headphones, frames(raw), False

  def read(self):
    if not self._frames:
      raise OSError("沒有聲音了")
    return self._frames.pop(0)

  def close(self):
    self.closed = True


class OpenMicTest(HearingFolder):

  def cut(self, raw):
    segmenter = open_mic.Segmenter()
    return [len(s) / 2 / hearing.RATE for s in map(segmenter.feed, frames(raw)) if s]

  def test_sentences(self):
    talk = sound(1, 3000)
    found = self.cut(sound(1, 0) + talk + sound(1.2, 0) + talk + sound(0.4, 0) + talk + sound(1.2, 0))
    self.assertEqual(len(found), 2)  # 中間停 0.4 秒的算同一句
    self.assertGreater(found[1], 2.3)
    self.assertEqual(open_mic.loudness(b""), 0)

  def test_keyboard_and_fan(self):
    clicks = b"".join(sound(0.05, 8000) + sound(1, 0) for _ in range(6))
    self.assertEqual(self.cut(sound(1, 0) + clicks), [])
    fan = sound(12, 0, noise=700)  # 環境突然變吵，不能一直當成有人在說話，也要還聽得到人聲
    self.assertLessEqual(len(self.cut(sound(2, 0) + fan)), 1)
    self.assertGreaterEqual(len(self.cut(fan + sound(1, 6000, noise=700) + sound(1.5, 0, noise=700))), 1)

  def listen(self, raw, answers=(), speaking=False, headphones=True):
    """回傳收到的訊號。answers 是每一句的辨識結果，例外就丟出來。"""
    answers = iter(answers)

    def recognize(_):
      answer = next(answers, "過來")
      if isinstance(answer, Exception):
        raise answer
      return answer

    source, got = FakeMicrophone(raw, headphones), []
    worker = open_mic.OpenMic(lambda: speaking, lambda: source)
    for name in ("heard", "interrupted", "silent", "idle", "failed"):
      getattr(worker, name).connect(lambda *text, name=name: got.append((name, *text)), Qt.ConnectionType.DirectConnection)
    self.engine._recognizer = object()
    with mock.patch.object(self.engine, "recognize", recognize), mock.patch.object(self.engine, "warm"):
      worker.run()
      deadline = time.monotonic() + 1
      while worker._todo.qsize() and time.monotonic() < deadline:
        time.sleep(0.01)
      time.sleep(0.05)
    self.assertTrue(source.closed)
    return [g for g in got if "麥克風中斷" not in g[-1]]

  ONE = sound(0.6, 0) + sound(1, 3000) + sound(1.2, 0)

  def test_talking_over_him(self):
    self.assertEqual(self.listen(self.ONE), [("heard", "過來")])
    self.assertEqual(self.listen(self.ONE, speaking=True), [("interrupted",), ("heard", "過來")])  # 戴耳機可以直接打斷
    self.assertEqual(self.listen(self.ONE, speaking=True, headphones=False), [])  # 喇叭會收到他自己的聲音

  def test_noise_and_failures(self):
    bad = hearing.HearingError("這句沒辦法辨識，請再說一次")
    self.assertEqual(self.listen(self.ONE * 4, ["嗯", "", "停", "嗯嗯好"]), [("heard", "停"), ("heard", "嗯嗯好")])
    self.assertEqual(self.listen(self.ONE * 2, [bad, "過來"]), [("heard", "過來")])  # 一次失敗不用吵主人
    self.assertEqual(self.listen(self.ONE * 3, [bad, bad, "過來"]), [("failed", str(bad)), ("heard", "過來")])

  def test_muted_and_idle(self):
    self.assertEqual(self.listen(sound(16, 0)), [("silent",)])
    with mock.patch.object(open_mic, "IDLE_FRAMES", 100):
      self.assertCountEqual(self.listen(self.ONE + sound(5, 0)), [("heard", "過來"), ("idle",)])

  def test_no_microphone(self):
    worker, failed = open_mic.OpenMic(lambda: False, mock.Mock(side_effect=OSError("busy"))), []
    worker.failed.connect(failed.append, Qt.ConnectionType.DirectConnection)
    worker.run()
    self.assertIn("找不到可用的麥克風", failed[0])

  def test_text_rules(self):
    self.assertTrue(open_mic.is_echo("主人我做好了請收下", "主人，我做好了，請收下這杯茶喵～"))
    self.assertFalse(open_mic.is_echo("幫我泡一杯茶", "主人，我做好了，請收下這杯茶喵～"))
    for text in ("關掉麥克風", "幫我把麥克風關掉吧", "先別聽了"):
      self.assertTrue(open_mic.CLOSE.fullmatch(text), text)
    self.assertFalse(open_mic.CLOSE.fullmatch("麥克風多少錢"))


class PressMicTest(HearingFolder):

  def setUp(self):
    super().setUp()
    self.make_installed()
    self.brain = self.make_brain()
    self.brain.use_local_hearing(True)
    self.sent, self.states = [], []
    self.brain.send = lambda text, spoken=False: self.sent.append(text)
    self.brain.listening_changed.connect(self.states.append)
    for patch in (mock.patch.object(open_mic.OpenMic, "start"), mock.patch.object(open_mic.OpenMic, "wait", return_value=True)):
      patch.start()
      self.addCleanup(patch.stop)

  def test_stays_on_until_pressed_again(self):
    self.brain.press_mic()
    worker = self.brain.mic
    worker.heard.emit("小魚你好")
    worker.heard.emit("今天好累")
    self.assertEqual((self.sent, self.states), (["曉妤你好" if self.brain.character_name == "曉妤" else "小魚你好", "今天好累"], [True]))
    self.brain.press_mic()
    worker.heard.emit("這句太晚了")
    self.assertEqual((len(self.sent), self.states, self.brain.mic), (2, [True, False], None))
    self.assertTrue(worker._stopped.is_set())

  def test_own_voice_and_close_phrase(self):
    self.brain.press_mic()
    self.brain.replied.emit("主人辛苦了，要不要喝杯熱茶", "happy")
    self.brain.mic.heard.emit("主人辛苦了要不要喝杯熱茶")
    self.assertEqual(self.sent, [])
    self.brain.mic.heard.emit("關掉麥克風")
    self.assertEqual((self.sent, self.brain.mic), ([], None))

  def test_pause_in_the_middle(self):
    self.brain.press_mic()
    self.brain.mic.heard.emit("我今天想")
    self.brain._chat = mock.Mock()
    self.brain.mic.heard.emit("去看電影")
    self.brain._chat = None
    self.assertEqual(self.sent[-1], "我今天想，去看電影")

  def test_google_and_switched_off_listen_once(self):
    for prepare in (lambda: self.brain.keep_mic_on(False), lambda: self.brain.use_local_hearing(False)):
      self.brain.keep_mic_on(True)
      self.brain.use_local_hearing(True)
      self.brain.press_mic()
      self.assertIsNotNone(self.brain.mic)
      prepare()  # 正開著的也要馬上關掉
      self.assertIsNone(self.brain.mic)
      with mock.patch.object(self.brain, "listen") as once:
        self.brain.press_mic()
        once.assert_called_once()
      self.assertIsNone(self.brain.mic)

  def test_missing_files(self):
    failed = []
    self.brain.failed.connect(failed.append)
    hearing.remove()
    self.brain.press_mic()
    self.assertIsNone(self.brain.mic)
    self.assertIn("重新下載", failed[0])
    self.assertEqual(self.states, [False])

  def test_voice_chat_is_not_away(self):
    self.brain.idle_seconds = lambda: 9999
    self.brain.press_mic()
    self.brain.mic.heard.emit("你好")
    self.brain.check_presence()
    self.assertFalse(self.brain.sleeping)
    self.brain.close_mic()
    self.brain.check_presence()
    self.assertTrue(self.brain.sleeping)


class HearingCardTest(HearingFolder):

  def test_download_switch_and_remove(self):
    brain = self.make_brain()
    card = HearingCard(brain)
    self.assertEqual(brain.config["listening"], "google")
    self.assertTrue(card.places.isHidden())
    self.assertIn("163 MB", card.main.text())

    def install(progress, cancelled):
      progress(5, 10)
      self.make_installed()

    with mock.patch.object(hearing, "install", install):
      card._on_main()
      self.assertEqual(card.main.text(), "取消下載")
      self.wait(lambda: brain.hearing_download is None)
    self.assertEqual(brain.config["listening"], "local")
    self.assertIn("只在這台電腦", card.note.text())
    self.assertTrue(card.main.isHidden())
    card.places.setCurrentIndex(0)
    card._choose()
    self.assertEqual(brain.config["listening"], "google")
    self.assertIn("傳給 Google", card.note.text())
    brain.use_local_hearing(True)
    with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
      card._remove()
    self.assertEqual((brain.config["listening"], hearing.installed()), ("google", False))
    self.assertFalse(card.main.isHidden())

  def test_failed_download_keeps_google(self):
    brain = self.make_brain()
    card = HearingCard(brain)
    with mock.patch.object(hearing, "install", side_effect=LLMError("下載中斷了")):
      card._on_main()
      self.wait(lambda: brain.hearing_download is None and "中斷" in card.status.text())
    self.assertEqual(brain.config["listening"], "google")


class UpdateTest(HearingFolder):

  def test_compare(self):
    for version, newer in (("v1.8.0", True), ("1.7.10", True), ("v1.7.2", False), ("v1.6.9", False),
                           ("v1.8.0-experimental.1", False), ("最新", False), (None, False)):
      self.assertEqual(updates.is_newer(version, "1.7.2"), newer, version)

  def ask(self, *reply):
    server = FakeServer(reply)
    self.addCleanup(server.server.shutdown)
    with mock.patch.object(updates, "API", f"http://127.0.0.1:{server.server.server_address[1]}/"):
      return updates.find_update()

  def test_find(self):
    self.assertEqual(self.ask(200, {"tag_name": "v99.0.0"}), "99.0.0")
    self.assertEqual(self.ask(200, {"tag_name": "v0.0.1"}), "")
    for reply, message in (((403, {}), "晚點"), ((500, {}), "連不上"), ((200, {}), "看不懂"), ((200, b"<html>"), "連不上|看不懂")):
      with self.assertRaisesRegex(LLMError, message):
        self.ask(*reply)

  def test_tells_once(self):
    brain = self.make_brain()
    told, full = [], [True]
    brain.is_fullscreen = lambda: full[0]
    brain.notice.connect(told.append)
    brain._on_update("99.0.0")
    self.assertEqual((told, brain.new_version), ([], "99.0.0"))  # 全螢幕時先不說
    full[0] = False
    brain._on_update("99.0.0")
    brain._on_update("99.0.0")
    self.assertEqual(len(told), 1)
    brain._on_update("99.1.0")
    self.assertEqual(len(told), 2)

  def test_switched_off(self):
    brain = self.make_brain()
    brain.config["updates"]["enabled"] = False
    with mock.patch.object(updates, "find_update") as find:
      brain._check_update()
      find.assert_not_called()

  def test_panel(self):
    brain = self.make_brain()
    panel = ControlPanel(brain, lambda: None, lambda: True)
    self.addCleanup(panel.deleteLater)
    look = panel.pages["look"]
    self.assertTrue(panel.update_button.isHidden() and look.download.isHidden())
    with mock.patch.object(updates, "find_update", return_value="99.0.0"):
      look._check_update()
      self.wait(look.check.isEnabled)
    self.assertEqual(panel.update_button.text(), "有新版 v99.0.0")
    self.assertFalse(panel.update_button.isHidden() or look.download.isHidden())
    with mock.patch.object(updates, "find_update", side_effect=LLMError("連不上 GitHub")):
      look._check_update()
      self.wait(look.check.isEnabled)
    self.assertIn("連不上", look.update_status.text())


if __name__ == "__main__":
  unittest.main()
