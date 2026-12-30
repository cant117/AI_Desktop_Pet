"""AI 可以呼叫的電腦工具：開程式、開網頁、看螢幕、設提醒、查電腦狀態。"""

import base64
import ctypes
from ctypes import wintypes
import io
import os
import re
from urllib.parse import urlparse
import webbrowser
from datetime import datetime, timedelta

from PIL import ImageGrab
import psutil

from .diary import logical_day
from .llm import LLMClient
from .memory import REPEATS, first_due

TOOLS = [
    {
        "name": "open_browser",
        "description": "打開使用者的網頁瀏覽器，可指定網址（例如 YouTube、Google、巴哈姆特等）",
        "parameters": {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "要開啟的完整網址，未指定則使用 https://www.google.com",
                }
            },
        },
    },
    {
        "name": "open_application",
        "description": "啟動電腦已安裝的軟體、遊戲或系統工具，如 Steam、Discord、Spotify、小算盤、工作管理員",
        "parameters": {
            "type": "object",
            "properties": {
                "app_name": {
                    "type": "string",
                    "description": "軟體或遊戲名稱，例如 steam, discord, 小算盤",
                }
            },
            "required": ["app_name"],
        },
    },
    {
        "name": "look_at_screen",
        "description": "截取使用者當前的電腦螢幕畫面並進行視覺分析。當主人問『看我螢幕』、『我在幹嘛』、『看這個』時呼叫此工具。",
        "parameters": {
            "type": "object",
            "properties": {
                "focus_hint": {
                    "type": "string",
                    "description": "主人特別想看的焦點或問題（可為空）",
                }
            },
        },
    },
    {
        "name": "set_reminder",
        "description": "設定提醒，時間到了會主動叫主人。『十分鐘後提醒我』填 minutes；『晚上八點叫我』『每天早上八點』『每週三下午三點』填 time，需要時加上 repeat 與 weekday。",
        "parameters": {
            "type": "object",
            "properties": {
                "content": {"type": "string", "description": "提醒內容"},
                "minutes": {"type": "number", "description": "幾分鐘後提醒"},
                "time": {"type": "string", "description": "24 小時制時間，例如 20:00"},
                "repeat": {
                    "type": "string",
                    "enum": ["once", "daily", "weekdays", "weekly"],
                    "description": "重複方式，預設 once",
                },
                "weekday": {
                    "type": "integer",
                    "description": "repeat 為 weekly 時的星期，1 是週一，7 是週日",
                },
            },
            "required": ["content"],
        },
    },
    {
        "name": "list_reminders",
        "description": "列出主人目前還沒到時間的提醒事項",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "start_focus",
        "description": "開始專注模式（番茄鐘），期間會安靜陪主人工作，時間到提醒休息。當主人說『我要專心工作』、『陪我讀書』時呼叫。",
        "parameters": {
            "type": "object",
            "properties": {
                "minutes": {
                    "type": "integer",
                    "description": "每輪專注幾分鐘，主人沒說就不要填",
                }
            },
        },
    },
    {
        "name": "get_system_status",
        "description": "獲取目前電腦的 CPU、記憶體使用率與電池電量",
        "parameters": {"type": "object", "properties": {}},
    },
]

# 小模型常常嘴上答應卻沒有動作，所以在人設之外再講清楚
TOOL_RULE = (
    "【工具使用】：主人要你設定提醒、開網頁、開程式、專注計時或查看電腦狀態時，"
    "一定要先呼叫對應的工具，成功後才回覆。沒有呼叫工具就等於沒做，不可以假裝做好了。"
)
TOOL_NOTE = "\n（系統附註：如果這句話是要你做事，請先呼叫工具再回覆。）"
_WANTS_ACTION = re.compile(
    r"提醒|叫我|叫醒|鬧鐘|打開|開啟|啟動|幫我開|專心|專注|番茄鐘|電量|電池|CPU|記憶體|電腦.*(?:卡|慢|狀態)",
    re.IGNORECASE,
)
_CLOCK = r"(?:\d{1,2}|[一二三四五六七八九十兩]{1,3}) ?(?:點|[:：]\d\d)"
_WHEN = re.compile(_CLOCK + r"|(?:\d+|[一二三四五六七八九十兩半]+) ?個?半?(?:分鐘?|小時|鐘頭)[之以]?後")
# 「幫我記得八點倒垃圾」是要提醒，「幫我記得我喜歡貓」只是要他記住，所以還要有時間
_KEEP_IN_MIND = re.compile(
    r"(?:[幫替]我|請[你妳]?|麻煩[你妳]?|要|^|[，,。 ])(?:記得|記住|記一下|記著|記下)|[別不]要?讓我忘|怕(?:我|自己)?會?忘"
)
_PAST = re.compile(r"昨|前[天晚]|上次|之前|以前|剛才|剛剛")
_DAY_AHEAD = re.compile(
    r"(大後|後|明)[天日早晚](?:[要請]|記得|提醒我|叫我)*(?:早上|上午|中午|下午|傍晚|晚上|凌晨|半夜)?的? ?" + _CLOCK
)


