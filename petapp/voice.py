"""語音朗讀（微軟語音與雲端配音）與語音輸入。"""

from array import array
import audioop
from collections import OrderedDict
import io
import queue
import re
import threading
import time

import edge_tts
from PyQt6.QtCore import QThread, pyqtSignal
import pygame
import speech_recognition as sr

from . import hearing
from .config import JA_TUNING
from .errors import LLMError
from .text import SentenceSplitter, delivery, japanese_line, speakable
from .tts import ON_THIS_PC, TTSError, download_sample, parallel_limit, synthesize, warm

MAX_SPOKEN = 220  # 太長的回覆念出來會很久，只念前面
TOO_LONG = "後面有點長，我整理在聊天頁裡了。"
TAIL_MS = 120  # 聲音結束後多播一點，尾音才不會被切掉
LEAD_MS = 150  # 合成的聲音開頭本來就有的空白，算在兩句之間的停頓裡

VOICES = {
    "zh-CN-XiaoyiNeural": "曉伊（少女音，預設）",
    "zh-CN-XiaoxiaoNeural": "曉曉（溫柔女聲）",
    "zh-TW-HsiaoChenNeural": "曉臻（台灣女聲）",
    "zh-TW-HsiaoYuNeural": "曉雨（台灣女聲）",
    "zh-TW-YunJheNeural": "雲哲（台灣男聲）",
    "zh-CN-YunxiNeural": "雲希（少年男聲）",
}

MOUTH_STEP_MS = 50
NOISE = re.compile(r"[嗯啊哦喔呃欸唉的。，]*")  # 本機辨識常把雜音聽成這些字，單獨出現時不理會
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


def brighten(raw: bytes, frequency: int, channels: int, tone: int) -> bytes:
  """加快播放 tone%，讓共鳴一起升高，聽起來更年輕。只調音調的話聲音會變尖。"""
  faster = round(frequency * (1 + tone / 100))
  return audioop.ratecv(raw, 2, channels, faster, frequency, None)[0]


class Line:
  """要念的一段話。句子會先在背景合成，前一句播完就能接著播。"""

  def __init__(self, make, workers: int):
    self.cancelled = False
    self.notify = False  # 念不出來時要讓使用者知道
    self.ready = queue.Queue()  # 依播放順序排列，None 代表結束
    self._make = make
    self._limit = workers
    self._todo = queue.Queue()
    self._workers = 0
    self._splitter = SentenceSplitter()
    self._length = 0
    self._ended = False

  def feed(self, text: str, final: bool = False) -> None:
    """text 是到目前為止的完整文字，final 代表已經寫完。"""
    if self.cancelled or self._ended:
      return
    for sentence in self._splitter.feed(text, final):
      if self._length <= MAX_SPOKEN:
        self._length += len(sentence)
        self.add(sentence if self._length <= MAX_SPOKEN else TOO_LONG)
    if final:
      self.end()

  def add(self, item: str) -> None:
    clip = Clip(item)
    self.ready.put(clip)
    self._todo.put(clip)
    if self._workers < self._limit:
      self._workers += 1
      # daemon：關閉桌寵時不必等網路回應
      threading.Thread(target=self._work, daemon=True).start()

  def end(self) -> None:
    if not self._ended:
      self._ended = True
      self.ready.put(None)
      for _ in range(self._workers):
        self._todo.put(None)

  def cancel(self) -> None:
    self.cancelled = True
    self.end()

  def _work(self) -> None:
    while clip := self._todo.get():
      if not self.cancelled:
        try:
          clip.audio, clip.warning, clip.tone = self._make(clip.item)
        except TTSError as e:
          clip.error = str(e)
        except Exception as e:  # 朗讀失敗不能影響聊天
          clip.error = f"語音朗讀失敗：{e}"
      clip.done.set()


class Clip:

  def __init__(self, item: str):
    self.item = item
    self.done = threading.Event()
    self.audio = b""
    self.warning = ""
    self.error = ""
    self.tone = 0


