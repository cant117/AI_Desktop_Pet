"""內建大腦：下載小型 AI 模型，在使用者自己的電腦上執行。

執行程式是 llama.cpp（MIT），只聽 127.0.0.1，而且每次啟動都換一把臨時金鑰，
所以其他電腦連不進來，瀏覽器裡的網頁也不能偷用。
"""

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import hashlib
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import zipfile

import psutil
import requests

from .errors import Cancelled, LLMError

PROVIDER = "builtin"
# 檔案很大，不放在會被 OneDrive 或漫遊設定檔同步的資料夾
BRAIN_DIR = os.path.join(
    os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "AI_Desktop_Pet", "brain"
)
VOICE_DIR = os.path.join(os.path.dirname(BRAIN_DIR), "voice")  # 本機配音，見 local_voice.py
# 安裝時勾了「自動下載內建大腦」會留下這個記號，下載完或使用者取消才移除
DOWNLOAD_FLAG = os.path.join(os.path.dirname(BRAIN_DIR), "download_brain")
IDLE_SECONDS = 15 * 60  # 這麼久沒用就關掉模型，把記憶體還給電腦
START_TIMEOUT = 180
CHUNK = 1 << 20
_engine_lock = threading.Lock()
GPU_NAMES = re.compile(r"NVIDIA|Radeon RX|\bArc\b", re.IGNORECASE)


@dataclass(frozen=True)
class Download:
  name: str
  url: str
  size: int
  sha256: str


@dataclass(frozen=True)
class Model:
  label: str
  file: Download
  memory: int  # 建議的電腦記憶體（GB）
  gpu_memory: int  # 用顯示卡執行需要的可用記憶體（MB）
  note: str


# 網址都固定在特定版本，下載後核對雜湊，內容不同就不使用
ENGINE = Download(
    "engine-b13710",
    "https://github.com/ggml-org/llama.cpp/releases/download/b13710/llama-b13710-bin-win-vulkan-x64.zip",
    31191983,
    "0fc304dd213c509effb10065311497023d1e708f69e0a7aee3a666812d4fd0e4",
)
MODELS = {
    "qwen3.5-4b": Model(
        "Qwen3.5 4B（建議，角色感最好）",
        Download(
            "Qwen3.5-4B-Q4_K_M.gguf",
            "https://huggingface.co/unsloth/Qwen3.5-4B-GGUF/resolve/e87f176479d0855a907a41277aca2f8ee7a09523/Qwen3.5-4B-Q4_K_M.gguf",
            2740937888,
            "00fe7986ff5f6b463e62455821146049db6f9313603938a70800d1fb69ef11a4",
        ),
        16,
        4500,
        "會傲嬌、會害羞，也比較會用工具。使用時約需要 4～6 GB 記憶體。",
    ),
    "gemma-4-e2b": Model(
        "Gemma 4 E2B（快速版，較省資源）",
        Download(
            "gemma-4-E2B_q4_0-it.gguf",
            "https://huggingface.co/google/gemma-4-E2B-it-qat-q4_0-gguf/resolve/675cff42a74c774d6cb76f76d8eacb49b48c9b93/gemma-4-E2B_q4_0-it.gguf",
            3349516256,
            "fa401b55b07ee70a54c6dae3903c783a6e65064312529ea57175cb5f8dec6634",
        ),
        8,
        4500,
        "回覆速度約是兩倍，語氣比較客氣。使用時約需要 2～3 GB 記憶體。",
    ),
}


def is_builtin(profile) -> bool:
  return bool(profile) and profile.get("provider") == PROVIDER


def memory_gb() -> float:
  return psutil.virtual_memory().total / 2**30


def recommended() -> str:
  """電腦記憶體不大時，改推薦比較省的模型。"""
  return "qwen3.5-4b" if memory_gb() > 12 else "gemma-4-e2b"


def download_requested() -> bool:
  return os.path.isfile(DOWNLOAD_FLAG)


def clear_download_request() -> None:
  try:
    os.remove(DOWNLOAD_FLAG)
  except OSError:
    pass


# ----------------- 檔案 -----------------
def _path(name: str) -> str:
  return os.path.join(BRAIN_DIR, name)


def engine_exe() -> str:
  return os.path.join(_path(ENGINE.name), "llama-server.exe")


