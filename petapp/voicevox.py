"""VOICEVOX：使用者自己安裝的免費日文配音軟體。找到就自動啟動，閒置一陣子或關閉桌寵時一起關掉。

只會執行使用者裝好的（或在他的磁碟找到、顯示在畫面上）那一份，不下載也不修改它。
角色都是聲優錄音後授權使用的，規定要標示「VOICEVOX:角色名」。
"""

import ctypes
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import zipfile

import psutil
import requests

from . import local_ai
from .errors import Cancelled, LLMError

PREFIX = "voicevox:"  # 聲音設定以此開頭時，代表用 VOICEVOX 的角色，後面接 style id
# 使用者試聽後挑的角色：style id -> (選單上的名字, 規定的標示, 聲音模型檔)
CHARACTERS = {
    8: ("春日部つむぎ（開朗）", "VOICEVOX:春日部つむぎ", "0.vvm"),
    0: ("四国めたん（甜美）", "VOICEVOX:四国めたん", "0.vvm"),
    10: ("雨晴はう（溫柔）", "VOICEVOX:雨晴はう", "0.vvm"),
    24: ("WhiteCUL（開心）", "VOICEVOX:WhiteCUL", "8.vvm"),
    46: ("小夜／SAYO（貓耳）", "VOICEVOX:小夜/SAYO", "15.vvm"),
}
# 一鍵安裝只留這幾個角色的模型（一個約 60 MB，全部 27 個有 1.6 GB），
# 也不要角色圖片和示範錄音（330 MB，只有 VOICEVOX 的編輯器會用到）。實測 2.2 GB 變 375 MB
MODELS = {model for _, _, model in CHARACTERS.values()}
EDITOR_ONLY = ("portrait.png", "icons", "voice_samples")
SERVICE = {  # 像本機配音一樣內建，不用新增服務
    "id": "voicevox", "name": "VOICEVOX", "kind": "voicevox", "base_url": "", "model": "", "api_key": "",
}
ENGINE = os.path.join("vv-engine", "run.exe")
USUAL_URL = "http://127.0.0.1:50021"  # 使用者自己打開 VOICEVOX 時用的網址
INTONATION = 1.15  # 語調起伏大一點比較活潑，試聽時使用者選的就是這個
START_TIMEOUT = 120
IDLE_SECONDS = 5 * 60  # 念一個角色約用 300～400 MB，沒在用就早點還給電腦
SEARCH_SECONDS = 2
DOWNLOAD_PAGE = "https://voicevox.hiroshiba.jp/"
TERMS_PAGE = "https://voicevox.hiroshiba.jp/term/"
# 一鍵安裝：官方 GitHub 固定版本，下載後核對雜湊。只取配音引擎（vv-engine），不要編輯器
FOLDER = os.path.join(os.path.dirname(local_ai.BRAIN_DIR), "voicevox")
ARCHIVE = local_ai.Download(
    "voicevox-windows-cpu-0.26.3.zip",
    "https://github.com/VOICEVOX/voicevox/releases/download/0.26.3/voicevox-windows-cpu-0.26.3.zip",
    2127668771,
    "e27c78f03fc1492a30f9e667074c969e0437a5404cb832cb660726617e4b1311",
)
INSIDE = "VOICEVOX/vv-engine/"
UNPACKED = 400 * 2**20


def role(style: int) -> str:
  return f"{PREFIX}{style}"


def style_of(role_name: str):
  """聲音設定是 VOICEVOX 的角色就回傳 style id，不是回傳 None。"""
  if not role_name.startswith(PREFIX):
    return None
  try:
    style = int(role_name[len(PREFIX):])
  except ValueError:
    return None
  return style if style in CHARACTERS else None


def credit(style: int) -> str:
  return CHARACTERS[style][1]


# ----------------- 找到它裝在哪裡 -----------------
def resolve(folder: str) -> str:
  """回傳 VOICEVOX 的資料夾（裡面有 vv-engine\\run.exe 的那層）。解壓縮常常會多包一層。"""
  if not folder:
    return ""
  for place in (folder, *_folders(folder)):
    if os.path.isfile(os.path.join(place, ENGINE)):
      return os.path.normpath(place)
  return ""


def _folders(parent: str) -> list:
  try:
    with os.scandir(parent) as entries:
      return [e.path for e in entries if e.is_dir()]
  except OSError:
    return []


