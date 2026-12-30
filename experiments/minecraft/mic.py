"""一直開著的麥克風：自己判斷什麼時候開始講、什麼時候講完，一句一句在這台電腦上辨識。

收音和辨識在不同的執行緒，辨識的時候也不會漏聽下一句。
"""

import array
from bisect import bisect_left, insort
from collections import deque
import ctypes
import difflib
import math
import queue
import re
import sys
import threading

from PyQt6.QtCore import QThread, pyqtSignal

from places import HOME

SPEECH = HOME / "speech"
RATE = 16000
FRAME_MS = 30
FRAME = RATE * FRAME_MS // 1000
LEAD_FRAMES = 12  # 開口前多留一點，第一個字才不會被切掉
SILENCE_FRAMES = 27  # 停頓約 0.8 秒就算講完
MIN_VOICED = 7  # 有聲音的部分太短，多半是鍵盤聲或咳嗽
MAX_FRAMES = 15000 // FRAME_MS
LISTEN_BACK = 5000 // FRAME_MS  # 用最近幾秒判斷環境有多吵
QUIETEST = 120  # 再安靜的房間也要比這個大聲才算說話
SILENT_FRAMES = 15000 // FRAME_MS  # 打開這麼久都完全沒聲音，多半是耳麥按到靜音
INTERRUPT_FRAMES = 15  # 連續講這麼久，才算真的要打斷他
HEADPHONES = re.compile(r"耳機|耳麥|耳塞|headphone|headset|earphone|earbud|buds|airpods", re.IGNORECASE)

CLOSE = re.compile(r"(?:請|幫我|把)*(?:關掉?|關閉)(?:你的)?麥克風(?:吧|喔|了)?|(?:把)?麥克風關掉(?:吧|喔)?|先?別聽了")

# 遊戲裡常講、但辨識常聽成別的字
_THINGS = r"(?:\d+|[一二兩三四五六七八九十]+)?[個塊顆棵些點]?(?:木頭|石頭|泥土|沙子|礫石|煤|鐵|銅|金|鑽石|紅石|青金石|樹)"
NOISE = re.compile(r"[嗯啊哦喔呃欸唉哎我你他的是。，]*")  # 雜音常被聽成這些字，單獨出現時不理會
_MISHEARD = [
    (re.compile(r"^別打過$"), lambda m: "別打怪"),
    (re.compile(r"(?:完|哇|花|娃|話)(?:沒|美|梅)礦"), lambda m: "挖煤礦"),
    (re.compile(rf"[花哇娃襪話](?={_THINGS})"), lambda m: "挖"),
    (re.compile(r"(?<![打離])[開看坎堪](?=(?:\d+|[一二兩三四五六七八九十]+)[個塊棵](?:木頭|樹))"), lambda m: "砍"),
    (re.compile(r"(?:看|坎|侃|堪)(?:數|樹|術)|砍(?:數|書|術|述)|^(幫我|去)看書"), lambda m: f"{m[1] or ''}砍樹"),
    (re.compile(r"[稿搞告高]子"), lambda m: "鎬子"),
    (re.compile(r"(?<=[挖採])(?:十|實|食)頭"), lambda m: "石頭"),
    (re.compile(r"(?<=[挖採])(?:沒|梅|美|每)礦"), lambda m: "煤礦"),
    (re.compile(r"(?<=[挖採])(?:貼|帖)礦"), lambda m: "鐵礦"),
    (re.compile(r"(?:火|貨)(?:吧|八|罷|爸)(?=$|[，。])"), lambda m: "火把"),
]


def loudness(frame: bytes) -> float:
  samples = memoryview(frame).cast("h")
  n = len(samples)
  if not n:
    return 0.0
  # 用整數算到最後才開根號，扣掉麥克風直流偏移，不用逐點轉浮點數。
  total = sum(samples)
  return math.sqrt(n * math.sumprod(samples, samples) - total * total) / n