class SpeechPlayer(QThread):
  """單一常駐執行緒。新的一段話會取代正在念的那段，不會重疊。"""

  started_speaking = pyqtSignal(list)  # 每一句開始時送出嘴型
  finished_speaking = pyqtSignal()
  failed = pyqtSignal(str)
  fell_back = pyqtSignal(str)  # 選的聲音失敗，已改用微軟語音，或這段先不念

  def __init__(self):
    super().__init__()
    self._wake = threading.Event()
    self._lock = threading.Lock()
    self._line = None
    self._closing = False
    self._cache = OrderedDict()
    self._japanese = OrderedDict()  # 翻好的日文，打招呼這類固定台詞不用每次重翻
    self.busy = False

  def begin(self, voice: dict, fallback: bool = True) -> Line:
    """開始一段可以邊寫邊念的話。fallback：雲端配音失敗時改用微軟語音。"""
    voice = dict(voice)
    custom = voice.get("custom")
    workers = parallel_limit(custom["service"]) if custom else 2
    line = Line(lambda text: self._make(text, voice, fallback), workers)
    if custom and custom["service"]["kind"] in ON_THIS_PC:
      line.notify = fallback
      warm(custom["service"], custom.get("sample"), custom.get("voice", ""))
    return self._start(line, voice["volume"])

  def prepare(self, voice: dict) -> None:
    """主人開始打字時先把本機配音準備好。"""
    custom = voice.get("custom")
    if voice["enabled"] and custom and custom["service"]["kind"] in ON_THIS_PC:
      warm(custom["service"], custom.get("sample"), custom.get("voice", ""))

  def say(self, text: str, voice: dict, fallback: bool = True) -> None:
    if speakable(text):
      self.begin(voice, fallback).feed(text, final=True)

  def play_sample(self, url: str, volume: int) -> None:
    line = self._start(Line(lambda link: (download_sample(link), "", 0), 1), volume)
    line.add(url)
    line.end()

  def play_audio(self, audio: bytes, volume: int) -> None:
    line = self._start(Line(lambda _: (audio, "", 0), 1), volume)
    line.add("")
    line.end()

  def _start(self, line: Line, volume: int) -> Line:
    line.volume = volume
    with self._lock:
      previous, self._line = self._line, line
      self.busy = True
    if previous:
      previous.cancel()
    self._wake.set()
    return line

  def stop_speaking(self) -> None:
    with self._lock:
      line, self._line = self._line, None
    if line:
      line.cancel()

  def forget(self) -> None:
    """音色的設定改了，先前做好的聲音不能再用。"""
    with self._lock:
      self._cache.clear()

  def close(self) -> None:
    self._closing = True
    self.stop_speaking()
    self._wake.set()
    self.wait(5000)

  def run(self):
    while True:
      self._wake.wait()
      self._wake.clear()
      if self._closing:
        break
      line = self._line
      if line:
        try:
          self._play_line(line)
        except Exception as e:
          self.failed.emit(f"語音朗讀失敗：{e}")
        line.cancel()
      with self._lock:
        self.busy = self._line is not None and self._line is not line
    if pygame.mixer.get_init():
      pygame.mixer.quit()

  def _play_line(self, line: Line) -> None:
    resume_at = 0.0
    while clip := line.ready.get():
      while not line.cancelled and not clip.done.wait(0.05):
        pass
      if line.cancelled:
        return
      if clip.warning:
        self.fell_back.emit(clip.warning)
      if clip.error:
        (self.fell_back if line.notify else self.failed).emit(clip.error)
        return
      # 等下一句合成的時間也算在停頓裡，網路慢的時候才不會停太久
      while not line.cancelled and time.monotonic() < resume_at:
        self.msleep(20)
      if line.cancelled:
        return
      self._play(clip.audio, line, clip.tone)
      resume_at = time.monotonic() + (delivery(clip.item)[2] - TAIL_MS - LEAD_MS) / 1000

  def _to_japanese(self, text: str, translate) -> str:
    with self._lock:
      if text in self._japanese:
        return self._japanese[text]
    found = japanese_line(translate(text))
    if not found:
      raise LLMError("AI 沒有翻成日文")
    with self._lock:
      self._japanese[text] = found
      if len(self._japanese) > CACHED_LINES:
        self._japanese.popitem(last=False)
    return found

  def _make(self, text: str, voice: dict, fallback: bool):
    """回傳 (聲音, 警告, 少女感)，在背景執行緒執行。"""
    warning = ""
    custom = voice.get("custom")
    japanese = False
    if voice.get("translate"):
      try:
        text, japanese = self._to_japanese(text, voice["translate"]), True
      except LLMError as e:
        warning = f"這句翻不成日文，先用中文念（{e}）"
    faster, higher, _ = delivery(text)
    rate, pitch = voice["rate"] + faster, voice["pitch"] + higher
    if custom:
      service = custom["service"]
      key = (service["id"], service["model"], custom["voice"], rate, text)
      with self._lock:
        if key in self._cache:
          self._cache.move_to_end(key)
          return self._cache[key], "", 0
      try:
        audio = synthesize(service, custom["voice"], text, rate, custom.get("sample"))
      except TTSError as e:
        # 選擇在自己電腦上配音的人，不能沒說一聲就把文字傳給微軟
        if not fallback or service["kind"] in ON_THIS_PC:
          raise
        voice["custom"] = None  # 這段話剩下的句子直接用內建聲音，不再等一次失敗
        warning = "；".join(filter(None, (warning, f"{e}。先用內建聲音代替")))
      else:
        with self._lock:
          self._cache[key] = audio
          if len(self._cache) > CACHED_LINES:
            self._cache.popitem(last=False)
        return audio, "", 0
    role, tone = voice["role"], voice["tone"]
    if japanese:  # 中文聲音念日文會很奇怪
      role = voice.get("ja_role") or "ja-JP-NanamiNeural"
      tuning = JA_TUNING.get(role, {"pitch": 0, "rate": 0, "tone": 0})
      rate, pitch, tone = tuning["rate"] + faster, tuning["pitch"] + higher, tuning["tone"]
    stream = edge_tts.Communicate(
        text, role, pitch=f"{pitch:+d}Hz", rate=f"{rate:+d}%"
    ).stream_sync()
    audio = b"".join(chunk["data"] for chunk in stream if chunk["type"] == "audio")
    return audio, warning, tone

  def _play(self, audio: bytes, line: Line, tone: int) -> None:
    if not pygame.mixer.get_init():
      pygame.mixer.init()
    try:
      sound = pygame.mixer.Sound(io.BytesIO(audio))
    except pygame.error:
      self.failed.emit("收到的內容不是可以播放的聲音")
      return

    frequency, _, channels = pygame.mixer.get_init()
    if tone:
      sound = pygame.mixer.Sound(buffer=brighten(sound.get_raw(), frequency, channels, tone))
    envelope = mouth_envelope(sound.get_raw(), frequency, channels)
    # 檔案結尾常有將近一秒的空白，略過才不會每句都停頓
    voiced = max((i for i, level in enumerate(envelope) if level > 0.03), default=0)
    ends_at = time.monotonic() + ((voiced + 1) * MOUTH_STEP_MS + TAIL_MS) / 1000
    sound.set_volume(line.volume / 100)
    channel = sound.play()
    self.started_speaking.emit(envelope)
    try:
      while channel and channel.get_busy():
        if line.cancelled or time.monotonic() > ends_at:
          channel.stop()
          break
        self.msleep(20)
    finally:
      self.finished_speaking.emit()


