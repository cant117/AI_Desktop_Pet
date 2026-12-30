"""自己的音色：錄音整理、GPT-SoVITS、本機配音與設定畫面。不會連到網路，也不用下載模型。

執行：python -m unittest tests.test_voice
"""

from array import array
import base64
import io
import json
import math
import os
import shutil
import sys
import tempfile
import time
import types
import unittest
from unittest import mock
import wave
import zipfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtWebEngineWidgets import QWebEngineView  # noqa: F401  要在 QApplication 之前匯入
from PyQt6.QtWidgets import QApplication, QDialog, QMessageBox

from petapp import config as settings, local_ai, local_voice, recording, sovits, tts
from petapp.brain import Brain
from petapp.config import LOCAL_SERVICE, LOCAL_VOICE, Config
from petapp.errors import LLMError
from petapp.local_ai import Download
from petapp.memory import ReminderStore
from petapp.panel import RecordingVoiceDialog, VoicePage
from petapp.state import StateStore
from tests.test_core import FakeServer


FIND = sovits.find


def tone(seconds, silence=0.0, volume=0.3):
  rate = recording.RATE
  quiet = [0] * int(silence * rate)
  loud = [int(volume * 32000 * math.sin(i * 0.05)) for i in range(int(seconds * rate))]
  return recording.Clip(array("h", quiet + loud + quiet).tobytes())


class Folder(unittest.TestCase):

  def setUp(self):
    self.folder = tempfile.mkdtemp()
    self.addCleanup(shutil.rmtree, self.folder, True)
    self.samples = os.path.join(self.folder, "voices")
    for module in (settings, recording):
      patch = mock.patch.object(module, "SAMPLE_DIR", self.samples)
      patch.start()
      self.addCleanup(patch.stop)
    for module, name in ((local_voice, "FOLDER"), (local_ai, "VOICE_DIR"), (local_ai, "BRAIN_DIR")):
      folder = mock.patch.object(module, name, os.path.join(self.folder, "brain" if name == "BRAIN_DIR" else "engine"))
      folder.start()
      self.addCleanup(folder.stop)
    search = mock.patch.object(sovits, "find", return_value="")  # 不去翻測試電腦的硬碟
    search.start()
    self.addCleanup(search.stop)

  def file(self, clip, name="我的 錄音.wav"):
    path = os.path.join(self.folder, name)
    clip.wav(path)
    return path


class RecordingTest(Folder):

  def test_load_cut_save(self):
    clip = recording.load(self.file(tone(4, silence=1)))
    self.assertAlmostEqual(clip.seconds, 6, delta=0.05)
    name = recording.save(clip)
    with wave.open(os.path.join(self.samples, name)) as saved:
      self.assertEqual((saved.getnchannels(), saved.getsampwidth(), saved.getframerate()), (1, 2, recording.RATE))
      self.assertAlmostEqual(saved.getnframes() / recording.RATE, 4.2, delta=0.1)  # 頭尾空白去掉，留一點
      peak = max(map(abs, array("h", saved.readframes(saved.getnframes()))))
    self.assertGreater(peak, 24000)  # 小聲的調大了
    long = recording.save(tone(20))
    with wave.open(os.path.join(self.samples, long)) as saved:
      self.assertLessEqual(saved.getnframes() / recording.RATE, recording.MAX_SECONDS)
    recording.remove(name)
    self.assertEqual(os.listdir(self.samples), [long])

  def test_bad_recordings(self):
    with self.assertRaisesRegex(recording.RecordingError, "幾乎沒有聲音"):
      recording.save(recording.Clip(bytes(recording.RATE * 2 * 5)))
    with self.assertRaisesRegex(recording.RecordingError, "只有 1"):
      recording.save(tone(1, silence=3))
    path = os.path.join(self.folder, "x.m4a")
    with open(path, "wb") as f:
      f.write(b"not audio")
    with self.assertRaisesRegex(recording.RecordingError, "WAV 或 MP3"):
      recording.load(path)

  def test_remove_stays_in_folder(self):
    outside = self.file(tone(1), "outside.wav")
    for name in ("../outside.wav", "..\\outside.wav", outside, ""):
      recording.remove(name)
    self.assertTrue(os.path.exists(outside))


