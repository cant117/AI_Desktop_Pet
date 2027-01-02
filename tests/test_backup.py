"""備份和搬家、用說的時候回短一點、麥克風快捷鍵。不會連到網路。
執行：python -m unittest tests.test_backup
"""

import json
import os
import shutil
import zipfile
from unittest import mock

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QMessageBox

from petapp import VERSION, backup, system
from petapp.brain import SPOKEN_NOTE
from petapp.config import encrypt_key, new_profile
from petapp.panel import ControlPanel
from tests.test_hearing import HearingFolder


def write(path, data):
  os.makedirs(os.path.dirname(path), exist_ok=True)
  mode = "wb" if isinstance(data, bytes) else "w"
  with open(path, mode, **({} if isinstance(data, bytes) else {"encoding": "utf-8"})) as f:
    f.write(data if isinstance(data, (bytes, str)) else json.dumps(data, ensure_ascii=False))


def read(path):
  with open(path, encoding="utf-8") as f:
    return json.load(f)


class BackupTest(HearingFolder):

  def setUp(self):
    super().setUp()
    self.old, self.new = os.path.join(self.folder, "old"), os.path.join(self.folder, "new")
    self.old_models, self.new_models = os.path.join(self.old, "characters"), os.path.join(self.new, "characters")
    chat = new_profile("deepseek", id="chat1", api_key=encrypt_key("sk-secret-123456789"))
    local = new_profile("ollama", id="local1")
    write(os.path.join(self.old, "config.json"), {
        "version": 2, "profiles": [chat, local], "chat_profile": "chat1", "birthday": "3月15日",
        "tts_services": [{"id": "fish1", "name": "Fish", "kind": "fish", "base_url": "https://api.fish.audio",
                          "model": "", "api_key": encrypt_key("fish-key")}],
    })
    self.states = {"builtin-cat": {"memory": {"likes": ["喜歡拉麵"]}, "journal": {"2026-12-30": "19:20 一起聊天。"}}}
    write(os.path.join(self.old, "character_data.json"), self.states)
    write(os.path.join(self.old, "reminders.json"), [{"id": "a", "text": "看牙醫", "due": "2027-01-05T07:30:00"}])
    write(os.path.join(self.old, "voices", "v1.wav"), b"RIFFvoice")
    write(os.path.join(self.old_models, "小桃", "小桃.model3.json"), "{}")
    write(os.path.join(self.old_models, "小桃", "tex", "a.png"), b"png")
    self.path = os.path.join(self.folder, "備份.zip")

  def export(self, with_models=True):
    return backup.export(self.path, with_models, self.old, self.old_models)

  def test_export_leaves_keys_out(self):
    self.assertEqual(self.export(), 2)
    with zipfile.ZipFile(self.path) as archive:
      names = set(archive.namelist())
      raw = b"".join(archive.read(n) for n in names)
    self.assertLessEqual({"backup.json", "config.json", "character_data.json", "reminders.json", "voices/v1.wav",
                          "characters/小桃/小桃.model3.json", "characters/小桃/tex/a.png"}, names)
    self.assertNotIn(b"dpapi:", raw)
    self.assertNotIn("secret", raw.decode("utf-8", "ignore"))
    info = backup.inspect(self.path)
    self.assertEqual((info.characters, info.diary_days, info.voices, info.models, info.keys_removed, info.version),
                     (1, 1, 1, ["小桃"], 2, VERSION))
    self.assertFalse(os.path.exists(self.path + ".part"))
    self.export(with_models=False)
    self.assertEqual(backup.inspect(self.path).models, [])

  def test_restore_on_a_new_computer(self):
    self.export()
    write(os.path.join(self.new, "reminders.json"), [{"id": "b", "text": "舊的提醒", "due": "2027-01-01T08:00:00"}])
    write(os.path.join(self.new, "voices", "old.wav"), b"old")
    write(os.path.join(self.new_models, "別的角色", "x.model3.json"), "{}")
    before = backup.restore(self.path, self.new, self.new_models)
    self.assertEqual(read(os.path.join(self.new, "character_data.json")), self.states)
    self.assertEqual(read(os.path.join(self.new, "character_data.json.bak")), self.states)
    self.assertEqual(read(os.path.join(self.new, "reminders.json"))[0]["text"], "看牙醫")
    self.assertEqual(read(os.path.join(self.new, "config.json"))["birthday"], "3月15日")
    self.assertEqual(os.listdir(os.path.join(self.new, "voices")), ["v1.wav"])
    self.assertTrue(os.path.isfile(os.path.join(self.new_models, "小桃", "tex", "a.png")))
    self.assertTrue(os.path.isfile(os.path.join(self.new_models, "別的角色", "x.model3.json")))  # 原本的角色留著
    self.assertEqual(read(os.path.join(before, "reminders.json"))[0]["text"], "舊的提醒")  # 原本的資料另存一份
    self.assertTrue(os.path.isfile(os.path.join(before, "voices", "old.wav")))
    self.assertEqual(sorted(backup.missing_keys(self.new)), ["DeepSeek", "Fish"])

  def test_same_computer_keeps_keys(self):
    self.export()
    backup.restore(self.path, self.old, self.old_models)
    config = read(os.path.join(self.old, "config.json"))
    self.assertTrue(config["profiles"][0]["api_key"].startswith("dpapi:"))
    self.assertEqual(backup.missing_keys(self.old), [])

  def test_no_settings_yet(self):
    os.remove(os.path.join(self.old, "config.json"))
    with self.assertRaises(backup.BackupError):
      self.export()
    self.assertFalse(os.path.exists(self.path))

  def test_bad_files_are_refused(self):
    self.export()
    cases = {
        "不是備份": lambda a: a.writestr("hello.txt", "x"),
        "路徑": lambda a: (a.writestr("backup.json", json.dumps({"app": "曉妤日記", "format": 1, "version": VERSION})),
                          a.writestr("../evil.json", "{}")),
        "新版": lambda a: (a.writestr("backup.json", json.dumps({"app": "曉妤日記", "format": 1, "version": "99.0.0"})),
                          a.writestr("config.json", "{}")),
        "記憶壞掉": lambda a: (a.writestr("backup.json", json.dumps({"app": "曉妤日記", "format": 1, "version": VERSION})),
                             a.writestr("config.json", "{}"), a.writestr("character_data.json", '{"x": {"memory": 5}}')),
        "設定壞掉": lambda a: (a.writestr("backup.json", json.dumps({"app": "曉妤日記", "format": 1, "version": VERSION})),
                             a.writestr("config.json", '{"profiles": "x"}')),
    }
    for label, fill in cases.items():
      bad = os.path.join(self.folder, f"{label}.zip")
      with zipfile.ZipFile(bad, "w") as archive:
        fill(archive)
      with self.subTest(label), self.assertRaises(backup.BackupError):
        backup.inspect(bad)
    write(os.path.join(self.folder, "假的.zip"), b"not a zip")
    with self.assertRaises(backup.BackupError):
      backup.inspect(os.path.join(self.folder, "假的.zip"))
    original = read(os.path.join(self.old, "config.json"))
    with self.assertRaises(backup.BackupError):
      backup.restore(os.path.join(self.folder, "新版.zip"), self.old, self.old_models)
    self.assertEqual(read(os.path.join(self.old, "config.json")), original)

  def test_failure_puts_everything_back(self):
    self.export()
    write(os.path.join(self.new, "config.json"), {"version": 2, "birthday": "原本的"})
    write(os.path.join(self.new, "voices", "old.wav"), b"old")
    real = backup.shutil.copyfileobj
    with mock.patch.object(backup.shutil, "copyfileobj", side_effect=OSError("磁碟滿了")), self.assertRaises(OSError):
      backup.restore(self.path, self.new, self.new_models)
    self.assertIs(backup.shutil.copyfileobj, real)
    self.assertEqual(read(os.path.join(self.new, "config.json"))["birthday"], "原本的")
    self.assertFalse(os.path.exists(os.path.join(self.new, "character_data.json")))
    self.assertEqual(os.listdir(os.path.join(self.new, "voices")), ["old.wav"])


