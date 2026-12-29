"""介面配色與樣式。文字與底色都明確指定，系統切到深色模式也不會看不清楚。"""

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QIcon, QPainter, QPixmap
from PyQt6.QtSvg import QSvgRenderer

from .config import ASSET_DIR

ASSETS = ASSET_DIR.replace("\\", "/")

FONT = '"Microsoft JhengHei UI", "Segoe UI", "Segoe UI Emoji"'
INK = "#382D3C"
MUTED = "#776878"
ROSE = "#B94269"
ROSE_DARK = "#962F54"
BLUSH = "#FCEBF1"
LINE = "#EADFE5"
PAPER = "#FFFCFD"
GOOD = "#2F7A52"
BAD = "#B3372F"

_GLYPHS = {
    "chat": "M5 4h14q2 0 2 2v10q0 2-2 2h-9l-5 3v-3q-2 0-2-2V6q0-2 2-2Z M8 9h8M8 13h5",
    "diary": "M6 20a2 2 0 0 1 0-4h13V3H6Q4 3 4 5v13M6 20h14M18 16v4M10 3v7l2.5-2 2.5 2V3",
    "memory": "M12 21 4 13C-2 6 7 0 12 7 17 0 26 6 20 13Z",
    "focus": "M20 14a8 8 0 1 1-16 0 8 8 0 1 1 16 0ZM9 2h6M12 2v4M12 14l3-4M18 8l2-2",
    "api": "M7 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6ZM17 3a3 3 0 1 0 0 6 3 3 0 0 0 0-6ZM17 15a3 3 0 1 0 0 6 3 3 0 0 0 0-6ZM10 11l4-3M10 13l4 3",
    "persona": "M16 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0ZM4 21a8 7 0 0 1 16 0",
    "character": "M3 12V4l6 3q3-1 6 0l6-3v8q1 9-9 9T3 12ZM8 12v1M16 12v1M11 16h2",
    "look": "M12 3a9 9 0 0 0 0 18q3 0 2-3t3-3q5 0 4-5Q19 3 12 3ZM7 12h.7M10 8h.7M15 8h.7M17 11h.7",
    "voice": "M9 6a3 3 0 1 1 6 0v5a3 3 0 1 1-6 0ZM5 11a7 7 0 1 0 14 0M12 18v3M9 21h6",
    "activity": "M21 14A9 9 0 0 1 10 3q-3 13 11 11ZM17 3v5M14.5 5.5h5",
    "apps": "M4 4h6v6H4ZM14 4h6v6h-6ZM4 14h6v6H4ZM14 14h6v6h-6Z",
    "send": "M3 4l18 8-18 8 3-8ZM6 12h14",
    "pop": "M13 4H4v16h16v-9M12 12l9-9M15 3h6v6",
}


def panel_icon(key: str, color=MUTED) -> QIcon:
  icon = QIcon()
  for mode, stroke in ((QIcon.Mode.Normal, color), (QIcon.Mode.Selected, ROSE_DARK)):
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
           f'<path fill="none" stroke="{stroke}" stroke-width="1.8" stroke-linecap="round" '
           f'stroke-linejoin="round" d="{_GLYPHS[key]}"/></svg>')
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(svg.encode()).render(painter)
    painter.end()
    icon.addPixmap(pixmap, mode)
  return icon

PET_STYLE = f"""
QLabel#focus {{
  background: {ROSE}; color: white; border-radius: 9px; padding: 3px 12px;
}}
QLabel#focus[rest="true"] {{ background: {GOOD}; }}
QWidget {{ font-family: {FONT}; font-size: 12px; color: {INK}; }}
QLabel#bubble {{
  background: rgba(255, 252, 253, 0.97);
  border: 1px solid #F0B8C8;
  border-radius: 12px;
  padding: 8px 11px;
  font-size: 13px;
}}
QLabel#bubble[error="true"] {{ border-color: {BAD}; }}
QPushButton {{
  background: rgba(255, 252, 253, 0.95);
  border: 1px solid #F0C6D2;
  border-radius: 8px;
  padding: 4px 2px;
}}
QPushButton:hover {{ background: {BLUSH}; border-color: {ROSE}; color: {ROSE_DARK}; }}
QPushButton:checked {{ background: {ROSE}; border-color: {ROSE}; color: white; }}
QLineEdit {{
  background: rgba(255, 255, 255, 0.97);
  border: 1px solid #E3C5CF;
  border-radius: 8px;
  padding: 4px 8px;
  selection-background-color: {ROSE};
}}
QLineEdit:focus {{ border-color: {ROSE}; }}
"""

MENU_STYLE = f"""
QMenu {{
  font-family: {FONT}; font-size: 13px; color: {INK};
  background: {PAPER}; border: 1px solid {LINE}; padding: 5px;
}}
QMenu::item {{ padding: 6px 24px 6px 12px; border-radius: 6px; }}
QMenu::item:selected {{ background: {BLUSH}; color: {ROSE_DARK}; }}
QMenu::item:disabled {{ color: #B5A5AB; }}
QMenu::separator {{ height: 1px; background: {LINE}; margin: 5px 8px; }}
QMenu::indicator {{ width: 14px; height: 14px; left: 4px; }}
"""

