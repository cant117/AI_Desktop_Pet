"""實驗：讓角色進到 Minecraft 裡一起玩。只有這個遊戲時執行：python -X utf8 play.py

用的是平常那一份設定和記憶，所以平常的曉妤日記要先關掉。
"""

import ctypes
from ctypes import wintypes
from datetime import date
import os
from pathlib import Path
import shutil
import sys

FROZEN = getattr(sys, "frozen", False)
if not FROZEN:
  HERE = Path(__file__).resolve().parent
  sys.path[:0] = [str(HERE.parent.parent), str(HERE)]

import petapp  # noqa: E402

# 要在其他模組匯入之前改，標題和版本才分得出是哪一份
petapp.APP_NAME += " 實驗版"
petapp.VERSION += " 實驗 1"

from petapp import config as settings  # noqa: E402

DATA = Path(os.environ.get("XIAOYU_DATA") or Path(os.environ["APPDATA"], "AI_Desktop_Pet"))
settings.MODEL_DIR = str(DATA / "characters")  # 要在其他模組匯入之前改

import pet  # noqa: E402
from PyQt6.QtCore import QAbstractNativeEventFilter  # noqa: E402
from PyQt6.QtGui import QCursor  # noqa: E402
from PyQt6.QtWidgets import QApplication, QMenu, QMessageBox  # noqa: E402

from petapp.memory import ReminderStore  # noqa: E402
from petapp.pet_window import MENU_STYLE, PetWindow  # noqa: E402
from petapp.state import StateStore  # noqa: E402

import game  # noqa: E402
import setup_tools  # noqa: E402
import small_talk  # noqa: E402

EULA = "https://aka.ms/MinecraftEULA"


def backup() -> None:
  """實驗版會寫入平常的記憶，每天第一次執行前先留一份。"""
  folder = DATA / "實驗前備份" / date.today().isoformat()
  if folder.exists() or not (DATA / "character_data.json").exists():
    return
  folder.mkdir(parents=True)
  for name in ("character_data.json", "config.json", "reminders.json"):
    if (DATA / name).exists():
      shutil.copy2(DATA / name, folder / name)


def eula_accepted(parent=None) -> bool:
  path = game.HOME / "server" / "eula.txt"
  if path.exists() and "eula=true" in path.read_text(encoding="utf-8"):
    return True
  path.parent.mkdir(parents=True, exist_ok=True)
  answer = QMessageBox.question(
      parent, "Minecraft 使用條款",
      f"要打開遊戲世界，需要先同意 Minecraft 的使用條款：<br><a href='{EULA}'>{EULA}</a><br><br>你同意嗎？",
      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
  )
  if answer != QMessageBox.StandardButton.Yes:
    return False
  path.write_text("eula=true\n", encoding="utf-8")
  return True


class MicHotkey(QAbstractNativeEventFilter):
  """遊戲全螢幕時按不到桌寵的按鈕，所以用快速鍵開關麥克風。"""

  ID = 0x4D43  # 和正式版呼叫桌寵的快速鍵分開

  def __init__(self, callback):
    super().__init__()
    self._callback = callback
    QApplication.instance().installNativeEventFilter(self)
    register = ctypes.windll.user32.RegisterHotKey  # 被別的程式用掉的話，換下一個
    self.keys = next((f"Ctrl+Alt+{k}" for k in "VNT" if register(None, self.ID, 0x4000 | 0x0002 | 0x0001, ord(k))), "")

  def nativeEventFilter(self, event_type, message):
    if event_type == b"windows_generic_MSG":
      msg = wintypes.MSG.from_address(int(message))
      if msg.message == 0x0312 and msg.wParam == self.ID:
        self._callback()
        return True, 0
    return False, 0


