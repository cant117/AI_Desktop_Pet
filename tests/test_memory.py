"""以虛構記憶測試核對、選取、摘要、追蹤和舊版存檔。"""

from datetime import date, timedelta
import json
import os
from pathlib import Path
import tempfile
import unittest

from petapp import companion, diary
from petapp.memory import (
    CURIOUS, CURIOUS_AGAIN_DAYS, check_changes, curious_topic, diary_prompt, format_memory, memory_prompt, merge_memory, note_facts, select_memory, update_stats,
)
from petapp.state import StateStore


DAY = date(2026, 12, 29)


def turn(text):
  return ["2026-12-29T10:00:00", text, "角色猜測喜歡芒果"]


def matching(data, today, query, stats=None):
  return format_memory(select_memory(data, today, query, stats, related_only=True), today, stats)


def recalled(*args, **kwargs):
  return "\n".join(s for _, s in diary.recall_rows(*args, **kwargs, notes=False))


class MemoryTests(unittest.TestCase):
  def test_pets_and_friends_are_kept_by_name(self):
    """小模型常漏掉寵物和朋友的名字，主人的原話要直接記下。"""
    turns = [turn("還好家裡的貓咪麻糬會陪我"), turn("阿哲是我高中同學"), turn("我家的狗很可愛"), turn("他是我朋友")]
    add = {"profile": [], "habits": [], "games": ["週末想跟阿哲一起玩星露谷"], "notes": []}
    _, add, _ = check_changes(turns, DAY, "日記", add, [])
    self.assertIn("主人的貓咪叫麻糬", add["profile"])
    self.assertIn("阿哲是主人的高中同學", add["profile"])  # 別的句子提到阿哲，不代表已經記了他是誰
    self.assertEqual(len(add["profile"]), 2)  # 「狗很可愛」沒有名字、「他」不知道是誰，都不記
    _, again, _ = check_changes(turns[:1], DAY, "日記", {"profile": ["主人的貓咪叫麻糬"]}, [])
    self.assertEqual(again["profile"], ["主人的貓咪叫麻糬"])

  def test_long_memories_keep_the_parts_owner_said(self):
    turns = [turn("下週三要去面試，好緊張"), turn("是一家做遊戲的公司，應徵 3D 美術")]
    add = {"notes": ["下週三要去面試，應徵 3D 美術，主人不願跟父母說"], "profile": ["是主人的學校", "玩了三場"]}
    _, add, _ = check_changes(turns, DAY, "日記", add, [])
    notes = " ".join(add["notes"])
    self.assertIn("應徵 3D 美術", notes)
    self.assertNotIn("父母", notes)  # 主人沒說過的那段丟掉，其他留下
    self.assertIn("緊張", notes)  # 模型漏了心情，用原話補上
    self.assertFalse(any(n.startswith("我") for n in add["notes"]))
    self.assertEqual(add["profile"], [])  # 沒有主詞或沒有意義的碎片

  def test_doing_things_with_friends_is_still_the_owner(self):
    self.assertTrue(diary.is_grounded("主人玩特戰英豪", "剛剛跟朋友打了三場特戰英豪"))
    self.assertTrue(diary.is_grounded("主人是資工系大三的學生", "我讀資工系大三，這學期有五科要交報告"))
    self.assertFalse(diary.is_grounded("主人喜歡貓", "我朋友喜歡貓"))
    self.assertFalse(diary.is_grounded("主人喜歡貓", "他很喜歡貓"))

  def test_curious_topics(self):
    empty = {"profile": [], "habits": [], "games": [], "notes": []}
    self.assertEqual(curious_topic(empty, {}, DAY), CURIOUS[0][2])
    known = dict(empty, profile=["主人是資工系大三的學生"])
    self.assertEqual(curious_topic(known, {}, DAY), CURIOUS[1][2])
    asked = {CURIOUS[1][2]: DAY.isoformat()}
    self.assertEqual(curious_topic(known, asked, DAY), CURIOUS[2][2])  # 剛問過的先不問
    later = DAY + timedelta(days=CURIOUS_AGAIN_DAYS)
    self.assertEqual(curious_topic(known, asked, later), CURIOUS[1][2])
    full = {"profile": ["主人在公司上班", "主人的貓叫麻糬"], "habits": ["喜歡拉麵", "不吃香菜"],
            "games": ["特戰英豪", "星露谷"], "notes": []}
    self.assertEqual(curious_topic(full, {}, DAY), "")

  def test_diary_batches(self):
    old = "[08:00] 主人說「" + "青" * 75 + "」"
    book = {"2023-01-01": old, "2025-01-01": "[19:00] 主人說「剪紙」\n剪紙"}
    listing, rows = next(diary.diary_batches(book, []))
    self.assertEqual(listing, "1. 剪紙\n2. " + "青" * 60)
    self.assertEqual(rows[1], ("2023-01-01", old))
    for length in (0, 60):
      more = {(DAY - timedelta(days=i)).isoformat(): str(i) + "乙" * length for i in range(400)}
      more.update(book)
      batches = list(diary.diary_batches(more, [("2023-01-01", old)]))
      self.assertEqual(len(batches), 2)
      self.assertEqual(batches[0][1][-1], ("2023-01-01", old))
      self.assertEqual(batches[0][1][0][0], DAY.isoformat())
      self.assertFalse(set(batches[0][1]) & set(batches[1][1]))
      for listing, rows in batches:
        self.assertLessEqual(len(listing), 3500)
        self.assertLessEqual(len(rows), 160)
        if not length:
          self.assertEqual(len(rows), 160)
        self.assertEqual(len(listing.splitlines()), len(rows))
        self.assertTrue(listing.startswith("1. "))
    rows = list(enumerate("甲乙丙丁"))
    self.assertEqual(diary.picked_rows(" 3，1, 1,99, 4,2 ", rows), [rows[2], rows[0], rows[3]])
    self.assertEqual(diary.picked_rows("0", rows), [])
    with self.assertRaises(ValueError):
      diary.picked_rows("我選 2，其他都錯", rows)

  def test_owner_questions_and_other_intents(self):
    groups = {
        "主人": [
            "我原先從事哪一行", "你還記得我小時候最愛什麼嗎", "我的暱稱是什麼？", "我平常都幾點起床",
            "我喜歡哪一種茶", "我上次送誰禮物", "我討厭吃什麼？", "我存錢想買什麼", "我在哪裡上班",
            "我的歌單裡有誰", "我曾去過冰島幾次", "你知道我生日嗎？",
            "上星期三聊了什麼？", "十天前做了什麼？", "去年八月在做什麼，我忘了", "12月7日去了哪裡？",
        ],
        "關係與物品": [
            "我阿公住哪", "我室友是誰", "我的相機是哪一款", "那台錄音機多少錢", "我的兔子叫什麼",
            "爸爸上次住院幾天", "我家的鸚鵡幾歲", "妹妹在哪裡念書", "那件外套誰送的？", "寵物叫什麼名字？",
        ],
        "閒聊": [
            "早安呀", "我今天好睏", "哈囉在嗎", "哈哈哈好可愛", "我回來了", "今天天氣如何？",
            "最近好嗎", "一起聊天吧", "是不是快下雨了？", "為什麼天空是藍色的？", "我剛吃完飯",
            "我想問今天星期幾", "告訴我地球有多大？", "我想知道海水為什麼是鹹的？",
        ],
        "命令": [
            "幫我開記事本", "提醒我十一點起床", "你能幫我看螢幕嗎", "教我怎麼煮麵", "請你替我關燈",
            "可以幫我設鬧鐘嗎", "打開我上次的網頁", "你還記得要提醒我嗎", "幫我查一下車票多少錢", "陪我玩遊戲嗎",
        ],
        "角色": [
            "妳叫什麼名字", "你生日是幾號", "妳自己喜歡吃什麼", "你記得你的生日嗎", "你今天去了哪裡",
            "妳昨天在做什麼", "妳喜歡我嗎", "你小時候的夢想是什麼", "告訴我你的興趣是什麼", "你平常幾點睡",
        ],
        "意見": [
            "晚餐要吃什麼好呢", "我該買哪一台", "我適合什麼髮型？", "你覺得我穿這件好看嗎", "我應該怎麼準備面試",
            "幫我推薦一本書", "我能不能去露營", "我要不要換工作", "我好緊張怎麼辦", "你建議我學哪一種樂器",
        ],
    }
    for kind, sentences in groups.items():
      self.assertGreaterEqual(len(sentences), 10)
      for text in sentences:
        with self.subTest(kind=kind, text=text):
          self.assertEqual(diary.asks_owner(text), kind in ("主人", "關係與物品"))

  def test_compact_impressions_keep_whole_items(self):
    groups = {field: [f"{label}{i}號" + "甲" * 42 for i in range(8)]
              for field, label in zip(("profile", "habits", "games", "notes"), "人事物時")}
    kept = [s for _, s in note_facts(groups, "我記得什麼？", {})]
    self.assertLessEqual(sum(map(len, kept)), 600)
    for items in groups.values():
      self.assertIn(items[0], kept)
    self.assertTrue(set(kept) <= {s for items in groups.values() for s in items})

  def test_note_facts_global_budget(self):
    items = [str(i).zfill(2) + "山" * 28 for i in range(20)]
    data = {"notes": items[:], "games": [items[0]]}
    self.assertEqual([s for _, s in note_facts(data, "我住哪？", {})], items)
    data["notes"].append("我住在東石")
    result = [s for _, s in note_facts(data, "我住哪？", {})]
    self.assertEqual(result[0], "我住在東石")
    self.assertLessEqual(sum(map(len, result)), 600)
    self.assertEqual(len(result), 20)
    self.assertTrue(set(result) <= set(data["notes"]))
    self.assertEqual(data["notes"][:20], items)

  def test_note_conflicts_and_duplicates(self):
    book = {"2026-11-01": "[8:05] 主人說「我住在彰化」",
            "2026-12-27": "[09:05] 我喜歡吃芋頭\n[21:30] 我不喜歡吃芋頭"}
    facts = [("2026-12-01", "住在竹東"), ("2026-11-01", "我住在彰化"),
             ("2026-11-10", "最近改喝鮮奶"), ("2026-09-13", "習慣喝豆漿"), ("", "媽媽喜歡吃芋頭")]
    rows = list(reversed(diary._parts(book)))
    notes = diary.Notes(facts, rows, [], 6)
    prompt = notes.prompt("我住哪？", DAY, book, rows[:1])
    self.assertEqual(prompt.count("彰化"), 1)
    self.assertEqual(prompt.count("我不喜歡吃芋頭"), 1)
    self.assertIn("- 58 天前，主人說「我住在彰化」（之前）\n", prompt)
    self.assertIn("- 前天，我喜歡吃芋頭（之前）\n", prompt)
    self.assertIn("- 媽媽喜歡吃芋頭\n", prompt)
    self.assertIn("- 習慣喝豆漿（之前）\n", prompt)
    self.assertEqual(prompt.count("（之前）"), 3)
    for old, new in (("彰化", "竹東"), ("我喜歡吃芋頭", "我不喜歡吃芋頭"), ("豆漿", "鮮奶")):
      self.assertLess(prompt.index(old), prompt.index(new))
    self.assertIn("[8:05]", book["2026-11-01"])

  def test_note_order_by_person_and_elapsed_time(self):
    self.assertTrue(diary.asks_owner("我多久前參加過茶會"))
    self.assertTrue(diary.asks_owner("上一句講了什麼"))
    self.assertTrue(diary.just_said("我方才提了誰？"))
    self.assertFalse(diary.just_said("昨天我說過什麼？"))
    book = {"2026-09-01": "我與阿山冷戰了", "2026-11-03": "我與曉梅和好了",
            "2026-12-29": "我與阿山和解了"}
    notes = diary.Notes([], list(reversed(diary._parts(book))), [], 4)
    prompt = notes.prompt("我上次和誰和好？", DAY, book)
    self.assertIn("- 119 天前，我與阿山冷戰了（之前）\n", prompt)
    self.assertIn("- 今天，我與阿山和解了\n", prompt)
    self.assertIn("我與曉梅和好了\n", prompt)
    self.assertLess(prompt.index("冷戰"), prompt.index("和解"))
    self.assertEqual(prompt.count("（之前）"), 1)

  def test_keyword_dates_people_and_ranking(self):
    journal = {"2026-12-27": "爸爸在果園收成草莓",
               "2026-12-28": "爸爸摘了草莓\n媽媽在果園收成草莓\n爸爸在果園採草莓\n爸爸在果園跑步"}
    words = "採摘、草莓、果園、收成"
    result = diary.keyword_row(journal, words, "我爸昨天做了什麼？", DAY)[1]
    self.assertIn("採草莓", result)
    self.assertNotIn("收成", result)
    self.assertNotIn("跑步", result)
    self.assertFalse(diary.keyword_row(journal, words, "哥哥昨天做了什麼？", DAY))
    journal = {"2026-12-28": "主人買了 skylark"}
    self.assertFalse(diary.keyword_row(journal, "sky", "我買了什麼？", DAY))
    self.assertIn("skylark", diary.keyword_row(journal, "Skylark", "我買了什麼？", DAY)[1])

  def test_rephrased_questions(self):
    # 共用同一本虛構日記，類似的人物、物品、地點會互相干擾。
    examples = [
        ("父親的嗜好是什麼？", "我爸愛種蘭花", "蘭花"),
        ("我媽上次在哪動手術？", "母親去仁和診所開刀", "仁和"),
        ("我姐的暱稱是什麼？", "姊姊的小名是米粒", "米粒"),
        ("我祖父叫什麼？", "阿公名叫正平", "正平"),
        ("上司在哪裡就讀？", "老闆在竹山高中念書", "竹山"),
        ("我的死黨住哪？", "好友搬到花蓮", "花蓮"),
        ("我的自行車在哪裡失竊？", "單車在車站被偷走", "車站"),
        ("摩托車的售價呢？", "買機車花了六萬", "六萬"),
        ("求職那次穿什麼？", "穿米色外套去面試", "米色"),
        ("我的測驗分數呢？", "期中考拿九十六分", "九十六"),
        ("海岸拍過什麼？", "沙灘拍到螃蟹", "螃蟹"),
        ("我忌口的食物有哪些？", "我對奇異果過敏", "奇異果"),
        ("我之前在憂慮什麼？", "我焦慮下學期的學費", "學費"),
        ("什麼事讓我沮喪？", "因為落選很難過", "落選"),
        ("我厭惡什麼味道？", "我不喜歡八角的氣味", "八角"),
        ("我通常幾點就寢？", "我凌晨兩點才睡", "兩點"),
        ("我遺失的是什麼？", "我弄丟了門禁卡", "門禁卡"),
        ("上次度假去了哪？", "去馬祖旅行", "馬祖"),
        ("我在哪跑步？", "河堤晨跑一小時", "河堤"),
        ("你記得我學的樂器嗎？", "週三上長笛課", "長笛"),
        ("我偏好哪種曲風？", "我愛古典樂", "古典"),
        ("我做過什麼甜食？", "第一次烤檸檬蛋糕", "檸檬"),
        ("我平常靠什麼鍛鍊？", "我每天游泳二十分鐘", "游泳"),
        ("我的毛孩叫什麼？", "鸚鵡叫綠豆", "綠豆"),
        ("我的掌機多少錢？", "SteamDeck 花了兩萬", "兩萬"),
        ("我為何畏懼犬類？", "我曾被野狗追到水溝旁", "水溝"),
    ]
    book = {(DAY - timedelta(days=i)).isoformat(): part for i, (_, part, _) in enumerate(examples)}
    for question, _, answer in examples:
      with self.subTest(question=question):
        self.assertIn(answer, diary.search(book, question)[0][1])
        self.assertIn(answer, recalled(book, question, DAY))

  def test_reject_wrong_subject_and_partial_match(self):
    items = ["朋友的生日是4月5日", "弟弟名字叫小武", "我爸住在基隆", "貓叫阿白",
             "我買了新桌子花了八百塊", "喜歡玩 Minecraft", "媽媽對蝦過敏"]
    book = {"2026-12-20": "\n".join(items)}
    for question in ("我的生日是幾月幾號？", "我姊叫什麼名字？", "我的狗叫什麼？",
                     "我的吉他多少錢？", "記得 Mine 嗎？", "我的護照號碼是多少？", "我對蝦過敏嗎？"):
      with self.subTest(question=question):
        self.assertEqual(recalled(book, question, DAY), "")
        self.assertEqual(matching({"profile": items}, DAY, question), "")
        self.assertIn("真的沒寫才說不記得，不能猜", diary.Notes([], [], [], 6).prompt(question, DAY, {}))
    self.assertIn("小武", recalled(book, "我弟叫什麼？", DAY))
    self.assertNotIn("小武", recalled(book, "我父親在哪居住？", DAY))
    self.assertFalse(diary.is_grounded("我喜歡單車", "我喜歡自行車"))

  def test_time_scope_and_index_edits(self):
    self.assertIsNone(diary.mentioned_days("比分是3-2", DAY))
    self.assertEqual(diary.mentioned_days("今天聊了什麼？", DAY), (DAY, DAY))
    self.assertFalse(matching({"notes": ["準備陶藝課"]}, DAY, "昨天陶藝課做了什麼？"))
    book = {"2025-12-03": "讀完紅樓夢", "2026-12-03": "讀完西遊記",
            "2026-12-15": "陶藝課做杯子", "2026-12-18": "陶藝課捏花瓶",
            "2026-12-28": "晚餐吃披薩"}
    index = diary.JournalIndex(book)
    for question, answer, other in [
        ("去年12月3日讀完什麼？", "紅樓夢", "西遊記"),
        ("2026-12-03讀完什麼？", "西遊記", "紅樓夢"),
        ("兩週前陶藝課做了什麼？", "杯子", "花瓶"),
        ("十一天前陶藝課做了什麼？", "花瓶", "杯子"),
    ]:
      result = recalled(book, question, DAY, index)
      self.assertIn(answer, result, question)
      self.assertNotIn(other, result)
    self.assertFalse(recalled(book, "昨天陶藝課做了什麼？", DAY, index))
    self.assertFalse(recalled(book, "上週陶藝課做了什麼？", DAY, index))
    book["2026-12-28"] = "晚餐吃飯糰"
    self.assertIn("飯糰", recalled(book, "晚餐吃什麼？", DAY, index))
    self.assertFalse(diary.search(book, "披薩", index=index))
    book.clear()
    self.assertFalse(diary.search(book, "飯糰", index=index))
    self.assertFalse(index.postings)

  def test_latest_without_rewriting(self):
    items = ["我不喜歡喝豆漿", "我喜歡喝豆漿", "我喜歡喝豆漿拿鐵", "朋友喜歡喝豆漿"]
    stats = {items[0]: {"day": "2026-12-25", "count": 1}, items[1]: {"day": "2026-10-25", "count": 8}}
    data = {"habits": list(items)}
    selected = select_memory(data, DAY, "我喜歡喝豆漿嗎？", stats, related_only=True)
    self.assertCountEqual(selected["habits"], [items[0], items[2]])
    self.assertEqual(data["habits"], items)
    book = {"2026-10-01": "我住在新竹", "2026-11-01": "我搬到嘉義了\n我搬到嘉義了"}
    result = recalled(book, "我現在住在哪裡？", DAY)
    self.assertEqual(result.count("嘉義"), 1)
    self.assertNotIn("新竹", result)
    self.assertIn("新竹", recalled(book, "10月1日我住在哪裡？", DAY))
    self.assertEqual(recalled(book, "我現在住在哪裡？", DAY, facts=["住在花蓮"]), "")
    self.assertIn("新竹", book["2026-10-01"])

  def test_follow_up_uses_last_owner_topic(self):
    history = [{"role": "user", "content": "我姊姊的事"}, {"role": "assistant", "content": "哥哥嗎"},
               {"role": "user", "content": "後來呢？"}]
    query, summary = diary.context_rows("她在哪裡上學？", history, [turn("昨天整理廚房")], [], DAY)
    self.assertFalse(summary)
    result = recalled({DAY.isoformat(): "姐姐就讀松林國中\n哥哥就讀楊柳國中"}, query, DAY)
    self.assertIn("松林", result)
    self.assertNotIn("楊柳", result)
    self.assertEqual(diary.context_rows("我想吃餅乾", history, [], [], DAY), ("我想吃餅乾", []))
    self.assertFalse(recalled({DAY.isoformat(): "我生日是7月8日"}, "妳的生日呢？", DAY))

  def test_link_explicit_name_only(self):
    book = {DAY.isoformat(): "若晴在青光書局工作。\n小周在銀行工作。"}
    question = "我室友在哪裡工作？"
    self.assertEqual(recalled(book, question, DAY), "")
    result = recalled(book, question, DAY, facts=["室友叫若晴", "同事叫小周"])
    self.assertIn("青光書局", result)
    self.assertNotIn("銀行", result)
    self.assertFalse(recalled({DAY.isoformat(): "我生日是7月8日"}, "妳記得妳的生日嗎？", DAY))

  def test_diary_includes_old_impressions_for_corrections(self):
    data = {"habits": ["喜歡吃酪梨", "喜歡吃芭樂"], "profile": ["名字叫小萬"]}
    _, prompt = diary_prompt("測試", "", data, [turn("昨天散步"), turn("我現在不喜歡吃酪梨了")], DAY)
    self.assertIn('"喜歡吃酪梨"', prompt)
    self.assertIn('"喜歡吃芭樂"', prompt)
    self.assertIn('"名字叫小萬"', prompt)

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
    # 心情連同原因記成一條，以後才看得懂是為了什麼緊張
    self.assertEqual(changed["notes"], ["主人明天（12月30日）要面試，有點緊張"])
    cares = {}
    companion.track(cares, changed["notes"], DAY)
    self.assertEqual(companion.due_cares(cares, DAY), [("主人明天（12月30日）要面試，有點緊張", "before")])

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
    _, summary = diary.context_rows("我想用木板做什麼？", [], turns, [], DAY)
    self.assertTrue(any("胡桃木書桌" in text for _, text in summary))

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
      self.assertIn("整理房間", diary.context_rows("接下來呢", [], restored["pending"], [], DAY)[1][0][1])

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

  def test_restore_all_characters_and_preserve_broken_copy(self):
    with tempfile.TemporaryDirectory() as folder:
      path = Path(folder, "state.json")
      store = StateStore(path)
      store.get("a")["pending"].append(turn("測試五子棋"))
      store.get("b")["journal"]["2026-11-30"] = "測試日記"
      store.save()
      original = path.read_bytes()
      path.write_bytes(b'{"a":')
      broken = StateStore(path)
      self.assertTrue(broken.needs_recovery)
      damaged = broken.recover()
      self.assertEqual(Path(damaged).read_bytes(), b'{"a":')
      self.assertEqual(path.read_bytes(), original)
      self.assertEqual(broken.get("b")["journal"]["2026-11-30"], "測試日記")
      self.assertEqual(broken.get("a")["pending"][0], turn("測試五子棋"))
      broken.save()
      with self.assertRaises(OSError):
        broken.recover()

  def test_invalid_nested_state_and_backup_cannot_replace_primary(self):
    with tempfile.TemporaryDirectory() as folder:
      path = Path(folder, "state.json")
      for invalid in ({"memory": {"habits": 1}}, {"pending": [["invalid", "a", "b"]]},
                      {"journal": "abc"}, {"bond": {"affinity": -4}}):
        raw = json.dumps({"a": invalid})
        path.write_text(raw)
        Path(str(path) + ".bak").write_text(raw)
        store = StateStore(path)
        self.assertTrue(store.needs_recovery)
        self.assertIsNone(store.recovery_data())
        store.get("a")
        with self.assertRaises(OSError):
          store.recover()
        with self.assertRaises(OSError):
          store.save()
        self.assertEqual(path.read_text(), raw)

  def test_external_change_stops_stale_save(self):
    with tempfile.TemporaryDirectory() as folder:
      path = Path(folder, "state.json")
      store = StateStore(path)
      store.get("test")
      store.save()
      old_backup = Path(store.backup).read_bytes()
      path.write_text('{"other":{}}')
      with self.assertRaises(OSError):
        store.save()
      self.assertEqual(path.read_text(), '{"other":{}}')
      self.assertEqual(Path(store.backup).read_bytes(), old_backup)

  def test_missing_primary_requires_consent(self):
    with tempfile.TemporaryDirectory() as folder:
      path = Path(folder, "state.json")
      Path(str(path) + ".bak").write_text('{"a":{}}')
      store = StateStore(path)
      self.assertTrue(store.needs_recovery)
      self.assertFalse(path.exists())
      self.assertEqual(store.recover(), "")
      self.assertFalse(StateStore(path).needs_recovery)

  def test_rank_and_bound(self):
    state = {"memory": {"profile": ["生日5月3日"] + [f"朋友{i}" for i in range(60)],
                        "habits": ["喜歡烏龍茶", "喜歡聽音樂"] + [f"習慣{i}" for i in range(50)]}}
    for _ in range(3):
      update_stats(state, {"habits": ["喜歡聽音樂"]}, DAY)
    data = state["memory"]
    prompt = matching(data, DAY, "我喜歡烏龍茶嗎", state["memory_stats"])
    self.assertIn("喜歡烏龍茶", prompt)
    self.assertNotIn("生日5月3日", prompt)
    self.assertNotIn("喜歡聽音樂", prompt)
    overview = memory_prompt(data, DAY, stats=state["memory_stats"])
    for expected in ("生日5月3日", "喜歡聽音樂"):
      self.assertIn(expected, overview)
    self.assertLess(len(overview), 1500)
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
    later = matching(state["memory"], DAY + timedelta(days=5), "最近面試心情如何", state["memory_stats"])
    self.assertIn("12月29日當時", later)
    self.assertIn("緊張", later)
    self.assertFalse(matching(state["memory"], DAY + timedelta(days=10), "最近面試心情如何", state["memory_stats"]))
    self.assertTrue(state["memory"]["notes"])

  def test_single_day_search_and_old_entries(self):
    journal = {}
    for i in range(50):
      diary.add_entry(journal, "2026-12-28", "08:00", "建模地點在台中" if i == 22 else f"第{i}段" + "讀書" * 70)
    self.assertIn("第0段", journal["2026-12-28"])
    result = recalled(journal, "昨天建模地點在哪裡", DAY)
    self.assertIn("台中", result)
    self.assertLess(len(result), 900)
    self.assertEqual(recalled(journal, "前天建模地點在哪裡", DAY), "")

  def test_follow_up_and_synonym(self):
    journal = {"2026-11-01": "[10:00] 用 Blender 做貓咪。"}
    query, _ = diary.context_rows("後來呢", [{"role": "user", "content": "那個作品"}], [], [], DAY)
    self.assertIn("Blender", recalled(journal, query, DAY))
    self.assertEqual(diary.context_rows("你好", [], [turn("（系統事件：主人正在玩）")], [], DAY), ("你好", []))

  def test_unrelated_summary_and_partial_english_word(self):
    old = [turn("明天有面試")]
    self.assertEqual(diary.context_rows("你記得我養了幾隻貓嗎？", [], old, [], DAY)[1], [])
    self.assertIn("面試", diary.context_rows("剛剛說了什麼？", [], old, [], DAY)[1][0][1])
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
    recall = recalled({DAY.isoformat(): entry}, "記得我養了幾隻貓嗎", DAY)
    self.assertIn("12隻貓", recall)
    self.assertNotIn("面試", recall)
    self.assertNotIn("香菜", recall)
    verified = diary.verified_entry("主人養了12隻貓。", turns, DAY)
    self.assertEqual(verified, "主人養了12隻貓。")

  def test_specific_question_avoids_unrelated_facts(self):
    facts = {"profile": ["生日是3月5日", "養了12隻貓"], "habits": ["不喜歡香菜"], "notes": ["面試"]}
    text = matching(facts, DAY, "記得我養了幾隻貓嗎")
    self.assertIn("12隻貓", text)
    self.assertNotIn("香菜", text)
    self.assertNotIn("面試", text)
    note = diary.Notes([("", "不喜歡香菜")], [(DAY.isoformat(), "朋友喜歡香菜")], [], 4)
    prompt = note.prompt("我跟朋友誰喜歡香菜？", DAY, {DAY.isoformat(): "朋友喜歡香菜"})
    self.assertIn("- 不喜歡香菜\n", prompt)
    self.assertIn("今天，朋友喜歡香菜\n", prompt)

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
