"""五子棋視窗。"""

import random

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from .gomoku import LEVELS, PET, SIZE, YOU, Board, choose
from .theme import INK, LINE, PANEL_STYLE, ROSE

THINK_MS = 600  # 停一下再下，才像在想
START = ("主人先下！", "來下棋吧，黑子是主人的", "這次我會認真看喔")
MIDDLE = ("嗯…下這裡好了", "這步怎麼樣？", "我想想喔", "換主人了", "這裡看起來不錯")


class BoardView(QWidget):
  clicked = pyqtSignal(int, int)

  def __init__(self, board: Board):
    super().__init__()
    self.board = board
    self.active = True
    self._hover = None
    self.setMouseTracking(True)
    self.setMinimumSize(420, 420)
    self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
    self.setAccessibleName("五子棋棋盤")

  def _grid(self) -> tuple:
    """回傳 (左, 上, 格子大小)。"""
    side = min(self.width(), self.height())
    step = side / (SIZE + 0.4)
    offset = step * 0.7
    return (self.width() - side) / 2 + offset, (self.height() - side) / 2 + offset, step

  def _cell(self, point: QPointF):
    left, top, step = self._grid()
    x, y = round((point.x() - left) / step), round((point.y() - top) / step)
    return (x, y) if 0 <= x < SIZE and 0 <= y < SIZE else None

  def mouseMoveEvent(self, event):
    cell = self._cell(event.position())
    if cell != self._hover:
      self._hover = cell
      self.update()

  def leaveEvent(self, event):
    self._hover = None
    self.update()

  def mousePressEvent(self, event):
    cell = self._cell(event.position())
    if cell and self.active and event.button() == Qt.MouseButton.LeftButton:
      self.clicked.emit(*cell)

  def paintEvent(self, event):
    painter = QPainter(self)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    left, top, step = self._grid()
    end = step * (SIZE - 1)
    edge = step * 0.65
    painter.setPen(QPen(QColor(LINE), 1))
    painter.setBrush(QColor("#FBF1E3"))
    painter.drawRoundedRect(QRectF(left - edge, top - edge, end + edge * 2, end + edge * 2), 10, 10)
    painter.setPen(QPen(QColor("#CDB59B"), 1))
    for i in range(SIZE):
      painter.drawLine(QPointF(left + i * step, top), QPointF(left + i * step, top + end))
      painter.drawLine(QPointF(left, top + i * step), QPointF(left + end, top + i * step))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#CDB59B"))
    for x, y in ((3, 3), (11, 3), (7, 7), (3, 11), (11, 11)):
      painter.drawEllipse(QPointF(left + x * step, top + y * step), 3, 3)

    radius = step * 0.43
    last = self.board.moves[-1] if self.board.moves else None
    for x, y in self.board.moves:
      center, who = QPointF(left + x * step, top + y * step), self.board.cells[y][x]
      painter.setPen(QPen(QColor(INK if who == YOU else "#B99AA5"), 1.2))
      painter.setBrush(QColor(INK if who == YOU else "#FFFFFF"))
      painter.drawEllipse(center, radius, radius)
      if (x, y) in self.board.line:
        painter.setPen(QPen(QColor(ROSE), 3))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(center, radius, radius)
      if (x, y) == last:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(ROSE))
        painter.drawEllipse(center, 3.5, 3.5)
    if self._hover and self.active and not self.board.cells[self._hover[1]][self._hover[0]]:
      ghost = QColor(INK)
      ghost.setAlpha(70)
      painter.setPen(Qt.PenStyle.NoPen)
      painter.setBrush(ghost)
      painter.drawEllipse(QPointF(left + self._hover[0] * step, top + self._hover[1] * step), radius, radius)


class GomokuWindow(QWidget):

  def __init__(self, brain):
    super().__init__(objectName="panel")
    self.brain = brain
    self.setStyleSheet(PANEL_STYLE)
    self.resize(520, 640)
    self.board = Board()
    self.view = BoardView(self.board)
    self.view.clicked.connect(self._play)
    self.status = QLabel()
    self.status.setWordWrap(True)
    self.status.setMinimumHeight(24)

    self.level = QComboBox()
    self.level.addItems(LEVELS)
    self.level.setCurrentIndex(self._level())
    self.level.currentIndexChanged.connect(self._set_level)
    self.back = QPushButton("悔棋")
    self.back.clicked.connect(self._undo)
    again = QPushButton("重新開始", objectName="primary")
    again.clicked.connect(self.restart)
    row = QHBoxLayout()
    row.addWidget(QLabel("難度"))
    row.addWidget(self.level)
    row.addStretch()
    row.addWidget(self.back)
    row.addWidget(again)

    layout = QVBoxLayout(self)
    layout.setContentsMargins(20, 16, 20, 16)
    layout.setSpacing(10)
    layout.addWidget(self.status)
    layout.addWidget(self.view, 1)
    layout.addLayout(row)

    self._timer = QTimer(self, singleShot=True, interval=THINK_MS)
    self._timer.timeout.connect(self._answer)
    brain.character_changed.connect(self._rename)
    self._rename()
    self.restart()

  def _level(self) -> int:
    level = self.brain.config["gomoku_level"]
    return level if isinstance(level, int) and 0 <= level < len(LEVELS) else 1

  def _set_level(self, index: int) -> None:
    self.brain.config["gomoku_level"] = index
    self.brain.save_soon()

  def _rename(self) -> None:
    self.setWindowTitle(f"和{self.brain.character_name}下五子棋")

  def _say(self, text: str) -> None:
    self.status.setText(f"{self.brain.character_name}：{text}")

  def restart(self) -> None:
    self._timer.stop()
    self.board = self.view.board = Board()
    self.view.active = True
    self._say(random.choice(START))
    self._refresh()

  def _refresh(self) -> None:
    self.back.setEnabled(self.view.active and len(self.board.moves) >= 2)
    self.view.update()

  def _play(self, x: int, y: int) -> None:
    if not self.board.place(x, y, YOU):
      return
    self.view.active = False
    if not self._finish():
      self._timer.start()
    self._refresh()

  def _answer(self) -> None:
    self.board.place(*choose(self.board, self._level()), PET)
    if not self._finish():
      self.view.active = True
      if len(self.board.moves) % 6 == 0:
        self._say(random.choice(MIDDLE))
    self._refresh()

  def _undo(self) -> None:
    self.board.undo(2)
    self._say("好啦，讓主人重下一次")
    self._refresh()

  def _finish(self) -> bool:
    if not self.board.is_over:
      return False
    result, line = {
        YOU: ("主人贏了，你輸了", "主人好厲害，再來一盤！"),
        PET: ("你贏了，主人輸了", "嘿嘿，這盤是我贏了！"),
    }.get(self.board.winner, ("平手", "平手！棋盤都下滿了"))
    self._say(line)
    self.brain.game_over(f"{result}，一共下了 {len(self.board.moves)} 手")
    return True

  def closeEvent(self, event):
    self._timer.stop()
    if not self.view.active and not self.board.is_over:
      self._answer()  # 關掉時輪到他，先補下這一步，再打開才接得上
    super().closeEvent(event)
