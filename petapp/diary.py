"""角色的日記：把對話寫成日記，聊天時再翻出相關的那幾段。

日記清單只交給本機模型。
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from itertools import chain, islice
import math
import re

DAY_STARTS_AT = 5  # 凌晨五點前都算前一天
RECENT_CHARS = 400  # 最近日記摘要上限
PENDING_TURNS = 40  # 一直連不上 AI 時，最多保留這麼多輪還沒寫的對話
EVENT = "（系統事件："

WEEKDAYS = "一二三四五六日"


def logical_day(now: datetime) -> date:
  return (now - timedelta(hours=DAY_STARTS_AT)).date()


def day_label(day: date) -> str:
  return f"{day.month}月{day.day}日"


# ----------------- 日期 -----------------
_NUMBERS = {c: i for i, c in enumerate("零一二三四五六七八九十")} | {"兩": 2}
_NEAR = {"大前天": -3, "前天": -2, "昨天": -1, "昨晚": -1, "明天": 1, "明晚": 1, "後天": 2, "大後天": 3}
_NEAR_DAY = re.compile("(?:" + "|".join(sorted(_NEAR, key=len, reverse=True)) + ")")
_WEEK_DAY = re.compile(r"(上上|上|這|本|下下|下)個?(?:週|周|星期|禮拜)([一二三四五六日天])")
_WEEKS = {"上上": -2, "上": -1, "這": 0, "本": 0, "下": 1, "下下": 2}
_DATE = re.compile(
    r"(?<!\d)(?:(\d{4}|去年|今年)(?:年|[-/])?)?(\d{1,2})\s*(?:月|/|-)\s*(\d{1,2})(?:\s*[日號])?(?![\d/])"
)
_DAYS_AGO = re.compile(r"(\d{1,3}|[一二兩三四五六七八九]?十[一二三四五六七八九]?|[一二兩三四五六七八九])\s*個?(天|週|星期|禮拜)前")


def _week_day(match, today: date) -> date:
  monday = today - timedelta(days=today.weekday())
  weekday = WEEKDAYS.index(match[2].replace("天", "日"))
  return monday + timedelta(days=7 * _WEEKS[match[1]] + weekday)


def pin_dates(text: str, today: date) -> str:
  """「明天」過幾天就看不懂了，在後面補上真正的日期。"""
  text = re.sub(r"(\d{1,2})\s*月\s*(\d{1,2})\s*日", r"\1月\2日", text)

  def pin(match, day):
    if re.match(r"\s*[（(]?\d+(?:月|/)", match.string[match.end() :]):
      return match[0]  # 已經寫了日期
    return f"{match[0]}（{day_label(day)}）"

  text = _NEAR_DAY.sub(lambda m: pin(m, today + timedelta(days=_NEAR[m[0]])), text)
  return _WEEK_DAY.sub(lambda m: pin(m, _week_day(m, today)), text)


def is_over(text: str, today: date) -> bool:
  """寫明的日期是不是都過了，例如「12月19日看演唱會」。"""
  days = []
  for month, day in re.findall(r"(\d{1,2})月(\d{1,2})日", text):
    try:
      days.append(date(today.year, int(month), int(day)))
    except ValueError:
      continue
  # 差距超過半年的比較可能是明年的事，或是生日這類每年都有的日子
  return bool(days) and all(0 < (today - day).days < 180 for day in days)


def mentioned_days(text: str, today: date):
  """回傳話裡提到的過去日期範圍 (開始, 結束)，沒有提到就是 None。"""
  days = [today + timedelta(days=_NEAR[w]) for w in _NEAR_DAY.findall(text)]
  days += [_week_day(m, today) for m in _WEEK_DAY.finditer(text)]
  for m in _DAYS_AGO.finditer(text):
    if "十" in m[1]:
      tens, ones = m[1].split("十")
      count = _NUMBERS.get(tens, 1) * 10 + _NUMBERS.get(ones, 0)
    else:
      count = int(_NUMBERS.get(m[1], 0) or m[1])
    days.append(today - timedelta(days=count * (1 if m[2] == "天" else 7)))
  for m in _DATE.finditer(text):
    if "-" in m[0] and not m[1]:
      continue  # 只有完整年月日才把連字號視為日期，避免誤判分數或減法。
    year = {"去年": today.year - 1, "今年": today.year}.get(m[1], m[1])
    for year in ([int(year)] if year else (today.year, today.year - 1)):
      try:
        day = date(year, int(m[2]), int(m[3]))
      except ValueError:
        continue
      if day <= today:
        days.append(day)
        break
  days = [day for day in days if day <= today]
  if days:
    return min(days), max(days)
  monday = today - timedelta(days=today.weekday())
  week = re.search(r"(上上|上|這|本)個?(?:週|周|星期|禮拜)", text)
  if week:
    first = monday + timedelta(weeks=_WEEKS[week[1]])
    return first, min(today, first + timedelta(days=6))
  if re.search(r"上個?月", text):
    end = today.replace(day=1) - timedelta(days=1)
    return end.replace(day=1), end
  if re.search(r"這個月|本月", text):
    return today.replace(day=1), today
  if "去年" in text and not _DATE.search(text):
    return date(today.year - 1, 1, 1), date(today.year - 1, 12, 31)
  if re.search(r"今[天晚].*(?:聊|說|提|做了|去了|發生)", text):
    return today, today
  if re.search(r"前幾天|這幾天|最近", text):
    return today - timedelta(days=7), today
  return None


# ----------------- 搜尋 -----------------
_TOKEN = re.compile(r"\d{1,2}月\d{1,2}日|[a-z0-9]+|[\u3400-\u9fff]+")
_COMMON = set("的了嗎呢吧啊呀喔哦喵是我你妳您他她它牠們在有和與就都也很不沒說要想跟到會去來個這那什麼還記得過嘛一天人主")
_COMMON_WORDS = {
    "主人", "今天", "知道", "怎麼", "哪裡", "哪個", "時候", "可以", "覺得", "因為", "所以",
    "之前", "以前", "上次", "日記", "現在", "已經", "真的", "喜歡", "告訴", "幫我", "提醒",
}
_ASKS_MEMORY = re.compile(r"記得|記不記|忘了|忘記|上次|之前|以前|那天|那次|[說提聊講]過|日記|叫什麼|哪一?天|幾號|生日.*嗎|什麼時候")


_GLUE = set("的了是嗎呢吧啊呀喔哦喵")  # 「資工系大三的學生」裡的「三的」「的學」不算詞


def _tokens(text: str) -> dict:
  """回傳 {詞: 權重}。中文沒有空格，用相鄰兩個字當作詞，單字只當輔助。"""
  found = {}
  for run in _TOKEN.findall(text.lower().replace("主人", " ")):
    if re.match(r"[a-z0-9]", run):
      if len(run) > 1:
        found[run] = 1.5
      continue
    for char in run:
      if char not in _COMMON:
        found.setdefault(char, 0.3)
    for i in range(len(run) - 1):
      pair = run[i : i + 2]
      if pair not in _COMMON_WORDS and not _COMMON.issuperset(pair) and not _GLUE & set(pair):
        found[pair] = 1.0
  return found


_OTHER = re.compile(
    r"朋友|同學|同事|室友|老師|老闆|家人|爸爸|媽媽|哥哥|姊姊|姐姐|弟弟|妹妹|"
    r"(?<=我)[爸媽哥姊姐弟妹]|(?<![吉其])[他她]們?|[你妳]"
)
_NEGATIVE = re.compile(r"不再|不太|不想|不愛|不喜歡|不喝|不吃|不玩|不是|不會|沒有|沒在|討厭|戒掉?|取消")
_QUESTION = re.compile(r"[?？]|[嗎呢]$|假如|如果|假設|例如|是不是|喜不喜歡|記不記得|你記得|要是")
_NUMBER = re.compile(r"\d+(?:\.\d+)?|[零〇一二兩三四五六七八九十百千]+(?=[月日號歲隻個點年])")
_PAST = re.compile(r"曾經|以前|小時候|過去|原本")


def _numbers_match(claim: str, spoken: str) -> bool:
  # 即使數字都出現過，「12 隻貓和 2 隻狗」也不能變成「2 隻貓」。
  values = _NUMBER.findall(claim)
  if not values:
    return True
  numbers = _NUMBER.findall(spoken)
  if not any(numbers[i:i + len(values)] == values for i in range(len(numbers))):
    return False
  for match in _NUMBER.finditer(claim):
    unit = re.match(r"(?:隻|台|位|本|個|杯)[\u3400-\u9fff]|歲|年|月|點", claim[match.end():])
    if unit and not re.search(r"(?<![\d零〇一二兩三四五六七八九十百千])" + re.escape(match[0] + unit[0]), spoken):
      return False
  return True


def statements(said: str):
  """分句核對，避免把不同人的話或同一批對話的數字湊成新事實。"""
  for sentence in re.split(r"[。！!；;\n]|(?<=[?？])", said):
    if _QUESTION.search(sentence.strip()):
      continue
    actor = ""
    for part in re.split(r"[，,]|但是|但(?=我)|可是|不過", sentence):
      part = part.strip()
      if not part:
        continue
      # 「跟朋友打遊戲」「陪媽媽逛街」的主詞還是主人
      other = next((m for m in _OTHER.finditer(part) if not re.search(r"[跟和與陪幫找帶替對給向]$", part[:m.start()])), None)
      if other:
        actor = other[0]
      elif part.startswith(("我", "主人")):
        actor = ""
      yield part, actor


def is_grounded(claim: str, said: str, *, correction=False) -> bool:
  claim = re.sub(r"\s", "", claim.lower())
  words = [w for w, weight in _tokens(claim).items() if weight >= 1 and not w[0].isdigit()]
  if not words or _QUESTION.search(claim):
    return False
  for part, actor in statements(said):
    spoken = re.sub(r"\s", "", part.lower())
    if (actor and actor not in claim) or any(w not in spoken for w in _OTHER.findall(claim)):
      continue
    if not correction and bool(_NEGATIVE.search(claim)) != bool(_NEGATIVE.search(spoken)):
      continue
    if not correction and _PAST.search(spoken) and not _PAST.search(claim):
      continue
    if not _numbers_match(claim, spoken):
      continue
    if any(word.isascii() and word not in _tokens(spoken) for word in words):
      continue
    if not correction and words[-1] not in spoken and re.search(r"(?:叫|地點|住在|在|名字|喜歡|愛喝|愛吃)", claim):
      continue
    if sum(word in spoken for word in words) >= len(words) * 0.6:
      return True
  return False


# 只在檢索時擴充詞義。寫入印象仍由 is_grounded 核對原話。
_ROLES = {
    "父親": "爸爸 父親 老爸 我爸", "母親": "媽媽 母親 老媽 我媽",
    "哥哥": "哥哥 大哥 我哥", "姊姊": "姐姐 姊姊 我姐 我姊",
    "弟弟": "弟弟 我弟", "妹妹": "妹妹 我妹", "祖母": "奶奶 阿嬤 祖母",
    "祖父": "爺爺 阿公 祖父", "朋友": "朋友 好友 摯友 死黨 夥伴",
    "上司": "老闆 主管 上司 上級", "同學": "同學 同窗", "同事": "同事 同僚",
    "室友": "室友", "老師": "老師 教師", "伴侶": "伴侶 另一半 男友 女友 男朋友 女朋友",
}
_SYNONYMS = {
    **_ROLES,
    "犬": "狗 犬", "貓": "貓", "動物": "動物 寵物 毛孩",
    "單車": "自行車 腳踏車 單車", "機車": "機車 摩托車",
    "求職": "面試 應徵 求職", "考試": "考試 測驗 檢定 期中考 期末考",
    "就學": "讀書 念書 就讀 上學", "職業": "工作 職業 任職 做什麼的",
    "轉職": "換工作 轉行 轉職", "爭執": "吵架 爭執 冷戰 和好 和解",
    "作品": "作品 建模 模型 blender", "軟體": "軟體 程式 app",
    "主機": "遊戲機 遊戲主機 掌機", "海邊": "海邊 海岸 沙灘 海裡",
    "醫療": "看醫生 生病 住院 獸醫", "手術": "手術 開刀", "禁忌": "過敏 不能吃 忌口",
    "擔憂": "煩惱 擔心 焦慮 憂慮", "難過": "難過 沮喪 傷心",
    "討厭": "討厭 不喜歡 不愛 厭惡", "休息": "睡覺 入睡 才睡 就寢",
    "失竊": "失竊 被偷 偷走", "遺失": "遺失 弄丟 不見了",
    "金額": "多少錢 價錢 價格 售價 花費 花了",
    "完成": "完成 做完 做好", "暱稱": "綽號 暱稱 小名",
    "地點": "住在 居住 搬到 搬去 住哪 住址", "購買": "買了 買的 購買 入手 新買",
    "姓名": "名字 姓名 叫什麼 名叫 叫我 我叫",
    "旅行": "旅行 旅遊 度假", "跑步": "跑步 慢跑 晨跑",
}
# 類別只往下展開，問某一種樂器時，其他樂器不會因此入選。
_CATEGORIES = {
    "家人 家裡 家庭": "父親 母親 哥哥 姊姊 弟弟 妹妹 祖父 祖母",
    "動物 寵物 毛孩": "犬 貓 倉鼠 兔子 鸚鵡 獸醫",
    "遊戲機 遊戲主機 掌機": "switch xbox playstation ps5 steamdeck",
    "運動 鍛鍊 健身": "跑步 游泳 瑜伽 爬山 羽球 籃球 重訓",
    "樂器": "鋼琴 提琴 吉他 長笛", "音樂 曲風": "爵士 古典 搖滾樂 民謠",
    "飲料 喝什麼 提神": "咖啡 奶茶 果汁 紅茶 綠茶 烏龍 牛奶 改喝",
    "甜點 甜食": "蛋糕 布丁 餅乾 冰淇淋",
    "讀書 念書 就讀 上學": "大學 高中 國中 研究所 小學",
    "工作 職業 任職": "工程師 設計師 老師 醫師 轉職",
    "心情 情緒": "擔憂 難過 開心 緊張 壓力",
}

_TAGS = defaultdict(set)
for _tag, _aliases in _SYNONYMS.items():
  for _alias in _aliases.split():
    _TAGS[_alias].add("@" + _tag)
for _names, _examples in _CATEGORIES.items():
  for _word in _examples.split():
    for _alias in _SYNONYMS.get(_word, _word).split():
      _TAGS[_alias].add("#" + _names.split()[0])
_ALIAS = re.compile("|".join(sorted((w for w in _TAGS if not w.isascii()), key=len, reverse=True)))
_FOLLOW = re.compile(r"^(?:那[他她它牠這個件次天時]|然後|後來|結果呢|接著|接下來|所以呢|剛[才剛]|繼續|[他她它牠](?:的|是|在|叫|呢|後來|有)|那(?:多少|幾|什麼|為什麼|在哪|要))|那個.*呢")
_FILLER = re.compile(
    r"還記不記得|記不記得|還記得|你知道|記得|忘記|忘了|主人說|主人|之前|以前|上次|目前|現在|最近|"
    r"什麼時候|為什麼|什麼|怎麼|哪一?[天個種裡次位]|多少次|幾次|幾隻|幾歲|幾號|多少錢|多少|"
    r"曾經|當時|後來|那時|說過|提過|聊過|到底|東西|真的|是不是|為何|原因|有沒有|發生|回事|有哪些"
)
_WEAK = _COMMON | set("叫多少幾何哪誰時候怎為從把被對跟最常新舊做已經再當去啦耶好大才早給")
_ROLE_TAGS = {"@" + role for role in _ROLES}
_ATTRIBUTES = {"名字", "姓名", "叫做", "@姓名", "價格", "價錢", "@金額", "@購買", "買了", "買的",
               "幾點", "早上", "晚上", "下午", "#幾點", "習慣", "工作", "@職業", "#工作",
               "歡吃", "歡喝", "歡玩", "歡聽", "愛吃", "愛喝", "愛玩", "愛聽", "常吃", "常喝", "常玩",
               "不吃", "不喝", "過敏", "@禁忌", "禁忌", "忌口", "食物", "不能", "能吃",
               "打算", "準備", "計畫", "想要", "想買", "想學", "喜歡", "平常", "通常"}
_SUBJECTS = ({"@犬"}, {"@貓"}, {"@動物", "#動物"}, {"@主機", "#遊戲機"}, {"@單車"}, {"@機車"})


def _features(text: str) -> set:
  lower = text.lower()
  keys = {w for w, weight in _tokens(lower).items() if weight >= 1}
  for term in _ALIAS.findall(lower):
    keys.update(_TAGS[term])
  for term in re.findall("[a-z0-9]+", lower):
    keys.update(_TAGS.get(term, ()))
  return keys


def query_words(text: str) -> dict:
  """原詞優先，其次才是同義詞和類別。問句套語與單字不能單獨召回。"""
  lower = text.lower()
  words = {w: weight for w, weight in _tokens(_FILLER.sub(" ", lower)).items()
           if weight >= 1 and not _WEAK.issuperset(w) and not set(w).intersection("我你妳的她它牠嗎呢吧啊呀喔")}
  for alias in _ALIAS.findall(lower) + re.findall("[a-z0-9]+", lower):
    for tag in _TAGS.get(alias, ()):
      if tag.startswith("@"):
        words[tag] = 0.9
  for names in _CATEGORIES:
    if any(name in lower for name in names.split()):
      words["#" + names.split()[0]] = 0.65
  return words


def asks_fact(text: str) -> bool:
  """問某一件事時，不要整篇日記和其他話題一起塞給小模型。"""
  return bool(_ASKS_MEMORY.search(text) or re.search(
      r"誰|幾[隻個歲點次年月台]|多少|什麼|哪[種位裡個]|為何|怎麼回事|叫啥|[?？嗎呢]", text))


def about_character(text: str) -> bool:
  return bool(re.search(r"[你妳]", text) and not re.search(r"我|主人", text)
              and (re.search(r"[你妳]的|[你妳]自己", text) or not re.search(r"記得|忘|昨|前|上次|那[天次]", text)))


_ASK = re.compile(r"誰|哪|幾|多少|多久|何時|為何|什麼|怎[樣麼]|啥|是不是|有沒有|記不記|記得|忘了|[?？嗎呢]")
_ADVICE = re.compile(
    r"建議|推薦|覺得|怎麼看|要不要|好不好|好嗎|好呢|如何是好|該不該|能不能|可不可以|"
    r"我(?:應該|該|可以|能否|適合)|怎麼辦|怎麼做才|適合我|不如|如果|假設|怎麼選|怎麼挑|選哪|哪個好"
)


def asks_owner(text: str, known=()) -> bool:
  """先排除要求、建議與角色本人的事，再找問題中的主體或回憶線索。"""
  if not _ASK.search(text) or _ADVICE.search(text):
    return False
  if re.search(r"^(?:我還?記得|我忘了)", text) and not _ASK.search(re.sub("記得|忘了", "", text)):
    return False
  if re.search(r"幫我|替我|請你|請妳|麻煩|提醒|叫醒|鬧鐘|打開|開啟|啟動|設定|查一下|看一下|陪我|教我|幫忙|講個|說個|^給我", text):
    return False
  subject = re.sub(r"[你妳](?:還?記得|知道|還?記不記得|忘了)", "", text)
  if re.search(r"[你妳](?:自己|的|最|平常|喜歡|愛|想|叫|生日|在|有|會|是|今天|昨天|小時候)", subject):
    return False
  if about_character(text) and not re.search(r"[你妳]知道", text):
    return False
  if re.search(r"我(?:們)?(?:現在)?在(?:做什麼|幹嘛|看什麼|玩什麼)|我好無聊|想我嗎|愛我嗎|我怎麼了|我們要|我們來", text):
    return False
  subject = re.sub(r"^(?:我想(?:知道|問問?)|告訴我|跟我說)[，, ]*", "", subject)
  return bool(
      re.search(r"我|主人|家[裡人]|寵物|毛孩|那[台件本隻個輛把雙天次]|當時|[他她牠它]的|做什麼的", subject)
      or re.search(r"記得|忘記|上次|之前|那天|那次|以前", text)
      or _FOLLOW.search(text) or just_said(text)
      or _ROLE_TAGS.intersection(query_words(text))
      or _DAYS_AGO.search(subject) or _WEEK_DAY.search(subject) or _DATE.search(subject)
      or re.search(r"上週|前天|昨天|幾天前|那時|外婆|外公|舅舅|阿姨|曾經|當初|小時候", subject)
      or (re.search(r"為何|為什麼|怎麼回事|後來|當初", text)
          and any(w in known for w in query_words(text) if w not in _ATTRIBUTES and not w.startswith(("@", "#"))))
  )


def confident(query: str, evidence: str) -> bool:
  """只命中人物稱謂或問句屬性時，還不足以認定找到事件。"""
  if not evidence:
    return False
  wanted = query_words(query)
  keys = _features(evidence)
  hits = wanted.keys() & keys
  if "生日" in wanted:
    return "生日" in keys
  if "@姓名" in wanted:
    return bool(re.search(r"叫|名[字稱]|姓名", evidence) and hits)
  if "@金額" in wanted and not re.search(r"元|塊|錢|花了|價格|售價", evidence):
    return False
  content = hits - _ATTRIBUTES - _ROLE_TAGS
  return bool(any(w.startswith(("@", "#")) or w not in _TAGS or not _TAGS[w] & _ROLE_TAGS
                  for w in content) or (hits and not wanted.keys() - _ATTRIBUTES))


def _known_names(query: str, facts) -> set:
  """只連結印象裡明說的稱呼，不從角色的回答猜人名。"""
  roles = _ROLE_TAGS.intersection(query_words(query))
  names = set()
  if roles:
    for item in facts:
      match = re.search(r"(?:名叫|名字是|叫)\s*([\u3400-\u9fff]{2,4}|[a-zA-Z]{2,20})(?=[，。；、,\s]|$)", item)
      if match and roles.intersection(_features(item)):
        names.add(match[1].lower())
  return names


def match_score(wanted: dict, keys: set, query: str) -> float:
  hits = wanted.keys() & keys
  if not hits:
    return 0
  roles = _ROLE_TAGS.intersection(wanted)
  if roles and not roles.intersection(hits) and not ("誰" in query and re.search(r"跟|和|還是", query)):
    return 0
  if any(group.intersection(wanted) and not group.intersection(hits) for group in _SUBJECTS):
    return 0
  if hits == {"#家人"} and wanted.keys() - {"#家人", "家人", "家裡", "家庭", "家屬"} - _ATTRIBUTES:
    return 0
  # 名字、價格等是問的屬性，不能只靠「名字」找到另一個人。
  if not hits - _ATTRIBUTES and wanted.keys() - _ATTRIBUTES:
    return 0
  if "生日" in wanted and "生日" not in keys:
    return 0
  own = re.search(r"我的?(?:現在)?(?:生日|名字|姓名|叫什麼|住哪|住在|喜歡|愛吃|愛喝|對.+過敏|做什麼工作|職業)", query)
  if own and not roles and keys & _ROLE_TAGS:
    return 0
  if re.search(r"我的?生日", query) and keys & {"@犬", "@貓"}:
    return 0
  score = sum(wanted[w] for w in hits)
  if re.search(r"平常|習慣|經常", query) and keys & {"每天", "每週", "平常", "固定"}:
    score *= 2
  return score


def fact_key(text: str):
  """只供顯示時辨認單一屬性，不改動存檔。複合敘述保留原文。"""
  plain = re.sub(r"^(?:\[\d{1,2}:\d\d\]\s*)?(?:主人說「?)?(?:更正[，,]?)?(?:主人|我)?的?(?:現在|目前|已經|以前|之前|原本)?", "", text).strip("。！ 」")
  if re.search(r"[，,；。！？?]", plain) or _QUESTION.search(plain) or asks_fact(plain):
    return None
  if re.match(r"生日(?:是|在|：)?\d+[月/]", plain):
    return "生日"
  if re.match(r"住在|搬到|搬去|居住在|住址是", plain):
    return "居住地"
  if re.match(r"名字(?:叫|是)|叫我|改名叫|叫[\u3400-\u9fffa-zA-Z]{2,6}$", plain):
    return "姓名"
  if re.match(r"最(?:喜歡|愛)(?:的)?(?:顏色|食物|飲料|音樂|運動)是", plain):
    return "最愛", plain.split("是", 1)[0][-2:]
  pref = re.fullmatch(r"(?:很|最)?(?:不再喜歡|不喜歡|喜歡|不愛|愛|討厭|戒掉?|不再|不)(?:喝|吃|玩)?(.+?)了?", plain)
  return ("偏好", pref[1].lower()) if pref else None


def recent_changes(history: list, pending: list, today: date) -> list:
  """尚未整理進印象本的明確陳述，也能擋下舊值。問題、假設和角色的推測不算。"""
  recent = [m["content"] for m in history if m["role"] == "user"]
  said = []
  for when, text, _ in pending:
    if text in recent:
      continue
    try:
      day = logical_day(datetime.fromisoformat(when))
    except ValueError:
      continue
    if 0 <= (today - day).days <= 3:
      said.append(text)
  return [text for text in said + recent if not is_event(text) and fact_key(text)]


def context_rows(text: str, history: list, pending: list, earlier: list, today: date) -> tuple:
  """只摘錄主人說過的重點。日記尚未寫好就重開程式也能接話。"""
  recent = [m["content"] for m in history if m["role"] == "user" and not is_event(m["content"])]
  quotes = list(earlier)
  for when, said, _ in pending:
    if is_event(said) or said in recent:
      continue
    try:
      day = logical_day(datetime.fromisoformat(when))
    except ValueError:
      continue
    if 0 <= (today - day).days <= 3:
      quotes.append((day, said))
  previous = [said for _, said in quotes] + recent
  topic = ""
  query = text
  if _FOLLOW.search(text) and previous:
    topic = next((s for s in reversed(previous[-4:]) if not _FOLLOW.search(s)), previous[-1])
    query += " " + topic[:80]
  wanted = query_words(query)
  span = mentioned_days(query, today)
  # 「木板要拿來做什麼」一類追問，材料在最近幾輪，目的可能在更早的計畫裡。
  asks_plan = re.search(r"(?:想用|拿來|用來|打算|計畫|準備).*什麼|用什麼", text)
  ranked = []
  for index, (day, said) in enumerate(quotes):
    if said in recent or (today - day).days > 3 or (span and not span[0] <= day <= span[1]):
      continue
    snippet = re.split(r"[。！!？?\n]", said.strip())[0][:64]
    if not snippet or snippet in ("好", "嗯", "好的", "謝謝", "知道了"):
      continue
    hits = match_score(wanted, _features(snippet), query)
    plan = asks_plan and re.search(r"想做|打算|準備|計畫|想要|為了|要做", snippet)
    if hits or plan or said == topic or re.search(r"聊了什麼|說了什麼|剛才|剛剛", text):
      ranked.append((hits, index, (day.isoformat(), snippet)))
  selected = list(dict.fromkeys(item for _, _, item in sorted(ranked, reverse=True)))[:3]
  return query, selected[::-1]


def _parts(journal: dict) -> list:
  return [
      (day, part) for day in sorted(journal) for part in journal[day].split("\n") if part.strip()
  ]


class JournalIndex:
  """每個角色只在記憶體裡建立索引。換角色或清空時跟著釋放。"""

  def __init__(self, journal):
    self.entries = {}
    self.rows = {}
    self.postings = defaultdict(dict)
    self.update(journal)

  def update(self, journal):
    if self.entries == journal:
      return False
    for day in sorted(self.entries.keys() | journal.keys()):
      if self.entries.get(day) == journal.get(day):
        continue
      for i, (_, keys) in enumerate(self.rows.pop(day, ())):
        for word in keys:
          del self.postings[word][day, i]
          if not self.postings[word]:
            del self.postings[word]
      if day in journal:
        self.rows[day] = [(s, _features(s)) for s in journal[day].splitlines() if s.strip()]
        for i, (_, keys) in enumerate(self.rows[day]):
          row = day, i
          for word in keys:
            self.postings[word][row] = None
    self.entries = journal.copy()
    return True

  def candidates(self, wanted, span=None):
    # 同一個常見詞只看近期幾段，稀有詞各自保留候選，避免常見詞擠掉人名。
    candidates = set()
    for word in wanted:
      rows = reversed(self.postings.get(word, {}))
      if span:
        rows = (row for row in rows if span[0] <= row[0] <= span[1])
      candidates.update(islice(rows, 64))
    for day, i in sorted(candidates):
      yield day, *self.rows[day][i]


def search(journal: dict, query: str, loose: bool = False, index=None, span=None, names=(), *, notes=False) -> list:
  """依相關程度回傳 [(日期, 段落)]。不再用任意單字放寬搜尋。"""
  wanted = query_words(query)
  if not wanted:
    return []
  if index is None:
    index = JournalIndex(journal)
  else:
    index.update(journal)
  weights = {w: value * math.log(2 + len(journal) / max(1, len(index.postings.get(w, ()))))
             for w, value in wanted.items()}
  for name in names:
    wanted.update(query_words(name))
  scored = []
  latest = {}
  for order, (day, part, keys) in enumerate(index.candidates(wanted, span)):
    if names and any(name in (keys if name.isascii() else part.lower()) for name in names):
      keys = keys | _ROLE_TAGS.intersection(weights)
    score = match_score(weights, keys, query)
    if loose and not score and not _ROLE_TAGS.intersection(wanted):
      # 類別不一定列得完。保留命中具體原詞的候選，仍排除純屬性和單字。
      score = sum(weights[w] for w in weights.keys() & keys - _ATTRIBUTES
                  if not w.startswith(("@", "#"))) * 0.5
    if score:
      key = fact_key(part)
      if key:
        latest[key] = order
      scored.append((score / (1 + max(0, len(part) - 80) / 500), day, order, part, key))
  if not notes and not span and not _PAST.search(query) and "之前" not in query:
    scored = [row for row in scored if not row[-1] or row[2] == latest[row[-1]]]
  scored.sort(reverse=True)
  best = scored[0][0] if scored else 0
  seen, found = set(), []
  for score, day, _, part, _ in scored:
    if not notes and score < best * 0.55:
      break
    key = re.sub(r"^\[\d\d:\d\d\]\s*", "", part)
    if key not in seen:
      seen.add(key)
      found.append((day, part))
  return found


def _clip(parts: list, limit: int) -> list:
  """依順序取到字數上限為止，至少留一段。"""
  kept, used = [], 0
  for day, part in parts:
    if kept and used + len(part) > limit:
      continue
    kept.append((day, part[:limit]))
    used += len(part)
  return kept


def _with_neighbours(journal: dict, found: list) -> list:
  """同一天的前後段通常在講同一件事，有空間就一起帶上。"""
  parts = _parts({day: journal[day] for day, _ in found})
  result = list(found)
  for item in found:
    at = parts.index(item)
    for other in parts[max(0, at - 1) : at + 2]:
      if other[0] == item[0] and other not in result:
        result.append(other)
  return result


def _render(parts: list) -> str:
  days = {}
  for day, part in sorted(parts, key=lambda item: item[0]):
    days.setdefault(day, []).append(part)
  return "\n".join(
      f"{day[:4]}年{day_label(date.fromisoformat(day))}：{' '.join(texts)}" for day, texts in days.items()
  )


def recent(journal: dict, today: date) -> str:
  """最近幾天的日記，重新開啟桌寵後也接得上話題。"""
  days = [(today - timedelta(days=i)).isoformat() for i in range(4)]
  parts = _parts({day: journal[day] for day in days if day in journal})
  kept = _clip(parts[::-1], RECENT_CHARS)[::-1]
  if not kept:
    return ""
  return f"【你最近寫的日記】：\n{_render(kept)}"


def recall_rows(journal: dict, text: str, today: date, index=None, facts=(), *, loose=False, notes=True) -> list:
  """先限定日期，再比對事件。明確問某天的事，不跨日補答案。"""
  if not journal or about_character(text):
    return []
  span = mentioned_days(text, today)
  names = _known_names(text, facts) if facts else ()
  if span:
    first, last = span[0].isoformat(), span[1].isoformat()
    topic = _DATE.sub("", _DAYS_AGO.sub("", _NEAR_DAY.sub("", _WEEK_DAY.sub("", text))))
    topic = re.sub(r"(?:上上?|這|本)個?(?:週|周|星期|禮拜|月)|去年|今[天晚]|當天|那天|幹嘛|[聊說做提講]了|聊什麼", "", topic)
    if query_words(topic):
      found = search(journal, topic, loose, index=index, span=(first, last), names=names, notes=notes)
    else:
      inside = {day: entry for day, entry in journal.items() if first <= day <= last}
      found = list(reversed(_parts(inside)))
  else:
    query = pin_dates(text, today)
    if re.search(r"今[天晚].*(?:要|行程|安排|計畫|做什麼)", text):
      query += f" {day_label(today)}"
    found = search(journal, query, loose, index=index, names=names, notes=notes)
    if not notes and found and not asks_fact(text) and not re.search(r"現在|目前|最近", text):
      found = _with_neighbours(journal, found[:2])
  if notes:
    return found
  if found:
    wanted = query_words(text)
    historical = span or re.search(r"以前|曾經|原本|之前|過去|當時", text)
    known = set() if historical else {fact_key(f) for f in facts}
    # 同一句事實以日期和當天追加順序為準，舊值不重複塞給小模型。
    selected = []
    for day, part in found:
      if asks_fact(text) and wanted:
        clauses = re.split(r"(?<=[。！？])|(?<=」)；", part)
        related = [s for s in clauses if match_score(wanted, _features(s), text)
                   or any(name in s.lower() for name in names)]
        if related:
          part = " ".join(related)
      key = fact_key(part)
      if key and not historical:
        if key in known:
          continue
        known.add(key)
      selected.append((day, part))
      if len(selected) == 2:
        break
    return selected
  return []


def keyword_row(journal: dict, raw: str, query: str, today: date):
  """改寫結果只當搜尋詞。只把日記原文交給模型，絕不引用模型猜的關鍵詞當事實。"""
  terms = list(dict.fromkeys(re.findall(r"[\u3400-\u9fff]{2,10}|[a-z0-9]{2,20}", raw[:240].lower())))[:10]
  if not terms:
    return None
  span = mentioned_days(query, today)
  bounds = tuple(d.isoformat() for d in span) if span else None
  roles = _ROLE_TAGS.intersection(query_words(query))
  chinese = [term for term in terms if not term.isascii()]
  other = set(terms) - set(chinese)
  best = (0, "", "")
  for day, entry in journal.items():
    if bounds and not bounds[0] <= day <= bounds[1]:
      continue
    for part in entry.splitlines():
      lower = part.lower()
      hits = sum(term in lower for term in chinese)
      if other:
        hits += len(other.intersection(_TOKEN.findall(lower)))
      if hits and (not roles or roles.intersection(_features(part))) and (hits, day) >= best[:2]:
        best = hits, day, part
  hits, day, part = best
  return (day, part) if hits else None


def diary_batches(journal: dict, candidates: list):
  """先保留字面候選，再由近到遠補足。每批按日期編號，保留未截斷的原文。"""
  recent = ((day, raw) for day in sorted(journal, reverse=True)
            for raw in reversed(journal[day].splitlines()))
  seen = set()
  batch = []
  size = sent = 0
  for day, raw in chain(candidates, recent):
    text = _plain(raw).replace("主人說", "").translate(_QUOTES).strip()[:60]
    if not text or text in seen:
      continue
    seen.add(text)
    cost = len(text) + len(str(len(batch) + 1)) + 3
    if len(batch) == 160 or size + cost > 3500:
      yield _numbered(batch)
      sent += 1
      if sent == 2:
        return
      batch, size = [], 0
    batch.append((day, raw, text))
    size += cost
  if batch:
    yield _numbered(batch)


_QUOTES = str.maketrans("", "", "「」『』“”\"")


def _numbered(batch):
  batch.sort(key=lambda row: row[0], reverse=True)
  listing = "\n".join(f"{i}. {text}" for i, (_, _, text) in enumerate(batch, 1))
  return listing, [(day, raw) for day, raw, _ in batch]


def picked_rows(answer: str, rows: list) -> list:
  answer = answer.strip().replace("，", ",")
  if answer == "0":
    return []
  if not re.fullmatch(r"[0-9]{1,3}(?:\s*,\s*[0-9]{1,3})*", answer):
    raise ValueError("日記編號格式錯誤")
  numbers = dict.fromkeys(map(int, answer.split(",")))
  return [rows[n - 1] for n in numbers if 1 <= n <= len(rows)][:3]


NOTE_TITLE = "【你記得的主人的事】"


def just_said(text: str) -> bool:
  return bool(re.search(r"剛才|剛剛|剛[說講提聊問]|方才|才剛|前一句|上一?[句輪]|這段對話|剛跟[你妳]", text))


def _relative(day: str, today: date) -> str:
  when = date.fromisoformat(day)
  ago = (today - when).days
  if 0 <= ago <= 2:
    return ("今天", "昨天", "前天")[ago]
  # 保留實際天數，跨月或閏年時回答「多久前」也不用估算。
  return f"{ago} 天前" if ago > 0 else day_label(when)


def _plain(text: str) -> str:
  return re.sub(r"^\[\d{1,2}:\d{2}\]\s*", "", " ".join(text.split()))


def _identity(text: str) -> str:
  # 同一件事可能同時在印象與日記裡。去除引述外框，保留人物、否定和數字。
  text = text.removeprefix("主人說").lstrip("「").rstrip("。！ 」")
  return re.sub(r"^(?:我|主人)(?=喜歡|愛|住在|養了|討厭|不喜歡)", "", text)


def _note_key(item: str, changed: set):
  plain = _identity(item)
  # 有明說「改」才把同一習慣的新舊內容排在一起，保留其他並存的喜好。
  habit = re.match(r"^(?:我|主人)?(?:現在|最近|目前|以前)?(?:改成?|習慣|喜歡|每天|常常|平常)?([吃喝穿用搭騎])", plain)
  if habit and habit[1] in changed:
    return "習慣", habit[1]
  state = re.match(r"^(?:我|主人)?[跟和與](.{1,8}?)(?:吵架|爭執|冷戰|和好|和解)", plain)
  if state:
    return "關係", state[1]
  return fact_key(item)


@dataclass
class Notes:
  """只保存本輪筆記用的資料。後援找到原文時，重新排版一次以共用去重及新舊判斷。"""
  facts: list
  entries: list
  quotes: list
  limit: int

  def prompt(self, text: str, today: date, journal: dict, extra=()) -> str:
    rows = []
    seen = set()
    for day, raw in chain(extra, self.entries):
      item = _plain(raw)
      identity = _identity(item)
      if not identity or identity in seen:
        continue
      seen.add(identity)
      rows.append((day, journal[day].rfind(raw), item, f"{_relative(day, today)}，{item}"))
      if len(rows) == self.limit:
        break

    facts = []
    for i, (day, raw) in enumerate(self.facts):
      item = _plain(raw)
      identity = _identity(item)
      if identity and identity not in seen:
        seen.add(identity)
        day = day or today.isoformat()
        facts.append((day, len(journal.get(day, "")) + i, item, item))
    first = min(len(extra), len(rows))
    rows[first:first] = facts
    for day, raw in self.quotes:
      item = _plain(raw)
      identity = _identity(item)
      if identity and identity not in seen:
        seen.add(identity)
        rows.append((day, len(journal.get(day, "")) + len(rows), item, f"{_relative(day, today)}，主人說「{item}」"))

    # 只調整同一屬性的行，其他行仍依原本的相關程度排列。同日依日記追加順序。
    changed = {m[1] for _, _, s, _ in rows
               if (m := re.match(r"^(?:我|主人)?(?:現在|最近|目前)?改成?([吃喝穿用搭騎])", _identity(s)))}
    groups = defaultdict(list)
    lines = []
    for i, (_, _, item, line) in enumerate(rows):
      key = _note_key(item, changed)
      if key:
        groups[key].append(i)
      lines.append(line)
    for indices in groups.values():
      if len(indices) > 1:
        ordered = sorted((rows[i] for i in indices), key=lambda row: row[:2])
        for i, row in zip(indices, ordered):
          lines[i] = row[3] + ("（之前）" if i != indices[-1] else "")
    missing = "上面或剛才的對話裡真的沒有" if just_said(text) else "上面真的沒寫"
    return (
        NOTE_TITLE + "\n" + "".join(f"- {line}\n" for line in lines)
        + f"\n主人問：「{text}」\n"
        + f"（「我」是主人。答案在上面就直接說出來，{missing}才說不記得，不能猜。"
        "用你平常的語氣說一兩句，全部用台灣繁體中文，最後加一個神情標記。）"
    )


def chat_hint(text: str, facts: list, journal: dict, index, today: date) -> str:
  """一般聊天只在具體詞吻合時提及舊事，不用改寫，也不把角色的事混進來。"""
  if about_character(text) or re.search(r"[你妳](?:自己|的|喜歡|最愛|想吃|想喝)", text):
    return ""
  words = {w for w in query_words(text) if not w.startswith(("@", "#"))} - _ATTRIBUTES
  words -= {"早餐", "午餐", "晚餐", "今天", "昨天", "明天", "等等", "時間", "天氣", "好累"}
  if not words:
    return ""
  items = {}
  for item in facts:
    if words & _features(item) and confident(text, item):
      items[_identity(_plain(item))] = _plain(item)
  if len(items) < 2:
    for day, raw in recall_rows(journal, text, today, index, facts, notes=False):
      item = _plain(raw)
      if words & _features(item) and confident(text, item):
        items.setdefault(_identity(item), f"{_relative(day, today)}，{item}")
  return "（主人相關印象：" + "；".join(list(items.values())[:2]) + "）\n" if items else ""


# ----------------- 寫日記 -----------------
def is_event(text: str) -> bool:
  return text.startswith(EVENT)


def _event_label(text: str) -> str:
  return re.split(r"。|，?請", text[len(EVENT) :])[0].strip("（）")


def transcript(turns: list, day: date) -> str:
  lines = []
  for when, said, reply in turns:
    clock = when[11:16]
    if is_event(said):
      lines.append(f"{clock}（{_event_label(said)}）")
    else:
      lines.append(f"{clock} 主人：{pin_dates(said, day)}")
    lines.append(f"　　　你：{reply[:80]}")
  return "\n".join(lines)


def verified_entry(text: str, turns: list, day: date) -> str:
  """模型添了沒有根據的情緒或情節時，改用這批對話的原話，避免下次又引用猜測。"""
  quotes = [pin_dates(said, day).strip() for _, said, _ in turns if not is_event(said) and said.strip()]
  if not quotes:
    return text
  evidence = "\n".join(quotes).lower()
  for clause in re.split(r"[，。！？；\n]", text):
    words = {w for w, weight in _tokens(clause).items() if weight >= 1}
    missing = {w for w in words if w not in evidence}
    emotions = re.findall(r"失落|低落|傷心|擔心|生氣|難過|開心|緊張|焦慮|沮喪|害怕|興奮", clause)
    if (len(missing) >= 4 and len(missing) > len(words) * 0.55
        or any(mood not in evidence for mood in emotions)
        or not _numbers_match(clause.replace(" ", ""), evidence.replace(" ", ""))):
      excerpts = [q if len(q) <= 70 else q[:69] + "…" for q in quotes]
      return "；".join(f"主人說「{quote}」" for quote in excerpts)
  return text


def add_entry(journal: dict, day: str, clock: str, text: str) -> None:
  text = re.sub(r"\s*\n\s*", " ", text).strip()
  # 只限制回憶時的篇幅，追加內容不重排或裁掉舊日記。
  previous = journal.get(day, "")
  journal[day] = (previous + "\n" if previous else "") + f"[{clock}] {text}"
