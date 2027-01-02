"""VOICEVOX：找到或一鍵安裝、設定、先翻成日文再念、失敗時不改傳給微軟。不會連到網路，也不會真的啟動 VOICEVOX。

執行：python -m unittest tests.test_voicevox
"""

import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock
import zipfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtWebEngineWidgets import QWebEngineView  # noqa: F401  要在 QApplication 之前匯入
from PyQt6.QtWidgets import QApplication, QMessageBox

from petapp import tts, voicevox
from petapp.brain import Brain
from petapp.config import Config, new_profile
from petapp.errors import LLMError
from petapp.memory import ReminderStore
from petapp.panel import VoicePage
from petapp.state import StateStore
from petapp.voice import SpeechPlayer


class Folder(unittest.TestCase):

  def setUp(self):
    self.folder = tempfile.mkdtemp()
    self.addCleanup(shutil.rmtree, self.folder, True)
    patch = mock.patch.object(voicevox, "FOLDER", os.path.join(self.folder, "own"))
    patch.start()
    self.addCleanup(patch.stop)
    voicevox.runner.forget()
    self.addCleanup(voicevox.runner.forget)

  def engine_in(self, *parts):
    path = os.path.join(self.folder, *parts, "vv-engine")
    os.makedirs(path)
    open(os.path.join(path, "run.exe"), "wb").close()
    return os.path.join(self.folder, *parts)


class FindTest(Folder):

  def test_roles(self):
    self.assertEqual(voicevox.style_of(voicevox.role(8)), 8)
    for name in ("voicevox:999", "voicevox:x", "zh-CN-XiaoyiNeural", "custom:8"):
      self.assertIsNone(voicevox.style_of(name))  # 只接受使用者挑過的角色
    self.assertEqual(voicevox.credit(46), "VOICEVOX:小夜/SAYO")

  def test_resolve(self):
    place = self.engine_in("下載", "VOICEVOX")
    self.assertEqual(voicevox.resolve(os.path.dirname(place)), os.path.normpath(place))  # 多包一層也找得到
    self.assertEqual(voicevox.resolve(self.folder), "")
    self.assertEqual(voicevox.resolve(""), "")

  def test_chosen_folder_first(self):
    chosen = self.engine_in("我的", "VOICEVOX")
    with mock.patch.object(voicevox, "find", return_value="") as find:
      self.assertEqual(voicevox.runner.folder(chosen), os.path.normpath(chosen))
      self.assertEqual(voicevox.runner.folder(), "")
      voicevox.runner.folder()
    find.assert_called_once()  # 找不到也只找一次，不會每句都搜尋硬碟

  def test_uses_the_one_already_open(self):
    with mock.patch.object(voicevox, "_ready", return_value=True), \
        mock.patch.object(voicevox.Runner, "_start") as start:
      self.assertEqual(voicevox.runner.ensure(), voicevox.USUAL_URL)
    start.assert_not_called()

  def test_restarts_when_model_changes(self):
    """它沒辦法卸下用過的角色，換模型檔時重新啟動，記憶體才不會越用越多。"""
    started = []

    def start(runner, folder):
      runner._process = mock.Mock(poll=lambda: None)
      runner._url = f"http://x{len(started)}"
      started.append(folder)

    with mock.patch.object(voicevox.Runner, "_start", start), \
        mock.patch.object(voicevox, "_ready", lambda url: url != voicevox.USUAL_URL), \
        mock.patch.object(voicevox.Runner, "_stop", lambda runner: setattr(runner, "_process", None) or setattr(runner, "_model", "")):
      runner = voicevox.Runner()
      chosen = self.engine_in("VOICEVOX")
      runner.ensure(chosen, "0.vvm")
      runner.ensure(chosen, "0.vvm")  # つむぎ換めたん：同一個檔，不用重開
      runner.ensure(chosen)  # 先準備的時候不知道要用哪個
      self.assertEqual(len(started), 1)
      runner.ensure(chosen, "15.vvm")
      self.assertEqual(len(started), 2)
    self.assertEqual(voicevox.IDLE_SECONDS, 5 * 60)

  def test_not_installed(self):
    with mock.patch.object(voicevox, "_ready", return_value=False), \
        mock.patch.object(voicevox, "find", return_value=""):
      with self.assertRaisesRegex(LLMError, "找不到 VOICEVOX"):
        voicevox.runner.ensure()