_WANTS_LOOK = re.compile(r"螢幕|畫面|我在(?:幹嘛|幹什麼|做什麼|看什麼|玩什麼)|look_at_screen")
_LOOK_NOW = re.compile(
    r"(?:曉妤|[你妳快來，, ]|幫我|可以)*看(?:一看|看|一下|一眼|下)*(?:我的?|這個|目前的?)*(?:螢幕|畫面)"
)
_FOCUS_NOW = re.compile(r"(?:曉妤|[那好，, ]|現在)*(?:我(?:要|想要?|準備要?)|[你妳]?陪我)(?:開始|來)?專[心注]")
# 人設很長時，本機的小模型幾乎不會呼叫工具，所以先用這段簡短的提示單獨問一次
TOOL_PICKER = (
    "你負責判斷主人這句話要不要使用工具。需要時呼叫對應的工具，不需要時只回答「不用」。"
)


def wants_action(text: str) -> bool:
  return bool(
      _WANTS_ACTION.search(text)
      or (_KEEP_IN_MIND.search(text) and _WHEN.search(text) and not _PAST.search(text))
  )


def wants_look(text: str) -> bool:
  return bool(_WANTS_LOOK.search(text))


def may_need_tool(text: str) -> bool:
  return wants_action(text) or wants_look(text)


def spoken_repeat(text: str) -> str:
  """小模型常會嘴上說「每天」，卻只設定一次。"""
  if re.search(r"每個?(?:平日|工作日|上班日)|平日", text):
    return "weekdays"
  if re.search(r"每[天日]|天天|每個?(?:早上|晚上|中午)", text):
    return "daily"
  if re.search(r"每個?(?:週|周|星期|禮拜)", text):
    return "weekly"
  return ""


def spoken_weekdays(text: str) -> list:
  """主人說到星期幾，1 是週一、7 是週日。"""
  return ["一二三四五六日".find(day) + 1 or 7
          for day in re.findall(r"(?:週|周|星期|禮拜)([一二三四五六日天])", text)]


def spoken_days_ahead(text: str) -> int:
  """「明天晚上八點」是 1。「今晚八點提醒我帶明天的便當」是 0，明天要接著時間才算。"""
  found = _DAY_AHEAD.search(text)
  return {"明": 1, "後": 2, "大後": 3}[found[1]] if found else 0


def wants_focus(text: str) -> bool:
  """「我今天很專心」只是在聊天，不是要開始計時。"""
  return not re.search(r"[很好超太真蠻滿沒不][^，。]?專[心注]", text)


def obvious_tools(text: str) -> list:
  """意思很明顯的要求，不用再問模型，免得它選錯或沒有動作。回傳 [(名稱, 參數), ...]。"""
  if re.search(r"[不沒別]|但是?|可是|[嗎？?]|提醒|叫我|打開|開啟|幫我開", text):
    return []
  if _LOOK_NOW.match(text):
    return [("look_at_screen", {})]
  if _FOCUS_NOW.match(text):
    minutes = re.search(r"(\d+) ?分", text)
    return [("start_focus", {"minutes": int(minutes[1])} if minutes else {})]
  return []