class ListenWorker(QThread):
  """聽一句話，變成文字。"""

  recognized = pyqtSignal(str)
  status = pyqtSignal(str)

  def __init__(self, local: bool = False):
    """local：在這台電腦上辨識。失敗時不會改傳給 Google。"""
    super().__init__()
    self._local = local

  def _understand(self, recognizer, audio) -> str:
    if not self._local:
      return recognizer.recognize_google(audio, language="zh-TW")
    text = hearing.engine.recognize(audio.get_raw_data(convert_rate=hearing.RATE, convert_width=2))
    if not text or NOISE.fullmatch(text):
      raise sr.UnknownValueError()
    return text

  def run(self):
    recognizer = sr.Recognizer()
    recognizer.dynamic_energy_threshold = True
    if self._local:
      hearing.engine.warm()
    try:
      with sr.Microphone() as source:
        recognizer.adjust_for_ambient_noise(source, duration=0.6)
        self.status.emit("（正在聽你說話...請講）")
        audio = recognizer.listen(source, timeout=6, phrase_time_limit=15)
      self.status.emit("（正在理解中...）")
      self.recognized.emit(self._understand(recognizer, audio))
    except hearing.HearingError as e:
      self.status.emit(str(e))
    except sr.WaitTimeoutError:
      self.status.emit("沒聽到聲音，你有在說話嗎？")
    except sr.UnknownValueError:
      self.status.emit("剛剛那句沒聽清楚")
    except sr.RequestError:
      self.status.emit("語音辨識服務連不上，請檢查網路")
    except (OSError, AttributeError):
      # AttributeError：沒裝 PyAudio，或麥克風開啟失敗時套件自身的例外
      self.status.emit("找不到可用的麥克風，請檢查裝置與隱私權設定")