class BrainBackupTest(HearingFolder):

  def test_export_saves_first_and_restore_waits_for_close(self):
    brain = self.make_brain()
    memory = {k: list(v) for k, v in brain.memory.items()}
    memory[next(iter(memory))].append("喜歡貓")
    brain.set_memory(memory)
    path = os.path.join(self.folder, "b.zip")
    with mock.patch.object(backup, "export", return_value=0) as export:
      brain.export_backup(path, True)
    export.assert_called_once_with(path, True)
    self.assertIn("喜歡貓", open(os.path.join(self.folder, "s.json"), encoding="utf-8").read())
    with mock.patch("petapp.brain.QCoreApplication.quit") as quit_app:
      brain.request_restore(path)
    quit_app.assert_called_once()
    self.assertEqual(brain.restore_from, path)

  def test_nothing_is_written_after_close(self):
    """還原好的資料，不能被還在跑的舊程式寫回去。"""
    brain = self.make_brain()
    brain.close()
    self.assertFalse([timer for timer in brain.findChildren(QTimer) if timer.isActive()])
    files = [os.path.join(self.folder, name) for name in os.listdir(self.folder)]
    before = {path: os.path.getmtime(path) for path in files if os.path.isfile(path)}
    brain.config["birthday"] = "01-01"
    brain.save_soon()
    brain._save_now()
    self.assertFalse(brain._save_timer.isActive())
    self.assertEqual({path: os.path.getmtime(path) for path in before}, before)


class SpokenTest(HearingFolder):

  def prompt(self, spoken, short=True):
    brain = self.make_brain()
    profile = new_profile("ollama", model="test")
    brain.config["profiles"], brain.config["chat_profile"] = [profile], profile["id"]
    brain.config["short_spoken"] = short
    with mock.patch.object(brain, "_ask") as ask:
      brain.send("今天好累喔", spoken=spoken)
    return ask.call_args[0][0]

  def test_only_spoken_gets_short(self):
    self.assertTrue(self.prompt(True).endswith(SPOKEN_NOTE))
    self.assertNotIn(SPOKEN_NOTE, self.prompt(False))
    self.assertNotIn(SPOKEN_NOTE, self.prompt(True, short=False))

  def test_microphone_sends_as_spoken(self):
    self.make_installed()
    brain = self.make_brain()
    brain.use_local_hearing(True)
    with mock.patch.object(brain, "send") as send, \
         mock.patch("petapp.open_mic.OpenMic.start"):
      brain.open_mic()
      brain.mic.heard.emit("你好")
    send.assert_called_once_with("你好", spoken=True)
    brain.close_mic(quiet=True)


