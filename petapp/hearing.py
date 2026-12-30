"""本機語音輸入：在使用者自己的電腦上把說的話變成文字，聲音不會傳出去。

模型是 SenseVoiceSmall，由 sherpa-onnx 執行，只用處理器。模型由使用者決定要不要下載。
"""

from array import array
import bz2
import ctypes
import os
import re
import shutil
import tarfile
import threading
import time

from . import local_ai
from .errors import Cancelled, LLMError

FOLDER = os.path.join(os.path.dirname(local_ai.BRAIN_DIR), "hearing")
RATE = 16000
IDLE_SECONDS = 5 * 60  # 這麼久沒說話就把記憶體還給電腦
MODEL, TOKENS = "model.int8.onnx", "tokens.txt"
NAME = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17"
ARCHIVE = local_ai.Download(
    f"{NAME}.tar.bz2",
    f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{NAME}.tar.bz2",
    163002883,
    "7d1efa2138a65b0b488df37f8b89e3d91a60676e416f515b952358d83dfd347e",
)
UNPACKED = 240 * 2**20
LICENSE_URL = "https://github.com/modelscope/FunASR#license"


class HearingError(Exception):
  """可以直接顯示給使用者看的錯誤。"""


# ----------------- 檔案 -----------------
def _model_dir() -> str:
  return os.path.join(FOLDER, "model")


def installed() -> bool:
  """整個資料夾解壓縮完才會改成正式名稱，所以存在就代表完整。"""
  return all(os.path.isfile(os.path.join(_model_dir(), name)) for name in (MODEL, TOKENS))


def install(progress=lambda done, total: None, cancelled=lambda: False) -> None:
  """下載並核對模型。中斷後再執行會從上次的地方繼續。"""
  if installed():
    return
  os.makedirs(FOLDER, exist_ok=True)
  part = os.path.join(FOLDER, ARCHIVE.name + ".part")
  have = os.path.getsize(part) if os.path.exists(part) else 0
  left = max(0, ARCHIVE.size - have) + UNPACKED + 200 * 2**20
  free = shutil.disk_usage(FOLDER).free
  if free < left:
    raise LLMError(f"硬碟空間不夠，還需要 {(left - free) / 1e9:.1f} GB")
  local_ai.download(ARCHIVE, part, lambda done: progress(done, ARCHIVE.size), cancelled)
  _unpack(part, cancelled)
  os.remove(part)


def _unpack(archive: str, cancelled) -> None:
  """只取需要的檔案。先解到暫時的資料夾，完成後才改名。"""
  target = _model_dir()
  temp = target + ".tmp"
  for folder in (temp, target):
    shutil.rmtree(folder, ignore_errors=True)
  os.makedirs(temp)
  try:
    with bz2.open(archive) as raw, tarfile.open(fileobj=raw, mode="r|") as packed:
      for item in packed:
        name = item.name.removeprefix(f"{NAME}/")
        if name not in (MODEL, TOKENS, "LICENSE", "README.md") or not item.isfile():
          continue
        with packed.extractfile(item) as source, open(os.path.join(temp, name), "wb") as output:
          while block := source.read(1 << 20):
            if cancelled():
              raise Cancelled()
            output.write(block)
    os.replace(temp, target)
  finally:
    shutil.rmtree(temp, ignore_errors=True)


def remove() -> None:
  engine.unload()
  shutil.rmtree(FOLDER)


