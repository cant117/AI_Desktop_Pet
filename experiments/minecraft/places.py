"""檔案放在哪裡。打包之後和從原始碼執行時不一樣。"""

import os
from pathlib import Path
import sys


def asset(*parts) -> Path:
  """跟著程式走的檔案，例如 asset("minecraft", "bot.js")。"""
  root = Path(sys._MEIPASS) if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent
  return root.joinpath(*parts)


def _home() -> Path:
  if os.environ.get("XIAOYU_EXPERIMENT"):
    return Path(os.environ["XIAOYU_EXPERIMENT"])
  # 語音辨識和遊戲不一定讀得到中文路徑，使用者名稱是中文時換一個地方
  home = Path.home()
  return (home if str(home).isascii() else Path(os.environ["ProgramData"])) / "Xiaoyu_Experiment"


HOME = _home()  # 下載的工具、世界和存檔，不在 OneDrive