class Segmenter:
  """把連續的聲音切成一句一句。每次放入 30 毫秒，講完一句時回傳那一句。"""

  def __init__(self):
    self._recent = deque(maxlen=LISTEN_BACK)
    self._levels = []
    self.loudest = 0.0
    self.reset()

  def reset(self) -> None:
    self._lead = deque(maxlen=LEAD_FRAMES)
    self._frames = []
    self.voiced = 0
    self._quiet = 0

  @property
  def talking(self) -> bool:
    return bool(self._frames)

  def feed(self, frame: bytes) -> bytes:
    level = loudness(frame)
    if len(self._recent) == LISTEN_BACK:
      self._levels.pop(bisect_left(self._levels, self._recent[0]))
    self._recent.append(level)
    insort(self._levels, level)
    self.loudest = max(self.loudest, level)
    # 講話時字和字之間也有空隙，所以取最小的那幾格當作環境音，不用等安靜才能校正
    floor = self._levels[len(self._levels) // 10]
    start_at = max(QUIETEST, floor * 3)
    if not self.talking:
      self._lead.append((frame, level > start_at))
      if sum(loud for _, loud in list(self._lead)[-6:]) >= 4:
        self._frames = [f for f, _ in self._lead]
        self.voiced, self._quiet = 4, 0
      return b""
    self._frames.append(frame)
    if level > start_at * 0.6:
      self.voiced += 1
      self._quiet = 0
    else:
      self._quiet += 1
    if self._quiet < SILENCE_FRAMES and len(self._frames) < MAX_FRAMES:
      return b""
    spoken = b"".join(self._frames) if self.voiced >= MIN_VOICED else b""
    self.reset()
    return spoken


def correct(text: str) -> str:
  """在遊戲裡，把常聽錯的字換回指令。"""
  for pattern, right in _MISHEARD:
    text = pattern.sub(right, text)
  return text


def is_echo(heard: str, spoken: str) -> bool:
  """沒戴耳機時，麥克風可能把他自己的話收進來。"""
  clean = lambda text: re.sub(r"[^\w]", "", text)
  heard, spoken = clean(heard), clean(spoken)
  if len(heard) < 4 or not spoken:
    return False
  same = sum(b.size for b in difflib.SequenceMatcher(None, heard, spoken, autojunk=False).get_matching_blocks() if b.size > 1)
  return same / len(heard) > 0.75


def traditional(text: str) -> str:
  """模型一律輸出簡體，用 Windows 內建的字表整句換成繁體。"""
  output = ctypes.create_unicode_buffer(len(text) + 1)
  size = ctypes.windll.kernel32.LCMapStringEx("zh-TW", 0x04000000, text, len(text), output, len(text), None, None, 0)
  text = (output[:size] if size == len(text) else text).replace("臺", "台")
  # 這幾個字繁體也有，字表不會換
  for pattern, right in ((r"(?<=[這那哪家屋洞夜心手村城嘴])里", "裡"), (r"(?<![皇太王天])后", "後"), (r"(?<![老么])么(?!么)", "麼"),
                         (r"干(?=[嘛嗎什掉活])", "幹"), (r"几", "幾"), (r"面(?=包)", "麵")):
    text = re.sub(pattern, right, text)
  return text


def load_recognizer():
  """SenseVoice，只用處理器在這台電腦上跑，聲音不會傳出去。"""
  if not getattr(sys, "frozen", False) and str(SPEECH / "lib") not in sys.path:
    sys.path.append(str(SPEECH / "lib"))
  import sherpa_onnx
  recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
      model=str(SPEECH / "model" / "model.int8.onnx"), tokens=str(SPEECH / "model" / "tokens.txt"),
      num_threads=2, language="zh", use_itn=False)  # 開了數字轉換，「十個」會變成「1個」

  def recognize(raw: bytes) -> str:
    samples = array.array("h", raw)
    scale = min(8, 24000 / max(1, max(map(abs, samples), default=1))) / 32768
    stream = recognizer.create_stream()
    stream.accept_waveform(RATE, [s * scale for s in samples])
    recognizer.decode_stream(stream)
    return traditional(re.sub(r"\s+", "", stream.result.text))

  return recognize


