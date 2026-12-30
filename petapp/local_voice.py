"""本機配音：聽一小段錄音，就用那個聲音念出文字。全程在使用者的電腦上執行。

執行程式和內建大腦共用（llama.cpp），模型是 Qwen3-TTS 1.7B（Apache 2.0）。
"""

from array import array
import base64
import io
import os
import re
import shutil
import threading
import time
import wave

import requests

from . import local_ai
from .errors import LLMError
from .local_ai import Download

FOLDER = local_ai.VOICE_DIR
SOURCE = "https://huggingface.co/ggml-org/Qwen3-TTS-12Hz-1.7B-Base-GGUF/resolve/ca27d74bc954b73dadab5b71ca265d87fc861a7c"
MODEL = Download(
    "Qwen3-TTS-12Hz-1.7B-Base-Q4_K_M.gguf",
    f"{SOURCE}/Qwen3-TTS-12Hz-1.7B-Base-Q4_K_M.gguf",
    1035965280,
    "8d18c94acb2addd042f97da63c98be144eafa76d0d9495177eab65130cf85129",
)
SPEAKER = Download(  # 聽出音色、把結果變成聲音
    "mmproj-Qwen3-TTS-12Hz-1.7B-Base-Q8_0.gguf",
    f"{SOURCE}/mmproj-Qwen3-TTS-12Hz-1.7B-Base-Q8_0.gguf",
    446422912,
    "6fd65188839bcd6ecc91b277ad471e22a0edfada4699a0fe82f1165c18cfcce2",
)
DOWNLOAD_GB = round((MODEL.size + SPEAKER.size) / 1e9, 1)
IDLE_SECONDS = 10 * 60  # 這麼久沒說話就把記憶體還給電腦

# (顯示卡至少要剩多少 MB, 主模型放幾層到顯示卡)。留空間給聊天模型，8 GB 的顯示卡才能兩個一起用
PLANS = ((7500, "99"), (2200, "0"))
SEEDS = (7, 8, 9)  # 固定起點，每一句的聲音才會一致。念壞時換下一個


# ----------------- 檔案 -----------------
def _path(file: Download) -> str:
  return os.path.join(FOLDER, file.name)


def installed() -> bool:
  """都是核對過雜湊才改成正式名稱，所以存在就代表完整。"""
  return all(map(os.path.isfile, (local_ai.engine_exe(), _path(MODEL), _path(SPEAKER))))


def install(progress=lambda done, total: None, cancelled=lambda: False) -> None:
  files = [f for f in (SPEAKER, MODEL) if not os.path.isfile(_path(f))]
  if not os.path.isfile(local_ai.engine_exe()):
    files.insert(0, local_ai.ENGINE)
  local_ai.install_files(files, FOLDER, progress, cancelled)


def remove() -> None:
  engine.unload()
  shutil.rmtree(FOLDER)
  local_ai.remove_unused_engine()


# ----------------- 合成 -----------------
class _Server(local_ai.Server):
  name = "本機配音"
  place = "語音"

  def _ready(self, model: str) -> bool:
    return installed()

  def _options(self, model: str) -> list:
    options = [
        "-m", _path(MODEL), "-mm", _path(SPEAKER),
        "-c", "1024", "-np", "1", "-b", "128", "-ub", "128", "--fit", "off",
    ]
    listing = self._list_devices()
    for memory, layers in PLANS:
      device = local_ai.choose_device(listing, memory)
      if device != "none":
        self._on_gpu = True
        return options + ["-dev", device, "-ngl", layers]
    self._on_gpu = False
    return options + ["-dev", "none", "-ngl", "0", "--no-mmproj-offload"]


def language(text: str) -> str:
  if re.search(r"[\u3040-\u30ff]", text):
    return "ja"
  if re.search(r"[\uac00-\ud7af]", text):
    return "ko"
  return "zh" if re.search(r"[\u3400-\u9fff]", text) or not re.search(r"[A-Za-z]{2}", text) else "en"


def readable(text: str) -> str:
  """模型會把「著涼」念成「助涼」，寫成「着」就念對。著名、顯著這類本來就念ㄓㄨˋ的不換。"""
  if language(text) != "zh":
    return text
  return re.sub(r"(?<![顯名巨專原編論土昭卓拙譯遺])著(?![名作稱述者])", "着", text)


def _broken(samples, rate: int, text: str) -> bool:
  """幾乎沒有聲音，或長得不合理（模型偶爾會停不下來）。"""
  silent = sum(abs(s) > 600 for s in samples) < rate * 0.08
  return silent or len(samples) / rate > 4 + 0.6 * len(text)


class Engine:
  """需要時才載入，閒置一陣子就釋放。可以從任何執行緒使用，一次念一句。"""

  def __init__(self):
    self._lock = threading.Lock()
    self._sample = ("", "")
    self.server = _Server()

  @property
  def loaded(self) -> bool:
    return self.server.running

  def warm(self, path: str) -> None:
    """角色開始想回覆時就先載入，第一句才不用多等。"""
    if not self.loaded and installed():
      threading.Thread(target=self._warm, args=(path,), daemon=True).start()

  def _warm(self, path: str) -> None:
    try:
      self.synthesize(path, "嗯。")  # 顯示卡第一次合成要多花幾秒準備
    except LLMError:
      pass  # 真的要念的時候會再回報

  def synthesize(self, path: str, text: str) -> bytes:
    """用 path 這段錄音的聲音念出 text，回傳 WAV。"""
    with self._lock:
      if self._sample[0] != path:
        try:
          with open(path, "rb") as f:
            self._sample = (path, base64.b64encode(f.read()).decode())
        except OSError as e:
          raise LLMError("找不到這個音色的錄音檔，請重新加入") from e
      for seed in SEEDS:
        samples, rate = self._speak(text, seed)
        if not _broken(samples, rate, text):
          break
      self.server.touch()
    if not samples:
      raise LLMError("這一句沒有可以念的內容")
    output = io.BytesIO()
    with wave.open(output, "wb") as target:
      target.setparams((1, 2, rate, 0, "NONE", ""))
      target.writeframes(samples.tobytes())
    return output.getvalue()

  def _speak(self, text: str, seed: int) -> tuple:
    body = {
        "input": readable(text), "lang": language(text), "speaker_ref_b64": self._sample[1],
        "seed": seed, "response_format": "pcm16",
    }
    for last in (False, True):
      url, key = self.server.ensure(MODEL.name)
      try:
        response = requests.post(
            url.removesuffix("/v1") + "/tts", json=body,
            headers={"Authorization": f"Bearer {key}"}, timeout=(5, 180),
        )
      except requests.exceptions.Timeout as e:
        self.server.stop()
        raise LLMError("本機配音太久沒有回應，電腦可能太忙了") from e
      except requests.exceptions.RequestException as e:
        if last or not self.server.crashed():
          raise LLMError("本機配音中斷了，請再試一次") from e
        continue  # 多半是遊戲把顯示卡的記憶體用完了，改用處理器再念一次
      if response.status_code != 200:
        raise LLMError(f"本機配音沒辦法念這一句（{response.status_code}）")
      rate = re.search(r"rate=(\d+)", response.headers.get("Content-Type", ""))
      samples = array("h")
      samples.frombytes(response.content[: len(response.content) // 2 * 2])
      return samples, int(rate[1]) if rate else 24000

  def unload(self) -> None:
    self.server.stop()

  def unload_if_idle(self) -> None:
    self.server.stop_if_idle(IDLE_SECONDS)


engine = Engine()
