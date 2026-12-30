"""和鋼鐵雄心 IV 溝通：準備獨立的遊戲資料夾、啟動遊戲、讀戰況、下命令。

戰況由模組每天寫進 logs/game.log。命令則是改寫模組的事件檔，除錯模式的遊戲會在約一秒內重新載入。
平常的存檔、設定和模組只會讀取，不會更動。
"""

import ctypes
import json
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
import threading
import time
import winreg

import psutil
from PyQt6.QtCore import QObject, QStandardPaths, pyqtSignal

import mic
import places
import war_orders as orders

HOME = Path(os.environ.get("XIAOYU_HOI4") or places.HOME / "hoi4")
APP_ID = "394360"
ANSWER_SECONDS = 4
PROPOSAL_SECONDS = 180
WAR_COST = 50  # 宣戰要花的政治點數，代替遊戲裡的正當化戰爭目標
NEEDED_GB = 8

REASONS = {
    "gone": "那個國家已經不在了", "friend": "你們在同一個陣營，不能打", "pp": f"政治點數不到 {WAR_COST}，還沒準備好",
    "subject": "你的國家是附庸，不能自己宣戰", "already": "已經是盟友了", "faction": "你們已經在不同的陣營，沒辦法結盟",
    "enemy": "你和主人的國家正在打仗", "stock": "你的庫存不夠", "peace": "主人現在沒有在跟誰打仗", "nowar": "你還沒跟那個國家開戰",
}
_LINE = re.compile(rb"(?:\[(\d+)\.(\d+)\.(\d+)\.\d+\]: )?XY\|([^\r\n]*)")


# ----------------- 找遊戲、準備資料夾 -----------------
def game_folder() -> Path | None:
  try:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
      steam = Path(winreg.QueryValueEx(key, "SteamPath")[0])
    libraries = (steam / "steamapps" / "libraryfolders.vdf").read_text(encoding="utf-8")
  except OSError:
    return None
  for path in [str(steam)] + re.findall(r'"path"\s+"([^"]+)"', libraries):
    folder = Path(path.replace("\\\\", "\\"), "steamapps", "common", "Hearts of Iron IV")
    if (folder / "hoi4.exe").exists():
      return folder
  return None


def usual_folder() -> Path:
  documents = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
  return Path(documents, "Paradox Interactive", "Hearts of Iron IV")


def _copy_mods(usual: Path, user: Path) -> tuple:
  """沿用平常啟用的模組。只複製說明檔，模組本體留在原處。"""
  try:
    chosen = json.loads((usual / "dlc_load.json").read_text(encoding="utf-8"))
  except (OSError, ValueError):
    return [], []
  mods = []
  for name in chosen.get("enabled_mods", []):
    source = usual / name
    if not source.is_file() or ".." in name:
      continue
    text = source.read_text(encoding="utf-8-sig", errors="replace")
    text = re.sub(r'(?m)^(\s*(?:path|archive)=")(?![A-Za-z]:|/)', lambda m: m[1] + usual.as_posix() + "/", text)
    (user / name).write_text(text, encoding="utf-8")
    mods.append(name)
  return mods, chosen.get("disabled_dlcs", [])


def prepare(user: Path, usual: Path) -> None:
  mod = user / "mod" / "xiaoyu"
  mod.mkdir(parents=True, exist_ok=True)
  shutil.copytree(places.asset("hoi4", "模組"), mod, dirs_exist_ok=True)
  (mod / "events").mkdir(exist_ok=True)
  descriptor = (mod / "descriptor.mod").read_text(encoding="utf-8")
  (user / "mod" / "xiaoyu.mod").write_text(f'{descriptor}path="{mod.as_posix()}"\n', encoding="utf-8")
  mods, disabled = _copy_mods(usual, user)
  (user / "dlc_load.json").write_text(
      json.dumps({"enabled_mods": mods + ["mod/xiaoyu.mod"], "disabled_dlcs": disabled}, ensure_ascii=False), encoding="utf-8")
  # 只有第一次沿用平常的設定，之後在這裡改的會留著
  for name in ("settings.txt", "pdx_settings.txt"):
    if (user / name).exists() or not (usual / name).exists():
      continue
    text = (usual / name).read_text(encoding="utf-8", errors="replace")
    # 生涯紀錄不要傳上雲端；無邊框視窗才看得到桌寵
    text = text.replace("save_career_to_cloud=yes", "save_career_to_cloud=no")
    text = re.sub(r'("display_mode"=\{\s*value=)"[^"]*"', r'\1"borderless_fullscreen"', text)
    (user / name).write_text(text, encoding="utf-8")