# ----------------- 文字 -----------------
# Windows 的字表只會一個字換一個字，一簡對多繁的詞要先換好
_WORDS = dict(pair.split(":") for pair in """
轻松:輕鬆 放松:放鬆 宽松:寬鬆 蓬松:蓬鬆 松一口气:鬆一口氣 松口气:鬆口氣 干净:乾淨 干杯:乾杯 干燥:乾燥 干脆:乾脆 饼干:餅乾
晒干:曬乾 吹干:吹乾 擦干:擦乾 烘干:烘乾 葡萄干:葡萄乾 口干:口乾 干嘛:幹嘛 干吗:幹嘛 干什么:幹什麼 干掉:幹掉 干活:幹活 能干:能幹 干劲:幹勁
关系:關係 联系:聯繫 系鞋带:繫鞋帶 复习:複習 复杂:複雜 重复:重複 复制:複製 回复:回覆 答复:答覆 制作:製作 制造:製造 自制:自製
周末:週末 周年:週年 周一:週一 周二:週二 周三:週三 周四:週四 周五:週五 周六:週六 周日:週日 上周:上週 下周:下週 这周:這週 本周:本週 每周:每週 一周:一週 两周:兩週
好丑:好醜 很丑:很醜 太丑:太醜 丑死:醜死 咸的:鹹的 太咸:太鹹 很咸:很鹹 好咸:好鹹 咸蛋:鹹蛋 咸鱼:鹹魚 咸酥:鹹酥
手表:手錶 胡子:鬍子 冲突:衝突 冲动:衝動 冲刺:衝刺 冲去:衝去 冲出:衝出 冲进:衝進 多余:多餘 其余:其餘 剩余:剩餘 业余:業餘 斗争:鬥爭 战斗:戰鬥 打斗:打鬥 奋斗:奮鬥
家伙:傢伙 伙伴:夥伴 游戏:遊戲 旅游:旅遊 出游:出遊 游乐:遊樂 游客:遊客 导游:導遊 日历:日曆 农历:農曆 占用:佔用 占据:佔據 霸占:霸佔 卷起:捲起 花卷:花捲 春卷:春捲 蛋卷:蛋捲
向往:嚮往 愿望:願望 志愿:志願 稻谷:稻穀 谷物:穀物 精致:精緻 细致:細緻 别致:別緻 备注:備註 注册:註冊 注定:註定 郁闷:鬱悶 忧郁:憂鬱 抑郁:抑鬱 征求:徵求 象征:象徵 特征:特徵
症状:症狀 病症:病症 生姜:生薑 姜汤:薑湯 姜茶:薑茶 仆人:僕人 女仆:女僕 公仆:公僕 秋千:鞦韆 抽烟:抽菸 香烟:香菸 建筑:建築 白云:白雲 乌云:烏雲 云朵:雲朵 云端:雲端 多云:多雲
借口:藉口 凭借:憑藉 台风:颱風 刮风:颳風 刮台风:颳颱風 面条:麵條 面粉:麵粉 面包:麵包 面馆:麵館 面摊:麵攤 面线:麵線
""".split())
_WORD = re.compile("|".join(sorted(_WORDS, key=len, reverse=True)))
_BEFORE = [
    (re.compile(pattern), right) for pattern, right in (
        (r"(?<=[头理剪染烫假白黑金短洗护吹掉落卷])发(?!现|生|展|出|给|到|的|了)|(?<=头)发|发(?=[型廊夹箍圈丝梢尾])", "髮"),
        (r"(?<=[吃煮拉泡汤凉炒拌碗杯])面(?![前对试子])|(?<=牛肉)面", "麵"),
        (r"(?<=[一二两三四五六七八九十几这那哪每半])只(?![是有要能会不好剩想可])", "隻"),
        (r"(?<![公英千百万一二两三四五六七八九十几半])里(?![长程民约])", "裡"),
        (r"(?<![皇太王天])后|(?<=[太天])后(?=[悔面来续])", "後"),
    )
]
_AFTER = [(re.compile(r"(?<![老么])么(?!么)"), "麼"), (re.compile("閑"), "閒"), (re.compile("臺"), "台"), (re.compile("茶幾"), "茶几"),
          (re.compile("(?<![看猜算說抓測瞄對])不準"), "不准"), (re.compile("批準"), "批准"), (re.compile("準許"), "准許")]
# 叫「曉妤」時常聽成別的字。後面要接得上話才算，「小魚乾」和「小雨」不受影響
_CALLED = re.compile(r"^[小曉](?:魚|雨|玉|宇|語|羽|余|餘|郁|鬱|育)(?=$|[，你我幫請早晚在今明可啊呀])")