SYSTEM_APPS = {
    "notepad": "notepad.exe",
    "記事本": "notepad.exe",
    "calc": "calc.exe",
    "calculator": "calc.exe",
    "小算盤": "calc.exe",
    "計算機": "calc.exe",
    "taskmgr": "taskmgr.exe",
    "工作管理員": "taskmgr.exe",
    "explorer": "explorer.exe",
    "檔案總管": "explorer.exe",
    "cmd": "cmd.exe",
    "spotify": "spotify:",
    "discord": "discord:",
    "steam": "steam://open/main",
}

VISION_SYSTEM = "你是畫面觀察助理，請用繁體中文簡短描述看到的內容。"


# ----------------- 視窗與螢幕 -----------------
def get_active_window():
  """回傳 (視窗標題, 是否為桌寵自己的視窗)。"""
  user32 = ctypes.windll.user32
  user32.GetForegroundWindow.restype = wintypes.HWND
  hwnd = wintypes.HWND(user32.GetForegroundWindow())
  length = user32.GetWindowTextLengthW(hwnd)
  title = ctypes.create_unicode_buffer(length + 1)
  user32.GetWindowTextW(hwnd, title, length + 1)
  pid = wintypes.DWORD()
  user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
  return title.value, pid.value == os.getpid()


def capture_screen(max_size=(1280, 720), quality=75):
  """回傳 (base64 JPEG, 極小灰階縮圖)，縮圖用來判斷畫面有沒有變化。"""
  shot = ImageGrab.grab().convert("RGB")
  fingerprint = shot.resize((32, 18)).convert("L").tobytes()
  shot.thumbnail(max_size)
  buffer = io.BytesIO()
  shot.save(buffer, format="JPEG", quality=quality)
  return base64.b64encode(buffer.getvalue()).decode("ascii"), fingerprint


def image_message(text: str, image: str) -> dict:
  return {
      "role": "user",
      "content": [
          {"type": "image", "data": image},
          {"type": "text", "text": text},
      ],
  }


# ----------------- 尋找已安裝的程式 -----------------
def find_start_menu_app(name: str):
  """在開始功能表找捷徑；只會開啟已安裝的程式，不執行任意指令。"""
  if len(name) < 2:
    return None
  best = None
  for root in (os.environ.get("ProgramData"), os.environ.get("APPDATA")):
    if not root:
      continue
    menu = os.path.join(root, "Microsoft", "Windows", "Start Menu", "Programs")
    for folder, _, files in os.walk(menu):
      for filename in files:
        stem, ext = os.path.splitext(filename)
        title = stem.lower()
        if ext.lower() not in (".lnk", ".url", ".appref-ms"):
          continue
        if name not in title or "uninstall" in title or "解除安裝" in title:
          continue
        # 名稱越短代表越接近使用者說的那個程式
        if best is None or len(title) < len(best[0]):
          best = (title, os.path.join(folder, filename))
  return best[1] if best else None


