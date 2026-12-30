"""自己的音色：把一段錄音整理成配音可以參考的樣本。

樣本只存在使用者的電腦（DATA_DIR/voices），不會打包，也不會上傳。
"""

from array import array
import audioop
from dataclasses import dataclass
import os
import threading
import wave

import pygame
from PyQt6.QtCore import QThread, pyqtSignal

from .config import SAMPLE_DIR, new_id

MIN_SECONDS, MAX_SECONDS = 3.0, 10.0  # GPT-SoVITS 只接受這個長度
MAX_FILE = 60 * 2**20
RATE = 24000
FILE_TYPES = "聲音檔 (*.wav *.mp3 *.ogg *.flac)"


class RecordingError(Exception):
  """可以直接顯示給使用者看的錯誤。"""


@dataclass
class Clip:
  """單聲道、16 位元、每秒 RATE 個取樣的聲音。"""

  raw: bytes

  @property
  def seconds(self) -> float:
    return len(self.raw) / 2 / RATE

  def cut(self, start: float, length: float) -> "Clip":
    first = int(start * RATE) * 2
    return Clip(self.raw[first : first + int(length * RATE) * 2])

  def tidy(self) -> "Clip":
    """去掉頭尾的空白，太小聲的調大。"""
    samples = array("h", self.raw)
    peak = max(map(abs, samples), default=0)
    if peak < 300:
      raise RecordingError("這一段幾乎沒有聲音，請換一段")
    step = RATE // 50
    loud = [
        i for i in range(0, len(samples), step)
        if max(map(abs, samples[i : i + step])) > peak * 0.04
    ]
    margin = RATE // 10
    raw = samples[max(0, loud[0] - margin) : loud[-1] + step + margin].tobytes()
    return Clip(audioop.mul(raw, 2, min(8.0, 26000 / peak)))

  def wav(self, file) -> None:
    with wave.open(file, "wb") as output:
      output.setparams((1, 2, RATE, 0, "NONE", ""))
      output.writeframes(self.raw)


def load(path: str) -> Clip:
  try:
    if os.path.getsize(path) > MAX_FILE:
      raise RecordingError("檔案太大了，請先剪成幾十秒以內的一小段")
    if not pygame.mixer.get_init():
      pygame.mixer.init()
    frequency, _, channels = pygame.mixer.get_init()
    raw = pygame.mixer.Sound(path).get_raw()
  except pygame.error as e:
    raise RecordingError("讀不了這個檔案，請先另存成 WAV 或 MP3") from e
  except OSError as e:
    raise RecordingError(f"打不開檔案：{e.strerror or e}") from e
  if channels == 2:
    raw = audioop.tomono(raw, 2, 0.5, 0.5)
  return Clip(audioop.ratecv(raw, 2, 1, frequency, RATE, None)[0])


def save(clip: Clip) -> str:
  """回傳檔名。"""
  clip = clip.tidy()
  if clip.seconds < MIN_SECONDS:
    raise RecordingError(f"去掉空白後只有 {clip.seconds:.1f} 秒，請選說話滿 {MIN_SECONDS:.0f} 秒的一段")
  os.makedirs(SAMPLE_DIR, exist_ok=True)
  name = f"{new_id()}.wav"
  clip.cut(0, MAX_SECONDS).wav(os.path.join(SAMPLE_DIR, name))
  return name


def remove(name: str) -> None:
  if name and os.path.basename(name) == name and name.endswith(".wav"):
    try:
      os.remove(os.path.join(SAMPLE_DIR, name))
    except OSError:
      pass


class Recorder(QThread):
  """用麥克風錄一段，錄滿或呼叫 stop 就結束。"""

  recorded = pyqtSignal(object)
  failed = pyqtSignal(str)

  def __init__(self):
    super().__init__()
    self._stop = threading.Event()

  def stop(self) -> None:
    self._stop.set()

  cancel = stop

  def run(self):
    try:
      import pyaudio

      audio = pyaudio.PyAudio()
      try:
        stream = audio.open(
            format=pyaudio.paInt16, channels=1, rate=RATE, input=True, frames_per_buffer=1200
        )
        chunks = []
        while not self._stop.is_set() and len(chunks) < MAX_SECONDS * RATE / 1200:
          chunks.append(stream.read(1200, exception_on_overflow=False))
        stream.close()
      finally:
        audio.terminate()
      self.recorded.emit(Clip(b"".join(chunks)))
    except (ImportError, OSError):
      self.failed.emit("找不到可用的麥克風，請檢查裝置與隱私權設定")