def installed(model: str) -> bool:
  """檔案在核對過雜湊之後才會改成正式名稱，所以存在就代表完整。"""
  return (
      model in MODELS
      and os.path.isfile(engine_exe())
      and os.path.isfile(_path(MODELS[model].file.name))
  )


def _missing(model: str) -> list:
  files = []
  if not os.path.isfile(engine_exe()):
    files.append(ENGINE)
  if not os.path.isfile(_path(MODELS[model].file.name)):
    files.append(MODELS[model].file)
  return files


def _have(file: Download) -> int:
  try:
    return os.path.getsize(_path(file.name + ".part"))
  except OSError:
    return 0


def download_size(model: str) -> int:
  """還要下載多少位元組。"""
  return sum(max(0, f.size - _have(f)) for f in _missing(model))


def install(model: str, progress=lambda done, total: None, cancelled=lambda: False) -> None:
  """下載並核對模型與執行程式。中斷後再執行會從上次的地方繼續。"""
  install_files(_missing(model), BRAIN_DIR, progress, cancelled)


def install_files(files: list, folder: str, progress, cancelled) -> None:
  """模型放在 folder，執行程式固定放在大腦的資料夾，由大腦和本機配音共用。"""
  os.makedirs(folder, exist_ok=True)
  left = 500 * 2**20
  for file in files:
    part = os.path.join(BRAIN_DIR if file is ENGINE else folder, file.name + ".part")
    left += file.size - (os.path.getsize(part) if os.path.exists(part) else 0)
  free = shutil.disk_usage(folder).free
  if free < left:
    raise LLMError(f"硬碟空間不夠，還需要 {(left - free) / 1e9:.1f} GB")
  total, before = sum(f.size for f in files), 0
  for file in files:
    report = lambda done, base=before: progress(base + done, total)
    if file is ENGINE:
      _install_engine(report, cancelled)
    else:
      path = os.path.join(folder, file.name)
      download(file, path + ".part", report, cancelled)
      os.replace(path + ".part", path)
    before += file.size


def _install_engine(progress, cancelled) -> None:
  while not _engine_lock.acquire(timeout=0.2):  # 大腦和配音同時下載時，只抓一份
    if cancelled():
      raise Cancelled()
  try:
    if not os.path.isfile(engine_exe()):
      os.makedirs(BRAIN_DIR, exist_ok=True)
      part = _path(ENGINE.name + ".part")
      download(ENGINE, part, progress, cancelled)
      _unpack(part)
      os.remove(part)
  finally:
    _engine_lock.release()


def download(file: Download, part: str, progress, cancelled) -> None:
  """下載到 part 並核對雜湊，中斷過的話會接著下載。"""
  _fetch(file, part, progress, cancelled)
  if _sha256(part, cancelled) != file.sha256:
    os.remove(part)
    raise LLMError("下載的檔案內容不正確，已經刪除，請再下載一次")


def _fetch(file: Download, part: str, progress, cancelled) -> None:
  failures = 0
  while (done := os.path.getsize(part) if os.path.exists(part) else 0) != file.size:
    if done > file.size:
      os.remove(part)
      continue
    try:
      with requests.get(
          file.url,
          headers={"Range": f"bytes={done}-"} if done else {},
          stream=True,
          timeout=(10, 30),
      ) as response:
        if response.status_code not in (200, 206):
          raise LLMError(f"下載失敗（{response.status_code}），請稍後再試")
        resumed = response.status_code == 206
        done = done if resumed else 0
        with open(part, "ab" if resumed else "wb") as output:
          for block in response.iter_content(CHUNK):
            if cancelled():
              raise Cancelled()
            output.write(block)
            done += len(block)
            failures = 0
            progress(done)
    except requests.exceptions.RequestException as e:
      failures += 1
      if failures > 5:
        raise LLMError("下載中斷了，請檢查網路。再按一次下載會從中斷的地方繼續") from e
      for _ in range(failures * 10):
        if cancelled():
          raise Cancelled() from e
        time.sleep(0.2)


def _sha256(path: str, cancelled) -> str:
  digest = hashlib.sha256()
  with open(path, "rb") as f:
    while block := f.read(CHUNK * 4):
      if cancelled():
        raise Cancelled()
      digest.update(block)
  return digest.hexdigest()


