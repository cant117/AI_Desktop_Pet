"""語音朗讀（微軟語音與雲端配音）與語音輸入。"""

from array import array
from collections import OrderedDict
import io
import threading

import edge_tts
from PyQt6.QtCore import QThread, pyqtSignal
import pygame
import speech_recognition as sr

from .text import speakable
from .tts import TTSError, download_sample, synthesize

MAX_SPOKEN = 220  # 太長的回覆念出來會很久，只念短的

VOICES = {
    "zh-CN-XiaoyiNeural": "曉伊（活潑女聲）",
    "zh-CN-XiaoxiaoNeural": "曉曉（溫柔女聲）",
    "zh-TW-HsiaoChenNeural": "曉臻（台灣女聲）",
    "zh-TW-HsiaoYuNeural": "曉雨（台灣女聲）",
    "zh-TW-YunJheNeural": "雲哲（台灣男聲）",
    "zh-CN-YunxiNeural": "雲希（少年男聲）",
}

MOUTH_STEP_MS = 50
CACHED_LINES = 24  # 打招呼這類固定台詞不用每次都重新付費合成


def mouth_envelope(raw: bytes, frequency: int, channels: int) -> list:
  """把聲音切成 50 毫秒一格的音量（0~1），讓嘴型跟著聲音開合。"""
  samples = array("h")
  samples.frombytes(raw[: len(raw) // 2 * 2])
  window = max(1, frequency * channels * MOUTH_STEP_MS // 1000)
  levels = []
  for start in range(0, len(samples), window):
    chunk = samples[start : start + window : 16]
    levels.append(sum(abs(s) for s in chunk) / max(1, len(chunk)))
  peak = max(levels, default=0)
  if peak <= 0:
    return []
  return [round(min(1.0, level / peak * 1.1), 2) for level in levels]


class SpeechPlayer(QThread):
  """單一常駐執行緒。新的一句會取代正在念的那句，不會重疊也不會搶檔案。"""

  started_speaking = pyqtSignal(list)
  finished_speaking = pyqtSignal()
  failed = pyqtSignal(str)
  fell_back = pyqtSignal(str)  # 雲端配音失敗，已改用微軟語音

  def __init__(self):
    super().__init__()
    self._wake = threading.Event()
    self._lock = threading.Lock()
    self._pending = None
    self._generation = 0
    self._closing = False
    self._cache = OrderedDict()
    self.busy = False

  def say(self, text: str, voice: dict, fallback: bool = True) -> None:
    """fallback：雲端配音失敗時改用微軟語音，試聽時則直接回報錯誤。"""
    text = speakable(text)
    if not text:
      return
    if len(text) > MAX_SPOKEN:
      text = "內容有點長，我整理在聊天頁裡了，請慢慢看。"
    voice = dict(voice)
    self._queue(lambda: self._make(text, voice, fallback), voice["volume"])

  def play_sample(self, url: str, volume: int) -> None:
    self._queue(lambda: download_sample(url), volume)

  def _queue(self, load, volume: int) -> None:
    with self._lock:
      self._generation += 1
      self._pending = (load, volume, self._generation)
      self.busy = True
    self._wake.set()

  def stop_speaking(self) -> None:
    with self._lock:
      self._generation += 1
      self._pending = None

  def close(self) -> None:
    self._closing = True
    self.stop_speaking()
    self._wake.set()
    self.wait(5000)

  def _is_current(self, generation: int) -> bool:
    return generation == self._generation and not self._closing

  def run(self):
    while True:
      self._wake.wait()
      self._wake.clear()
      if self._closing:
        break
      with self._lock:
        job, self._pending = self._pending, None
      if job:
        try:
          self._speak(*job)
        except TTSError as e:
          self.failed.emit(str(e))
        except Exception as e:  # 朗讀失敗不能影響聊天
          self.failed.emit(f"語音朗讀失敗：{e}")
      with self._lock:
        self.busy = self._pending is not None
    if pygame.mixer.get_init():
      pygame.mixer.quit()

  def _make(self, text: str, voice: dict, fallback: bool) -> bytes:
    custom = voice.get("custom")
    if custom:
      service = custom["service"]
      key = (service["id"], service["model"], custom["voice"], voice["rate"], text)
      if key in self._cache:
        self._cache.move_to_end(key)
        return self._cache[key]
      try:
        audio = synthesize(service, custom["voice"], text, voice["rate"])
      except TTSError as e:
        if not fallback:
          raise
        self.fell_back.emit(f"{e}。先用內建聲音代替")
      else:
        self._cache[key] = audio
        if len(self._cache) > CACHED_LINES:
          self._cache.popitem(last=False)
        return audio
    stream = edge_tts.Communicate(
        text, voice["role"], pitch=f"{voice['pitch']:+d}Hz", rate=f"{voice['rate']:+d}%"
    ).stream_sync()
    return b"".join(chunk["data"] for chunk in stream if chunk["type"] == "audio")

  def _speak(self, load, volume, generation):
    audio = load()
    if not self._is_current(generation):
      return
    if not pygame.mixer.get_init():
      pygame.mixer.init()
    try:
      sound = pygame.mixer.Sound(io.BytesIO(audio))
    except pygame.error as e:
      raise TTSError("收到的內容不是可以播放的聲音") from e

    frequency, _, channels = pygame.mixer.get_init()
    envelope = mouth_envelope(sound.get_raw(), frequency, channels)
    sound.set_volume(volume / 100)
    channel = sound.play()
    self.started_speaking.emit(envelope)
    try:
      while channel and channel.get_busy():
        if not self._is_current(generation):
          channel.stop()
          break
        self.msleep(40)
    finally:
      self.finished_speaking.emit()


class ListenWorker(QThread):
  recognized = pyqtSignal(str)
  status = pyqtSignal(str)

  def run(self):
    recognizer = sr.Recognizer()
    recognizer.dynamic_energy_threshold = True
    try:
      with sr.Microphone() as source:
        recognizer.adjust_for_ambient_noise(source, duration=0.6)
        self.status.emit("（正在聽你說話...請講）")
        audio = recognizer.listen(source, timeout=6, phrase_time_limit=15)
      self.status.emit("（正在理解中...）")
      self.recognized.emit(recognizer.recognize_google(audio, language="zh-TW"))
    except sr.WaitTimeoutError:
      self.status.emit("沒聽到聲音，你有在說話嗎？")
    except sr.UnknownValueError:
      self.status.emit("剛剛那句沒聽清楚")
    except sr.RequestError:
      self.status.emit("語音辨識服務連不上，請檢查網路")
    except (OSError, AttributeError):
      # AttributeError：沒裝 PyAudio，或麥克風開啟失敗時套件自身的例外
      self.status.emit("找不到可用的麥克風，請檢查裝置與隱私權設定")
