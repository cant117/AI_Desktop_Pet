"""打包實驗版：曉妤日記加上 Minecraft 和鋼鐵雄心 IV 陪玩，做成免安裝的 ZIP。

先執行 python -m pip install pyinstaller -r requirements.txt，再執行 python -X utf8 build_experiment.py
Minecraft、語音模型、Node.js 和 Java 都不放進去，由使用者第一次玩時從官方下載。
"""

import os
from pathlib import Path
import shutil
import sys
import tempfile
import zipfile

import PyInstaller.__main__

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
import build  # noqa: E402  正式版的打包設定

NAME = "曉妤日記 實驗版"
ZIP_NAME = "Xiaoyu_Diary_Experimental.zip"
FILES = ["minecraft/bot.js", "minecraft/package.json", "minecraft/package-lock.json"]
FILES += [p.relative_to(HERE).as_posix() for p in (HERE / "hoi4/模組").rglob("*") if p.is_file()]


def main() -> None:
  output = ROOT / "dist"
  output.mkdir(exist_ok=True)
  with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
    arguments = [
        str(HERE / "hoi4/war_play.py"), "--name", NAME, "--windowed", "--noconfirm", "--clean",
        "--icon", str(ROOT / "assets/icon.ico"),
        "--distpath", f"{temp}/dist", "--workpath", f"{temp}/work", "--specpath", temp,
        "--paths", str(ROOT), "--paths", str(HERE / "minecraft"), "--paths", str(HERE / "hoi4"),
        "--collect-data", "speech_recognition", "--collect-binaries", "sherpa_onnx", "--hidden-import", "sherpa_onnx",
    ]
    for item in build.RESOURCES:
      arguments += ["--add-data", f"{ROOT / item}{os.pathsep}{Path(item).parent}"]
    for item in FILES:
      arguments += ["--add-data", f"{HERE / item}{os.pathsep}{Path(item).parent}"]
    PyInstaller.__main__.run(arguments)

    app = Path(temp, "dist", NAME)
    build.trim(app)
    shutil.copyfile(HERE / "說明.md", app / "使用說明.txt")
    shutil.copyfile(HERE / "第三方授權.txt", app / "第三方授權.txt")
    shutil.copyfile(ROOT / "LICENSE", app / "LICENSE.txt")
    files = [f for f in app.rglob("*") if f.is_file()]
    bad = [f.name for f in files if f.name.lower() in build.FORBIDDEN_NAMES or f.name.lower().endswith((*build.FORBIDDEN_TYPES, ".jar"))]
    if bad:
      raise SystemExit(f"停止打包，發現不該分享的檔案：{bad}")
    draft = Path(temp, ZIP_NAME)
    with zipfile.ZipFile(draft, "w", zipfile.ZIP_DEFLATED) as archive:
      for f in files:
        archive.write(f, Path(NAME) / f.relative_to(app))
    shutil.copyfile(draft, output / ZIP_NAME)
  print(f"完成：{output / ZIP_NAME}（{(output / ZIP_NAME).stat().st_size / 1024 / 1024:.0f} MB）")


if __name__ == "__main__":
  main()