def traditional(text: str) -> str:
  """模型一律輸出簡體，換成台灣用的繁體。"""
  text = _WORD.sub(lambda found: _WORDS[found[0]], text)
  for pattern, right in _BEFORE:
    text = pattern.sub(right, text)
  output = ctypes.create_unicode_buffer(len(text) + 1)
  size = ctypes.windll.kernel32.LCMapStringEx(
      "zh-TW", 0x04000000, text, len(text), output, len(text), None, None, 0
  )
  text = output[:size] if size == len(text) else text
  for pattern, right in _AFTER:
    text = pattern.sub(right, text)
  return text


def called(text: str, name: str) -> str:
  """把開頭聽錯的名字換回來。只認得內建角色，自訂的名字不猜。"""
  return _CALLED.sub(name, text) if name == "曉妤" else text


def tidy(text: str) -> str:
  """去掉中文字之間的空格，英文單字之間的留著。"""
  return traditional(re.sub(r"(?<![A-Za-z0-9])\s+|\s+(?![A-Za-z0-9])", "", text))


# ----------------- 辨識 -----------------
def _load():
  import sherpa_onnx  # 用到時才載入，開程式才不會變慢

  return sherpa_onnx.OfflineRecognizer.from_sense_voice(
      model=os.path.join(_model_dir(), MODEL), tokens=os.path.join(_model_dir(), TOKENS),
      num_threads=2, language="zh", use_itn=False,  # 開了數字轉換，「十個」會變成「1個」
  )


class Engine:
  """模型載入一次之後留著，閒置一陣子才釋放。"""

  def __init__(self):
    self._lock = threading.Lock()
    self._recognizer = None
    self._used = 0.0

  @property
  def loaded(self) -> bool:
    return self._recognizer is not None

  def _ready(self):
    """要先拿到鎖才能呼叫。"""
    if self._recognizer is None:
      if not installed():
        raise HearingError("本機語音輸入的檔案不見了，請到「語音」重新下載")
      try:
        self._recognizer = _load()
      except Exception as e:  # 缺元件、檔案損壞，套件丟的例外都不一樣
        print(f"[語音輸入] {type(e).__name__}: {e}")
        raise HearingError("本機語音輸入打不開，請到「語音」刪除檔案後重新下載") from e
    self._used = time.monotonic()
    return self._recognizer

  def warm(self) -> None:
    """趁使用者還在說話時先載入，說完才不用等。失敗時留給 recognize 回報。"""

    def load():
      try:
        with self._lock:
          self._ready()
      except HearingError:
        pass

    threading.Thread(target=load, daemon=True).start()

  def recognize(self, raw: bytes) -> str:
    """raw 是 16000 Hz、16 位元、單聲道的聲音。聽不出內容時回傳空字串。"""
    samples = array("h", raw)
    if not samples:
      return ""
    peak = max(max(samples, default=0), -min(samples, default=0), 1)
    scale = min(8, 24000 / peak) / 32768  # 麥克風太小聲時放大一點
    with self._lock:
      recognizer = self._ready()
      try:
        stream = recognizer.create_stream()
        stream.accept_waveform(RATE, [s * scale for s in samples])
        recognizer.decode_stream(stream)
        text = stream.result.text
      except Exception as e:
        print(f"[語音輸入] {type(e).__name__}: {e}")
        raise HearingError("這句沒辦法辨識，請再說一次") from e
      self._used = time.monotonic()
    return tidy(text)

  def unload(self) -> None:
    with self._lock:
      self._recognizer = None

  def unload_if_idle(self, seconds: int = IDLE_SECONDS) -> None:
    # 正在辨識時不等它，下一輪再看
    if self._recognizer and self._lock.acquire(blocking=False):
      try:
        if time.monotonic() - self._used > seconds:
          self._recognizer = None
      finally:
        self._lock.release()


engine = Engine()
