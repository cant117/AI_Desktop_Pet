"""把曉妤日記打包成可以分享的 zip。

執行前先安裝：python -m pip install pyinstaller
執行：python build.py
只會放入程式本身與自己畫的素材，不含任何 Live2D 模型、金鑰、設定或記憶。
"""

import os
from pathlib import Path
import shutil
import tempfile
import zipfile

import PyInstaller.__main__

ROOT = Path(__file__).resolve().parent
NAME = "曉妤日記"
ZIP_NAME = "Xiaoyu_Diary.zip"  # GitHub 不接受中文的檔名
# 用白名單而不是整個資料夾，之後多放了檔案也不會不小心被打包
RESOURCES = [
    "web/index.html",
    "web/catgirl.js",
    "web/catgirl_art.js",
    "assets/icon.png",
    "assets/arrow_up.png",
    "assets/arrow_down.png",
]
FORBIDDEN_NAMES = {
    "config.json", "key.txt", "api_key.txt", "memory.json", "reminders.json", "character_data.json", "pet.png",
}
FORBIDDEN_TYPES = (".moc3", ".model3.json", ".exp3.json", ".motion3.json", ".wav")

GUIDE = """曉妤日記

住在桌面上、陪著你的 AI 角色。預設是曉妤，也可以換成你自己的角色。

1. 把整個資料夾解壓縮到你喜歡的位置，執行「曉妤日記.exe」。
   從舊版「AI 桌寵」更新的話，先結束舊的，解壓縮到新的位置就好，設定和記憶會自動接上。舊的程式資料夾可以刪除。
2. 第一次啟動會問你要怎麼聊天。選「下載內建大腦」最簡單，不用註冊也不用金鑰，下載約 2.8 GB。
   也可以貼上免費金鑰，或使用自己的 API、Ollama。
3. 想換角色，到「Live2D 角色」匯入你有權使用的模型。匯入的模型需要網路才能顯示，內建角色不用。
4. 想換聲音，到「語音」按「匯入音色」。微軟音色免費，其他雲端配音需要自己的金鑰。
5. 想改他的個性，到「角色人設」。同一頁的「你和他的關係」可以選妹妹、家人、朋友或戀人，
   都有寫好的內容，可以直接用，也可以自己改。「戀人」只能給基本資料寫明滿 18 歲的角色，內建的曉妤不能選。
6. 右鍵點他可以打開聊天視窗、下五子棋、播放陪讀聲音。你的生日可以在「互動與作息」填。
7. 開機自動啟動預設是關閉的，可以在「外觀與啟動」打開。

Windows 可能會顯示「已保護您的電腦」，這是因為程式沒有購買數位簽章。
設定、金鑰（已加密）、記憶和日記存在 %APPDATA%\\AI_Desktop_Pet，刪除該資料夾就會全部清除。
內建大腦的檔案在 %LOCALAPPDATA%\\AI_Desktop_Pet，可以在「API 連線」按「刪除檔案」移除。
移除程式前，請先關閉開機自動啟動。

本程式以 GPL v3 授權，條款見 LICENSE.txt，原始碼：
https://github.com/cant117/AI_Desktop_Pet
"""


def main() -> None:
  # OneDrive 會同步專案資料夾，所以在暫存區建置，只把成品放回來
  with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
    arguments = [
        str(ROOT / "pet.py"), "--name", NAME, "--windowed", "--noconfirm", "--clean",
        "--icon", str(ROOT / "assets/icon.ico"),
        "--distpath", f"{temp}/dist", "--workpath", f"{temp}/work", "--specpath", temp,
        "--collect-data", "speech_recognition",
    ]
    for item in RESOURCES:
      arguments += ["--add-data", f"{ROOT / item}{os.pathsep}{Path(item).parent}"]
    PyInstaller.__main__.run(arguments)

    app = Path(temp, "dist", NAME)
    # 程式用不到的大型檔案：網頁除錯資源、離線語音模型、其他系統的執行檔
    for unused in (
        *app.rglob("*.debug.pak"),
        *app.rglob("*devtools_resources.pak"),
        *app.rglob("pocketsphinx-data"),
        *app.rglob("flac-linux*"),
        *app.rglob("flac-mac"),
    ):
      shutil.rmtree(unused) if unused.is_dir() else unused.unlink()
    (app / "使用說明.txt").write_text(GUIDE, encoding="utf-8-sig")
    shutil.copyfile(ROOT / "LICENSE", app / "LICENSE.txt")
    files = [f for f in app.rglob("*") if f.is_file()]
    bad = [
        f for f in files
        if f.name.lower() in FORBIDDEN_NAMES or f.name.lower().endswith(FORBIDDEN_TYPES)
    ]
    if bad:
      raise SystemExit(f"停止打包，發現不該分享的檔案：{[f.name for f in bad]}")
    draft = Path(temp, ZIP_NAME)
    with zipfile.ZipFile(draft, "w", zipfile.ZIP_DEFLATED) as archive:
      for f in files:
        archive.write(f, Path(NAME) / f.relative_to(app))
    output = ROOT / "dist"
    output.mkdir(exist_ok=True)
    shutil.copyfile(draft, output / draft.name)
  size = (output / draft.name).stat().st_size / 1024 / 1024
  print(f"完成：{output / draft.name}（{size:.0f} MB）")


if __name__ == "__main__":
  main()
