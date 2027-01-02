"""曉妤日記執行入口。

執行：python pet.py
"""

from datetime import datetime
import os
import subprocess
import sys
import tempfile
import traceback

# 一定要在建立 QApplication 之前匯入 QtWebEngine
from PyQt6.QtWebEngineWidgets import QWebEngineView  # noqa: F401
from PyQt6.QtCore import QLockFile, QTimer
from PyQt6.QtWidgets import QApplication, QMessageBox

from petapp import APP_NAME, VERSION, backup, local_ai
from petapp.brain import Brain
from petapp.config import DATA_DIR, Config
from petapp.panel import ControlPanel, FitToScreen
from petapp.pet_window import PetWindow
from petapp.state import StateStore
from petapp.system import MIC_HOTKEY_ID, GlobalHotkey, announce_running, autostart_command, refresh_autostart


ERROR_LOG = os.path.join(DATA_DIR, "錯誤紀錄.txt")
ERROR_LOG_BYTES = 500_000


def keep_running_on_errors(notify) -> None:
  """PyQt6 遇到沒處理到的錯誤會直接關掉程式，什麼都不說。改成記進錯誤紀錄，程式繼續執行。
  notify() 在每次開啟後第一次出錯時提醒一次。"""
  told = []

  def hook(kind, value, tb):
    if issubclass(kind, KeyboardInterrupt):
      sys.__excepthook__(kind, value, tb)
      return
    text = "".join(traceback.format_exception(kind, value, tb))
    if sys.__stderr__:
      print(text, file=sys.__stderr__)
    try:
      if os.path.getsize(ERROR_LOG) > ERROR_LOG_BYTES:
        os.replace(ERROR_LOG, ERROR_LOG + ".old")
    except OSError:
      pass
    try:
      with open(ERROR_LOG, "a", encoding="utf-8") as file:
        file.write(f"==== {datetime.now():%Y-%m-%d %H:%M:%S} v{VERSION}\n{text}\n")
    except OSError:
      pass
    if not told:
      told.append(True)
      try:
        notify()
      except Exception:
        pass

  sys.excepthook = hook


def tell_when_free(brain: Brain, text: str, tries: int = 30) -> None:
  """等開場白說完再講，才不會把它蓋掉。最多等一分鐘。"""
  def check(left=tries):
    if left and (brain.is_thinking or brain.speech.busy):
      QTimer.singleShot(2000, lambda: check(left - 1))
    else:
      brain.notice.emit(text)
  QTimer.singleShot(3000, check)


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


def finish_restore(path: str) -> None:
  """程式的東西都存好、停下來之後才還原，再重新打開。"""
  try:
    before = backup.restore(path)
  except (backup.BackupError, OSError) as exc:
    QMessageBox.critical(None, APP_NAME, f"還原失敗，原本的資料沒有改動。\n\n{exc}")
  else:
    text = f"還原好了。原本的資料留在：\n{before}"
    missing = backup.missing_keys()
    if missing:
      text += "\n\n這些服務要重新貼上金鑰：" + "、".join(missing) + "\n到控制面板的「API 連線」或「語音」設定。"
    QMessageBox.information(None, APP_NAME, text)
  # 打包版要清掉自己的環境變數，新開的才會是獨立的程式
  env = {k: v for k, v in os.environ.items() if not k.startswith("_PYI")}
  env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
  subprocess.Popen(autostart_command(), env=env, close_fds=True)


def main() -> int:
  # 模型貼圖是本機檔案，WebGL 需要這個參數才能讀取
  app = QApplication(sys.argv + ["--allow-file-access-from-files"])
  app.setApplicationName(APP_NAME)
  app.setStyle("Fusion")
  app.setQuitOnLastWindowClosed(False)
  fitter = FitToScreen(app)  # 小螢幕或放大縮放時，視窗不要超出螢幕
  app.installEventFilter(fitter)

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
  keep_running_on_errors(lambda: brain.failed.emit(f"剛剛出了一點小問題，已經記在「{ERROR_LOG}」，程式會繼續執行"))
  pet = PetWindow(brain)
  hotkeys = {"hotkey": GlobalHotkey(app, pet.summon), "mic_hotkey": GlobalHotkey(app, pet.press_mic, MIC_HOTKEY_ID)}

  def apply_hotkey(name: str = "hotkey") -> bool:
    keys = config[name]
    return hotkeys[name].set_keys(keys["keys"] if keys["enabled"] else "")

  panel = ControlPanel(brain, pet.reset_position, apply_hotkey)
  moved = panel.pages["look"].fix_hotkeys()
  panel.pages["look"].update_hotkeys()
  if moved:
    tell_when_free(brain, "；".join(moved) + "。想換的話到「外觀與啟動」。")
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
  for hotkey in hotkeys.values():
    hotkey.close()
  pet.tray.hide()
  stopped = brain.close()
  lock.unlock()
  if brain.restore_from:
    finish_restore(brain.restore_from)
  if not stopped:
    # 麥克風等工作無法立即中斷；設定已存檔，直接結束以免卡住或閃退
    os._exit(code)
  return code


if __name__ == "__main__":
  sys.exit(main())
