"""背景執行緒：聊天、記憶整理、陪玩、一次性工作。"""

from datetime import datetime
import threading
import time

from PyQt6.QtCore import QThread, pyqtSignal

from .diary import NOTE_TITLE, diary_batches, keyword_row, picked_rows
from .llm import Cancelled, RECALL_TIMEOUT, LLMClient, LLMError, runs_locally
from .memory import diary_prompt, parse_diary
from .text import MOOD_INSTRUCTION, clean_reply
from .tools import (
    TOOL_PICKER,
    VISION_SYSTEM,
    capture_screen,
    get_active_window,
    image_message,
    obvious_tools,
    wants_focus,
    wants_look,
)

COMPANION_TOKENS = 150
IGNORED_WINDOWS = ("桌面", "工作管理員", "Program Manager", "Task Manager")


def now_text() -> str:
  now = datetime.now()
  return f"{now:%Y-%m-%d %H:%M}（星期{'一二三四五六日'[now.weekday()]}）"


def build_system(persona: str, *context: str, clock: bool = True) -> str:
  return "\n\n".join([
      persona,
      *filter(None, context),
      *([f"【現在時間】：{now_text()}"] if clock else []),
      MOOD_INSTRUCTION,
  ])


class ChatWorker(QThread):
  partial = pyqtSignal(str)
  succeeded = pyqtSignal(str, str)  # 文字, 情緒
  failed = pyqtSignal(str)

  def __init__(
      self,
      profile,
      system,
      history,
      prompt,
      runner,
      max_tokens,
      temperature,
      image=None,
      vision_profile=None,
      remember=None,
      tool_request="",
      name="",
      recall_request=None,
  ):
    """runner 為 None 時不提供工具；remember 是寫進對話記錄的簡短版本。

    tool_request 有內容時，先單獨判斷這句話要用哪個工具並執行，再請角色說出結果。
    """
    super().__init__()
    self._tool_request = tool_request
    self._recall_request = recall_request
    self._recalled = threading.Event()
    self.recalled = None
    self._name = name
    self.remember = remember or prompt
    self._prompt = prompt
    self._image = image
    self._profile = profile
    self._vision_profile = vision_profile
    self._client = LLMClient(profile)
    self._system = system
    self._history = list(history)
    self._cancelled = False
    self._runner = self._run_tool = runner
    self._max_tokens = max_tokens
    self._temperature = temperature
    self._last_partial = ""

  def cancel(self):
    self._cancelled = True
    self._recalled.set()
    self._client.cancel()

  def _search_again(self):
    query, journal, today, notes = self._recall_request
    deadline = time.monotonic() + RECALL_TIMEOUT
    client = LLMClient(self._profile)
    if client.kind == "ollama":
      client.match_chat_context(
          self._system, self._history + [self._message()], self._max_tokens,
          self._runner.definitions() if self._runner else None,
      )
    result = []

    def search():
      try:
        if runs_locally(self._profile):
          selected = []
          for listing, rows in diary_batches(journal, notes.entries):
            if self._recalled.is_set() or time.monotonic() >= deadline:
              return
            selected = picked_rows(client.pick_diary(self.remember, listing), rows)
            if selected:
              break
        else:
          words = client.keywords(query)
          entry = keyword_row(journal, words, query, today)
          selected = [entry] if entry else []
        result.append(selected)
      except Exception:
        pass  # 搜尋失敗仍照常聊天
      finally:
        self._recalled.set()

    threading.Thread(target=search, daemon=True).start()
    if not self._recalled.wait(max(0, deadline - time.monotonic())) or self._cancelled:
      self._recalled.set()
      client.cancel()
      return
    if not result or time.monotonic() > deadline:
      return
    entries = result[0]
    self.recalled = (self.remember, query, today, runs_locally(self._profile)), journal, entries
    if entries:
      clock = self._prompt.partition(NOTE_TITLE)[0]
      self._prompt = clock + notes.prompt(self.remember, today, journal, entries)

  def _message(self) -> dict:
    if not self._image:
      return {"role": "user", "content": self._prompt}
    if self._vision_profile["id"] == self._profile["id"]:
      return image_message(self._prompt, self._image)
    # 聊天模型看不懂圖片：先請視覺模型描述，再交給角色回答
    chat_client = self._client
    self._client = LLMClient(self._vision_profile)
    if self._cancelled:
      raise Cancelled()
    seen = self._client.chat(
        VISION_SYSTEM,
        [image_message(f"請詳細描述這張圖片，並留意這個要求：{self._prompt}", self._image)],
        max_tokens=600,
        temperature=0.3,
    )
    self._client = chat_client
    if self._cancelled:
      raise Cancelled()
    return {
        "role": "user",
        "content": f"{self._prompt}\n\n圖片內容（由視覺模型描述）：\n{seen.strip()}",
    }

  def _use_tools_first(self) -> None:
    system = f"{TOOL_PICKER}現在是 {now_text()}。"
    # 主人沒有提到螢幕，就不讓模型自己決定去看
    tools = [
        tool for tool in self._runner.definitions()
        if (tool["name"] != "look_at_screen" or wants_look(self._tool_request))
        and (tool["name"] != "start_focus" or wants_focus(self._tool_request))
    ]
    calls = obvious_tools(self._tool_request) or self._client.pick_tools(
        system, self._tool_request, tools
    )
    results = []
    for name, arguments in calls:
      if self._cancelled:
        raise Cancelled()
      results.append(self._runner(name, arguments))
    if results:
      self._prompt += (
          "\n（你剛才已經動手做了，結果是：" + "；".join(results)
          + "。用自己的話簡短告訴主人結果，沒有成功就老實說。最後加一個神情標記。）"
      )
      self._run_tool = lambda name, arguments: "剛才已經做過了，不用再做一次"

  def _on_text(self, raw):
    text, _ = clean_reply(raw, streaming=True, name=self._name)
    if text and text != self._last_partial:
      self._last_partial = text
      self.partial.emit(text)

  def run(self):
    try:
      if self._cancelled:
        return
      if self._tool_request and self._runner:
        self._use_tools_first()
      elif self._recall_request:
        try:
          self._search_again()
        except Exception:
          pass  # 額外搜尋不可阻止原本的請求
      if self._cancelled:
        return
      raw = self._client.chat(
          self._system,
          self._history + [self._message()],
          max_tokens=self._max_tokens,
          temperature=self._temperature,
          tools=self._runner.definitions() if self._runner else None,
          run_tool=self._run_tool,
          on_text=self._on_text,
      )
      text, mood = clean_reply(raw, name=self._name)
      self.succeeded.emit(text or "主人，已經處理好了", mood)
    except Cancelled:
      pass
    except LLMError as e:
      self.failed.emit(str(e))
    except Exception as e:
      self.failed.emit(f"發生未預期的錯誤：{type(e).__name__}: {e}")


