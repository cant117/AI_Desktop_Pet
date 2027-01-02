"""沒處理到的錯誤：要記進錯誤紀錄，程式不能直接關掉。

執行：python -m unittest tests.test_errors
"""

import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtWebEngineWidgets import QWebEngineView  # noqa: F401  要在 QApplication 之前匯入
from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtWidgets import QApplication

import pet


class Sender(QObject):
  fired = pyqtSignal()


class ErrorLogTest(unittest.TestCase):

  @classmethod
  def setUpClass(cls):
    cls.app = QApplication.instance() or QApplication(["test"])

  def setUp(self):
    folder = tempfile.mkdtemp()
    self.addCleanup(shutil.rmtree, folder, True)
    self.log = os.path.join(folder, "錯誤紀錄.txt")
    patch = mock.patch.object(pet, "ERROR_LOG", self.log)
    patch.start()
    self.addCleanup(patch.stop)
    self.addCleanup(setattr, sys, "excepthook", sys.excepthook)

  def test_slot_error_is_logged_not_fatal(self):
    told = []
    pet.keep_running_on_errors(lambda: told.append(True))
    sender = Sender()

    def broken():
      raise ValueError("壞掉了")

    sender.fired.connect(broken)
    with mock.patch("sys.__stderr__", None):  # 打包版沒有主控台
      sender.fired.emit()
      sender.fired.emit()
    # 還活著才跑得到這裡
    with open(self.log, encoding="utf-8") as file:
      text = file.read()
    self.assertEqual(text.count("ValueError: 壞掉了"), 2)
    self.assertIn(f"v{pet.VERSION}", text)
    self.assertEqual(told, [True])  # 只提醒一次

  def test_big_log_is_rotated(self):
    with open(self.log, "w", encoding="utf-8") as file:
      file.write("x" * (pet.ERROR_LOG_BYTES + 1))
    pet.keep_running_on_errors(lambda: None)
    try:
      raise KeyError("a")
    except KeyError:
      sys.excepthook(*sys.exc_info())
    self.assertTrue(os.path.exists(self.log + ".old"))
    self.assertLess(os.path.getsize(self.log), 5000)


if __name__ == "__main__":
  unittest.main()
