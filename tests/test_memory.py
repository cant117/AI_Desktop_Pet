"""以虛構記憶測試核對、選取、摘要、追蹤和舊版存檔。"""

from datetime import date, timedelta
import json
import os
import tempfile
import unittest

from petapp import companion, diary
from petapp.memory import check_changes, diary_prompt, memory_prompt, merge_memory, select_memory, update_stats
from petapp.state import StateStore


DAY = date(2026, 12, 29)


def turn(text):
  return ["2026-12-29T10:00:00", text, "角色猜測喜歡芒果"]


class MemoryTests(unittest.TestCase):
  def test_bad_claims(self):
    for said, claim in [
        ("我不喜歡香菜", "喜歡香菜"), ("我喜歡香菜", "不喜歡香菜"),
        ("我朋友喜歡香菜", "喜歡香菜"), ("我同事很忙，喜歡喝烏龍茶", "喜歡喝烏龍茶"),
        ("我有12隻貓", "有2隻貓"), ("我生日是12月13日", "生日是2月3日"),
        ("我養了十二隻貓", "養了二隻貓"), ("我有12隻貓\n我有2隻狗", "養了2隻貓"),
        ("我有12隻貓和2隻狗", "我有2隻貓"), ("我曾經喜歡香菜", "喜歡香菜"),
        ("我的面試在台北", "面試在台南"),
        ("我喜歡香菜嗎？", "喜歡香菜"), ("如果我喜歡香菜", "喜歡香菜"),
        ("我喜歡玩 Minecraft", "喜歡玩 Mine"), ("我會彈吉他", "我會彈鋼琴"),
    ]:
      with self.subTest(said=said, claim=claim):
        self.assertFalse(diary.is_grounded(claim, said))
    for said, claim in [("我不喜歡香菜", "不喜歡香菜"), ("我有12隻貓", "有12隻貓"),
                        ("朋友喜歡貓，我喜歡狗狗", "喜歡狗狗"), ("我最愛玩Minecraft", "愛玩Minecraft")]:
      self.assertTrue(diary.is_grounded(claim, said), claim)

  def test_ignore_assistant_and_unrelated_correction(self):
    _, add, remove = check_changes(
        [turn("我喜歡咖啡，但我不吃辣了"), turn("（系統事件：主人喜歡芒果）")],
        DAY, "聊天", {"habits": ["喜歡芒果"]}, ["喜歡咖啡"]
    )
    self.assertNotIn("喜歡芒果", add["habits"])
    self.assertEqual(remove, [])

  def test_missing_diary_fields(self):
    turns = [turn("我朋友喜歡香菜，但我不喜歡香菜。"), turn("我明天要面試，有點緊張。")]
    _, add, remove = check_changes(turns, DAY, "聊天", {}, [])
    changed = merge_memory({"habits": ["喜歡香菜"]}, add, remove)
    self.assertEqual(changed["habits"], ["不喜歡香菜"])
    self.assertIn("有點緊張", changed["notes"])
    cares = {}
    companion.track(cares, changed["notes"], DAY)
    self.assertEqual(companion.due_cares(cares, DAY), [("我明天（12月30日）要面試", "before")])

  def test_correct_without_model_help(self):
    original = {"habits": ["喜歡香菜", "喜歡香菜水餃", "朋友喜歡香菜"]}
    _, add, remove = check_changes([turn("我不喜歡香菜")], DAY, "聊天", {"habits": ["喜歡香菜"]}, [])
    changed = merge_memory(original, add, remove)
    self.assertCountEqual(changed["habits"], ["不喜歡香菜", "喜歡香菜水餃", "朋友喜歡香菜"])
    self.assertEqual(merge_memory(changed, add, []), changed)

  def test_birthday_correction_preserves_family(self):
    old = {"profile": ["生日是3月9日", "媽媽生日是3月9日", "貓咪生日是3月9日"]}
    _, add, remove = check_changes([turn("更正，我的生日是3月8日")], DAY, "聊天", {}, [])
    changed = merge_memory(old, add, remove)
    self.assertEqual(companion.find_birthday(changed["profile"]), (3, 8))
    self.assertEqual(changed["profile"][:2], old["profile"][1:])
    _, add, _ = check_changes([turn("我的生日是2月30日")], DAY, "聊天", {}, [])
    self.assertEqual(merge_memory(changed, add, []), changed)

  def test_two_plans_on_different_days(self):
    turns = [turn("我明天要面試"), turn("我後天要面試")]
    _, add, _ = check_changes(turns, DAY, "聊天", {}, [])
    self.assertEqual(len(add["notes"]), 2)
    self.assertIn("12月30日", add["notes"][0])
    self.assertIn("12月31日", add["notes"][1])

  def test_event_cannot_be_saved_as_a_permanent_trait(self):
    turns = [turn("我明天要面試")]
    _, add, _ = check_changes(turns, DAY, "聊天", {"profile": ["明天要面試"]}, [])
    self.assertFalse(add["profile"])
    self.assertEqual(add["notes"], ["明天（12月30日）要面試"])

  def test_project_goal_and_changed_habit_across_topics(self):
    turns = [turn("我以前愛喝咖啡，現在戒咖啡了，改喝無糖茶。"), turn("這週我在學木工，想做胡桃木書桌。"),
             turn("我明天要去買木板。")]
    _, add, _ = check_changes(turns, DAY, "聊天", {"habits": ["主人明天要去買木板。"]}, [])
    memory = merge_memory({"habits": ["喜歡喝咖啡"]}, add, [])
    self.assertCountEqual(memory["habits"], ["現在戒咖啡了", "改喝無糖茶"])
    self.assertIn("買木板", memory["notes"][0])
    _, summary = diary.context("我想用木板做什麼？", [], turns, [], DAY)
    self.assertIn("胡桃木書桌", summary)

  def test_legacy_round_trip(self):
    old = {
        "memory": {"profile": ["生日是5月3日"] + [f"朋友{i}" for i in range(35)],
                   "habits": ["喜歡烏龍茶"], "games": [], "notes": ["12月30日要面試"]},
        "cares": {"12月30日要面試": "before"}, "journal": {"2026-12-20": "舊日記"},
        "pending": [turn("今天要整理房間")], "custom": "保留未知欄位",
    }
    with tempfile.TemporaryDirectory() as folder:
      path = os.path.join(folder, "state.json")
      with open(path, "w", encoding="utf8") as f:
        json.dump({"a": old, "b": old}, f)
      store = StateStore(path)
      state = store.get("a")
      new = {"profile": ["新資料"]}
      state["memory"] = merge_memory(state["memory"], new, [])
      update_stats(state, new, DAY)
      store.save()
      again = StateStore(path)
      restored = again.get("a")
      for key in old:
        if key != "memory":
          self.assertEqual(restored[key], old[key])
      self.assertEqual(restored["memory"]["profile"][:-1], old["memory"]["profile"])
      self.assertEqual(again.get("b")["memory"], old["memory"])
      self.assertEqual(restored["memory_stats"]["新資料"]["count"], 1)
      self.assertIn("整理房間", diary.context("接下來呢", [], restored["pending"], [], DAY)[1])

  def test_unreadable_state_survives_save(self):
    with tempfile.TemporaryDirectory() as folder:
      path = os.path.join(folder, "state.json")
      for broken in ('{"a":{"journal":', '{"a":null}', '[]'):
        with open(path, "w", encoding="utf8") as f:
          f.write(broken)
        state = StateStore(path)
        state.get("b")
        with self.assertRaises(OSError):
          state.save()
        with open(path, encoding="utf8") as f:
          self.assertEqual(f.read(), broken)

  def test_rank_and_bound(self):
    state = {"memory": {"profile": ["生日5月3日"] + [f"朋友{i}" for i in range(60)],
                        "habits": ["喜歡烏龍茶", "喜歡聽音樂"] + [f"習慣{i}" for i in range(50)]}}
    for _ in range(3):
      update_stats(state, {"habits": ["喜歡聽音樂"]}, DAY)
    data = state["memory"]
    prompt = memory_prompt(data, DAY, "我喜歡烏龍茶嗎", state["memory_stats"])
    for expected in ("生日5月3日", "喜歡烏龍茶", "喜歡聽音樂"):
      self.assertIn(expected, prompt)
    self.assertLess(len(prompt), 1500)
    self.assertLess(len(diary_prompt("角色", "", data, [turn("烏龍茶")], DAY)[1]), 2000)
    self.assertEqual(state["memory_stats"]["喜歡聽音樂"]["count"], 3)
    state["memory"]["habits"].remove("喜歡聽音樂")
    update_stats(state, {}, DAY)
    self.assertFalse(state["memory_stats"])

  def test_recent_feeling_is_temporary(self):
    _, add, _ = check_changes([turn("我因為面試很緊張")], DAY, "聊天", {}, [])
    state = {"memory": merge_memory({}, add, [])}
    update_stats(state, add, DAY)
    self.assertIn("面試很緊張", memory_prompt(state["memory"], DAY, stats=state["memory_stats"]))
    self.assertNotIn("緊張", memory_prompt(state["memory"], DAY + timedelta(days=5), stats=state["memory_stats"]))
    self.assertTrue(state["memory"]["notes"])

  def test_single_day_search_and_old_entries(self):
    journal = {}
    for i in range(50):
      diary.add_entry(journal, "2026-12-28", "08:00", "建模地點在台中" if i == 22 else f"第{i}段" + "讀書" * 70)
    self.assertIn("第0段", journal["2026-12-28"])
    result = diary.recall(journal, "昨天建模地點在哪裡", DAY)
    self.assertIn("台中", result)
    self.assertLess(len(result), 900)
    self.assertEqual(diary.recall(journal, "前天建模地點在哪裡", DAY), "")

  def test_follow_up_and_synonym(self):
    journal = {"2026-11-01": "[10:00] 用 Blender 做貓咪。"}
    query, _ = diary.context("後來呢", [{"role": "user", "content": "那個作品"}], [], [], DAY)
    self.assertIn("Blender", diary.recall(journal, query, DAY))
    self.assertEqual(diary.context("你好", [], [turn("（系統事件：主人正在玩）")], [], DAY), ("你好", ""))

  def test_unrelated_summary_and_partial_english_word(self):
    old = [turn("明天有面試")]
    self.assertEqual(diary.context("你記得我養了幾隻貓嗎？", [], old, [], DAY)[1], "")
    self.assertIn("面試", diary.context("剛剛說了什麼？", [], old, [], DAY)[1])
    journal = {"2026-12-01": "主人用 Blender 建模"}
    self.assertEqual(diary.search(journal, "Blend"), [])
    self.assertTrue(diary.search(journal, "BLENDER"))

  def test_diary_uses_quotes_when_model_invents_details(self):
    turns = [turn("我養了12隻貓"), turn("我明天要面試，有點緊張"), turn("我不喜歡香菜")]
    entry, _, _ = check_changes(turns, DAY, "主人養了2隻貓，今天心情低落。我替他準備草莓牛奶。", {}, [])
    self.assertNotIn("低落", entry)
    self.assertNotIn("草莓牛奶", entry)
    self.assertIn("12隻貓", entry)
    self.assertIn("面試", entry)
    self.assertIn("12月30日", entry)
    recall = diary.recall({DAY.isoformat(): entry}, "記得我養了幾隻貓嗎", DAY)
    self.assertIn("12隻貓", recall)
    self.assertNotIn("面試", recall)
    self.assertNotIn("香菜", recall)
    verified = diary.verified_entry("主人養了12隻貓。", turns, DAY)
    self.assertEqual(verified, "主人養了12隻貓。")

  def test_specific_question_avoids_unrelated_facts(self):
    facts = {"profile": ["生日是3月5日", "養了12隻貓"], "habits": ["不喜歡香菜"], "notes": ["面試"]}
    text = memory_prompt(facts, DAY, "記得我養了幾隻貓嗎")
    self.assertIn("12隻貓", text)
    self.assertNotIn("香菜", text)
    self.assertNotIn("面試", text)
    note = diary.unsure("我跟朋友誰喜歡香菜？", "朋友喜歡香菜，但我不喜歡", ["不喜歡香菜"], "", DAY)
    self.assertIn("兩人", note)

  def test_event_has_to_be_unambiguous(self):
    note = "12月30日要面試"
    cares = {note: "", "12月30日要考試": ""}
    for text in ("面試還沒結束", "面試取消了嗎？", "朋友的面試取消了", "面試可能取消", "考試要是取消就好了"):
      companion.settle_events(cares, text, DAY)
      self.assertEqual(cares[note], "")
    companion.settle_events(cares, "我的面試取消了", DAY)
    self.assertEqual(companion.due_cares(cares, DAY), [("12月30日要考試", "before")])
    two = {note: "", "12月31日要面試": ""}
    companion.settle_events(two, "面試取消了", DAY)
    self.assertFalse(any(two.values()))
    companion.settle_events(two, "12月31日的面試取消了", DAY)
    self.assertEqual(two[note], "")
    self.assertEqual(two["12月31日要面試"], "done")

  def test_goal_is_not_a_result(self):
    _, add, _ = check_changes([turn("我明天要完成報告")], DAY, "聊天", {}, [])
    cares = {}
    companion.track(cares, add["notes"], DAY)
    companion.settle_events(cares, "我明天要完成報告", DAY)
    self.assertEqual(len(companion.due_cares(cares, DAY)), 1)
    companion.settle_events(cares, "報告已經完成了", DAY)
    self.assertEqual(companion.due_cares(cares, DAY), [])
