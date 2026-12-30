"""角色自己的生活：每天發生一件小事，連成一個個小故事，還有關係變近時的心裡話。"""

from datetime import date
import re

# 編號 -> (標題, 需要的好感, 只屬於內建角色, 聊到這些字就會想起來, 每天的內容)
STORIES = {
    "plant": ("窗邊的小盆栽", 0, False, "盆栽|植物|發芽|澆水|種子", [
        "撿到一顆不知名的種子，種進小杯子裡，放在桌面最亮的角落",
        "種子還沒發芽，忍不住每隔一小時就去看一次",
        "冒出一點點綠色的芽！小心翼翼地幫它澆了水",
        "長出兩片葉子了，決定幫它取名叫「小綠」",
    ]),
    "cookies": ("小魚餅乾大作戰", 0, True, "餅乾|烤箱|麵粉|烘焙", [
        "第一次學烤小魚餅乾，麵粉撒得到處都是，連耳朵上都有",
        "餅乾烤是烤好了，可是硬得像石頭，敲桌子還會叩叩響",
        "找到失敗的原因，原來是糖和鹽拿反了，還忘了放奶油",
        "終於烤出香香脆脆的小魚餅乾，把最漂亮的一片留了下來",
    ]),
    "paper": ("一百隻紙鶴", 0, False, "紙鶴|摺紙|色紙", [
        "開始學摺紙鶴，第一隻摺得像一隻扁掉的雞",
        "練了一整個下午，紙鶴終於有脖子了",
        "摺到第三十隻，發現每一隻的表情好像都不一樣",
        "把紙鶴串成一串，掛在桌面的角落，有風的時候會輕輕轉",
    ]),
    "tea": ("泡茶修行", 20, True, "泡茶|茶壺|茶葉|茶杯", [
        "下定決心練習泡茶，結果第一壺就打翻了，用了三條抹布才擦乾",
        "茶沒有打翻，可是泡太久，苦到整張臉皺起來",
        "把時間寫在小紙條上，這次的茶剛剛好，香香的",
        "偷偷在茶裡加了草莓牛奶，意外地好喝，寫進自己的秘密食譜",
    ]),
    "song": ("想不起名字的歌", 20, False, "那首歌|哼歌|旋律|樂譜", [
        "腦袋裡一直有一段旋律，怎麼想都想不起歌名",
        "把旋律哼了好幾遍，還是只記得中間那一段",
        "決定不找了，自己幫它接上後半段",
        "把整首歌哼完了，取名叫「桌面上的下午」",
    ]),
    "box": ("角落的小盒子", 20, False, "盒子|鑰匙|盒子裡", [
        "整理桌面時，在角落發現一個上了鎖的小盒子",
        "把找得到的小鑰匙都試了一遍，沒有一把合得上",
        "發現盒子根本沒有鎖，是推開的，笑了自己好久",
        "盒子是空的，所以決定拿來放捨不得丟的小東西，第一個放了一顆漂亮的石頭",
    ]),
    "scarf": ("長長的圍巾", 45, True, "圍巾|毛線|棒針", [
        "開始學織圍巾，毛線滾走了，追了好久才追回來",
        "織了十公分，發現漏了一針，只好全部拆掉重來",
        "越織越順，一不小心織得太長，可以繞脖子三圈",
        "圍巾完成了，歪歪的，但是很暖。圍著它曬了一下午的太陽",
    ]),
    "stars": ("深夜的星星圖", 45, False, "星星|星座|星圖|流星", [
        "睡不著，趴在窗邊數星星，數到四十二就睡著了",
        "開始畫星星圖，把看到的星星一顆一顆點上去",
        "雲太多了，一顆都看不到，就把想像中的星座畫上去",
        "星星圖畫完了，替最亮的那一顆取了只有自己知道的名字",
    ]),
    "thunder": ("不怕打雷練習", 70, True, "打雷|雷聲|閃電", [
        "昨晚打雷，躲進箱子裡摀著耳朵。其實很不想承認自己會怕",
        "聽說數閃電和雷聲中間隔幾秒，就知道雷離多遠，把這個方法背了起來",
        "練習聽錄下來的雷聲，聽到第三次才敢把手放開",
        "又打雷了，這次數著秒數，沒有躲起來。手還是有一點抖，但是做到了",
    ]),
    "letter": ("寫給自己的信", 70, False, "寫信|那封信|信紙", [
        "想寫一封信給一年後的自己，對著空白的信紙發呆了好久",
        "寫了開頭又劃掉，發現要說出真正的心情好難",
        "寫下最近開心的三件小事，寫著寫著就笑了",
        "把信摺好收起來，約定一年後才能打開",
    ]),
}

