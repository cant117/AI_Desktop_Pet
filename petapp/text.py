"""回覆文字清理：去除思考內容、取出情緒標記、整理成適合朗讀的句子。"""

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

_MOOD_TAG = re.compile(r"[\[【](" + "|".join(MOODS) + r")[\]】]")
_THINK = re.compile(r"<think>[\s\S]*?(?:</think>|$)")
_PARTIAL_TAG = re.compile(r"(?:[\[【][^\[\]【】]{0,2}|<[a-z]{0,5})$")


def clean_reply(raw: str, streaming: bool = False):
  """回傳 (顯示文字, 情緒代碼)。串流中會先藏起還沒收完的標記。"""
  text = _THINK.sub("", raw)
  tags = _MOOD_TAG.findall(text)
  text = _MOOD_TAG.sub("", text)
  if streaming:
    text = _PARTIAL_TAG.sub("", text)
  return text.strip(), MOODS[tags[-1]] if tags else ""


def speakable(text: str) -> str:
  text = re.sub(r"```[\s\S]*?```", "", text)
  text = re.sub(r"https?://\S+", "", text)
  text = re.sub(r"（.*?）|\(.*?\)|\[.*?\]|\*[^*]*\*", "", text)
  # 表情符號與裝飾符號唸出來會很怪
  text = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D#*_`]", "", text)
  text = text.strip()
  return text if re.search(r"\w", text) else ""