def free_memory_gb() -> float:
  class Status(ctypes.Structure):
    _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [(f"n{i}", ctypes.c_ulonglong) for i in range(7)]

  status = Status()
  status.length = ctypes.sizeof(status)
  ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
  return status.n1 / 1024**3


def running(image: str) -> set:
  output = subprocess.run(
      ["tasklist", "/FI", f"IMAGENAME eq {image}", "/FO", "CSV", "/NH"],
      capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW,
  ).stdout.decode("utf-8", "ignore")
  return {int(pid) for pid in re.findall(rf'(?i)"{re.escape(image)}","(\d+)"', output)}


def _game_alive(pid: int) -> bool:
  """已經知道遊戲的行程編號，不必每五秒另外啟動一次 tasklist。"""
  try:
    return psutil.Process(pid).name().lower() == "hoi4.exe"
  except psutil.NoSuchProcess:
    return False
  except (psutil.Error, OSError):
    return pid in running("hoi4.exe")


# ----------------- 寫給遊戲看的事件檔 -----------------
def _effect(name: str, arguments: dict, her: str) -> str:
  """命令換成遊戲的腳本。做得到就回報 ok，做不到回報原因。"""
  t = arguments.get("target", "")
  no = lambda reason: f'log = "XY|no|@|{reason}"'
  ok = 'log = "XY|ok|@"'
  if name == "war":
    return f"""if = {{ limit = {{ NOT = {{ {t} = {{ exists = yes }} }} }} {no("gone")} }}
else_if = {{ limit = {{ {her} = {{ has_war_with = {t} }} }} {t} = {{ clr_country_flag = xy_hold set_country_flag = xy_attack }} {ok} }}
else_if = {{ limit = {{ {her} = {{ is_in_faction_with = {t} }} }} {no("friend")} }}
else_if = {{ limit = {{ {her} = {{ is_subject = yes }} }} {no("subject")} }}
else_if = {{ limit = {{ {her} = {{ has_political_power < {WAR_COST} }} }} {no("pp")} }}
else = {{ {her} = {{ add_political_power = -{WAR_COST} declare_war_on = {{ target = {t} type = annex_everything }} }} {t} = {{ clr_country_flag = xy_hold set_country_flag = xy_attack }} {ok} }}"""
  if name in ("attack", "hold"):
    on, off = ("xy_attack", "xy_hold") if name == "attack" else ("xy_hold", "xy_attack")
    if t:
      return f"""if = {{ limit = {{ {her} = {{ has_war_with = {t} }} }} {t} = {{ clr_country_flag = {off} set_country_flag = {on} }} {ok} }}
else = {{ {no("nowar")} }}"""
    everyone = "every_country = {{ limit = {{ has_country_flag = {0} }} clr_country_flag = {0} }}"
    if name == "hold":
      return f"{everyone.format('xy_attack')} {her} = {{ set_country_flag = xy_hold_all }} {ok}"
    return (f"{everyone.format('xy_hold')} {her} = {{ clr_country_flag = xy_hold_all "
            f"every_enemy_country = {{ set_country_flag = xy_attack }} }} {ok}")
  if name == "make":
    clear = " ".join(f"clr_country_flag = xy_make_{kind}" for kind in orders.MAKES)
    return f"{her} = {{ {clear} set_country_flag = xy_make_{arguments['kind']} }} {ok}"
  if name == "ally":
    return f"""if = {{ limit = {{ {her} = {{ is_in_faction_with = ROOT }} }} {no("already")} }}
else_if = {{ limit = {{ {her} = {{ has_war_with = ROOT }} }} {no("enemy")} }}
else_if = {{ limit = {{ is_faction_leader = yes {her} = {{ is_in_faction = no }} }} add_to_faction = {her} {ok} }}
else_if = {{ limit = {{ is_in_faction = no {her} = {{ is_faction_leader = yes }} }} {her} = {{ add_to_faction = ROOT }} {ok} }}
else_if = {{ limit = {{ is_in_faction = no {her} = {{ is_in_faction = no }} }} create_faction = xy_alliance add_to_faction = {her} {ok} }}
else = {{ {no("faction")} }}"""
  if name == "help":
    return f"""if = {{ limit = {{ {her} = {{ has_war_with = ROOT }} }} {no("enemy")} }}
else_if = {{ limit = {{ has_war = no }} {no("peace")} }}
else = {{ every_enemy_country = {{ limit = {{ NOT = {{ is_in_faction_with = {her} }} }}
	if = {{ limit = {{ NOT = {{ has_war_with = {her} }} }} {her} = {{ declare_war_on = {{ target = PREV type = annex_everything }} }} }}
	set_country_flag = xy_attack }} {ok} }}"""
  if name == "give":
    kind, amount = arguments["kind"], arguments["amount"]
    return f"""if = {{ limit = {{ {her} = {{ has_equipment = {{ {kind} > {amount} }} }} }} {her} = {{ send_equipment = {{ equipment = {kind} amount = {amount} target = ROOT }} }} {ok} }}
else = {{ {no("stock")} }}"""
  if name == "free":
    clear = " ".join(f"clr_country_flag = {flag}" for flag in ("xy_hold_all", *(f"xy_make_{kind}" for kind in orders.MAKES)))
    return f"every_country = {{ clr_country_flag = xy_attack clr_country_flag = xy_hold }} {her} = {{ {clear} }} {ok}"
  raise ValueError(name)