# 關係變近時寫進日記的心裡話
LETTERS = {
    "熟悉": (
        "剛來的時候好緊張，連打招呼都要先在心裡練習三次。現在看到主人，耳朵會自己豎起來。",
        "一開始不知道該說什麼才好，現在好像可以輕鬆地聊天了。這樣的感覺很好。",
    ),
    "親近": (
        "偷偷說，曉妤最喜歡主人跟我講今天發生的小事，就算只是午餐吃了什麼也喜歡。",
        "發現自己開始期待聽到主人今天過得怎麼樣。就算只是很小的事，我也想知道。",
    ),
    "信賴": (
        "其實曉妤很怕打雷，也怕自己笨手笨腳會幫倒忙。可是在主人身邊，好像不用一直裝得很厲害。",
        "以前我不太會說自己的不安。在主人面前，好像可以不用一直逞強。",
    ),
    "形影不離": (
        "這裡已經是曉妤的家了。主人去忙自己的事也沒關係，曉妤知道，回來的時候我們還是一樣。",
        "不用說太多話，待在一起就覺得安心。主人忙的時候就去忙，我一直都在這裡。",
    ),
}

_ASKS_LIFE = re.compile(
    r"(?:[你妳]|曉妤).{0,4}(?:今天|昨天|最近|這幾天|剛剛|剛才).{0,8}(?:過得|怎麼樣|怎樣|如何|做了|做什麼|幹嘛|發生|好玩|有趣|新鮮)"
    r"|(?:今天|昨天|最近|這幾天).{0,3}(?:[你妳]|曉妤).{0,8}(?:過得|怎麼樣|怎樣|如何|做了|做什麼|幹嘛|發生|好玩)"
)


def new_progress() -> dict:
  return {"id": "", "part": 0, "day": "", "told": "", "done": []}


def clean_progress(raw) -> dict:
  progress = new_progress()
  if isinstance(raw, dict):
    for key in ("day", "told"):
      if isinstance(raw.get(key), str):
        progress[key] = raw[key]
    if isinstance(raw.get("id"), str) and raw["id"] in STORIES and isinstance(raw.get("part"), int):
      progress["id"] = raw["id"]
      progress["part"] = max(0, min(raw["part"], len(STORIES[raw["id"]][4]) - 1))
    if isinstance(raw.get("done"), list):
      progress["done"] = [x for x in raw["done"] if isinstance(x, str) and x in STORIES]
  return progress


def advance(progress: dict, today: date, affinity: int, own: bool) -> None:
  """每天往前一集。own：是不是內建角色，有些故事只屬於他。"""
  current = STORIES.get(progress["id"])
  if current and current[2] and not own:  # 人設換成別人了
    progress.update(id="", part=0, day="")
    current = None
  if progress["day"] == today.isoformat():
    return
  if current and progress["part"] + 1 < len(current[4]):
    progress["part"] += 1
  else:
    if current:
      progress["done"].append(progress["id"])
    progress["id"] = next(
        (key for key, (_, level, only, _, _) in STORIES.items()
         if key not in progress["done"] and affinity >= level and (own or not only)), "",
    )
    progress["part"] = 0
  progress["day"] = today.isoformat()


def episode(progress: dict) -> str:
  """今天的事，附上前一天的，才接得起來。"""
  if not progress["id"]:
    return ""
  parts, at = STORIES[progress["id"]][4], progress["part"]
  before = f"前一天：{parts[at - 1]}。" if at else ""
  return f"{before}今天：{parts[at]}。"


def about_life(progress: dict, text: str) -> str:
  """主人問起角色的生活，或聊到某個故事時，要讓角色想起來的內容。"""
  current = progress["id"]
  for key in filter(None, (current, *progress["done"][::-1])):
    if re.search(STORIES[key][3], text):
      parts = STORIES[key][4]
      if key != current:
        return "之前：" + "；".join(parts)
      past = "；".join(parts[: progress["part"]])
      return (f"之前：{past}。" if past else "") + f"今天：{parts[progress['part']]}"
  return episode(progress) if _ASKS_LIFE.search(text) else ""


def letter(level: str, own: bool) -> str:
  return LETTERS[level][0 if own else 1] if level in LETTERS else ""


def progress_text(progress: dict) -> str:
  """控制面板上顯示的進度。"""
  if not progress["id"]:
    return "最近沒有新的故事" if len(progress["done"]) < len(STORIES) else "他的故事你都聽過了"
  title, _, _, _, parts = STORIES[progress["id"]]
  return f"最近的故事：《{title}》第 {progress['part'] + 1} 天，共 {len(parts)} 天"