class DiaryWorker(QThread):
  written = pyqtSignal(str, dict, list)  # 日記, 新增的印象, 移除的印象
  failed = pyqtSignal(str)

  def __init__(self, profile, *details):
    super().__init__()
    self.discarded = False
    self.owner = None
    self._client = LLMClient(profile)
    self._system, self._prompt = diary_prompt(*details)

  def cancel(self):
    self._client.cancel()

  def run(self):
    try:
      raw = self._client.chat(
          self._system,
          [{"role": "user", "content": self._prompt}],
          max_tokens=800,
          temperature=0.3,
      )
      self.written.emit(*parse_diary(clean_reply(raw)[0]))
    except Cancelled:
      pass
    except (LLMError, ValueError) as e:
      self.failed.emit(str(e))


class CompanionWorker(QThread):
  commentary = pyqtSignal(str, str)
  failed = pyqtSignal(str)

  def __init__(self, chat_profile, vision_profile, persona, memory_text, interval):
    super().__init__()
    self._chat_profile = chat_profile
    self._vision_profile = vision_profile
    self._persona = persona
    self._memory_text = memory_text
    self._interval = interval
    self._stop = threading.Event()
    self._client = None

  def cancel(self):
    self._stop.set()
    client = self._client
    if client:
      client.cancel()

  def _ask(self, profile, system, message, tokens, temperature):
    self._client = LLMClient(profile)
    if self._stop.is_set():
      raise Cancelled()
    return self._client.chat(
        system, [message], max_tokens=tokens, temperature=temperature
    )

  def run(self):
    last_frame, errors = None, 0
    while not self._stop.wait(self._interval):
      title, is_self = get_active_window()
      if not title or is_self or any(x in title for x in IGNORED_WINDOWS):
        continue
      try:
        image, frame = capture_screen((960, 540), 60)
        if last_frame and _difference(frame, last_frame) < 1.5:
          continue  # 畫面幾乎沒變，省下一次請求
        last_frame = frame
        raw = self._comment(title, image)
        errors = 0
        text, mood = clean_reply(raw)
        if text and not self._stop.is_set():
          self.commentary.emit(text, mood)
      except Cancelled:
        return
      except (LLMError, OSError) as e:
        errors += 1
        print(f"[陪玩] {e}")
        if errors >= 3:
          self.failed.emit(str(e))
          return

  def _comment(self, title, image):
    system = build_system(self._persona, self._memory_text)
    request = (
        "請依照你的人設，對主人的操作或當前狀況做出即興短評（打氣、吐槽、驚呼或嘲諷），"
        "1~2 句以內。"
    )
    if self._vision_profile["id"] == self._chat_profile["id"]:
      # 聊天模型自己看得懂圖，一次請求就夠
      message = image_message(f"主人正在使用《{title}》，這是現在的畫面。{request}", image)
      return self._ask(self._chat_profile, system, message, COMPANION_TOKENS, 0.8)

    look = (
        f"主人正在玩遊戲或操作視窗『{title}』。請觀察畫面，簡述當前戰況或狀態："
        "（例如：激烈戰鬥、角色陣亡黑白畫面、大獲全勝、殘血危急、選角色裝備、或掛機中？）"
        "重點說明即可，25字以內。"
    )
    status = self._ask(
        self._vision_profile, VISION_SYSTEM, image_message(look, image), 150, 0.3
    )
    prompt = f"【陪玩情境】：主人正在使用《{title}》，你瞥見畫面：『{status.strip()}』。{request}"
    message = {"role": "user", "content": prompt}
    return self._ask(self._chat_profile, system, message, COMPANION_TOKENS, 0.8)


