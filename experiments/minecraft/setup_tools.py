"""第一次玩之前，把需要的東西準備好。

全部從官方網址下載並核對雜湊，放在 places.HOME，不會安裝到系統裡。已經有的不會重抓。
"""

import bz2
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import zipfile

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import QProgressDialog
import requests

from places import HOME, asset

MINECRAFT = HOME / "minecraft"
SPEECH = HOME / "speech"
VERSION = "1.21.1"
NODE = (
    "https://nodejs.org/dist/v24.24.0/node-v24.24.0-win-x64.zip",
    "sha256", "97cde0e6f2bfc44422cdb37ea507ca06f257b8bd70852ee532d44684e46561fc",
)
JAVA = (
    "https://github.com/adoptium/temurin21-binaries/releases/download/jdk-21.0.13.1%2B2/"
    "OpenJDK21U-jre_x64_windows_hotspot_21.0.13.1_2.zip",
    "sha256", "e15ee1e54a5a3b38027a09cedfa87bc3348d7dd3ce50866dd3d9671d7fffc6c1",
)
MODEL = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17"
MODEL_FILE = (
    f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{MODEL}.tar.bz2",
    "sha256", "7d1efa2138a65b0b488df37f8b89e3d91a60676e416f515b952358d83dfd347e",
)
MANIFEST = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"
HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

NEEDS = {
    "minecraft": (
        "第一次玩 Minecraft，要先下載這些東西（約 170 MB，裝好佔 350 MB）：<br><br>"
        "・Minecraft 1.21.1 官方伺服器與中文名稱（Mojang）<br>"
        "・Mineflayer，讓角色進到遊戲裡的工具（npm）<br>"
        "・Node.js 和 Java 21，電腦裡已經有合適的版本就不會下載"
    ),
    "speech": (
        "第一次打開麥克風，要先下載在這台電腦上辨識語音的模型（約 160 MB）。<br>"
        "之後說的話只在電腦裡辨識，不會傳出去。<br><br>"
        "模型是阿里巴巴 FunASR 的 SenseVoiceSmall，使用條款見 "
        "<a href='https://github.com/modelscope/FunASR#license'>FunASR 的授權說明</a>。"
    ),
}


class Cancelled(Exception):
  pass


# ----------------- 找電腦裡已經有的 -----------------
def _version(program: str, *arguments) -> int:
  try:
    result = subprocess.run([program, *arguments], capture_output=True, timeout=10, creationflags=HIDDEN)
  except (OSError, subprocess.TimeoutExpired):
    return 0
  found = re.search(rb'(?:version "|^v)(\d+)', result.stdout + result.stderr)
  return int(found[1]) if found else 0


def find_java() -> str:
  own = MINECRAFT / "java" / "bin" / "java.exe"
  if own.exists():
    return str(own)
  installed = shutil.which("java")
  return installed if installed and _version(installed, "-version") >= 21 else ""


def find_node() -> str:
  own = MINECRAFT / "node" / "node.exe"
  if own.exists():
    return str(own)
  installed = shutil.which("node")
  return installed if installed and _npm(installed).exists() and _version(installed, "--version") >= 22 else ""


def _npm(node: str) -> Path:
  return Path(node).resolve().parent / "node_modules" / "npm" / "bin" / "npm-cli.js"


def _has_packages() -> bool:
  # npm 全部裝完才會寫這個檔案，裝到一半中斷的不算
  return (MINECRAFT / "node_modules" / ".package-lock.json").exists()


def ready(kind: str) -> bool:
  if kind == "speech":
    return (SPEECH / "model" / "model.int8.onnx").exists() and (SPEECH / "model" / "tokens.txt").exists()
  return (
      _has_packages() and (MINECRAFT / "server" / "server.jar").exists() and (MINECRAFT / "zh_tw.json").exists()
      and bool(find_node()) and bool(find_java())
  )


# ----------------- 下載 -----------------
def _slim_packages() -> None:
  """遊戲資料庫有五百多 MB，絕大部分是手機版和其他版本，用不到。"""
  data = MINECRAFT / "node_modules" / "minecraft-data" / "minecraft-data" / "data"
  try:
    used = set(json.loads((data / "dataPaths.json").read_text(encoding="utf-8"))["pc"][VERSION].values())
    keep = {data / folder for folder in used} | {data / "pc" / "common"}
    folders = [*(data / "bedrock").iterdir(), *(data / "pc").iterdir()]
  except (OSError, KeyError, ValueError):
    return  # 套件換了存法就不清，只是比較佔空間
  for folder in folders:
    if folder.is_dir() and folder not in keep and folder.name != "common":
      shutil.rmtree(folder, ignore_errors=True)