class InstallTest(Folder):

  def fake_download(self, names):
    def download(file, part, progress, cancelled):
      with zipfile.ZipFile(part, "w") as packed:
        for name in names:
          packed.writestr(name, b"x")
      progress(file.size)
    return mock.patch.object(voicevox.local_ai, "download", side_effect=download)

  def test_install_only_engine_and_remove(self):
    seen = []
    info = "VOICEVOX/vv-engine/resources/character_info/abc/"
    names = ["VOICEVOX/VOICEVOX.exe", "VOICEVOX/vv-engine/run.exe", "VOICEVOX/vv-engine/model/a.bin",
             "VOICEVOX/vv-engine/model/0.vvm", "VOICEVOX/vv-engine/model/3.vvm", "VOICEVOX/vv-engine/model/s0.vvm",
             info + "metas.json", info + "policy.md", info + "portrait.png", info + "icons/1.png", info + "voice_samples/1.wav"]
    with self.fake_download(names):
      voicevox.install(lambda done, total: seen.append(done))
    self.assertTrue(voicevox.installed())
    own = voicevox.FOLDER
    self.assertEqual(sorted(os.listdir(own)), ["vv-engine"])  # 不要編輯器，壓縮檔也刪掉
    self.assertTrue(os.path.isfile(os.path.join(own, "vv-engine", "model", "a.bin")))
    # 只留選好的角色的模型，角色資料夾只留它打開時需要的
    self.assertEqual(sorted(os.listdir(os.path.join(own, "vv-engine", "model"))), ["0.vvm", "a.bin"])
    kept = os.listdir(os.path.join(own, "vv-engine", "resources", "character_info", "abc"))
    self.assertEqual(sorted(kept), ["metas.json", "policy.md"])
    self.assertEqual(seen, [voicevox.ARCHIVE.size])
    self.assertEqual(voicevox.runner.folder(), os.path.normpath(own))  # 裝好就會用它
    voicevox.remove()
    self.assertFalse(os.path.exists(own))

  def test_bad_archive(self):
    with self.fake_download(["VOICEVOX/vv-engine/../../../evil.txt"]):
      with self.assertRaises(LLMError):
        voicevox.install()
    self.assertFalse(voicevox.installed())
    self.assertFalse(os.path.exists(os.path.join(self.folder, "evil.txt")))

  def test_not_enough_disk(self):
    with mock.patch.object(voicevox.shutil, "disk_usage", return_value=mock.Mock(free=10)):
      with self.assertRaisesRegex(LLMError, "硬碟空間不夠"):
        voicevox.install()


class SpeakTest(Folder):

  def test_request(self):
    answers = [mock.Mock(json=lambda: {"speedScale": 1.0, "accent_phrases": []}), mock.Mock(content=b"wav")]
    with mock.patch.object(voicevox.runner, "ensure", return_value="http://x") as ensure, \
        mock.patch.object(voicevox.requests, "post", side_effect=answers) as post:
      self.assertEqual(voicevox.synthesize(8, "はい", 1.06, "D:/VV"), b"wav")
    ensure.assert_called_once_with("D:/VV", "0.vvm")
    body = post.call_args_list[1].kwargs["json"]
    self.assertEqual((body["speedScale"], body["intonationScale"]), (1.06, voicevox.INTONATION))
    self.assertEqual(post.call_args_list[0].kwargs["params"], {"text": "はい", "speaker": 8})

  def test_player_translates_and_never_falls_back_to_microsoft(self):
    service = {**voicevox.SERVICE, "folder": ""}
    voice = {"role": "zh-CN-XiaoyiNeural", "rate": 6, "pitch": -8, "tone": 16, "volume": 100,
             "custom": {"service": service, "voice": "8"}, "translate": lambda text: "ただいま"}
    player = SpeechPlayer()
    with mock.patch.object(voicevox, "synthesize", return_value=b"wav") as synthesize:
      self.assertEqual(player._make("我回來了", dict(voice), True), (b"wav", "", 0))
    self.assertEqual(synthesize.call_args.args[:2], (8, "ただいま"))
    player.forget()  # 做好的聲音會記住，清掉才會真的再合成一次
    with mock.patch.object(voicevox, "synthesize", side_effect=LLMError("找不到 VOICEVOX")), \
        mock.patch("petapp.voice.edge_tts.Communicate") as microsoft:
      with self.assertRaisesRegex(tts.TTSError, "找不到 VOICEVOX"):
        player._make("晚安", dict(voice), True)
    microsoft.assert_not_called()
    self.assertEqual(tts.parallel_limit(service), 1)
    self.assertTrue(tts.supports_speed(service))


  def test_prepare_loads_the_chosen_voice(self):
    with mock.patch.object(voicevox.runner, "ensure", return_value="http://x") as ensure, \
        mock.patch.object(voicevox.requests, "post") as post:
      voicevox.prepare(46, "D:/VV")
    ensure.assert_called_once_with("D:/VV", voicevox.CHARACTERS[46][2])
    self.assertEqual(post.call_args.args[0], "http://x/initialize_speaker")
    self.assertEqual(post.call_args.kwargs["params"]["speaker"], 46)
    with mock.patch.object(voicevox, "prepare", side_effect=LLMError("找不到")) as prepare:
      tts._warm_voicevox({"folder": ""}, 8)  # 準備失敗不吵，真的要念時再說
    prepare.assert_called_once_with(8, "")

  def test_typing_wakes_voicevox_only_when_chosen(self):
    player = SpeechPlayer()
    service = {**voicevox.SERVICE, "folder": ""}
    microsoft = {"enabled": True, "role": "zh-CN-XiaoyiNeural", "volume": 100}
    with mock.patch.object(tts.threading, "Thread") as thread:
      player.prepare(microsoft)
      player.prepare({**microsoft, "enabled": False, "custom": {"service": service, "voice": "8"}})
      thread.assert_not_called()
      player.prepare({**microsoft, "custom": {"service": service, "voice": "8"}})
    self.assertEqual(thread.call_args.kwargs["args"], (service, 8))