def _difference(a: bytes, b: bytes) -> float:
  return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


class TaskWorker(QThread):
  """在背景執行一個函式，給設定頁的「測試連線」等按鈕使用。"""

  succeeded = pyqtSignal(object)
  failed = pyqtSignal(str)

  def __init__(self, function):
    super().__init__()
    self._function = function

  def run(self):
    try:
      self.succeeded.emit(self._function())
    except LLMError as e:
      self.failed.emit(str(e))
    except Exception as e:
      self.failed.emit(f"{type(e).__name__}: {e}")


class FileDownload(QThread):
  """下載內建大腦或本機配音。關閉桌寵或按取消都會保留進度，下次接著下載。"""

  progress = pyqtSignal(object, object)  # 位元組會超過 32 位元整數
  succeeded = pyqtSignal()
  failed = pyqtSignal(str)
  cancelled = pyqtSignal()

  def __init__(self, install):
    """install(progress, cancelled) 負責下載和核對。"""
    super().__init__()
    self._install = install
    self._cancelled = False
    self._shown = 0.0

  def cancel(self):
    self._cancelled = True

  def _on_progress(self, done, total):
    now = time.monotonic()
    if now - self._shown > 0.2 or done == total:
      self._shown = now
      self.progress.emit(done, total)

  def run(self):
    try:
      self._install(self._on_progress, lambda: self._cancelled)
      self.succeeded.emit()
    except Cancelled:
      self.cancelled.emit()
    except LLMError as e:
      self.failed.emit(str(e))
    except OSError as e:
      self.failed.emit(f"檔案寫入失敗：{e.strerror or e}")
