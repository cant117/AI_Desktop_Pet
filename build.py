"""把曉妤日記打包成可以分享的安裝檔與 zip。

執行前先安裝：python -m pip install pyinstaller，以及 Inno Setup 6（winget install JRSoftware.InnoSetup）
執行：python build.py
只會放入程式本身與自己畫的素材，不含任何 Live2D 模型、金鑰、設定或記憶。
"""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile

import PyInstaller.__main__

from petapp import VERSION

ROOT = Path(__file__).resolve().parent
NAME = "曉妤日記"
ZIP_NAME = "Xiaoyu_Diary.zip"  # GitHub 不接受中文的檔名
SETUP_NAME = "Xiaoyu_Diary_Setup.exe"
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
FORBIDDEN_TYPES = (".moc3", ".model3.json", ".exp3.json", ".motion3.json", ".wav", ".bak", ".onnx")

GUIDE = """曉妤日記

住在桌面上、陪著你的 AI 角色。預設是曉妤，也可以換成你自己的角色。

1. 用安裝檔裝好的話，從開始功能表打開「曉妤日記」。用 ZIP 的話，解壓縮後執行「曉妤日記.exe」。
   要更新時，先結束曉妤日記，再執行新的安裝檔就好，設定和記憶會自動接上。
   以前用 ZIP 或舊版「AI 桌寵」的話，裝好後舊的程式資料夾可以刪除。
2. 安裝時勾選「自動下載內建大腦」，打開後就會自己下載，好了就能聊天，不用註冊也不用金鑰。
   沒有勾選的話，第一次啟動會問你要怎麼聊天，也可以在那時下載（約 3 GB）。
   也可以用 Groq 聊天（貼上自己的免費金鑰），或使用自己的 API、Ollama。
3. 想換角色，到「Live2D 角色」匯入你有權使用的模型。匯入的模型需要網路才能顯示，內建角色不用。
4. 初次使用預設只顯示文字。到「語音」開啟朗讀後，回覆會傳給微軟或你選擇的配音服務。
   想用自己的聲音，按「用錄音做音色」，選一段 3 到 10 秒的錄音。可以下載本機配音（約 1.5 GB），
   電腦裡已經有 GPT-SoVITS 的話也可以用，會自動啟動。兩種都在你的電腦上配音。請只用自己的聲音，或主人同意的聲音。
5. 想改他的個性，到「角色人設」。同一頁的「你和他的關係」可以選妹妹、家人、朋友或戀人，
   都有寫好的內容，可以直接用，也可以自己改。「戀人」只能給基本資料寫明滿 18 歲的角色，內建的曉妤不能選。
6. 右鍵點他可以打開聊天視窗、下五子棋、播放陪讀聲音。你的生日可以在「互動與作息」填。
7. 按桌寵的麥克風按鈕或 Ctrl+Alt+M 可以用說的。預設由 Google 辨識，到「語音」下載本機語音輸入（163 MB）後，聲音就不會離開電腦，而且按一次就能一直聊，再按一次才關。
8. 開機自動啟動預設是關閉的，可以在「外觀與啟動」打開。有新版本時會提醒你，也在同一頁關閉。
9. 換電腦或重灌前，到「關係與記憶」按「備份到檔案」。金鑰不會放進去，還原後要重新貼上。
10. 想聽日文語音，到「語音」把「說的語言」改成日文，畫面還是中文。
    想要動畫風的少女聲，在「聲音」選 VOICEVOX 的角色，按「下載並安裝 VOICEVOX」（下載約 2.1 GB，裝好約 400 MB）。
11. 遇到問題時，%APPDATA%\\AI_Desktop_Pet\\錯誤紀錄.txt 會記下發生了什麼，回報時可以附上。

Windows 可能會顯示「已保護您的電腦」，這是因為程式沒有購買數位簽章。
設定、金鑰（已加密）、記憶和日記存在 %APPDATA%\\AI_Desktop_Pet，刪除該資料夾就會全部清除。
內建大腦、本機配音和本機語音輸入的檔案在 %LOCALAPPDATA%\\AI_Desktop_Pet，可以在「API 連線」和「語音」刪除。
移除：用安裝檔裝的，到 Windows 設定的「已安裝的應用程式」移除，設定、記憶和日記會保留。
用 ZIP 的，先關閉開機自動啟動，再刪除資料夾。

本程式以 GPL v3 授權，條款見 LICENSE.txt，原始碼：
https://github.com/cant117/Xiaoyu_Diary
"""


def find_inno() -> str:
  for base in (os.environ.get("LOCALAPPDATA", "") + r"\Programs", os.environ.get("ProgramFiles(x86)", "")):
    path = Path(base, "Inno Setup 6", "ISCC.exe")
    if path.is_file():
      return str(path)
  raise SystemExit("找不到 Inno Setup 6，請先安裝：winget install JRSoftware.InnoSetup")


def trim(app: Path) -> None:
  """刪掉程式用不到的大型檔案：網頁除錯資源、離線辨識模型、其他系統的執行檔。"""
  for unused in (
      *app.rglob("*.debug.pak"),
      *app.rglob("*devtools_resources.pak"),
      *app.rglob("pocketsphinx-data"),
      *app.rglob("flac-linux*"),
      *app.rglob("flac-mac"),
      *app.rglob("sherpa-onnx-c*-api.lib"),
  ):
    shutil.rmtree(unused) if unused.is_dir() else unused.unlink()


def main() -> None:
  inno = find_inno()
  # OneDrive 會同步專案資料夾，所以在暫存區建置，只把成品放回來
  with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
    arguments = [
        str(ROOT / "pet.py"), "--name", NAME, "--windowed", "--noconfirm", "--clean",
        "--icon", str(ROOT / "assets/icon.ico"),
        "--distpath", f"{temp}/dist", "--workpath", f"{temp}/work", "--specpath", temp,
        "--collect-data", "speech_recognition",
        "--collect-binaries", "sherpa_onnx", "--hidden-import", "sherpa_onnx",
    ]
    for item in RESOURCES:
      arguments += ["--add-data", f"{ROOT / item}{os.pathsep}{Path(item).parent}"]
    PyInstaller.__main__.run(arguments)

    app = Path(temp, "dist", NAME)
    trim(app)
    (app / "使用說明.txt").write_text(GUIDE, encoding="utf-8-sig")
    shutil.copyfile(ROOT / "LICENSE", app / "LICENSE.txt")
    shutil.copyfile(ROOT / "第三方授權.txt", app / "第三方授權.txt")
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
    subprocess.run(
        [inno, "/Qp", f"/DAppVersion={VERSION}", f"/DSource={app}", f"/O{temp}", str(ROOT / "installer/setup.iss")],
        check=True,
    )
    output = ROOT / "dist"
    output.mkdir(exist_ok=True)
    for name in (ZIP_NAME, SETUP_NAME):
      shutil.copyfile(Path(temp, name), output / name)
      print(f"完成：{output / name}（{(output / name).stat().st_size / 1024 / 1024:.0f} MB）")


if __name__ == "__main__":
  main()
