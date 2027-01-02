"""Windows 整合：閒置時間、全域快捷鍵、開機自動啟動。"""

import ctypes
from ctypes import wintypes
import os
import sys
import winreg

from PyQt6.QtCore import QAbstractNativeEventFilter

from .config import PROJECT_DIR

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "AI_Desktop_Pet"
MUTEX_NAME = "XiaoyuDiary_Running"  # 和 installer/setup.iss 的 AppMutex 相同
WM_HOTKEY = 0x0312
HOTKEY_ID = 0x4150
MIC_HOTKEY_ID = 0x4151
MODIFIERS = {"ALT": 0x1, "CTRL": 0x2, "SHIFT": 0x4, "META": 0x8}
MOD_NOREPEAT = 0x4000


class _LastInput(ctypes.Structure):
  _fields_ = [("size", wintypes.UINT), ("time", wintypes.DWORD)]


def idle_seconds() -> float:
  """距離上次使用鍵盤或滑鼠經過幾秒。"""
  info = _LastInput(ctypes.sizeof(_LastInput), 0)
  if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
    return 0.0
  elapsed = (ctypes.windll.kernel32.GetTickCount() - info.time) & 0xFFFFFFFF
  return elapsed / 1000


def is_fullscreen() -> bool:
  """主人是不是正在全螢幕玩遊戲、看影片或簡報，或是電腦鎖住了。"""
  state = ctypes.c_int()
  if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state)) != 0:
    return False
  return state.value in (1, 2, 3, 4)


# ----------------- 全域快捷鍵 -----------------
def parse_hotkey(text: str):
  """把 "Ctrl+Alt+P" 轉成 (修飾鍵, 虛擬鍵碼)，不支援的組合回傳 None。"""
  parts = [p.strip().upper() for p in text.split("+") if p.strip()]
  if len(parts) < 2 or any(p not in MODIFIERS for p in parts[:-1]):
    return None
  modifiers = 0
  for part in parts[:-1]:
    modifiers |= MODIFIERS[part]
  if modifiers in (0, MODIFIERS["SHIFT"]):
    return None  # 只按 Shift 會搶走正常打字
  key = parts[-1]
  if len(key) == 1 and key.isascii() and key.isalnum():
    return modifiers, ord(key)
  if key == "SPACE":
    return modifiers, 0x20
  if key[0] == "F" and key[1:].isdigit() and 1 <= int(key[1:]) <= 12:
    return modifiers, 0x6F + int(key[1:])
  return None


class GlobalHotkey(QAbstractNativeEventFilter):

  def __init__(self, app, callback, hotkey_id: int = HOTKEY_ID):
    super().__init__()
    self._id = hotkey_id
    self._app = app
    self._callback = callback
    self._active = False
    app.installNativeEventFilter(self)

  def set_keys(self, text: str) -> bool:
    """傳入空字串代表停用。回傳是否註冊成功。"""
    self._unregister()
    if not text:
      return True
    parsed = parse_hotkey(text)
    if parsed is None:
      return False
    self._active = bool(
        ctypes.windll.user32.RegisterHotKey(
            None, self._id, parsed[0] | MOD_NOREPEAT, parsed[1]
        )
    )
    return self._active

  def _unregister(self):
    if self._active:
      ctypes.windll.user32.UnregisterHotKey(None, self._id)
      self._active = False

  def close(self):
    self._unregister()
    self._app.removeNativeEventFilter(self)

  def nativeEventFilter(self, event_type, message):
    if event_type == b"windows_generic_MSG":
      msg = wintypes.MSG.from_address(int(message))
      if msg.message == WM_HOTKEY and msg.wParam == self._id:
        self._callback()
        return True, 0
    return False, 0


def announce_running() -> None:
  """讓安裝檔知道程式正在執行。程式結束時 Windows 會自動收回。"""
  ctypes.windll.kernel32.CreateMutexW(None, False, MUTEX_NAME)


# ----------------- 開機自動啟動 -----------------
def autostart_command() -> str:
  if getattr(sys, "frozen", False):
    return f'"{sys.executable}"'
  python = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
  if not os.path.exists(python):
    python = sys.executable
  return f'"{python}" "{os.path.join(PROJECT_DIR, "pet.py")}"'


def autostart_enabled() -> bool:
  try:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
      return winreg.QueryValueEx(key, RUN_NAME)[0] == autostart_command()
  except OSError:
    return False


def refresh_autostart() -> None:
  """程式換了位置或檔名時，讓已經開啟的開機啟動指向現在這一份。"""
  try:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
      winreg.QueryValueEx(key, RUN_NAME)
  except OSError:
    return  # 沒有開啟，就維持關閉
  if not autostart_enabled():
    set_autostart(True)


def set_autostart(enabled: bool) -> None:
  with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
    if enabled:
      winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, autostart_command())
    else:
      try:
        winreg.DeleteValue(key, RUN_NAME)
      except FileNotFoundError:
        pass
