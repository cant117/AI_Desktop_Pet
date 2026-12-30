"""曉妤日記執行入口。

執行：python pet.py
"""

import os
import sys
import tempfile

# 一定要在建立 QApplication 之前匯入 QtWebEngine
from PyQt6.QtWebEngineWidgets import QWebEngineView  # noqa: F401
from PyQt6.QtCore import QLockFile, QTimer
from PyQt6.QtWidgets import QApplication, QMessageBox

from petapp import APP_NAME, local_ai
from petapp.brain import Brain
from petapp.config import Config
from petapp.panel import ControlPanel
from petapp.pet_window import PetWindow
from petapp.state import StateStore
from petapp.system import GlobalHotkey, announce_running, refresh_autostart


def open_states() -> StateStore | None:
  states = StateStore()
  if not states.needs_recovery:
    return states
  if states.recovery_data() is None:
    raise OSError("記憶檔 character_data.json 讀取失敗，也找不到完整備份。\n"
                  "已停止啟動以保留原檔，請確認檔案同步完成，或在程式關閉時從自己的備份還原。")
  answer = QMessageBox.question(
      None, "復原角色記憶",
      "找不到記憶主檔或內容不完整。要使用本機備份復原所有角色嗎？\n\n"
      "備份可能缺少最近的變更。若原檔還在，會另存一份再復原。\n選「否」會結束程式，不會改動檔案。",
      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
  )
  if answer != QMessageBox.StandardButton.Yes:
    return None
  original = states.recover()
  if original:
    QMessageBox.information(None, "已復原記憶", f"原檔保存在下列位置，可能含私人內容，請勿公開。\n{original}")
  return states


def main() -> int:
  # 模型貼圖是本機檔案，WebGL 需要這個參數才能讀取
  app = QApplication(sys.argv + ["--allow-file-access-from-files"])
  app.setApplicationName(APP_NAME)
  app.setStyle("Fusion")
  app.setQuitOnLastWindowClosed(False)

  lock = QLockFile(os.path.join(tempfile.gettempdir(), "ai_pet.lock"))
  if not lock.tryLock(100):
    QMessageBox.information(None, APP_NAME, "已經在執行了，請看看桌面或系統匣。")
    return 0
  announce_running()

  if getattr(sys, "frozen", False):
    refresh_autostart()
  try:
    states = open_states()
    if states is None:
      return 0
    config = Config()
  except OSError as exc:
    QMessageBox.critical(None, APP_NAME, str(exc))
    return 1
  brain = Brain(config, states=states)
  pet = PetWindow(brain)
  hotkey = GlobalHotkey(app, pet.summon)

  def apply_hotkey() -> bool:
    keys = config["hotkey"]
    return hotkey.set_keys(keys["keys"] if keys["enabled"] else "")

  panel = ControlPanel(brain, pet.reset_position, apply_hotkey)
  panel.pages["look"].update_hotkey()
  pet.file_dropped.connect(panel.confirm_file)
  pet.panel_requested.connect(panel.open)
  brain.setup_needed.connect(lambda: panel.open("api"))
  pet.show()
  brain.watch_updates()
  if config.can_chat():
    local_ai.clear_download_request()
    brain.warm_up()
  elif local_ai.download_requested():
    QTimer.singleShot(800, panel.start_brain)
  else:
    QTimer.singleShot(800, panel.welcome)

  code = app.exec()
  panel.flush()
  hotkey.close()
  pet.tray.hide()
  stopped = brain.close()
  lock.unlock()
  if not stopped:
    # 麥克風等工作無法立即中斷；設定已存檔，直接結束以免卡住或閃退
    os._exit(code)
  return code


if __name__ == "__main__":
  sys.exit(main())