# ----------------- 一鍵安裝 -----------------
def installed() -> bool:
  """解壓縮完才會改成正式名稱，所以存在就代表完整。"""
  return os.path.isfile(os.path.join(FOLDER, ENGINE))


def download_size() -> int:
  part = os.path.join(FOLDER, ARCHIVE.name + ".part")
  return max(0, ARCHIVE.size - (os.path.getsize(part) if os.path.exists(part) else 0))


def install(progress=lambda done, total: None, cancelled=lambda: False) -> None:
  """下載、核對、只解出配音引擎。中斷後再執行會從上次的地方繼續。"""
  if installed():
    return
  os.makedirs(FOLDER, exist_ok=True)
  part = os.path.join(FOLDER, ARCHIVE.name + ".part")
  left = download_size() + UNPACKED + 200 * 2**20
  free = shutil.disk_usage(FOLDER).free
  if free < left:
    raise LLMError(f"硬碟空間不夠，還需要 {(left - free) / 1e9:.1f} GB")
  local_ai.download(ARCHIVE, part, lambda done: progress(done, ARCHIVE.size), cancelled)
  _unpack(part, cancelled)
  os.remove(part)
  runner.forget()


def _needed(name: str) -> bool:
  """name 是 vv-engine 裡的相對路徑。"""
  parts = name.split("/")
  if parts[0] == "model" and name.endswith(".vvm"):
    return parts[-1] in MODELS
  if parts[:2] == ["resources", "character_info"] and len(parts) > 3:
    return parts[3] not in EDITOR_ONLY  # 每個角色的 metas.json、policy.md 要留著，不然它打不開
  return True


def _unpack(archive: str, cancelled) -> None:
  target = os.path.join(FOLDER, "vv-engine")
  temp = target + ".tmp"
  for folder in (temp, target):
    shutil.rmtree(folder, ignore_errors=True)
  root = os.path.realpath(temp)
  try:
    with zipfile.ZipFile(archive) as packed:
      for item in packed.infolist():
        if not item.filename.startswith(INSIDE) or item.is_dir() or not _needed(item.filename[len(INSIDE):]):
          continue
        path = os.path.realpath(os.path.join(temp, item.filename[len(INSIDE):]))
        if not path.startswith(root + os.sep):  # 不讓檔名跳出資料夾
          raise LLMError("下載的檔案內容不正確，請再下載一次")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with packed.open(item) as source, open(path, "wb") as output:
          while block := source.read(1 << 20):
            if cancelled():
              raise Cancelled()
            output.write(block)
    os.replace(temp, target)
  finally:
    shutil.rmtree(temp, ignore_errors=True)


def remove() -> None:
  runner.stop()
  shutil.rmtree(FOLDER, ignore_errors=True)
  runner.forget()


def find() -> str:
  """先看一鍵安裝和安裝檔預設的位置，再看常見位置最外面兩層名字有 VOICEVOX 的資料夾。"""
  usual = [
      FOLDER,
      os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "VOICEVOX"),
      os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "VOICEVOX"),
  ]
  for folder in usual:
    if found := resolve(folder):
      return found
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
      if "voicevox" in os.path.basename(folder).lower() and (found := resolve(folder)):
        return found
  return ""


# ----------------- 啟動與關閉 -----------------
def _ready(url: str) -> bool:
  try:
    return requests.get(url + "/version", timeout=1).status_code == 200
  except requests.RequestException:
    return False