def _report(who: str) -> str:
  numbers = "|".join(f"[?{name}]" for name in (
      "num_of_military_factories", "num_of_civilian_factories", "num_of_naval_factories", "num_divisions", "political_power",
      "surrender_progress", "num_controlled_states", "manpower_k", "stability", "num_deployed_planes"))
  flags = {"faction": "is_in_faction = yes", "leader": "is_faction_leader = yes", "democratic": "has_government = democratic",
           "subject": "is_subject = yes"}
  if who == "her":
    flags |= {"holding": "has_country_flag = xy_hold_all"} | {f"make_{k}": f"has_country_flag = xy_make_{k}" for k in orders.MAKES}
  lines = [f'log = "XY|c|{who}|[THIS.GetTag]|[THIS.GetName]|{numbers}"']
  lines += [f'if = {{ limit = {{ {test} }} log = "XY|is|{who}|{name}" }}' for name, test in flags.items()]
  lines.append(f"""every_enemy_country = {{ limit = {{ exists = yes }}
	log = "XY|foe|{who}|[THIS.GetTag]|[THIS.GetName]|[?num_divisions]|[?surrender_progress]"
	if = {{ limit = {{ has_capitulated = yes }} log = "XY|fallen|{who}|[THIS.GetTag]" }}
	if = {{ limit = {{ has_country_flag = xy_attack }} log = "XY|attacking|[THIS.GetTag]" }} }}""")
  return "\n".join(lines)


# 保障獨立的國家和同陣營的國家，宣戰時會一起參戰
_GUARDS = """every_country = { limit = { exists = yes NOT = { tag = PREV } OR = { has_guaranteed = PREV is_in_faction_with = PREV } }
	log = "XY|guard|[PREV.GetTag]|[THIS.GetTag]|[THIS.GetName]|[?num_divisions]" }"""


