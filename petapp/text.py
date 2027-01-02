"""回覆文字清理：去除思考內容、取出情緒標記、整理成適合朗讀的句子。"""

import ctypes
import re

MOODS = {
    "害羞": "shy",
    "生氣": "angry",
    "難過": "sad",
    "驚訝": "shock",
    "開心": "happy",
    "平靜": "",
}

MOOD_INSTRUCTION = (
    "【神情標記】：每次回覆的最後面加上一個神情標記，只能從這些選一個："
    + "".join(f"[{name}]" for name in MOODS)
    + "。標記只用來控制表情，不要解釋它。"
)

_MOOD_TAG = re.compile(r"[\[【（](" + "|".join(MOODS) + r")[\]】）]")  # 小模型有時會寫成（開心）
_UNKNOWN_TAG = re.compile(r"\[[\u4e00-\u9fff]{2,4}\]")  # 模型自己發明的標記，例如 [鼓勵]
_THINK = re.compile(r"<think>[\s\S]*?(?:</think>|$)")
_PARTIAL_TAG = re.compile(r"(?:\\|[\[【][^\[\]【】]{0,3}\\?|<[a-z]{0,5})$")

# 小模型有時會像寫小說，把整句話放進「」裡
_WHOLE_QUOTE = re.compile(r"^((?:（[^（）]*）\s*)*)「((?:[^「」]|「[^「」]*」)*)」$")
_OPEN_QUOTE = re.compile(r"^((?:（[^（）]*）\s*)*)「(?=(?:[^「」]|「[^「」]*」?)*$)")


def _is_simplified(char: str) -> bool:
  return "\u4e00" <= char <= "\u9fff" and not char.encode("big5", "ignore")


def to_traditional(text: str) -> str:
  """小模型偶爾會混進幾個簡體字，換回繁體。日文，或整段都是簡體（多半是主人要求的）則不動。"""
  # 這兩個字繁體也有，只在確定用錯的詞裡換
  text = re.sub(r"(?<=[什怎這那多])么", "麼", text)
  text = re.sub(r"(?<=[鐘天年月之以然今最隨])后", "後", text)
  found = {char for char in text if _is_simplified(char)}
  if not found or re.search(r"[\u3040-\u30ff]", text):
    return text
  hanzi = re.findall(r"[\u4e00-\u9fff]", text)
  if len(hanzi) >= 20 and sum(char in found for char in hanzi) > len(hanzi) / 4:
    return text
  chars = "".join(found)
  output = ctypes.create_unicode_buffer(len(chars) + 1)
  # 0x04000000 = LCMAP_TRADITIONAL_CHINESE，Windows 內建的一對一字表
  size = ctypes.windll.kernel32.LCMapStringEx(
      "zh-TW", 0x04000000, chars, len(chars), output, len(chars), None, None, 0
  )
  return text.translate(str.maketrans(chars, output[:size])) if size == len(chars) else text


_STRAY_KANA = re.compile(r"(?<=[\u4e00-\u9fff])[がはをにのでもとへや](?=[\u4e00-\u9fff])")


def drop_stray_kana(text: str) -> str:
  """小模型講中文時偶爾混進日文助詞，例如「主人が想吃什麼」。整段是日文（主人要求的）就不動。"""
  kana = re.findall(r"[\u3040-\u30ff]", text)
  if not kana or len(kana) > 3 or len(re.findall(r"[\u4e00-\u9fff]", text)) < 6:
    return text
  if re.search(r"日文|日語|日本語|假名|助詞|念作|讀作", text):  # 在教日文，假名是故意寫的
    return text
  return _STRAY_KANA.sub("", text)


def japanese_line(raw: str) -> str:
  """從翻譯結果取出要念的日文。沒有假名就是沒翻成功。"""
  text = _THINK.sub("", raw)
  line = next((x for x in text.splitlines() if re.search(r"[\u3040-\u30ff]", x)), "")
  line = re.sub(r"（.*?）|\(.*?\)", "", line)
  return line.strip().strip("「」『』\"'“”").strip()