class HotkeyTest(HearingFolder):

  def test_two_hotkeys_do_not_clash(self):
    summon, mic = system.GlobalHotkey(self.app, lambda: None), system.GlobalHotkey(self.app, lambda: None, system.MIC_HOTKEY_ID)
    self.addCleanup(summon.close)
    self.addCleanup(mic.close)
    # 少有人用的組合，測試時才不會和這台電腦的其他程式衝突
    self.assertTrue(summon.set_keys("Ctrl+Alt+Shift+F11"))
    self.assertTrue(mic.set_keys("Ctrl+Alt+Shift+F12"))
    self.assertFalse(mic.set_keys("Ctrl+Alt+Shift+F11"))  # 和另一個一樣就不行
    self.assertTrue(mic.set_keys(""))

  def test_settings_page(self):
    brain = self.make_brain()
    calls = []
    apply = lambda name="hotkey": calls.append(name) or name == "hotkey"
    panel = ControlPanel(brain, lambda: None, apply)
    self.addCleanup(panel.deleteLater)
    look = panel.pages["look"]
    look.update_hotkeys()
    self.assertEqual(calls, ["hotkey", "mic_hotkey"])
    self.assertFalse(look._hotkey_status["hotkey"].isVisibleTo(look))
    self.assertTrue(look._hotkey_status["mic_hotkey"].isVisibleTo(look))
    look._keys["mic_hotkey"].setKeySequence("Ctrl+Alt+K")
    look._set_keys("mic_hotkey")
    self.assertEqual(brain.config["mic_hotkey"]["keys"], "Ctrl+Alt+K")

  def test_memory_page_backup_buttons(self):
    brain = self.make_brain()
    panel = ControlPanel(brain, lambda: None, lambda name="hotkey": True)
    self.addCleanup(panel.deleteLater)
    page = panel.memory_page
    path = os.path.join(self.folder, "備份.zip")
    with mock.patch.object(backup, "models_size", return_value=0):
      page.show()
    self.assertFalse(page.with_models.isVisible())
    real = backup.export

    def export(p, m):  # 測試用的設定檔叫 c.json
      shutil.copyfile(os.path.join(self.folder, "c.json"), os.path.join(self.folder, "config.json"))
      return real(p, m, self.folder, os.path.join(self.folder, "m"))

    with mock.patch("petapp.panel.QFileDialog.getSaveFileName", return_value=(path, "")), \
         mock.patch.object(backup, "export", export):
      page._save_backup()
    self.assertTrue(os.path.isfile(path))
    self.assertIn("已備份", page.backup_status.text())
    with mock.patch("petapp.panel.QFileDialog.getOpenFileName", return_value=(path, "")), \
         mock.patch("petapp.panel.QMessageBox.question", return_value=QMessageBox.StandardButton.No) as asked, \
         mock.patch.object(brain, "request_restore") as restore:
      page._load_backup()
    self.assertIn("原本的資料會先另存一份", asked.call_args[0][2])
    restore.assert_not_called()
    write(path, b"broken")
    with mock.patch("petapp.panel.QFileDialog.getOpenFileName", return_value=(path, "")):
      page._load_backup()
    self.assertIn("打不開", page.backup_status.text())


class FinishRestoreTest(HearingFolder):
  """pet.py 在程式關掉之後還原並重新打開。"""

  def run_finish(self, restore):
    import pet
    with mock.patch.object(pet.backup, "restore", restore), \
         mock.patch.object(pet.backup, "missing_keys", return_value=["Groq"]), \
         mock.patch.object(pet.QMessageBox, "information") as told, mock.patch.object(pet.QMessageBox, "critical") as failed, \
         mock.patch.dict(os.environ, {"_PYI_APPLICATION_HOME_DIR": "x"}), mock.patch.object(pet.subprocess, "Popen") as popen:
      pet.finish_restore("b.zip")
    env = popen.call_args.kwargs["env"]
    self.assertEqual(env["PYINSTALLER_RESET_ENVIRONMENT"], "1")
    self.assertFalse([k for k in env if k.startswith("_PYI")])
    return told, failed

  def test_success_tells_missing_keys_and_reopens(self):
    told, failed = self.run_finish(lambda path: "C:/old")
    self.assertIn("Groq", told.call_args[0][2])
    self.assertIn("C:/old", told.call_args[0][2])
    failed.assert_not_called()

  def test_failure_still_reopens(self):
    def broken(path):
      raise backup.BackupError("壞掉了")
    told, failed = self.run_finish(broken)
    self.assertIn("原本的資料沒有改動", failed.call_args[0][2])
    told.assert_not_called()