class SovitsTest(Folder):

  def test_request(self):
    server = FakeServer(
        (200, b"RIFF"), (200, b"RIFF"),
        (400, {"message": "tts failed", "Exception": "參考音頻在3~10秒範圍外"}), (404, {}),
    )
    self.addCleanup(server.close)
    service = {**tts.new_service("gptsovits"), "base_url": server.url}
    sample = {"path": self.file(tone(3)), "text": "你好呀。", "lang": "ja"}
    self.assertEqual(tts.synthesize(service, "a.wav", "今天好冷喔。", 5, sample), b"RIFF")
    path, headers, body = server.requests[0]
    self.assertEqual(path, "/tts")
    self.assertNotIn("Authorization", headers)
    self.assertEqual(
        {k: body[k] for k in ("text", "text_lang", "ref_audio_path", "prompt_text", "prompt_lang", "speed_factor")},
        {"text": "今天好冷喔。", "text_lang": "zh", "ref_audio_path": sample["path"], "prompt_text": "你好呀。",
         "prompt_lang": "ja", "speed_factor": 1.05},
    )
    tts.synthesize(service, "a.wav", "おはよう", 0, sample)
    self.assertEqual(server.requests[1][2]["text_lang"], "auto")
    with self.assertRaisesRegex(tts.TTSError, "合成失敗.*3~10"):
      tts.synthesize(service, "a.wav", "嗨", 0, sample)
    with self.assertRaisesRegex(tts.TTSError, "api_v2.py"):
      tts.synthesize(service, "a.wav", "嗨", 0, sample)
    with self.assertRaisesRegex(tts.TTSError, "同一台電腦"):
      tts.synthesize({**service, "base_url": "http://192.168.1.5:9880"}, "a.wav", "嗨", 0, sample)
    with self.assertRaisesRegex(tts.TTSError, "選擇它的資料夾"):
      tts.synthesize({**service, "base_url": "http://127.0.0.1:1"}, "a.wav", "嗨", 0, sample)
    with self.assertRaisesRegex(tts.TTSError, "重新加入"):
      tts.synthesize(service, "a.wav", "嗨", 0)

  def test_incomplete_text_is_not_used(self):
    server = FakeServer((200, b"RIFF"), (200, b"RIFF"), (400, {"Exception": "prompt_text cannot be empty when using SoVITS_V3"}))
    self.addCleanup(server.close)
    service = {**tts.new_service("gptsovits"), "base_url": server.url}
    sample = {"path": self.file(tone(8)), "text": "嘿嘿", "lang": "ja"}
    tts.synthesize(service, "", "今天好冷。", 0, sample)
    tts.synthesize(service, "", "今天好冷。", 0, {**sample, "text": ""})
    self.assertEqual([r[2]["prompt_text"] for r in server.requests], ["", ""])
    with self.assertRaisesRegex(tts.TTSError, "修改內容"):
      tts.synthesize(service, "", "今天好冷。", 0, sample)

  def package(self, *parents):
    """假的整合包，用測試自己的 Python 當作它的程式。"""
    folder = os.path.join(self.folder, *parents)
    os.makedirs(os.path.join(folder, "runtime"))
    for name in ("api_v2.py", "runtime/python.exe"):
      open(os.path.join(folder, name), "w").close()
    return folder

  def test_find_folder(self):
    inner = self.package("GPT-SoVITS-v2", "GPT-SoVITS-v2")
    self.assertEqual(sovits.resolve(os.path.dirname(inner)), inner)
    self.assertEqual(sovits.resolve(inner), inner)
    self.assertEqual((sovits.resolve(""), sovits.resolve(self.samples)), ("", ""))
    disk = types.SimpleNamespace(mountpoint=self.folder, opts="rw,fixed")
    with mock.patch.object(sovits.psutil, "disk_partitions", return_value=[disk]), \
        mock.patch.object(sovits.os.path, "expanduser", return_value=self.samples), \
        mock.patch.dict(os.environ, {"OneDrive": self.samples}):
      self.assertEqual(FIND(), inner)

  def test_starts_and_stops_by_itself(self):
    folder = self.package("GPT-SoVITS")
    with open(os.path.join(folder, "api_v2.py"), "w", encoding="utf-8") as f:
      f.write(
          "import http.server, sys\n"
          "print('気温')\n"  # 編碼不對就會在這裡結束
          "class H(http.server.BaseHTTPRequestHandler):\n"
          "  def do_GET(self): self.send_response(200); self.end_headers()\n"
          "http.server.HTTPServer(('127.0.0.1', int(sys.argv[-1])), H).serve_forever()\n"
      )
    runner = sovits.Runner()
    self.addCleanup(runner.stop)
    with mock.patch.object(sovits, "PYTHON", sys.executable), mock.patch.object(sovits, "resolve", return_value=folder):
      url = runner.ensure(folder, "http://127.0.0.1:1")
      process = runner._process
      self.assertEqual(runner.ensure(folder, "http://127.0.0.1:1"), url)  # 已經開好的繼續用
      self.assertIs(runner._process, process)
      runner.stop_if_idle()
      self.assertTrue(runner.running)
      runner._used -= sovits.IDLE_SECONDS + 1
      runner.stop_if_idle()
      self.assertFalse(runner.running)
      self.assertIsNotNone(process.poll())
      with open(os.path.join(folder, "api_v2.py"), "w") as f:
        f.write("raise SystemExit(1)")
      with self.assertRaisesRegex(LLMError, "啟動失敗"):
        runner.ensure(folder, "http://127.0.0.1:1")

  def test_uses_the_one_already_open(self):
    server = FakeServer((200, {}))
    self.addCleanup(server.close)
    runner = sovits.Runner()
    self.assertEqual(runner.ensure(self.folder, server.url), server.url)
    self.assertFalse(runner.running)