class GamePetWindow(PetWindow):
  """「陪玩」按鈕改成可以選：看畫面點評，或進 Minecraft 一起玩。"""

  def __init__(self, brain):
    super().__init__(brain)
    self._setup = None
    self.companion_button.clicked.disconnect()
    self.companion_button.clicked.connect(self._choose_play)
    self.companion_button.setToolTip("看畫面點評，或進 Minecraft 一起玩")
    self.mic_hotkey = MicHotkey(self._toggle_mic)
    self.mic_button.setToolTip("打開後可以一直說話，再按一次關閉" + (f"（{self.mic_hotkey.keys}）" if self.mic_hotkey.keys else ""))
    brain.game_changed.connect(lambda _: self._show_playing())
    brain.companion_changed.connect(lambda _: self._show_playing())

  def _toggle_mic(self) -> None:
    if self.brain.mic:
      self.brain.close_mic()
    else:
      self._prepare("speech", self.brain.open_mic)
    self.mic_button.setChecked(bool(self.brain.mic))

  def _prepare(self, kind: str, start) -> None:
    """需要的東西都有了就直接開始，沒有就先問過再下載。"""
    if setup_tools.ready(kind):
      start()
      return
    if self._setup:
      self.brain.notice.emit("還在準備，等一下就好")
      return
    answer = QMessageBox.question(
        self, "準備一起玩", setup_tools.NEEDS[kind] + f"<br><br>會放在 {setup_tools.HOME}，不想玩時整個刪掉就好。要現在下載嗎？",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes,
    )
    if answer != QMessageBox.StandardButton.Yes:
      return
    setup = self._setup = setup_tools.Setup(kind)
    dialog = setup_tools.SetupDialog(setup)

    def finished():
      self._setup = None
      dialog.deleteLater()

    setup.finished.connect(finished)
    setup.succeeded.connect(start)
    setup.failed.connect(self.brain.failed)
    self.brain.launch(setup)
    dialog.show()

  def _show_playing(self) -> None:
    self.companion_button.setChecked(self.brain.companion_on or bool(self.brain.game))

  def _choose_play(self) -> None:
    self._show_playing()  # 按鈕的狀態看有沒有真的在玩，不看有沒有按過
    menu = QMenu(self)
    menu.setStyleSheet(MENU_STYLE)
    self._fill_play(menu)
    menu.exec(QCursor.pos())

  def _add_talk_menu(self, menu: QMenu) -> None:
    talk = self.brain.talk
    choices = QMenu("玩遊戲時的話量", self)
    choices.setStyleSheet(MENU_STYLE)
    for level, (label, _) in small_talk.LEVELS.items():
      action = choices.addAction(label, lambda level=level: talk.set_level(level))
      action.setCheckable(True)
      action.setChecked(level == talk.level)
    menu.addMenu(choices)

  def _fill_play(self, menu: QMenu) -> None:
    brain = self.brain
    if brain.game:
      menu.addAction("離開 Minecraft", brain.leave_game)
      menu.addAction("關閉麥克風" if brain.mic else "打開麥克風，一直聽我說話", self._toggle_mic)
      self._add_talk_menu(menu)
      menu.addAction("複製伺服器位址", lambda: QApplication.clipboard().setText(f"127.0.0.1:{game.PORT}"))
      return
    menu.addAction("進 Minecraft 一起玩（實驗）", self._enter)
    watching = brain.companion_on
    menu.addAction("停止看畫面點評" if watching else "看畫面點評", lambda: brain.set_companion(not watching))

  def _enter(self) -> None:
    if eula_accepted(self):
      self._prepare("minecraft", self.brain.enter_game)

  def _fill_menu(self, menu: QMenu) -> None:
    super()._fill_menu(menu)
    first = menu.actions()[0]
    play = QMenu("陪玩", menu)
    self._fill_play(play)
    menu.insertMenu(first, play)
    menu.insertSeparator(first)


def main(brain=game.GameBrain, window=GamePetWindow) -> int:
  backup()
  pet.StateStore = lambda: StateStore(str(DATA / "character_data.json"))
  pet.Config = lambda: settings.Config(str(DATA / "config.json"), str(DATA / "key.txt"))
  pet.Brain = lambda config, states: brain(config, ReminderStore(str(DATA / "reminders.json")), states)
  pet.PetWindow = window
  pet.refresh_autostart = lambda: None  # 開機啟動的是正式版，不要改成這一份
  return pet.main()


if __name__ == "__main__":
  sys.exit(main())