class Setup(QThread):
  progress = pyqtSignal(str, int)  # 正在做什麼, 百分比（-1 是不知道還要多久）
  succeeded = pyqtSignal()
  failed = pyqtSignal(str)

  def __init__(self, kind: str):
    super().__init__()
    self.kind = kind
    self._cancelled = False
    self._process = None

  def cancel(self) -> None:
    self._cancelled = True
    process = self._process
    if process and process.poll() is None:
      process.kill()

  def run(self) -> None:
    try:
      self._minecraft() if self.kind == "minecraft" else self._speech()
      self.succeeded.emit()
    except Cancelled:
      pass
    except requests.RequestException:
      self.failed.emit("下載中斷了，請確認網路後再試一次。已經下載好的不用重來。")
    except OSError as e:
      self.failed.emit("硬碟空間不夠，清出 1 GB 後再試一次。" if e.errno == 28 else f"檔案沒辦法寫入：{e.strerror or e}")
    except Exception as e:
      self.failed.emit(str(e) if isinstance(e, ValueError) else f"準備失敗：{type(e).__name__}: {e}")

  def _check(self) -> None:
    if self._cancelled:
      raise Cancelled()

  def _json(self, url: str) -> dict:
    self._check()
    response = requests.get(url, timeout=30)
    response.raise_for_status()
    return response.json()

  def _download(self, label: str, url: str, algorithm: str, digest: str, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    seen, done = hashlib.new(algorithm), 0
    self.progress.emit(label, 0)
    try:
      with requests.get(url, stream=True, timeout=30) as response, open(part, "wb") as file:
        response.raise_for_status()
        total = int(response.headers.get("Content-Length") or 0)
        for block in response.iter_content(1 << 18):
          self._check()
          file.write(block)
          seen.update(block)
          done += len(block)
          self.progress.emit(label, done * 100 // total if total else -1)
      if seen.hexdigest() != digest:
        raise ValueError("下載的檔案不完整，請再試一次。")
      part.replace(path)
    finally:
      part.unlink(missing_ok=True)
    return path

  def _program(self, label: str, source: tuple, folder: Path) -> None:
    """免安裝的 zip，裡面都多包了一層資料夾。"""
    archive = self._download(f"正在下載 {label}", *source, folder.with_suffix(".zip"))
    draft = folder.with_name(folder.name + "_new")
    shutil.rmtree(draft, ignore_errors=True)
    try:
      self.progress.emit(f"正在解壓縮 {label}", -1)
      with zipfile.ZipFile(archive) as packed:
        for item in packed.infolist():
          self._check()
          packed.extract(item, draft)
      shutil.rmtree(folder, ignore_errors=True)
      next(draft.iterdir()).replace(folder)
    finally:
      archive.unlink(missing_ok=True)
      shutil.rmtree(draft, ignore_errors=True)

  def _minecraft(self) -> None:
    MINECRAFT.mkdir(parents=True, exist_ok=True)
    if not find_node():
      self._program("Node.js", NODE, MINECRAFT / "node")
    if not find_java():
      self._program("Java", JAVA, MINECRAFT / "java")
    if not _has_packages():
      self._packages()
    jar, names = MINECRAFT / "server" / "server.jar", MINECRAFT / "zh_tw.json"
    if jar.exists() and names.exists():
      return
    info = self._json(next(v["url"] for v in self._json(MANIFEST)["versions"] if v["id"] == VERSION))
    if not jar.exists():
      server = info["downloads"]["server"]
      self._download("正在下載 Minecraft 伺服器", server["url"], "sha1", server["sha1"], jar)
    if not names.exists():
      sha1 = self._json(info["assetIndex"]["url"])["objects"]["minecraft/lang/zh_tw.json"]["hash"]
      self._download("正在下載中文名稱", f"https://resources.download.minecraft.net/{sha1[:2]}/{sha1}", "sha1", sha1, names)

  def _packages(self) -> None:
    self.progress.emit("正在下載 Mineflayer", -1)
    for name in ("package.json", "package-lock.json"):
      shutil.copyfile(asset("minecraft", name), MINECRAFT / name)
    node = find_node()
    with open(MINECRAFT / "npm.log", "wb") as log:
      # 照鎖定檔安裝，版本和雜湊都固定。套件的安裝腳本用不到，一律不執行
      self._process = subprocess.Popen(
          [node, str(_npm(node)), "ci", "--ignore-scripts", "--no-fund", "--no-audit"],
          cwd=MINECRAFT, stdin=subprocess.DEVNULL, stdout=log, stderr=log, creationflags=HIDDEN,
      )
      self._check()
      code = self._process.wait()
    self._check()
    if code or not _has_packages():
      raise ValueError("Mineflayer 沒有下載完成，請確認網路後再試一次。")
    self.progress.emit("正在清掉用不到的資料", -1)
    _slim_packages()

  def _speech(self) -> None:
    folder = SPEECH / "model"
    archive = self._download("正在下載語音辨識模型", *MODEL_FILE, SPEECH / "model.tar.bz2")
    self.progress.emit("正在解壓縮，大約半分鐘", -1)
    try:
      folder.mkdir(parents=True, exist_ok=True)
      with bz2.open(archive) as raw, tarfile.open(fileobj=raw, mode="r|") as packed:
        for item in packed:
          name = item.name.removeprefix(f"{MODEL}/")
          if name not in ("LICENSE", "README.md", "tokens.txt", "model.int8.onnx"):
            continue
          part = folder / (name + ".part")
          with packed.extractfile(item) as source, open(part, "wb") as target:
            while block := source.read(1 << 20):
              self._check()
              target.write(block)
          part.replace(folder / name)
    finally:
      archive.unlink(missing_ok=True)


class SetupDialog(QProgressDialog):
  """不擋住桌寵，準備的時候還是可以聊天。"""

  def __init__(self, setup: Setup, parent=None):
    super().__init__("正在準備…", "取消", 0, 100, parent)
    self.setWindowTitle("準備一起玩")
    self.setWindowModality(Qt.WindowModality.NonModal)
    self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.WindowTitleHint | Qt.WindowType.WindowCloseButtonHint)
    self.setAutoClose(False)
    self.setAutoReset(False)
    self.setMinimumDuration(0)
    self.setMinimumWidth(360)
    setup.progress.connect(self._show)
    self.canceled.connect(setup.cancel)

  def _show(self, label: str, percent: int) -> None:
    self.setMaximum(100 if percent >= 0 else 0)
    self.setLabelText(label)
    self.setValue(max(0, percent))