class LocalVoiceTest(Folder):

  def install(self):
    """用假的下載內容安裝一次。"""
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
      z.writestr("build/llama-server.exe", "exe")

    def download(file, part, progress, cancelled):
      with open(part, "wb") as f:
        f.write(archive.getvalue() if file is local_ai.ENGINE else b"model")
      progress(file.size)

    seen = []
    with mock.patch.object(local_ai, "download", download):
      local_voice.install(lambda done, total: seen.append((done, total)))
    return seen

  def test_install_and_remove(self):
    self.assertFalse(local_voice.installed())
    total = local_voice.MODEL.size + local_voice.SPEAKER.size + local_ai.ENGINE.size
    self.assertEqual(self.install()[-1], (total, total))
    self.assertTrue(local_voice.installed())
    self.assertEqual(
        sorted(os.listdir(local_voice.FOLDER)), sorted([local_voice.MODEL.name, local_voice.SPEAKER.name])
    )
    local_ai.remove("gemma-4-e2b")  # 刪掉大腦時，配音還要用執行程式
    self.assertTrue(local_voice.installed())
    local_voice.remove()
    self.assertFalse(os.path.exists(local_ai.BRAIN_DIR))
    self.install()
    brain = os.path.join(local_ai.BRAIN_DIR, local_ai.MODELS["gemma-4-e2b"].file.name)
    open(brain, "wb").close()
    local_voice.remove()  # 反過來，刪掉配音時大腦還要用
    self.assertTrue(local_ai.installed("gemma-4-e2b"))
    self.assertFalse(local_voice.installed())

  def test_wrong_download_is_refused(self):
    self.install()
    with mock.patch.object(local_voice, "SPEAKER", Download("v.gguf", "", 3, "0" * 64)):
      with open(os.path.join(local_voice.FOLDER, "v.gguf.part"), "wb") as f:
        f.write(b"bad")
      with self.assertRaisesRegex(LLMError, "不正確"):
        local_voice.install()
    self.assertFalse(os.path.exists(os.path.join(local_voice.FOLDER, "v.gguf")))
    self.assertFalse(os.path.exists(os.path.join(local_voice.FOLDER, "v.gguf.part")))

  def test_shares_graphics_memory(self):
    self.install()
    server = local_voice.Engine().server

    def options(free):
      listing = f"  Vulkan0: NVIDIA RTX (8151 MiB, {free} MiB free)"
      with mock.patch.object(server, "_list_devices", return_value=listing):
        return " ".join(server._options("")).partition("-dev ")[2]

    self.assertEqual(options(11000), "Vulkan0 -ngl 99")
    self.assertEqual(options(6800), "Vulkan0 -ngl 0")  # 留空間給聊天模型
    self.assertEqual(options(1000), "none -ngl 0 --no-mmproj-offload")
    self.assertFalse(server._on_gpu)

  def test_language(self):
    for text, code in (("今天玩 Minecraft", "zh"), ("おはよう", "ja"), ("안녕", "ko"), ("Good night!", "en"), ("3:05", "zh")):
      self.assertEqual(local_voice.language(text), code)

  def test_words_read_wrong(self):
    self.assertEqual(local_voice.readable("別著涼，睡著了，看著我"), "別着涼，睡着了，看着我")
    self.assertEqual(local_voice.readable("這本名著很著名，效果顯著"), "這本名著很著名，效果顯著")
    self.assertEqual(local_voice.readable("著しい変化です"), "著しい変化です")

  def test_engine(self):
    engine = local_voice.Engine()
    with self.assertRaisesRegex(LLMError, "找不到"):
      engine.synthesize("x", "嗨")
    path = os.path.join(self.samples, recording.save(tone(4)))
    with self.assertRaisesRegex(LLMError, "還沒有下載"):
      engine.synthesize(path, "嗨")
    second = array("h", [9000] * 24000).tobytes()
    replies = [bytes(48000), second * 60, second]  # 沒聲音、停不下來、正常
    posts = []

    def post(url, json, headers, timeout):
      posts.append((url, json, headers))
      reply = replies.pop(0)
      if isinstance(reply, Exception):
        raise reply
      return types.SimpleNamespace(
          status_code=200, content=reply, headers={"Content-Type": "audio/pcm;rate=24000;bits=16"}
      )

    with mock.patch.object(engine.server, "ensure", return_value=("http://127.0.0.1:1/v1", "k")), \
         mock.patch.object(local_voice.requests, "post", post):
      audio = engine.synthesize(path, "你好")
      with wave.open(io.BytesIO(audio)) as result:
        self.assertEqual((result.getframerate(), result.getnframes()), (24000, 24000))
      self.assertEqual([p[1]["seed"] for p in posts], list(local_voice.SEEDS))
      self.assertEqual((posts[0][0], posts[0][2]), ("http://127.0.0.1:1/tts", {"Authorization": "Bearer k"}))
      with open(path, "rb") as f:
        self.assertEqual(base64.b64decode(posts[0][1]["speaker_ref_b64"]), f.read())
      dropped = local_voice.requests.exceptions.ConnectionError()
      replies[:] = [dropped, second]
      with mock.patch.object(engine.server, "crashed", return_value=True):
        self.assertTrue(engine.synthesize(path, "你好"))  # 當掉時重新啟動再念一次
      replies[:] = [dropped]
      with self.assertRaisesRegex(LLMError, "中斷"):
        engine.synthesize(path, "你好")