def events(her: str, session: int, waiting: list) -> str:
  steps = "\n".join(
      f"if = {{ limit = {{ check_variable = {{ global.xy_n < {n} }} }} set_variable = {{ global.xy_n = {n} }}\n"
      f"{_effect(name, arguments, her).replace('@', str(n))}\n}}"
      for n, name, arguments in waiting
  )
  return f"""# 由程式改寫，不用手動修改
add_namespace = xy
country_event = {{
id = xy.1
hidden = yes
is_triggered_only = yes
immediate = {{
if = {{ limit = {{ NOT = {{ check_variable = {{ global.xy_s = {session} }} }} }} set_variable = {{ global.xy_s = {session} }} set_variable = {{ global.xy_n = 0 }} }}
every_country = {{ limit = {{ has_country_flag = xy_hers NOT = {{ tag = {her} }} }} clr_country_flag = xy_hers }}
{her} = {{ if = {{ limit = {{ exists = yes NOT = {{ has_country_flag = xy_hers }} }} set_country_flag = xy_hers }} }}
{steps}
log = "XY|day"
{_report("me")}
{her} = {{ if = {{ limit = {{ exists = yes }}
{_report("her")}
if = {{ limit = {{ is_in_faction_with = ROOT }} log = "XY|rel|ally" }}
else_if = {{ limit = {{ has_war_with = ROOT }} log = "XY|rel|enemy" }}
every_neighbor_country = {{ limit = {{ exists = yes NOT = {{ has_war_with = {her} }} NOT = {{ is_in_faction_with = {her} }} NOT = {{ tag = ROOT }} is_subject = no }}
	log = "XY|near|[THIS.GetTag]|[THIS.GetName]|[?num_divisions]"
	{_GUARDS} }}
every_country = {{ limit = {{ is_in_faction_with = {her} NOT = {{ tag = {her} }} }} log = "XY|friend|[THIS.GetTag]" }}
}} }}
every_neighbor_country = {{ limit = {{ exists = yes NOT = {{ has_war_with = ROOT }} NOT = {{ is_in_faction_with = ROOT }} is_subject = no }}
	log = "XY|mynear|[THIS.GetTag]|[THIS.GetName]|[?num_divisions]"
	{_GUARDS} }}
log = "XY|end"
}}
}}
"""


# ----------------- 讀戰況 -----------------
def _number(text: str) -> float:
  try:
    return float(text)
  except ValueError:
    return 0.0


def _country(fields: list) -> dict:
  tag, name, *numbers = fields
  name = mic.traditional(name)
  mil, civ, dock, div, pp, surrender, states, manpower, stability, planes, *_ = [_number(n) for n in numbers] + [0.0] * 10
  return {
      "tag": tag, "name": name, "mil": int(mil), "civ": int(civ), "dock": int(dock), "div": int(div), "pp": int(pp),
      "surrender": surrender, "states": int(states), "manpower": int(manpower), "stability": stability, "planes": int(planes),
      "faction": False, "leader": False, "subject": False, "ruling": "",
  }


class Report:
  """把一天份的紀錄收成一份戰況。"""

  def __init__(self):
    self._state = None

  def feed(self, kind: str, fields: list) -> dict | None:
    if kind == "day":
      self._state = {
          "date": fields[0], "me": None, "her": None, "foes": {}, "my_foes": {}, "near": {}, "my_near": {}, "guards": {}, "friends": set(),
          "attacking": set(), "holding": False, "making": "", "relation": "none",
      }
      return None
    state = self._state
    if state is None:
      return None
    if kind == "end":
      self._state = None
      return state if state["me"] else None
    if kind == "c":
      state[fields[0]] = _country(fields[1:])
    elif kind == "is" and state[fields[0]]:
      if fields[1] == "holding":
        state["holding"] = True
      elif fields[1].startswith("make_"):
        state["making"] = fields[1][5:]
      elif fields[1] == "democratic":
        state[fields[0]]["ruling"] = "democratic"
      else:
        state[fields[0]][fields[1]] = True
    elif kind == "foe":
      foes = state["foes" if fields[0] == "her" else "my_foes"]
      foes[fields[1]] = {"name": mic.traditional(fields[2]), "div": int(_number(fields[3])), "surrender": _number(fields[4]), "fallen": False}
    elif kind == "fallen":
      foes = state["foes" if fields[0] == "her" else "my_foes"]
      if fields[1] in foes:
        foes[fields[1]]["fallen"] = True
    elif kind == "attacking":
      state["attacking"].add(fields[0])
    elif kind in ("near", "mynear"):
      state["near" if kind == "near" else "my_near"][fields[0]] = {"name": mic.traditional(fields[1]), "div": int(_number(fields[2]))}
    elif kind == "guard":
      state["guards"].setdefault(fields[0], {})[fields[1]] = {"name": mic.traditional(fields[2]), "div": int(_number(fields[3]))}
    elif kind == "friend":
      state["friends"].add(fields[0])
    elif kind == "rel":
      state["relation"] = fields[0]
    return None


