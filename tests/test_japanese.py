"""日文語音：畫面是中文，念之前一句一句翻成日文。也檢查中文回答裡夾雜的日文助詞。不會連到網路。

執行：python -m unittest tests.test_japanese
"""

import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtWebEngineWidgets import QWebEngineView  # noqa: F401  要在 QApplication 之前匯入
from PyQt6.QtWidgets import QApplication

from petapp.brain import Brain
from petapp.config import Config, new_profile
from petapp.errors import LLMError
from petapp.llm import LLMClient
from petapp.memory import ReminderStore
from petapp.panel import VoicePage
from petapp.state import StateStore
from petapp.text import clean_reply, drop_stray_kana, japanese_line
from petapp.voice import SpeechPlayer


def microsoft():
  """假的微軟語音，記下念了什麼、用哪個聲音。"""
  calls = []

  def make(text, role, pitch, rate):
    calls.append((text, role))
    return mock.Mock(stream_sync=lambda: [{"type": "audio", "data": b"mp3"}])

  return calls, mock.patch("petapp.voice.edge_tts.Communicate", side_effect=make)


VOICE = {"role": "zh-CN-XiaoyiNeural", "rate": -9, "pitch": -8, "tone": 16, "volume": 100}


class TextTest(unittest.TestCase):

  def test_stray_particles(self):
    self.assertEqual(drop_stray_kana("主人が想吃什麼都可以告訴我喵～"), "主人想吃什麼都可以告訴我喵～")
    self.assertEqual(drop_stray_kana("不過主人は一定可以的嘛！"), "不過主人一定可以的嘛！")
    self.assertEqual(clean_reply("[開心] 主人が今天辛苦了喵")[0], "主人今天辛苦了喵")
    # 主人想學日文，或整段是日文，都不能動
    for text in ("「ありがとう」是謝謝的意思喔，主人", "こんにちは、ご主人様！今日もよろしくね", "日文的は當助詞時念作wa喔"):
      self.assertEqual(drop_stray_kana(text), text)
    self.assertEqual(drop_stray_kana("好"), "好")

  def test_japanese_line(self):
    self.assertEqual(japanese_line("「ご主人様、おかえりにゃ～」"), "ご主人様、おかえりにゃ～")
    self.assertEqual(japanese_line("<think>想一下</think>\n翻譯：\nおはよう（にっこり）"), "おはよう")
    self.assertEqual(japanese_line("對不起，我不會翻譯"), "")


class SpeakJapaneseTest(unittest.TestCase):

  def setUp(self):
    self.player = SpeechPlayer()

  def test_translated_and_read_by_japanese_voice(self):
    asked = []
    voice = {**VOICE, "translate": lambda text: asked.append(text) or "おかえりなさい、ご主人様！"}
    calls, patch = microsoft()
    with patch:
      audio, warning, tone = self.player._make("主人回來啦！", voice, True)
      self.player._make("主人回來啦！", voice, True)  # 同一句不用再翻
    self.assertEqual(asked, ["主人回來啦！"])
    self.assertEqual(calls[0], ("おかえりなさい、ご主人様！", "ja-JP-NanamiNeural"))
    self.assertEqual((audio, warning, tone), (b"mp3", "", 10))
    voice["ja_role"] = "ja-JP-KeitaNeural"
    with patch:
      self.player._make("主人回來啦！", voice, True)
    self.assertEqual(calls[-1][1], "ja-JP-KeitaNeural")

  def test_translation_fails_reads_chinese(self):
    def broken(text):
      raise LLMError("連不上 AI 服務")

    for translate in (broken, lambda text: "我不會日文"):
      calls, patch = microsoft()
      with patch:
        _, warning, tone = self.player._make("主人回來啦！", {**VOICE, "translate": translate}, True)
      self.assertEqual(calls, [("主人回來啦！", "zh-CN-XiaoyiNeural")])
      self.assertIn("先用中文念", warning)
      self.assertEqual(tone, 16)

  def test_imported_voice_gets_japanese(self):
    service = {"id": "s", "kind": "fish", "model": "", "base_url": ""}
    voice = {**VOICE, "custom": {"service": service, "voice": "v"}, "translate": lambda text: "ただいま"}
    with mock.patch("petapp.voice.synthesize", return_value=b"wav") as synthesize:
      self.assertEqual(self.player._make("我回來了", voice, True)[0], b"wav")
    self.assertEqual(synthesize.call_args.args[2], "ただいま")


class BrainTest(unittest.TestCase):

  @classmethod
  def setUpClass(cls):
    cls.app = QApplication.instance() or QApplication(["test"])

  def setUp(self):
    self.folder = tempfile.mkdtemp()
    self.addCleanup(shutil.rmtree, self.folder, True)
    path = lambda name: os.path.join(self.folder, name)
    self.config = Config(path("c.json"), path("k.txt"))
    self.brain = Brain(self.config, ReminderStore(path("r.json")), StateStore(path("s.json")))
    self.addCleanup(self.brain.close)

  def test_voice_settings(self):
    self.assertNotIn("translate", self.brain.voice_settings())
    self.config["voice"]["language"] = "ja"
    with self.assertRaises(LLMError):  # 還沒設定聊天服務：這句改念中文
      self.brain.voice_settings()["translate"]("好")
    profile = new_profile("ollama", model="m")
    self.config["profiles"], self.config["chat_profile"] = [profile], profile["id"]
    translate = self.brain.voice_settings()["translate"]
    with mock.patch.object(LLMClient, "to_japanese", return_value="はい") as to_japanese:
      self.assertEqual(translate("好"), "はい")
    self.assertEqual(to_japanese.call_args.args, ("好", self.brain.character_name))

  def test_prompt(self):
    client = LLMClient(new_profile("ollama", model="m"))
    with mock.patch.object(LLMClient, "_request", return_value={"text": "はい"}) as request:
      self.assertEqual(client.to_japanese("好喵", "曉妤"), "はい")
    body = request.call_args.args[0]
    self.assertIn("曉妤", body["messages"][0]["content"])
    self.assertEqual(body["messages"][-1]["content"], "好喵")

  def test_page(self):
    page = VoicePage(self.brain)
    page.refresh()
    self.assertTrue(page.ja_note.isHidden())
    page.language.setCurrentIndex(page.language.findData("ja"))
    page._set_language()
    self.assertEqual(self.config["voice"]["language"], "ja")
    self.assertFalse(page.ja_note.isHidden() or page.ja_roles.isHidden())
    page.ja_roles.setCurrentIndex(page.ja_roles.findData("ja-JP-KeitaNeural"))
    page.ja_roles.activated.emit(page.ja_roles.currentIndex())
    self.assertEqual(self.brain.voice_settings()["ja_role"], "ja-JP-KeitaNeural")
    # 中文的預設聲音不能跟著改
    self.assertEqual(self.brain.voice_settings()["role"], "zh-CN-XiaoyiNeural")


if __name__ == "__main__":
  unittest.main()