class Runner:
  """可以從任何執行緒使用。"""

  def __init__(self):
    self._lock = threading.Lock()
    self._process = self._job = None
    self._url = ""
    self._model = ""  # 目前載入的聲音模型檔
    self._found = None  # 找過的位置，None 代表還沒找
    self._searched = 0.0
    self._used = 0.0

  @property
  def running(self) -> bool:
    process = self._process
    return process is not None and process.poll() is None

  def folder(self, chosen: str = "") -> str:
    """使用者選的資料夾優先，沒有就自己找（只找一次）。"""
    if chosen:
      return resolve(chosen)
    # 沒找到的話隔一分鐘再找，使用者可能剛自己裝好；找一次最多兩秒，不能每句都找
    stale = not self._found and time.monotonic() - self._searched > 60
    if self._found is None or stale or (self._found and not resolve(self._found)):
      self._found, self._searched = find(), time.monotonic()
    return self._found

  def forget(self) -> None:
    """使用者剛裝好或換了資料夾，下次重新找。"""
    self._found = None

  def ensure(self, chosen: str = "", model: str = "") -> str:
    """回傳可以使用的網址。使用者自己開著的 VOICEVOX 優先，沒有才在背景啟動。
    model 是這次要用的聲音模型檔。它沒辦法卸下用過的角色，換到別的模型檔時重新啟動，記憶體才不會越用越多。"""
    self._used = time.monotonic()
    with self._lock:
      if self.running and model and self._model and model != self._model:
        self._stop()
      if not self.running:
        if _ready(USUAL_URL):
          return USUAL_URL
        folder = self.folder(chosen)
        if not folder:
          raise LLMError("找不到 VOICEVOX。請先到官網免費下載安裝，裝好就會自動找到；裝在別的地方的話，到「語音」選擇它的資料夾")
        self._start(folder)
    deadline = time.monotonic() + START_TIMEOUT
    while True:
      with self._lock:
        process, address = self._process, self._url
      if process is None:
        raise LLMError("VOICEVOX 已經關閉")
      if process.poll() is not None:
        raise LLMError("VOICEVOX 啟動失敗。請先自己打開 VOICEVOX，確認它可以使用")
      if _ready(address):
        self._used = time.monotonic()
        self._model = model or self._model
        return address
      if time.monotonic() > deadline:
        self.stop()
        raise LLMError("VOICEVOX 太久沒有啟動完成，電腦的記憶體可能不夠")
      time.sleep(0.3)

  def _start(self, folder: str) -> None:
    self._stop()
    with socket.socket() as s:  # 不用它預設的連接埠，才不會撞到使用者自己打開的
      s.bind(("127.0.0.1", 0))
      port = s.getsockname()[1]
    threads = max(2, min(4, (os.cpu_count() or 4) // 2))
    arguments = [os.path.join(folder, ENGINE), "--host", "127.0.0.1", "--port", str(port),
                 "--cpu_num_threads", str(threads)]
    # 它也是打包過的程式，不能沿用桌寵的環境，否則會載入到桌寵的元件
    environment = {k: v for k, v in os.environ.items() if not k.startswith(("_PYI", "_MEIPASS"))}
    environment["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    kernel32 = ctypes.WinDLL("kernel32")
    frozen = getattr(sys, "_MEIPASS", None)
    if frozen:
      kernel32.SetDllDirectoryW(None)
    try:
      self._process = subprocess.Popen(
          arguments, cwd=os.path.dirname(arguments[0]), env=environment,
          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
          creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS,
      )
    except OSError as e:
      raise LLMError("VOICEVOX 無法執行，可能被防毒軟體擋住了") from e
    finally:
      if frozen:
        kernel32.SetDllDirectoryW(ctypes.c_wchar_p(frozen))
    self._job = local_ai.tie_to_this_process(self._process)
    self._url = f"http://127.0.0.1:{port}"

  def _stop(self) -> None:
    self._model = ""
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


def prepare(style: int, chosen: str = "") -> None:
  """先啟動 VOICEVOX 並載入這個角色的聲音，第一句才不用多等。出錯時丟出 LLMError。"""
  url = runner.ensure(chosen, CHARACTERS[style][2])
  try:
    requests.post(f"{url}/initialize_speaker", params={"speaker": style, "skip_reinit": "true"}, timeout=120)
  except requests.RequestException as e:
    raise LLMError("VOICEVOX 準備失敗") from e


def synthesize(style: int, text: str, speed: float, chosen: str = "") -> bytes:
  """念一句日文，回傳 wav。出錯時丟出 LLMError，訊息可以直接給使用者看。"""
  url = runner.ensure(chosen, CHARACTERS[style][2])
  try:
    query = requests.post(f"{url}/audio_query", params={"text": text, "speaker": style}, timeout=60)
    query.raise_for_status()
    body = query.json()
    body.update(speedScale=round(max(0.5, min(2.0, speed)), 2), intonationScale=INTONATION)
    audio = requests.post(f"{url}/synthesis", params={"speaker": style}, json=body, timeout=120)
    audio.raise_for_status()
  except (requests.RequestException, ValueError) as e:
    raise LLMError("VOICEVOX 配音失敗，下一句會再試一次") from e
  return audio.content