class PageTest(Folder):

  @classmethod
  def setUpClass(cls):
    cls.app = QApplication.instance() or QApplication(["test"])

  def setUp(self):
    super().setUp()
    path = lambda name: os.path.join(self.folder, name)
    self.config = Config(path("c.json"), path("k.txt"))
    self.brain = Brain(self.config, ReminderStore(path("r.json")), StateStore(path("s.json")))
    self.addCleanup(self.brain.close)

  def test_prepare_voice_at_most_every_half_minute(self):
    with mock.patch.object(self.brain.speech, "prepare") as prepare:
      self.brain.prepare_voice()
      self.brain.prepare_voice()
      self.assertEqual(prepare.call_count, 1)
      self.brain._voice_prepared -= 31
      self.brain.prepare_voice()
      self.assertEqual(prepare.call_count, 2)

  def test_settings(self):
    self.brain.use_voice(voicevox.role(24))
    voice = self.config.voice(self.brain.folder)
    self.assertEqual(voice["custom"]["service"]["kind"], "voicevox")
    self.assertEqual(voice["custom"]["voice"], "24")
    self.assertTrue(voice["japanese"])
    profile = new_profile("ollama", model="m")
    self.config["profiles"], self.config["chat_profile"] = [profile], profile["id"]
    self.assertIn("translate", self.brain.voice_settings())  # 語言設定是中文也要翻

  def test_page_download_and_remove(self):
    page = VoicePage(self.brain)
    page.refresh()
    labels = [page.roles.itemText(i) for i in range(page.roles.count())]
    self.assertEqual(sum("VOICEVOX" in label for label in labels), 5)
    self.assertTrue(page.voicevox_box.isHidden())
    page.roles.setCurrentIndex(page.roles.findData(voicevox.role(46)))
    with mock.patch.object(voicevox, "find", return_value=""):
      page._choose()
    card = page.voicevox_box
    self.assertFalse(card.isHidden() or card.main.isHidden())
    self.assertIn("VOICEVOX:小夜/SAYO", card.note.text())
    self.assertFalse(page.language.isEnabled())
    self.assertEqual(page.language.currentData(), "ja")

    def install(progress, cancelled):
      os.makedirs(os.path.join(voicevox.FOLDER, "vv-engine"))
      open(os.path.join(voicevox.FOLDER, "vv-engine", "run.exe"), "wb").close()

    with mock.patch("petapp.brain.voicevox.install", side_effect=install):
      card._on_main()
      deadline = time.monotonic() + 5
      while self.brain.voicevox_download and time.monotonic() < deadline:
        self.app.processEvents()
        time.sleep(0.01)
      self.app.processEvents()
    self.assertIsNone(self.brain.voicevox_download)
    self.assertTrue(card.main.isHidden())
    self.assertFalse(card.remove.isHidden())
    self.assertIn("已經可以用了", card.note.text())
    with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
      card._remove()
    self.assertFalse(voicevox.installed())
    with mock.patch.object(voicevox, "find", return_value=""):
      card.refresh()
    self.assertFalse(card.main.isHidden())


if __name__ == "__main__":
  unittest.main()