def _unpack(archive: str) -> None:
  """只取需要的檔案。先解到暫時的資料夾，完成後才改名。"""
  target = _path(ENGINE.name)
  temp = target + ".tmp"
  shutil.rmtree(temp, ignore_errors=True)
  shutil.rmtree(target, ignore_errors=True)
  os.makedirs(temp)
  with zipfile.ZipFile(archive) as z:
    for item in z.namelist():
      name = os.path.basename(item)
      if name.lower().endswith(".dll") or name == "llama-server.exe" or "LICENSE" in name:
        with z.open(item) as source, open(os.path.join(temp, name), "wb") as output:
          shutil.copyfileobj(source, output)
  os.replace(temp, target)


def remove(model: str) -> None:
  """刪除模型。沒有其他東西要用時，執行程式也一起刪除。"""
  server.stop()
  name = MODELS[model].file.name
  for path in (_path(name), _path(name + ".part")):
    if os.path.exists(path):
      os.remove(path)
  remove_unused_engine()


def remove_unused_engine() -> None:
  names = [m.file.name for m in MODELS.values()]
  if os.path.isdir(VOICE_DIR) or any(os.path.exists(_path(n + end)) for n in names for end in ("", ".part")):
    return
  shutil.rmtree(BRAIN_DIR, ignore_errors=True)


# ----------------- 執行 -----------------
class _JobLimits(ctypes.Structure):
  """JOBOBJECT_EXTENDED_LIMIT_INFORMATION，只用到 flags 這一欄。"""

  _fields_ = [
      ("process_time", ctypes.c_int64),
      ("job_time", ctypes.c_int64),
      ("flags", wintypes.DWORD),
      ("min_working_set", ctypes.c_size_t),
      ("max_working_set", ctypes.c_size_t),
      ("active_processes", wintypes.DWORD),
      ("affinity", ctypes.c_size_t),
      ("priority", wintypes.DWORD),
      ("scheduling", wintypes.DWORD),
      ("io", ctypes.c_uint64 * 6),
      ("memory", ctypes.c_size_t * 4),
  ]


def tie_to_this_process(process) -> object:
  """桌寵不管怎麼結束（包含當機），模型都會跟著關閉，不會留在背景吃記憶體。"""
  kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
  kernel32.CreateJobObjectW.restype = wintypes.HANDLE
  kernel32.SetInformationJobObject.argtypes = [
      wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD
  ]
  kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
  job = kernel32.CreateJobObjectW(None, None)
  limits = _JobLimits(flags=0x2000)  # KILL_ON_JOB_CLOSE
  kernel32.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
  kernel32.AssignProcessToJobObject(job, int(process._handle))
  return job  # 代號要一直留著，關閉的那一刻模型就會結束


def close_job(job) -> None:
  ctypes.WinDLL("kernel32").CloseHandle(wintypes.HANDLE(job))


def _environment() -> dict:
  """乾淨的電腦可能沒有微軟的執行元件，借用 PyQt6 內附的。"""
  import PyQt6

  folders = [os.path.join(os.path.dirname(PyQt6.__file__), "Qt6", "bin")]
  if getattr(sys, "frozen", False):
    folders.append(sys._MEIPASS)
  return {**os.environ, "PATH": os.pathsep.join([os.environ.get("PATH", ""), *folders])}