class Microphone:
  """預設的麥克風。"""

  def __init__(self):
    import pyaudio
    self._audio = pyaudio.PyAudio()
    try:
      self._stream = self._audio.open(
          format=pyaudio.paInt16, channels=1, rate=RATE, input=True, frames_per_buffer=FRAME)
      try:
        self.headphones = bool(HEADPHONES.search(self._audio.get_default_output_device_info()["name"]))
      except OSError:
        self.headphones = False
    except Exception:
      self._audio.terminate()
      raise

  def read(self) -> bytes:
    return self._stream.read(FRAME, exception_on_overflow=False)

  def close(self) -> None:
    self._stream.close()
    self._audio.terminate()


class OpenMic(QThread):
  heard = pyqtSignal(str)
  interrupted = pyqtSignal()  # 他在講話時，主人開口了
  silent = pyqtSignal()  # 打開一陣子了，完全沒有聲音
  failed = pyqtSignal(str)

  def __init__(self, is_speaking, source=Microphone, load=load_recognizer):
    """is_speaking 回傳他現在是不是正在出聲。"""
    super().__init__()
    self._is_speaking = is_speaking
    self._source = source
    self._load = load
    self._stopped = threading.Event()
    self._todo = queue.Queue()
    self.talking = False

  def cancel(self) -> None:
    self._stopped.set()

  def run(self) -> None:
    try:
      source = self._source()
    except Exception:  # 沒有麥克風、被別的程式佔用、隱私權沒開，套件丟的例外都不一樣
      self.failed.emit("找不到可用的麥克風，請檢查裝置與隱私權設定")
      return
    # daemon：關閉時不必等辨識做完
    threading.Thread(target=self._understand, daemon=True).start()
    segmenter, deaf, told, listened = Segmenter(), 0, False, 0
    try:
      while not self._stopped.is_set():
        frame = source.read()
        speaking = self._is_speaking()
        if speaking and not source.headphones:
          deaf = 15  # 用喇叭時會聽到他自己的聲音，等他說完再聽
        if deaf:
          deaf -= 1
          segmenter.reset()
          self.talking = False
          continue
        sentence = segmenter.feed(frame)
        listened += 1
        if listened == SILENT_FRAMES and segmenter.loudest < 20:
          self.silent.emit()
        self.talking = segmenter.talking and segmenter.voiced >= MIN_VOICED
        if not segmenter.talking:
          told = False
        elif speaking and not told and segmenter.voiced >= INTERRUPT_FRAMES:
          told = True
          self.interrupted.emit()
        if sentence:
          self._todo.put(sentence)
    except OSError:
      if not self._stopped.is_set():
        self.failed.emit("麥克風中斷了，請確認有接好再重新打開")
    finally:
      self.talking = False
      self._todo.put(None)
      source.close()

  def _understand(self) -> None:
    try:
      recognize = self._load()  # 大約一秒，趁主人還沒開口先載入
    except Exception as e:
      print(f"[語音辨識] {type(e).__name__}: {e}")
      self.failed.emit("語音辨識的檔案不完整，請刪掉 Xiaoyu_Experiment 裡的 speech 資料夾再打開一次")
      self.cancel()
      return
    problems = 0
    while (raw := self._todo.get()) is not None:
      try:
        text = recognize(raw)
        problems = 0
      except Exception as e:  # 一句失敗不能讓麥克風整個停掉
        print(f"[語音辨識] {type(e).__name__}: {e}")
        problems += 1
        if problems == 2 and not self._stopped.is_set():
          self.failed.emit("語音辨識出了問題，請關掉麥克風再打開一次")
        continue
      if not self._stopped.is_set() and not NOISE.fullmatch(text):
        self.heard.emit(text)
