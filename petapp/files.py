"""讀取使用者拖給桌寵的檔案。"""

import base64
from dataclasses import dataclass
import io
import os

from PIL import Image, UnidentifiedImageError

IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}
MAX_TEXT_BYTES = 2 * 1024 * 1024
MAX_TEXT_CHARS = 20000
MAX_IMAGE_BYTES = 40 * 1024 * 1024


class AttachmentError(Exception):
  """可以直接顯示給使用者看的檔案問題。"""


@dataclass
class Attachment:
  name: str
  kind: str  # "text" 或 "image"
  data: str  # 文字內容，或 base64 JPEG
  truncated: bool = False

  @property
  def summary(self) -> str:
    if self.kind == "image":
      return "圖片（會縮小後再傳送）"
    size = f"文字檔，{len(self.data)} 字"
    return size + ("（檔案太長，只會傳送前面這一段）" if self.truncated else "")


def text_attachment(text: str, name: str = "拖曳的文字") -> Attachment:
  text = text.strip()
  if not text:
    raise AttachmentError("裡面沒有文字")
  return Attachment(name, "text", text[:MAX_TEXT_CHARS], len(text) > MAX_TEXT_CHARS)


def _decode(raw: bytes) -> str:
  if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
    return raw.decode("utf-16")
  if b"\0" in raw:
    raise AttachmentError("目前只看得懂文字檔和圖片")
  for encoding in ("utf-8-sig", "cp950", "gb18030"):
    try:
      return raw.decode(encoding)
    except UnicodeDecodeError:
      continue
  raise AttachmentError("看不懂這個檔案的文字編碼")


def load_attachment(path: str) -> Attachment:
  name = os.path.basename(path)
  try:
    if os.path.isdir(path):
      raise AttachmentError("請一次拖一個檔案，不能拖資料夾")
    size = os.path.getsize(path)
    if os.path.splitext(name)[1].lower() in IMAGE_TYPES:
      if size > MAX_IMAGE_BYTES:
        raise AttachmentError("圖片太大了（上限 40 MB）")
      with Image.open(path) as image:
        image = image.convert("RGBA")
        image.thumbnail((1280, 1280))
        # 透明部分墊白底，否則轉成 JPEG 會變黑
        canvas = Image.new("RGB", image.size, "white")
        canvas.paste(image, mask=image.getchannel("A"))
      buffer = io.BytesIO()
      canvas.save(buffer, format="JPEG", quality=85)
      return Attachment(name, "image", base64.b64encode(buffer.getvalue()).decode("ascii"))
    if size > MAX_TEXT_BYTES:
      raise AttachmentError("檔案太大了（文字檔上限 2 MB）")
    with open(path, "rb") as f:
      raw = f.read()
  except (UnidentifiedImageError, Image.DecompressionBombError) as e:
    raise AttachmentError("這張圖片打不開，可能已損壞") from e
  except OSError as e:
    raise AttachmentError(f"讀不到檔案：{e.strerror or e}") from e
  return text_attachment(_decode(raw), name)