def clean_reply(raw: str, streaming: bool = False, name: str = ""):
  """回傳 (顯示文字, 情緒代碼)。串流中會先藏起還沒收完的標記。"""
  text = re.sub(r"\\([\[\]])", r"\1", _THINK.sub("", raw))  # 有時會寫成 \[開心\]
  tags = _MOOD_TAG.findall(text)
  text = _UNKNOWN_TAG.sub("", _MOOD_TAG.sub("", text))
  if streaming:
    text = _PARTIAL_TAG.sub("", text)
  text = text.strip()
  if name:  # 小模型有時會像寫劇本，先寫自己的名字
    for colon in "：:":
      text = text.removeprefix(name + colon).lstrip()
    if streaming and name.startswith(text):
      text = ""
  text = _WHOLE_QUOTE.sub(r"\1\2", text.strip())
  if streaming:
    text = _OPEN_QUOTE.sub(r"\1", text)
  return to_traditional(drop_stray_kana(text.strip())), MOODS[tags[-1]] if tags else ""


def with_mood(text: str, mood: str) -> str:
  """把神情標記補回去。放進對話紀錄的回覆如果沒有標記，模型會跟著越來越少寫。"""
  return f"{text}[{next(name for name, code in MOODS.items() if code == mood)}]"


_OPENING = re.compile(r"^(?:[欸诶誒嗯啊哇嗚哦喔唔呀]+[？！?!…～、，。\s]+)+")


def for_history(text: str) -> str:
  """放進對話紀錄的版本：拿掉（動作描寫）和開頭的「欸？」。留著的話，小模型會每次都照抄。"""
  text = re.sub(r"（[^（）]*）\s*", "", text).strip() or text
  return _OPENING.sub("", text) or text


def speakable(text: str) -> str:
  text = re.sub(r"```[\s\S]*?```", "", text)
  text = re.sub(r"https?://\S+", "", text)
  text = re.sub(r"（.*?）|\(.*?\)|\[.*?\]|\*[^*]*\*", "", text)
  # 表情符號與裝飾符號唸出來會很怪
  text = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D#*_`]", "", text)
  text = re.sub(r"～+(?=\w)", "～，", text.strip())  # 只有波浪號時，語音幾乎不會停
  return text if re.search(r"\w", text) else ""


# 句尾 -> (語速 %, 音調 Hz, 念完停多久毫秒)。每句稍有不同，才不像念稿
_DELIVERY = {
    "…": (-8, -3, 850),
    "～": (-3, 2, 650),
    "？": (-2, 3, 700),
    "！": (3, 4, 600),
    "。": (0, 0, 700),
}


def delivery(sentence: str) -> tuple:
  """依句尾決定怎麼念。"""
  end = sentence.rstrip(" 」』”’）)\n")[-1:]
  end = {"?": "？", "!": "！", ".": "。"}.get(end, end)
  return _DELIVERY.get(end, (0, 0, 450))


# 中文標點後面就能斷句；英文標點要看後面，避免切開 3.5 或網址
_SENTENCE_END = re.compile(
    r"(?:[。！？…～\n]|[!?](?=[\s\u3000-\u9fff])|\.(?=\s))[。！？!?…～\s」』”’）)]*"
)
FIRST_SENTENCE = 4  # 第一句盡快念出來，後面的湊長一點，語氣才自然
NEXT_SENTENCE = 14


def _is_closed(text: str) -> bool:
  """括號、動作描寫（*...*）或程式碼還沒收尾時不能切，否則會被念出來。"""
  text = re.sub(r"^\s*\* ", "", text, flags=re.M)  # 項目符號
  return (
      text.count("```") % 2 == 0
      and text.count("*") % 2 == 0
      and all(text.count(a) <= text.count(b) for a, b in ("（）", "()", "[]"))
  )


class SentenceSplitter:
  """AI 還在寫的時候，從越來越長的文字裡取出已經完整的句子。"""

  def __init__(self):
    self._taken = ""
    self._first = True

  def feed(self, text: str, final: bool = False) -> list:
    if not text.startswith(self._taken):
      self._taken = ""  # 使用工具後會重新開始寫一段
    start = len(self._taken)
    sentences = []
    for match in _SENTENCE_END.finditer(text, start):
      if match.end() == len(text) and not final:
        break  # 後面可能還有「！」或引號
      chunk = text[start : match.end()]
      spoken = speakable(chunk) if _is_closed(chunk) else ""
      if len(spoken) >= (FIRST_SENTENCE if self._first else NEXT_SENTENCE):
        sentences.append(spoken)
        self._first = False
        start = match.end()
    if final:
      rest = speakable(text[start:])
      if rest:
        sentences.append(rest)
      start = len(text)
    self._taken = text[:start]
    return sentences
