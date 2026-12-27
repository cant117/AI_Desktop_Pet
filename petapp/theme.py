"""介面配色與樣式。文字與底色都明確指定，系統切到深色模式也不會看不清楚。"""

from .config import ASSET_DIR

ASSETS = ASSET_DIR.replace("\\", "/")

FONT = '"Microsoft JhengHei UI", "Segoe UI", "Segoe UI Emoji"'
INK = "#3B2F35"
MUTED = "#7A6870"
ROSE = "#C2456B"
ROSE_DARK = "#A63658"
BLUSH = "#FBEAEF"
LINE = "#EBD5DC"
PAPER = "#FFFBFC"
GOOD = "#2F7A52"
BAD = "#B3372F"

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
QListWidget#nav {{
  background: {BLUSH}; border: none; padding: 14px 10px; outline: none; font-size: 14px;
}}
QListWidget#nav::item {{ padding: 10px 14px; border-radius: 8px; margin-bottom: 2px; color: {INK}; }}
QListWidget#nav::item:hover {{ background: #F6DCE4; }}
QListWidget#nav::item:selected {{ background: {ROSE}; color: white; }}

QTextEdit#talk {{ font-size: 14px; padding: 6px 8px; }}
QLabel#title {{ font-size: 20px; font-weight: 600; }}
QLabel#section {{ font-size: 14px; font-weight: 600; padding-top: 10px; }}
QLabel#hint {{ color: {MUTED}; font-size: 12px; }}
QLabel[state="good"] {{ color: {GOOD}; }}
QLabel[state="bad"] {{ color: {BAD}; }}
QLabel[state="busy"] {{ color: {MUTED}; }}

QLineEdit, QTextEdit, QComboBox, QAbstractSpinBox, QListWidget#list, QTableWidget {{
  background: white; border: 1px solid {LINE}; border-radius: 8px;
  selection-background-color: {ROSE}; selection-color: white;
}}
QLineEdit, QComboBox, QAbstractSpinBox {{ padding: 6px 9px; min-height: 20px; }}
QTextEdit {{ padding: 6px; }}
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

QLabel#mine, QLabel#theirs, QLabel#problem {{ border-radius: 12px; padding: 9px 13px; font-size: 14px; }}
QLabel#mine {{ background: {ROSE}; color: white; }}
QLabel#theirs {{ background: {BLUSH}; }}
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