class VoicePageTest(Folder):

  @classmethod
  def setUpClass(cls):
    cls.app = QApplication.instance() or QApplication(["test"])

  def setUp(self):
    super().setUp()
    path = lambda name: os.path.join(self.folder, name)
    self.config = Config(path("c.json"), path("k.txt"))
    self.brain = Brain(self.config, ReminderStore(path("r.json")), StateStore(path("s.json")))
    self.addCleanup(self.brain.close)

  def wait(self, ready, seconds=5):
    deadline = time.monotonic() + seconds
    while not ready() and time.monotonic() < deadline:
      self.app.processEvents()
      time.sleep(0.01)
    self.assertTrue(ready())

  def dialog(self, engine=1):
    dialog = RecordingVoiceDialog(self.brain)
    dialog.engines.setCurrentIndex(engine)
    with mock.patch("petapp.panel.QFileDialog.getOpenFileName", return_value=(self.file(tone(8)), "")):
      dialog._choose()
    dialog.text.setText("你好呀，今天好冷。")
    return dialog

  def test_needs_consent_and_text(self):
    dialog = self.dialog()
    self.assertFalse(dialog.use.isEnabled())
    dialog.consent.setChecked(True)
    self.assertTrue(dialog.use.isEnabled())
    self.assertNotIn("沒有打完整", dialog.note.text())
    dialog.text.setText("嘿")
    self.assertIn("沒有打完整", dialog.note.text())
    dialog.text.clear()
    self.assertTrue(dialog.use.isEnabled())
    dialog.reject()

  def test_folder_is_filled_in(self):
    sovits.find.return_value = "D:\\GPT-SoVITS"
    dialog = self.dialog()
    self.assertIn("不用自己開", dialog.note.text())
    dialog.consent.setChecked(True)
    dialog._use()
    self.assertEqual([s["folder"] for s in self.config["tts_services"]], ["D:\\GPT-SoVITS"])
    page = VoicePage(self.brain)
    self.addCleanup(page.deleteLater)
    self.assertEqual(page.place.path.text(), "D:\\GPT-SoVITS")
    with mock.patch("petapp.panel.QFileDialog.getExistingDirectory", return_value=self.folder), \
        mock.patch.object(QMessageBox, "information") as told:
      page.place._choose()
    told.assert_called_once()
    self.assertEqual(self.config["tts_services"][0]["folder"], "D:\\GPT-SoVITS")

  def test_local_needs_download(self):
    dialog = self.dialog(engine=0)
    dialog.consent.setChecked(True)
    self.assertFalse(dialog.get.isHidden())
    self.assertTrue(dialog.use.isHidden())
    dialog.text.clear()
    self.assertFalse(dialog.form.isRowVisible(dialog.text))  # 內建的不用知道錄音說了什麼
    with mock.patch.object(local_voice, "installed", return_value=True):
      dialog._refresh()
      self.assertTrue(dialog.get.isHidden())
      self.assertTrue(dialog.use.isEnabled())
    dialog.reject()

  def test_add_speak_and_remove(self):
    server = FakeServer((400, {"message": "tts failed"}))
    self.addCleanup(server.close)
    page = VoicePage(self.brain)
    self.addCleanup(page.deleteLater)
    dialog = self.dialog()
    dialog.consent.setChecked(True)
    dialog.start.setValue(1.5)
    dialog._use()
    self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
    with mock.patch.object(page, "_preview"):
      page.imported(dialog.service_id, dialog.imported)
    page._reload_services()
    self.assertTrue(page.key.isHidden() or not page.service_rows.isRowVisible(page.key))
    self.config["tts_services"][0]["base_url"] = server.url
    source = self.config.voice(self.brain.folder)["custom"]
    self.assertEqual((source["service"]["kind"], source["sample"]["text"]), ("gptsovits", "你好呀，今天好冷。"))
    self.assertTrue(os.path.isfile(source["sample"]["path"]))
    json.dumps(self.config.data)  # 要能存檔

    # 失敗時要提醒，而且不能改傳給微軟
    problems = []
    self.brain.voice_problem.connect(problems.append)
    self.config["voice"]["enabled"] = True
    with mock.patch("petapp.voice.edge_tts.Communicate") as microsoft:
      self.brain.speak("今天外面好冷，記得穿外套。")
      self.wait(lambda: problems)
    microsoft.assert_not_called()
    self.assertIn("合成失敗", problems[0])

    page.voices.setCurrentRow(0)
    self.assertFalse(page.edit_spoken.isHidden())
    with mock.patch("petapp.panel.SpokenTextDialog.exec", return_value=QDialog.DialogCode.Accepted), \
        mock.patch("petapp.panel.QLineEdit.text", return_value="今天好冷喔。"):
      page._edit_spoken()
    self.assertEqual(self.config["voices"][0]["text"], "今天好冷喔。")
    with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
      page._remove()
    self.assertEqual((self.config["voices"], os.listdir(self.samples)), ([], []))

  def test_cancel_leaves_nothing(self):
    dialog = self.dialog()
    dialog.consent.setChecked(True)
    self.assertTrue(dialog._save_draft())
    self.assertEqual(len(os.listdir(self.samples)), 1)
    dialog.text.setText("改過的字。")  # 內容變了，舊的草稿就不要
    self.assertEqual(os.listdir(self.samples), [])
    dialog._save_draft()
    dialog.reject()
    self.assertEqual((os.listdir(self.samples), self.config["voices"]), ([], []))

  def test_local_service_is_built_in(self):
    self.assertIs(self.config.tts_service(LOCAL_VOICE), LOCAL_SERVICE)
    self.assertEqual(tts.service_name([], LOCAL_VOICE), "本機配音")
    self.assertEqual(tts.parallel_limit(LOCAL_SERVICE), 1)
    self.assertFalse(tts.supports_speed(LOCAL_SERVICE))


if __name__ == "__main__":
  unittest.main()