class Server:
  """需要時才啟動，閒置一陣子就關閉。可以從任何執行緒使用。"""

  name = "內建大腦"
  place = "API 連線"  # 在控制面板的哪一頁管理

  def __init__(self):
    self.use_gpu = True
    self._lock = threading.Lock()
    self._process = None
    self._job = None
    self._model = ""
    self._on_gpu = False
    self._gpu_failed = self._gpu_crashed = False
    self._url = self._key = ""
    self._used = 0.0

  @property
  def running(self) -> bool:
    process = self._process
    return process is not None and process.poll() is None

  def touch(self) -> None:
    self._used = time.monotonic()

  def crashed(self) -> bool:
    """回覆到一半斷線時，確認是不是模型自己當掉了。是的話，先改用處理器重新啟動。"""
    with self._lock:
      process = self._process
      if process is None:
        return False
      try:
        process.wait(2)
      except subprocess.TimeoutExpired:
        return False
      self._gpu_crashed = self._gpu_crashed or self._on_gpu  # 多半是遊戲把顯示卡的記憶體用完了
      return True

  def ensure(self, model: str, cancelled=lambda: False) -> tuple:
    """確定模型已經可以使用，回傳 (網址, 金鑰)。"""
    if not self._ready(model):
      raise LLMError(f"{self.name}還沒有下載，請到控制面板的「{self.place}」下載")
    self.touch()
    with self._lock:
      if not self.running or self._model != model:
        self._start(model)
    deadline = time.monotonic() + START_TIMEOUT
    while True:
      with self._lock:
        process, url, key = self._process, self._url, self._key
        if process is None:
          raise Cancelled()
        if process.poll() is not None:
          if not self._on_gpu:
            raise LLMError(f"{self.name}啟動失敗，請再試一次。如果一直失敗，請到「{self.place}」刪除後重新下載")
          self._gpu_failed = True  # 顯示卡不能用就改用處理器
          self._start(model)
          continue
      if _healthy(url):
        self.touch()
        return url + "/v1", key
      if cancelled():
        raise Cancelled()
      if time.monotonic() > deadline:
        self.stop()
        raise LLMError(f"{self.name}太久沒有啟動完成，電腦的記憶體可能不夠")
      time.sleep(0.15)

  def _start(self, model: str) -> None:
    self._stop()
    options = self._options(model)
    with socket.socket() as s:
      s.bind(("127.0.0.1", 0))
      port = s.getsockname()[1]
    self._url, self._key = f"http://127.0.0.1:{port}", secrets.token_urlsafe(24)
    cores = psutil.cpu_count(logical=False) or 4
    arguments = [
        engine_exe(), *options,
        "--host", "127.0.0.1", "--port", str(port), "--no-ui",
        "-t", str(max(2, min(8, cores - 1))), "--cache-ram", "0",
    ]
    try:
      self._process = subprocess.Popen(
          arguments,
          stdin=subprocess.DEVNULL,
          stdout=subprocess.DEVNULL,
          stderr=subprocess.DEVNULL,
          env={**_environment(), "LLAMA_API_KEY": self._key},
          creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS,
      )
    except OSError as e:
      raise LLMError(f"{self.name}無法執行，可能被防毒軟體擋住了") from e
    self._job = tie_to_this_process(self._process)
    self._model = model

  def _ready(self, model: str) -> bool:
    return installed(model)

  def _options(self, model: str) -> list:
    """啟動這個模型的參數，同時決定要不要用顯示卡。"""
    device = choose_device(self._list_devices(), MODELS[model].gpu_memory)
    self._on_gpu = device != "none"
    return [
        "-m", _path(MODELS[model].file.name),
        # 兩個位置各 16384：聊天和整理記憶分開，才不會互相沖掉快取
        "-c", "32768", "-np", "2",
        "-dev", device, "-ngl", "99" if self._on_gpu else "0",
        "--jinja", "--reasoning-budget", "0", "--ctx-checkpoints", "6",
    ]

  def _list_devices(self) -> str:
    if not self.use_gpu or self._gpu_failed or self._gpu_crashed:
      return ""
    try:
      listing = subprocess.run(
          [engine_exe(), "--list-devices"],
          capture_output=True, stdin=subprocess.DEVNULL, timeout=20, env=_environment(),
          creationflags=subprocess.CREATE_NO_WINDOW,
      )
    except (OSError, subprocess.TimeoutExpired):
      return ""
    return (listing.stdout + listing.stderr).decode("utf-8", "replace")

  def _stop(self) -> None:
    process, self._process = self._process, None
    if process and process.poll() is None:
      process.kill()
      process.wait(5)
    if self._job:
      close_job(self._job)
      self._job = None

  def stop(self) -> None:
    with self._lock:
      self._stop()

  def stop_if_idle(self, seconds: int = IDLE_SECONDS) -> None:
    if self.running and time.monotonic() - self._used > seconds:
      self.stop()
      self._gpu_crashed = False  # 下次再試試看顯示卡

  def set_gpu(self, enabled: bool) -> None:
    if enabled != self.use_gpu:
      self.use_gpu = enabled
      self._gpu_failed = self._gpu_crashed = False
      self.stop()  # 下次使用時以新的方式啟動


def choose_device(listing: str, memory: int) -> str:
  """有夠大的獨立顯示卡才使用，內建顯示不一定比處理器快。"""
  for name, label, free in re.findall(r"^\s*(\w+): (.+) \(\d+ MiB, (\d+) MiB free\)", listing, re.M):
    if GPU_NAMES.search(label) and int(free) >= memory:
      return name
  return "none"


def _healthy(url: str) -> bool:
  try:
    return requests.get(url + "/health", timeout=2).status_code == 200
  except requests.exceptions.RequestException:
    return False


server = Server()