PANEL_STYLE = f"""
QWidget {{ font-family: {FONT}; font-size: 13px; color: {INK}; }}
QWidget#panel, QWidget#page, QScrollArea, QStackedWidget {{ background: {PAPER}; border: none; }}
QWidget#rail {{ background: #FBF3F6; border-right: 1px solid {LINE}; }}
QLabel#brand {{ font-size: 17px; font-weight: 700; color: #70344C; }}
QListWidget#nav {{ background: transparent; border: none; outline: none; font-size: 14px; }}
QListWidget#nav::item {{ padding: 6px 9px; border-radius: 10px; margin-bottom: 3px; color: #5E505F; }}
QListWidget#nav::item:hover {{ background: #F7E9EF; }}
QListWidget#nav::item:selected {{ background: #F6DBE5; color: {ROSE_DARK}; }}
QLabel#title {{ font-size: 21px; font-weight: 700; }}
QLabel#intro {{ font-size: 18px; font-weight: 600; }}
QLabel#portrait {{ background: #FBE5EE; border: 4px solid #FFF2F6; border-radius: 48px; }}
QLabel#badge {{ background: {BLUSH}; color: {ROSE_DARK}; padding: 4px 10px; border-radius: 10px; font-size: 12px; }}
QWidget#card, QWidget#composer {{ background: white; border: 1px solid {LINE}; border-radius: 15px; }}
QWidget#composer[active="true"] {{ border: 1px solid {ROSE}; }}
QWidget#separator {{ background: {LINE}; }}
QLabel#section {{ font-size: 14px; font-weight: 600; padding-top: 10px; }}
QLabel#hint {{ color: {MUTED}; font-size: 13px; }}
QLabel[state="good"] {{ color: {GOOD}; }}
QLabel[state="bad"] {{ color: {BAD}; }}
QLabel[state="busy"] {{ color: {MUTED}; }}

QLineEdit, QTextEdit, QComboBox, QAbstractSpinBox, QListWidget#list, QTableWidget {{
  background: white; border: 1px solid {LINE}; border-radius: 8px;
  selection-background-color: {ROSE}; selection-color: white;
}}
QLineEdit, QComboBox, QAbstractSpinBox {{ padding: 6px 9px; min-height: 20px; }}
QTextEdit {{ padding: 7px; }}
QTextEdit#talk, QTextEdit#talk:focus {{ font-size: 14px; border: none; padding: 5px; background: transparent; }}
QTextEdit#entry {{ padding: 12px; font-size: 14px; }}
QLineEdit:focus, QTextEdit:focus, QComboBox:focus, QAbstractSpinBox:focus {{
  border-color: {ROSE};
}}
QComboBox::drop-down {{ border: none; width: 28px; }}
QComboBox::down-arrow {{ image: url("{ASSETS}/arrow_down.png"); width: 14px; height: 14px; }}
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{ border: none; background: transparent; width: 24px; }}
QAbstractSpinBox::up-arrow {{ image: url("{ASSETS}/arrow_up.png"); width: 11px; height: 11px; }}
QAbstractSpinBox::down-arrow {{ image: url("{ASSETS}/arrow_down.png"); width: 11px; height: 11px; }}
QComboBox QLineEdit {{ border: none; padding: 0; background: transparent; }}
QComboBox QAbstractItemView {{ background: white; color: {INK}; border: 1px solid {LINE}; outline: none; }}
QListWidget#list {{ padding: 5px; outline: none; }}
QListWidget#list::item {{ padding: 8px 10px; border-radius: 6px; color: {INK}; }}
QListWidget#list::item:hover {{ background: {BLUSH}; }}
QListWidget#list::item:selected {{ background: #F6DCE4; color: {ROSE_DARK}; }}
QTableWidget {{ gridline-color: {LINE}; }}
QTableWidget::item:selected {{ background: #F6DCE4; color: {ROSE_DARK}; }}
QHeaderView::section {{
  background: {BLUSH}; color: {MUTED}; border: none; padding: 6px 9px; font-size: 12px;
}}

QPushButton {{
  background: white; border: 1px solid #DDBFCA; border-radius: 8px; padding: 7px 15px;
}}
QPushButton:hover {{ border-color: {ROSE}; color: {ROSE_DARK}; }}
QPushButton:focus {{ border-color: {ROSE}; }}
QPushButton:disabled {{ color: #B5A5AB; background: #F8F1F3; border-color: {LINE}; }}
QPushButton#primary {{ background: {ROSE}; border-color: {ROSE}; color: white; font-weight: 600; }}
QPushButton#primary:hover, QPushButton#primary:focus {{ background: {ROSE_DARK}; color: white; }}
QPushButton#primary:disabled {{ background: #DFAEBD; border-color: #DFAEBD; color: white; }}
QPushButton#quiet {{ background: transparent; color: {MUTED}; border: 1px solid transparent; padding: 6px 9px; }}
QPushButton#quiet:hover, QPushButton#quiet:focus {{ background: {BLUSH}; color: {ROSE_DARK}; }}

QLabel#mine, QLabel#theirs, QLabel#problem {{ border-radius: 14px; padding: 10px 14px; font-size: 14px; }}
QLabel#mine {{ background: {ROSE}; color: white; border-bottom-right-radius: 4px; }}
QLabel#theirs {{ background: #F6EFF4; border-bottom-left-radius: 4px; }}
QLabel#problem {{ background: #FBEBE9; color: {BAD}; }}

QProgressBar {{
  background: {LINE}; border: none; border-radius: 5px; max-height: 10px; min-height: 10px;
}}
QProgressBar::chunk {{ background: {ROSE}; border-radius: 5px; }}
QSlider::groove:horizontal {{ height: 4px; background: {LINE}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {ROSE}; border-radius: 2px; }}
QSlider::handle:horizontal {{
  width: 16px; height: 16px; margin: -6px 0; border-radius: 8px; background: {ROSE};
}}
QSlider::sub-page:horizontal:disabled, QSlider::handle:horizontal:disabled {{ background: {LINE}; }}
QScrollBar:vertical {{ width: 10px; background: transparent; }}
QScrollBar::handle:vertical {{ background: #E3C9D2; border-radius: 5px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{
  background: transparent; height: 0;
}}
QToolTip {{ background: white; color: {INK}; border: 1px solid {LINE}; }}
"""
