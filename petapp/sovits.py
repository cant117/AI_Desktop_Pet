"""自動啟動使用者自己裝好的 GPT-SoVITS，閒置一陣子或關閉桌寵時一起關掉。

只會執行使用者指定（或在他的磁碟找到、顯示在畫面上）的整合包，不下載也不修改它。
"""

import ctypes
import os
import re
import socket
import subprocess
import sys
import threading
import time
from urllib.parse import urlparse

import psutil

from . import local_ai
from .errors import LLMError

SCRIPT = "api_v2.py"
PYTHON = os.path.join("runtime", "python.exe")
START_TIMEOUT = 180  # 第一次載入模型，硬碟慢的電腦要一兩分鐘
IDLE_SECONDS = 10 * 60
SEARCH_SECONDS = 2


# ----------------- 找到它裝在哪裡 -----------------
def resolve(folder: str) -> str:
  """回傳真正放著程式的那一層。解壓縮常常會多包一層同名的資料夾。"""
  if not folder:
    return ""
  for place in (folder, *_folders(folder)):
    if all(os.path.isfile(os.path.join(place, name)) for name in (SCRIPT, PYTHON)):
      return os.path.normpath(place)
  return ""


def _folders(parent: str) -> list:
  try:
    with os.scandir(parent) as entries:
      return [e.path for e in entries if e.is_dir()]
  except OSError:
    return []


def find() -> str:
  """在常見的位置找名字有 SoVITS 的資料夾，只看最外面兩層。"""
  deadline = time.monotonic() + SEARCH_SECONDS
  home = os.path.expanduser("~")
  cloud = os.environ.get("OneDrive") or home
  places = [d.mountpoint for d in psutil.disk_partitions() if "fixed" in d.opts]
  places += [os.path.join(base, name) for base in (home, cloud) for name in ("Desktop", "Downloads", "Documents")]
  outer = [f for place in places for f in _folders(place)]
  for folders in (outer, (inner for f in outer for inner in _folders(f))):
    for folder in folders:
      if time.monotonic() > deadline:
        return ""
      if "sovits" in os.path.basename(folder).lower() and (found := resolve(folder)):
        return found
  return ""


# ----------------- 啟動與關閉 -----------------
def _listening(url: str) -> bool:
  """只看連接埠。它念到一半時不會回應別的要求，但其實是開著的。"""
  address = urlparse(url)
  try:
    socket.create_connection((address.hostname, address.port or 80), timeout=1).close()
    return True
  except (OSError, ValueError):
    return False


class Runner:
  """可以從任何執行緒使用。"""

  def __init__(self):
    self._lock = threading.Lock()
    self._process = self._job = None
    self._folder = self._url = ""
    self._used = 0.0

  @property
  def running(self) -> bool:
    process = self._process
    return process is not None and process.poll() is None

  def ensure(self, folder: str, url: str) -> str:
    """回傳可以使用的網址。使用者自己開好的優先，沒有才在背景啟動。"""
    self._used = time.monotonic()
    with self._lock:
      if not (self.running and self._folder == folder):
        if _listening(url):
          return url
        if not folder:
          raise LLMError("GPT-SoVITS 還沒有啟動。到「語音」的「配音服務」選擇它的資料夾，之後就會自動啟動")
        if not resolve(folder):
          raise LLMError("找不到 GPT-SoVITS，資料夾可能搬走了。請到「語音」的「配音服務」重新選擇")
        self._start(folder)
    deadline = time.monotonic() + START_TIMEOUT
    while True:
      with self._lock:
        process, address = self._process, self._url
      if process is None:
        raise LLMError("GPT-SoVITS 已經關閉")
      if process.poll() is not None:
        raise LLMError("GPT-SoVITS 啟動失敗。請先雙擊它資料夾裡的 go-webui.bat，確認它自己可以使用")
      if _listening(address):
        self._used = time.monotonic()
        return address
      if time.monotonic() > deadline:
        self.stop()
        raise LLMError("GPT-SoVITS 太久沒有啟動完成，電腦的記憶體可能不夠")
      time.sleep(0.3)

  def _start(self, folder: str) -> None:
    self._stop()
    with socket.socket() as s:  # 不用預設的連接埠，才不會撞到使用者自己開的
      s.bind(("127.0.0.1", 0))
      port = s.getsockname()[1]
    runtime = os.path.join(folder, "runtime")
    environment = {k: v for k, v in os.environ.items() if not re.match(r"_PYI|_MEIPASS|PYTHON", k)}
    environment["PATH"] = os.pathsep.join([runtime, environment.get("PATH", "")])
    # utf8：它會把文字印出來，繁體中文的 Windows 遇到日文或簡體字就會出錯，沒有聲音
    arguments = [os.path.join(folder, PYTHON), "-X", "utf8", "-I", SCRIPT, "-a", "127.0.0.1", "-p", str(port)]
    kernel32 = ctypes.WinDLL("kernel32")
    frozen = getattr(sys, "_MEIPASS", None)
    if frozen:
      kernel32.SetDllDirectoryW(None)  # 不然它會載入到桌寵的元件
    try:
      self._process = subprocess.Popen(
          arguments, cwd=folder, env=environment,
          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
          creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS,
      )
    except OSError as e:
      raise LLMError("GPT-SoVITS 無法執行，可能被防毒軟體擋住了") from e
    finally:
      if frozen:
        kernel32.SetDllDirectoryW(ctypes.c_wchar_p(frozen))
    self._job = local_ai.tie_to_this_process(self._process)
    self._folder, self._url = folder, f"http://127.0.0.1:{port}"

  def _stop(self) -> None:
    process, self._process = self._process, None
    if process and process.poll() is None:
      process.kill()
      process.wait(5)
    if self._job:
      local_ai.close_job(self._job)
      self._job = None

  def stop(self) -> None:
    with self._lock:
      self._stop()

  def stop_if_idle(self) -> None:
    if self.running and time.monotonic() - self._used > IDLE_SECONDS:
      self.stop()


runner = Runner()
