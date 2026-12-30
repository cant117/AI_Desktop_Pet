"""開真的遊戲測每一種命令：python -X utf8 test_live.py <空的暫存資料夾> orders|front

orders 測每種命令，front 測前線真的有改變，還有送裝備、參戰和組新陣營。一次只能跑一種。
用暫存的遊戲資料夾。大約三分鐘，記憶體要有 7 GB 以上。結束時會關掉自己開的遊戲。
"""

from pathlib import Path
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent.parent), str(HERE.parent / "minecraft"), str(HERE)]

from PyQt6.QtCore import QCoreApplication, Qt  # noqa: E402

import war_game  # noqa: E402


class TestSession(war_game.WarSession):
  def extra_arguments(self):
    return [f"-start_tag={OWNER}", "-start_speed=4"]


PART = sys.argv[2] if len(sys.argv) > 2 else "orders"
OWNER = "HUN" if PART == "front" else "GER"
failed = []


def check(label, passed, detail=""):
  print("通過" if passed else "失敗", label, detail, flush=True)
  if not passed:
    failed.append(label)


def until(test, seconds):
  end = time.monotonic() + seconds
  while time.monotonic() < end:
    if test():
      return True
    time.sleep(0.2)
  return False


def front(session) -> int:
  now = lambda: session.state
  do = lambda *step: session.order([step])["text"]
  enemy = lambda: now()["foes"].get("ETH") or {"surrender": 1.0, "div": 0}
  check("組成新的陣營", "已經下令" in do("ally", {}) and until(lambda: now()["relation"] == "ally", 5), now()["me"]["leader"])
  for name, seconds in (("hold", 30), ("attack", 60)):
    print(" ", do(name, {}), flush=True)
    began, date, states = enemy()["surrender"], now()["date"], now()["her"]["states"]
    until(lambda: "ETH" not in now()["foes"], seconds)
    print(f"  {name}：{date} → {now()['date']}，衣索比亞離投降 {began:.0%} → {enemy()['surrender']:.0%}，她的省區 {states} → {now()['her']['states']}", flush=True)
  def switch(tag):
    session.change_country(tag)
    until(lambda: now() and now()["her"] and now()["her"]["tag"] == tag, 8)
  switch("SOV")
  check("送步槍", "已經下令" in do("give", {"kind": "infantry_equipment", "amount": 200}))
  check("送火砲", "已經下令" in do("give", {"kind": "artillery_equipment", "amount": 20}))
  switch("ROM")
  until(lambda: now()["her"]["pp"] >= 50, 30)
  print("  羅馬尼亞打主人：", do("war", {"target": OWNER}), flush=True)
  check("主人被宣戰", until(lambda: "ROM" in now()["my_foes"], 5))
  check("敵國不能結盟", "正在打仗" in do("ally", {}))
  switch("BUL")
  check("加入主人的戰爭", "已經下令" in do("help", {}) and until(lambda: "ROM" in now()["foes"], 5), sorted(now()["foes"]))
  errors = (session.user / "logs" / "error.log").read_text(encoding="utf-8", errors="replace").splitlines()
  ours = [line for line in errors if "xy_" in line and "Reloading Events" not in line]
  check("模組沒有錯誤訊息", not ours, "\n".join(ours[:6]))
  return bool(failed)


def main() -> int:
  app = QCoreApplication([])  # noqa: F841
  session = TestSession(Path(sys.argv[1]))
  her = "ITA"
  seen = []
  session.received.connect(seen.append, Qt.ConnectionType.DirectConnection)
  began = time.monotonic()
  session.start(her)
  pid = session._pid
  now = lambda: session.state
  do = lambda *step: session.order([step])["text"]
  try:
    if not until(now, 170):
      check("遊戲開始並回報戰況", False)
      return 1
    check("遊戲開始並回報戰況", True, f"{time.monotonic() - began:.0f} 秒，{now()['date']}")
    print("  她", now()["her"], "\n  主人", now()["me"], "\n  敵人", now()["foes"], "\n  鄰國", now()["near"], "\n  盟友", now()["friends"], flush=True)
    if PART == "front":
      return front(session)
    check("戰況完整", now()["me"]["tag"] == "GER" and now()["her"]["tag"] == her and now()["her"]["div"] > 0 and now()["near"])
    print("  保護", {t: list(g) for t, g in now()["guards"].items()})
    check("知道誰在保護南斯拉夫", "FRA" in now()["guards"].get("YUG", {}))
    check("生產飛機", "已經下令" in do("make", {"kind": "air"}) and until(lambda: now()["making"] == "air", 5))
    check("改成生產步兵", "已經下令" in do("make", {"kind": "army"}) and until(lambda: now()["making"] == "army", 5))
    check("沒開戰時要求進攻會先問", "先問主人" in (asked := do("attack", {"target": "YUG"})) and "保護" in asked and bool(session.proposal))
    check("主人沒在打仗時不會參戰", "沒有在跟誰打仗" in do("help", {}))
    print("  送步槍：", do("give", {"kind": "infantry_equipment", "amount": 100}))
    print("  送太多：", do("give", {"kind": "infantry_equipment", "amount": 5000}))
    check("政治點數夠了", until(lambda: now()["her"]["pp"] >= 50, 60), now()["her"]["pp"])
    check("宣戰", "已經下令" in do("war", {"target": "YUG"}) and until(lambda: "YUG" in now()["foes"], 5))
    check("宣戰後進攻", until(lambda: "YUG" in now()["attacking"], 5))
    check("收到開戰消息", any(m["event"] == "war" for m in seen))
    check("對一國採守勢", "已經下令" in do("hold", {"target": "YUG"}) and until(lambda: "YUG" not in now()["attacking"], 5))
    check("全線防守", "已經下令" in do("hold", {}) and until(lambda: now()["holding"], 5))
    check("全面進攻", "已經下令" in do("attack", {}) and until(lambda: "YUG" in now()["attacking"] and not now()["holding"], 5))
    print("  結盟：", do("ally", {}))
    check("結盟", until(lambda: now()["relation"] == "ally", 5), now()["friends"])
    check("不能打盟友", "同一個陣營" in do("war", {"target": "GER"}))
    check("取消命令", "已經下令" in do("free", {}) and until(lambda: not now()["attacking"] and not now()["making"], 5))
    before = now()["her"]
    print("  現在", now()["date"], before, now()["foes"].get("YUG"))
    do("attack", {})
    session.change_country("HUN")
    check("換一個國家", until(lambda: now() and now()["her"] and now()["her"]["tag"] == "HUN", 8))
    errors = (session.user / "logs" / "error.log").read_text(encoding="utf-8", errors="replace").splitlines()
    ours = [line for line in errors if "xy_" in line and "Reloading Events" not in line]
    check("模組沒有錯誤訊息", not ours, "\n".join(ours[:6]))
    print("  可用記憶體", round(war_game.free_memory_gb(), 1), "GB")
  finally:
    session.stop()
    subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
  print(f"{len(failed)} 項沒過：{failed}" if failed else "全部通過")
  return bool(failed)


if __name__ == "__main__":
  sys.exit(main())