# ----------------- 工具執行 -----------------
class ToolRunner:

  def __init__(self, apps: dict, vision_profile, reminders, start_focus=None, request: str = ""):
    """request 是主人的原話，用來補上模型漏填的重複方式。"""
    self.apps = dict(apps)
    self.vision_profile = vision_profile
    self.reminders = reminders
    self.start_focus = start_focus
    self.request = request

  def definitions(self) -> list:
    if self.vision_profile:
      return TOOLS
    return [t for t in TOOLS if t["name"] != "look_at_screen"]

  def __call__(self, name: str, arguments: dict) -> str:
    handler = {
        "open_browser": self._open_browser,
        "open_application": self._open_application,
        "look_at_screen": self._look_at_screen,
        "set_reminder": self._set_reminder,
        "list_reminders": self._list_reminders,
        "start_focus": self._start_focus,
        "get_system_status": self._system_status,
    }.get(name)
    if handler is None:
      return f"未知工具: {name}"
    try:
      return handler(arguments)
    except Exception as e:  # 工具失敗要讓 AI 知道，而不是中斷整段對話
      return f"執行失敗: {e}"

  def _open_browser(self, arguments) -> str:
    url = str(arguments.get("url") or "https://www.google.com").strip()
    if "://" not in url:
      url = "https://" + url
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
      return "執行失敗: 只能開啟 http 或 https 網址"
    webbrowser.open(url)
    return f"成功打開瀏覽器，網址: {url}"

  def _open_application(self, arguments) -> str:
    app = str(arguments.get("app_name") or "").lower().strip()
    if not app:
      return "執行失敗: 沒有指定程式名稱"
    custom = {k.lower(): v for k, v in self.apps.items()}
    target = custom.get(app) or SYSTEM_APPS.get(app)
    if target is None:
      target = next(
          (v for k, v in custom.items() if k in app or (len(app) > 1 and app in k)),
          None,
      )
    target = target or find_start_menu_app(app)
    if target is None:
      return f"找不到「{app}」。可以請主人到控制面板的「應用程式」頁加入它的路徑。"
    os.startfile(target)
    return f"已成功為主人啟動 {app}！"

  def _look_at_screen(self, arguments) -> str:
    if not self.vision_profile:
      return "主人沒有開啟看螢幕的功能"
    prompt = (
        "請用繁體中文簡要觀察並描述這個電腦畫面。主人目前正在做什麼？"
        "（例如在寫程式、看影片、打遊戲、聊天？）重點說明即可，50字以內。"
    )
    hint = str(arguments.get("focus_hint") or "").strip()
    if hint:
      prompt += f" 主人特別想問：{hint}"
    image, _ = capture_screen()
    seen = LLMClient(self.vision_profile).chat(
        VISION_SYSTEM, [image_message(prompt, image)], max_tokens=300, temperature=0.3
    )
    return (
        "【視覺感測回報】：你剛才瞥了一眼主人的螢幕，看到以下內容：『"
        f"{seen.strip() or '畫面有些模糊，沒看清楚。'}』。"
        "請根據你的人設向主人說出你的真實吐槽或評價。"
    )

  def _set_reminder(self, arguments) -> str:
    content = str(arguments.get("content") or "")
    clock = str(arguments.get("time") or "")
    if not clock:
      due = self.reminders.add(content, float(arguments.get("minutes") or 0))
      return f"提醒已設定，會在 {due:%m/%d %H:%M} 通知主人"
    repeat = str(arguments.get("repeat") or "").replace("once", "") or spoken_repeat(self.request)
    weekday = int(arguments.get("weekday") or 0)
    if self.request:  # 小模型會自己填一個主人沒說過的星期
      days = spoken_weekdays(self.request)
      weekday = weekday if weekday in days else days[0] if days else 0
    due = first_due(clock, repeat, weekday or None)
    if weekday and re.search(r"下個?(?:週|周|星期|禮拜)", self.request):
      if due.isocalendar()[:2] == datetime.now().isocalendar()[:2]:
        due += timedelta(days=7)
    ahead = spoken_days_ahead(self.request)
    if ahead and not repeat and not weekday:
      now = datetime.now()
      # 半夜還沒睡時說的「明天」，是指睡醒之後
      day = logical_day(now) + timedelta(days=ahead)
      due = max(due, datetime.combine(day, due.time()))
    self.reminders.add_at(content, due, repeat)
    label = f"（{REPEATS[repeat]}重複）" if repeat else ""
    day = "一二三四五六日"[due.weekday()]
    return f"提醒已設定，{'第一次' if repeat else ''}會在 {due:%m/%d}（週{day}）{due:%H:%M} 通知主人{label}"

  def _list_reminders(self, arguments) -> str:
    items = self.reminders.items()
    if not items:
      return "目前沒有任何提醒"
    return "\n".join(
        f"{i['due'].replace('T', ' ')[:16]}（{REPEATS[i['repeat']]}）{i['text']}"
        for i in items
    )

  def _start_focus(self, arguments) -> str:
    if not self.start_focus:
      return "目前不能開始專注模式"
    minutes = max(0, min(180, int(arguments.get("minutes") or 0)))
    self.start_focus(minutes)
    return "專注模式已開始，請用一句話幫主人加油"

  def _system_status(self, arguments) -> str:
    parts = [
        f"CPU {psutil.cpu_percent(interval=0.5):.0f}%",
        f"記憶體 {psutil.virtual_memory().percent:.0f}%",
    ]
    battery = psutil.sensors_battery()
    if battery:
      state = "充電中" if battery.power_plugged else "未接電源"
      parts.append(f"電池 {battery.percent:.0f}%（{state}）")
    return "、".join(parts)