class WarSession(QObject):
  """和 Minecraft 的 Session 用法相同，所以聊天的部分可以共用。"""

  received = pyqtSignal(dict)

  def __init__(self, home: Path = None):
    super().__init__()
    self.user = (home or HOME) / "user"
    self.her = ""
    self.state = None
    self.asked_make = False  # 生產重點是主人指定的，她就不會自己改
    self.proposal = None  # (命令, 說出口的時間)：等主人同意的事
    self._pid = 0
    self._lock = threading.RLock()
    self._waiting = []  # [編號, 名稱, 參數]
    self._answers = {}  # 編號: (Event, 結果)
    self._next = 1
    self._session = random.randint(1, 900000)
    self._watching = 0  # 每次開始或離開都加一，舊的讀取執行緒會自己結束

  @property
  def alive(self) -> bool:
    return bool(self._watching % 2)

  # ----------------- 進出 -----------------
  def start(self, tag: str) -> None:
    """找不到遊戲或開不起來時丟 OSError，訊息可以直接給主人看。"""
    self.her, self.state, self.proposal, self._waiting, self.asked_make = tag, None, None, [], False
    marker = self.user.parent / "game.pid"
    games = running("hoi4.exe")
    try:
      ours = int(marker.read_text())
    except (OSError, ValueError):
      ours = 0
    if ours not in games:
      if games:
        raise OSError("鋼鐵雄心 IV 已經開著了，請先存檔關掉，再從這裡打開")
      folder = game_folder()
      if not folder:
        raise OSError("找不到鋼鐵雄心 IV，請確認 Steam 裡有安裝")
      if not running("steam.exe"):
        raise OSError("請先打開 Steam 並登入，再試一次")
      prepare(self.user, usual_folder())
      self._write()
      (self.user / "logs" / "game.log").unlink(missing_ok=True)
      ours = subprocess.Popen(
          [str(folder / "hoi4.exe"), "-gdpr-compliant", "-debug", f"-userdir={self.user.as_posix()}/", *self.extra_arguments()],
          cwd=folder,
      ).pid
      marker.write_text(str(ours))
    else:
      self._write()
    self._pid = ours
    self._watching += 1
    threading.Thread(target=self._watch, args=(self._watching,), daemon=True).start()

  def extra_arguments(self) -> list:
    return []

  def stop(self) -> None:
    """只是不再看戰況，遊戲是主人在玩的，不會關掉。"""
    if self.alive:
      self._watching += 1
      with self._lock:
        self._waiting = []
        self._write()

  def change_country(self, tag: str) -> None:
    with self._lock:
      self.her, self.state, self.proposal, self._waiting, self.asked_make = tag, None, None, [], False
      self._write()

  def say(self, text: str) -> None:
    """遊戲裡沒有可以顯示她說話的地方，看桌寵的對話框就好。"""

  hint = say

  # ----------------- 下命令 -----------------
  def _write(self) -> None:
    folder = self.user / "mod" / "xiaoyu" / "events"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "xy_events.txt").write_text(events(self.her, self._session, self._waiting), encoding="utf-8")

  def submit(self, steps: list) -> list:
    """把命令交給遊戲，不等結果。之後會收到 result。"""
    with self._lock:
      numbers = []
      for name, arguments in steps:
        numbers.append(self._next)
        self._waiting.append((self._next, name, arguments))
        self._next += 1
      self._write()
    return numbers

  def order(self, steps: list) -> dict:
    """在聊天的背景執行緒呼叫，等遊戲回報做了沒有。"""
    state = self.state
    if not state:
      return {"ok": False, "text": "遊戲還沒開始，或是時間還沒走，現在沒辦法下命令"}
    if not state["her"]:
      return {"ok": False, "text": "你的國家已經不在了，沒辦法下命令"}
    todo, asking = [], []
    for name, arguments in steps:
      if name in ("make", "free"):
        self.asked_make = name == "make"
      unsure = name == "war" and arguments.get("sure") is False
      target = arguments.get("target")
      if name in ("war", "attack") and target and target not in state["foes"] and (name == "attack" or unsure):
        asking.append(("war", {"target": target, "sure": True}))
      elif name == "hold" and target and target not in state["foes"]:
        todo.append(("hold", {}))
      elif target == self.her:
        continue
      else:
        todo.append((name, arguments))
    texts, ok = [], True
    if asking:
      self.proposal = (asking, time.monotonic())
      names = "和".join(orders.name_of(a["target"]) for _, a in asking)
      texts.append(f"你還沒跟{names}開戰，所以還沒有動手。先問主人是不是真的要對{names}宣戰，主人說好才會打" + "".join(
          "。" + warning for _, a in asking if (warning := orders.guard_warning(state, a["target"]))))
    if todo:
      with self._lock:
        numbers = self.submit(todo)
        for n in numbers:
          self._answers[n] = [threading.Event(), None]
      deadline = time.monotonic() + ANSWER_SECONDS
      for n, step in zip(numbers, todo):
        answer = self._answers[n]
        answer[0].wait(max(0, deadline - time.monotonic()))
        self._answers.pop(n, None)
        if answer[1] is None:
          texts.append(f"{orders.describe(*step)}：命令交代下去了，遊戲時間往前走就會照做")
        elif answer[1] == "ok":
          texts.append(f"{orders.describe(*step)}：已經下令了")
        else:
          ok = False
          texts.append(f"{orders.describe(*step)}：{REASONS.get(answer[1], '遊戲不允許')}")
    return {"ok": ok, "text": "；".join(texts) or "沒有可以做的事"}

  def _answered(self, n: int, result: str) -> None:
    with self._lock:
      step = next(((name, arguments) for k, name, arguments in self._waiting if k == n), None)
      if not step:
        return
      self._waiting = [w for w in self._waiting if w[0] != n]
      self._write()  # 做完就拿掉，讀舊存檔時才不會再做一次
      answer = self._answers.get(n)
      if answer:
        answer[1] = result
        answer[0].set()
    self.received.emit({"event": "result", "n": n, "ok": result == "ok", "step": step})

  # ----------------- 讀紀錄 -----------------
  def _watch(self, turn: int) -> None:
    path, position, rest, report = self.user / "logs" / "game.log", 0, b"", Report()
    ready, checked = False, time.monotonic()
    while self._watching == turn:
      try:
        with open(path, "rb") as file:
          size = file.seek(0, os.SEEK_END)
          if size < position:
            position, rest = 0, b""
          if not position and size > 200_000:
            position = size - 200_000  # 中途才接上，只看最近的
          data = b""
          if size > position:
            file.seek(position)
            data = file.read()
            position += len(data)
      except OSError:
        data = b""
      lines = []
      if data:
        lines = (rest + data).split(b"\n")
        rest = lines.pop()
      latest = None
      for line in lines:
        if b"XY|" not in line:
          continue
        found = _LINE.search(line)
        if not found:
          continue
        kind, *fields = found[4].decode("utf-8", "replace").split("|")
        if kind == "day":
          fields = ["{} 年 {} 月 {} 日".format(*(int(part or 0) for part in found.groups()[:3]))]
        try:
          if kind in ("ok", "no"):
            self._answered(int(fields[0]), "ok" if kind == "ok" else fields[1])
          elif kind in ("cap", "war"):
            self.received.emit({"event": kind, "first": (fields[0], mic.traditional(fields[1])), "second": (fields[2], mic.traditional(fields[3]))})
          else:
            latest = report.feed(kind, fields) or latest
        except (IndexError, ValueError, KeyError):
          continue  # 寫到一半的行
      if latest and self._watching == turn:
        self.state = latest
        if not ready:
          ready = True
          self.received.emit({"event": "ready"})
        self.received.emit({"event": "status", "state": latest})
      if time.monotonic() - checked > 5:
        checked = time.monotonic()
        if not _game_alive(self._pid):
          if self._watching == turn:
            self._watching += 1
            self.received.emit({"event": "closed"})
          return
      time.sleep(0.3)
