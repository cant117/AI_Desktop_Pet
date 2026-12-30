"""準備工具的測試，不會真的連網路。執行：python -X utf8 -m unittest test_setup"""

import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent.parent), str(HERE)]

import places
import setup_tools


class Reply:

  def __init__(self, data):
    self.data, self.headers = data, {"Content-Length": str(len(data))}

  def __enter__(self): return self
  def __exit__(self, *_): pass
  def raise_for_status(self): pass
  def iter_content(self, size): return (self.data[i:i + 4] for i in range(0, len(self.data), 4))


class SetupTest(unittest.TestCase):

  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.home = Path(folder.name)
    for name, value in (("MINECRAFT", self.home / "minecraft"), ("SPEECH", self.home / "speech")):
      patch = mock.patch.object(setup_tools, name, value)
      patch.start()
      self.addCleanup(patch.stop)
    self.setup = setup_tools.Setup("minecraft")

  def download(self, data, digest):
    with mock.patch.object(setup_tools.requests, "get", return_value=Reply(data)):
      return self.setup._download("x", "https://example.invalid/x", "sha256", digest, self.home / "x.bin")

  def test_only_verified_files_are_kept(self):
    data = b"official file"
    self.assertEqual(self.download(data, hashlib.sha256(data).hexdigest()).read_bytes(), data)
    (self.home / "x.bin").unlink()
    with self.assertRaisesRegex(ValueError, "不完整"):
      self.download(data, "0" * 64)
    self.assertEqual(list(self.home.iterdir()), [])

  def test_cancel_leaves_nothing_behind(self):
    self.setup.progress.connect(lambda *_: self.setup.cancel())
    with self.assertRaises(setup_tools.Cancelled):
      self.download(b"0123456789", "")
    self.assertEqual(list(self.home.iterdir()), [])

  def test_portable_program_loses_its_outer_folder(self):
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
      archive.writestr("node-v1/node.exe", b"exe")
    data = packed.getvalue()
    with mock.patch.object(setup_tools.requests, "get", return_value=Reply(data)):
      self.setup._program("Node.js", ("https://example.invalid", "sha256", hashlib.sha256(data).hexdigest()), self.home / "node")
    self.assertEqual([p.relative_to(self.home).as_posix() for p in self.home.rglob("*") if p.is_file()], ["node/node.exe"])

  def test_old_or_missing_programs_are_not_used(self):
    for output, expected in ((b'java version "1.8.0_401"', ""), (b'openjdk version "17.0.1"', ""), (b'openjdk version "21.0.2"', "java")):
      result = mock.Mock(stdout=b"", stderr=output)
      with mock.patch.object(setup_tools.shutil, "which", return_value="java"), \
          mock.patch.object(setup_tools.subprocess, "run", return_value=result):
        self.assertEqual(setup_tools.find_java(), expected)
    with mock.patch.object(setup_tools.shutil, "which", return_value=None):
      self.assertFalse(setup_tools.find_java() or setup_tools.find_node() or setup_tools.ready("minecraft"))

  def test_unused_versions_are_removed(self):
    data = self.home / "minecraft/node_modules/minecraft-data/minecraft-data/data"
    for folder in ("pc/1.8", "pc/1.21", "pc/1.21.1", "pc/common", "bedrock/1.20", "bedrock/common"):
      (data / folder).mkdir(parents=True)
    (data / "dataPaths.json").write_text(json.dumps({"pc": {"1.21.1": {"blocks": "pc/1.21.1", "items": "pc/1.21"}}}), encoding="utf-8")
    setup_tools._slim_packages()
    self.assertEqual({p.relative_to(data).as_posix() for p in data.glob("*/*")}, {"pc/1.21", "pc/1.21.1", "pc/common", "bedrock/common"})

  def test_lock_file_is_pinned(self):
    package = json.loads((HERE / "package.json").read_text(encoding="utf-8"))
    lock = json.loads((HERE / "package-lock.json").read_text(encoding="utf-8"))["packages"]
    self.assertEqual(lock[""]["dependencies"], package["dependencies"])
    for name, item in lock.items():
      if name:
        self.assertTrue(item["resolved"].startswith("https://registry.npmjs.org/") and item["integrity"], name)

  def test_chinese_user_name_uses_another_folder(self):
    environment = {k: v for k, v in os.environ.items() if k != "XIAOYU_EXPERIMENT"} | {"ProgramData": r"C:\ProgramData"}
    with mock.patch.dict(os.environ, environment, clear=True):
      with mock.patch.object(places.Path, "home", return_value=Path(r"C:\Users\小明")):
        self.assertEqual(places._home(), Path(r"C:\ProgramData\Xiaoyu_Experiment"))
      with mock.patch.object(places.Path, "home", return_value=Path(r"C:\Users\ming")):
        self.assertEqual(places._home(), Path(r"C:\Users\ming\Xiaoyu_Experiment"))


if __name__ == "__main__":
  unittest.main()
