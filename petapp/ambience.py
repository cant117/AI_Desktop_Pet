"""陪讀聲音：雨聲、海浪和輕音樂。全部由程式即時產生，不需要音檔，也沒有版權問題。"""

from array import array
import audioop
import math
import random

from PyQt6.QtCore import QObject, pyqtSignal
import pygame

SOUNDS = {"rain": "雨聲", "sea": "海浪", "music": "輕音樂", "both": "雨聲＋輕音樂"}
RATE = 22050
SECONDS = 32
FADE_MS = 1200
DUCKED = 0.35  # 他說話時把背景聲音調小

# 每 4 秒換一個和弦，全用同一個音階，怎麼接都好聽。數字是 MIDI 音高
_CHORDS = ((48, 55, 64), (45, 52, 60), (41, 48, 57), (43, 50, 59), (48, 55, 64), (40, 52, 59), (41, 53, 60), (43, 50, 62))
_SCALE = (67, 69, 72, 74, 76, 79, 81)


def _noise(rng, low: float, high: float) -> list:
  """濾波後的雜訊。low 越小越悶，high 越大越沒有低頻。"""
  total, fade = RATE * SECONDS, RATE
  smooth = slow = 0.0
  samples = []
  for _ in range(total + fade):
    smooth += low * (rng.random() * 2 - 1 - smooth)
    slow += high * (smooth - slow)
    samples.append(smooth - slow)
  for i in range(fade):  # 尾巴疊到開頭，循環時才聽不出接縫
    ratio = i / fade
    samples[i] = samples[i] * math.sqrt(ratio) + samples[total + i] * math.sqrt(1 - ratio)
  del samples[total:]
  return samples


def _rain(rng) -> list:
  samples = _noise(rng, 0.35, 0.02)
  total = len(samples)
  for _ in range(SECONDS * 14):  # 滴在窗邊的雨滴
    at, pitch, loud = rng.randrange(total), rng.uniform(0.12, 0.35), rng.uniform(0.03, 0.12)
    for i in range(500):
      samples[(at + i) % total] += loud * math.sin(i * pitch) * math.exp(-i / 90)
  return samples


def _sea(rng) -> list:
  samples, waves = _noise(rng, 0.12, 0.004), 4  # 整數個浪，循環才接得上
  step = 2 * math.pi * waves / len(samples)
  return [x * (0.25 + 0.75 * (0.5 - 0.5 * math.cos(i * step)) ** 1.6) for i, x in enumerate(samples)]


def _note(samples: list, start: float, pitch: int, seconds: float, loud: float) -> None:
  """像音樂盒的柔和音色。超過結尾的部分繞回開頭。"""
  total, step = len(samples), 2 * math.pi * 440 * 2 ** ((pitch - 69) / 12) / RATE
  at, length, sin = int(start * RATE), int(seconds * RATE), math.sin
  decay, attack = math.exp(-4.5 / length), RATE // 50
  level = loud
  for i in range(length):
    level *= decay
    phase = i * step
    value = level * (sin(phase) + 0.25 * sin(2 * phase) + 0.08 * sin(3 * phase))
    samples[(at + i) % total] += value * i / attack if i < attack else value


def _music(rng) -> list:
  samples = [0.0] * (RATE * SECONDS)
  last = 3
  for bar, chord in enumerate(_CHORDS):
    for order, pitch in enumerate(chord):
      _note(samples, bar * 4 + order * 0.12, pitch, 4.5, 0.16)
    for beat in (0.5, 1.5, 2, 3):
      if rng.random() < 0.7:
        last = max(0, min(len(_SCALE) - 1, last + rng.choice((-2, -1, -1, 1, 1, 2))))
        _note(samples, bar * 4 + beat, _SCALE[last], 2.4, 0.13)
  return samples


def render(kind: str) -> bytes:
  """產生可以無縫循環的 16 位元單聲道聲音。"""
  rng = random.Random(222)
  if kind == "both":
    rain, music = _level(_rain(rng), 0.10), _level(_music(rng), 0.32)
    samples = [a + b for a, b in zip(rain, music)]
  else:
    make, peak = {"rain": (_rain, 0.22), "sea": (_sea, 0.4), "music": (_music, 0.5)}[kind]
    samples = _level(make(rng), peak)
  return array("h", [max(-32767, min(32767, int(x * 32767))) for x in samples]).tobytes()


def _level(samples: list, peak: float) -> list:
  scale = peak / max(max(samples), -min(samples), 1e-9)
  return [x * scale for x in samples]


class Ambience(QObject):
  changed = pyqtSignal()
  failed = pyqtSignal(str)

  def __init__(self, settings: dict):
    super().__init__()
    self._settings = settings
    self._cache = {}
    self._sound = None
    self._worker = None
    self._ducked = False
    self.playing = False

  def play(self) -> None:
    kind = self._settings["sound"]
    if kind not in SOUNDS:
      kind = self._settings["sound"] = "rain"
    self.playing = True
    self.changed.emit()
    if kind in self._cache:
      self._start(kind)
    elif not self._worker:  # 第一次要花一兩秒產生，放到背景做
      from .workers import TaskWorker

      self._worker = TaskWorker(lambda: (kind, render(kind)))
      self._worker.succeeded.connect(self._made)
      self._worker.finished.connect(self._done)
      self._worker.start()

  def _made(self, result: tuple) -> None:
    kind, raw = result
    self._cache[kind] = raw

  def _done(self) -> None:
    self._worker = None
    if self.playing:  # 產生的時候可能已經改選別的
      self.play()

  def _start(self, kind: str) -> None:
    try:
      if not pygame.mixer.get_init():
        pygame.mixer.init()
      rate, _, channels = pygame.mixer.get_init()
      raw = audioop.ratecv(self._cache[kind], 2, 1, RATE, rate, None)[0]
      if channels == 2:
        raw = audioop.tostereo(raw, 2, 1, 1)
      sound = pygame.mixer.Sound(buffer=raw)
      self._halt()
      self._sound = sound
      self.set_volume()
      sound.play(loops=-1, fade_ms=FADE_MS)
    except pygame.error as e:
      self.playing = False
      self.changed.emit()
      self.failed.emit(f"陪讀聲音播放失敗：{e}")

  def set_volume(self) -> None:
    if self._sound:
      self._sound.set_volume(self._settings["volume"] / 100 * (DUCKED if self._ducked else 1))

  def duck(self, on: bool) -> None:
    self._ducked = on
    self.set_volume()

  def _halt(self) -> None:
    if self._sound and pygame.mixer.get_init():
      self._sound.fadeout(400)
    self._sound = None

  def stop(self) -> None:
    self.playing = False
    self._halt()
    self.changed.emit()

  def close(self) -> None:
    self.stop()
    if self._worker:
      self._worker.wait(5000)
