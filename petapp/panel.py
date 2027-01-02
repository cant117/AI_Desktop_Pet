"""控制面板：聊天、API 連線、人設、外觀、語音、互動、記憶、應用程式。

所有設定變更後自動儲存，不需要另外按儲存。
"""

from datetime import date, datetime
import html
import io
import json
import os
import re
import time

from PyQt6.QtCore import QEvent, QFile, QObject, QSize, Qt, QTime, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices, QGuiApplication, QKeySequence, QPixmap
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QKeySequenceEdit,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from . import APP_NAME, VERSION, backup, companion, hearing, local_ai, local_voice, recording, sovits, stories, tts, updates, voicevox
from .ambience import SOUNDS
from .brain import Brain
from .config import (
    ASSET_DIR,
    CUSTOM_VOICE,
    JA_VOICES,
    LOCAL_VOICE,
    MODEL_DIR,
    PLAIN_TUNING,
    PROVIDERS,
    TUNING,
    decrypt_key,
    encrypt_key,
    new_profile,
    write_json,
)
from .gomoku_window import GomokuWindow
from .live2d import (
    BUILTIN,
    DEFAULT_VIEW,
    MOODS,
    ModelError,
    build_model,
    customize,
    import_models,
    list_characters,
    list_models,
)
from .llm import LLMClient, is_local
from .local_ai import is_builtin
from .memory import MEMORY_FIELDS, REPEATS, first_due
from .persona import (
    DEFAULT_CARD,
    FIELDS,
    FILE_LIMIT,
    LINES,
    STAGES,
    clean_card,
    from_file,
    to_file,
)
from .relation import RELATIONS
from .system import autostart_enabled, set_autostart
from .theme import MENU_STYLE, PANEL_STYLE, panel_icon
from .voice import VOICES
from .weather import WeatherError, fetch_weather
from .workers import TaskWorker

MAX_CHAT_ROWS = 200
PREVIEW_LINE = "你好，今天也要好好休息喔。"


# ----------------- 小工具 -----------------
def keep_on_screen(window: QWidget) -> None:
  """視窗比螢幕大或跑到螢幕外時，縮小並搬回來。
  小筆電開 125%～150% 縮放時，可用的高度常常不到 700，控制面板的下緣會被切掉。"""
  if not window.isVisible() or window.isMaximized() or window.isFullScreen():
    return
  frame = window.frameGeometry()
  screen = QGuiApplication.screenAt(frame.center()) or window.screen() or QGuiApplication.primaryScreen()
  area = screen.availableGeometry()
  if area.contains(frame):
    return
  border = frame.size() - window.size()  # 標題列和邊框
  width = max(window.minimumWidth(), min(window.width(), area.width() - border.width()))
  height = max(window.minimumHeight(), min(window.height(), area.height() - border.height()))
  window.resize(width, height)
  x = min(max(frame.x(), area.left()), area.right() + 1 - width - border.width())
  y = min(max(frame.y(), area.top()), area.bottom() + 1 - height - border.height())
  window.move(max(x, area.left()), max(y, area.top()))


class FitToScreen(QObject):
  """一般視窗和對話框打開時檢查一次，太大就縮小放進螢幕裡。桌寵自己管位置，不在這裡處理。"""

  def eventFilter(self, watched, event):
    if (
        event.type() == QEvent.Type.Show
        and isinstance(watched, QWidget)
        and watched.isWindow()
        and watched.windowType() in (Qt.WindowType.Window, Qt.WindowType.Dialog)
    ):
      QTimer.singleShot(0, lambda: self._fit(watched))
    return False

  @staticmethod
  def _fit(window):
    try:
      keep_on_screen(window)
    except RuntimeError:  # 視窗已經關掉刪除了
      pass


HOTKEY_LABELS = (("hotkey", "叫出輸入框"), ("mic_hotkey", "開關麥克風"))
# 預設的組合被占用時依序試這些。F7～F10 配 Ctrl+Alt 很少有程式在用
HOTKEY_SPARES = {
    "hotkey": ("Ctrl+Alt+F9", "Ctrl+Shift+F9", "Ctrl+Alt+F7"),
    "mic_hotkey": ("Ctrl+Alt+F10", "Ctrl+Shift+F10", "Ctrl+Alt+F8"),
}


class WheelGuard(QObject):
  """捲動頁面時，避免滑鼠剛好經過的滑桿或選單被改掉。"""

  def eventFilter(self, watched, event):
    if event.type() == QEvent.Type.Wheel and not watched.hasFocus():
      event.ignore()
      return True
    return False


def hint(text: str) -> QLabel:
  label = QLabel(text, objectName="hint")
  label.setWordWrap(True)
  return label


def section(text: str) -> QLabel:
  return QLabel(text, objectName="section")


def app_logo(size):
  image = QLabel()
  image.setFixedSize(size, size)
  image.setPixmap(QPixmap(os.path.join(ASSET_DIR, "icon.png")).scaled(
      size * 2, size * 2, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
  ))
  image.setScaledContents(True)
  return image


def open_download_page() -> None:
  QDesktopServices.openUrl(QUrl(updates.PAGE))


def divider():
  line = QWidget(objectName="separator")
  line.setFixedHeight(1)
  return line


def set_status(label: QLabel, text: str, state: str) -> None:
  label.setText(text)
  label.setProperty("state", state)
  label.style().unpolish(label)
  label.style().polish(label)


def align_labels(root: QWidget) -> None:
  """讓表單標籤和右邊的欄位垂直置中對齊。"""
  for form in root.findChildren(QFormLayout):
    for row in range(form.rowCount()):
      label = form.itemAt(row, QFormLayout.ItemRole.LabelRole)
      field = form.itemAt(row, QFormLayout.ItemRole.FieldRole)
      if label and field and label.widget():
        label.widget().setMinimumHeight(field.sizeHint().height())


def button_row(*buttons) -> QHBoxLayout:
  row = QHBoxLayout()
  for button in buttons:
    row.addWidget(button)
  row.addStretch()
  return row


class Page(QWidget):
  title = ""

  def __init__(self, brain: Brain):
    super().__init__(objectName="page")
    self.brain = brain
    self.config = brain.config
    self.body = QVBoxLayout(self)
    self.body.setContentsMargins(28, 22, 28, 22)
    self.body.setSpacing(10)
    self.header = QHBoxLayout()
    self.heading = QLabel(self.title, objectName="title")
    self.heading.setTextFormat(Qt.TextFormat.PlainText)
    self.header.addWidget(self.heading)
    self.header.addStretch()
    self.body.addLayout(self.header)

  def form(self) -> QFormLayout:
    form = QFormLayout()
    form.setHorizontalSpacing(18)
    form.setVerticalSpacing(10)
    form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    self.body.addLayout(form)
    return form

  def refresh(self) -> None:
    """每次切換到這一頁時呼叫。"""

  def bind(self, group: str, key: str, after=None):
    """產生一個把數值寫回設定並安排存檔的函式。"""

    def apply(value):
      (self.config[group] if group else self.config)[key] = value
      self.brain.save_soon()
      if after:
        after()

    return apply

  def slider(self, value, low, high, suffix, apply) -> QWidget:
    box = QWidget()
    row = QHBoxLayout(box)
    row.setContentsMargins(0, 0, 0, 0)
    bar = QSlider(Qt.Orientation.Horizontal, minimum=low, maximum=high)
    bar.setValue(int(value))
    label = QLabel(f"{bar.value()}{suffix}")
    label.setFixedWidth(54)
    label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

    def changed(number):
      label.setText(f"{number}{suffix}")
      apply(number)

    bar.valueChanged.connect(changed)
    row.addWidget(bar)
    row.addWidget(label)
    return box

  def checkbox(self, text, value, apply) -> QCheckBox:
    box = QCheckBox(text)
    box.setChecked(bool(value))
    box.toggled.connect(apply)
    return box

  def spin(self, value, low, high, suffix, apply) -> QSpinBox:
    box = QSpinBox(minimum=low, maximum=high)
    box.setSuffix(suffix)
    box.setValue(int(value))
    box.valueChanged.connect(apply)
    return box


# ----------------- 聊天 -----------------
class ChatInput(QTextEdit):
  """按 Enter 送出，Shift+Enter 換行，內容變多時自動長高。"""

  submitted = pyqtSignal()

  def __init__(self):
    super().__init__(objectName="talk", acceptRichText=False, placeholderText="輸入訊息…")
    self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    self.textChanged.connect(self._fit)
    self._fit()

  def _highlight(self, active):
    box = self.parentWidget()
    if box and box.objectName() == "composer":
      box.setProperty("active", active)
      box.style().unpolish(box)
      box.style().polish(box)

  def focusInEvent(self, event):
    super().focusInEvent(event)
    self._highlight(True)

  def focusOutEvent(self, event):
    super().focusOutEvent(event)
    self._highlight(False)

  def _fit(self):
    self.setFixedHeight(max(40, min(130, int(self.document().size().height()) + 16)))

  def resizeEvent(self, event):
    super().resizeEvent(event)
    self._fit()

  def keyPressEvent(self, event):
    enter = event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
    if enter and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
      self.submitted.emit()
    else:
      super().keyPressEvent(event)


class ChatPage(Page):
  title = "聊天"

  def __init__(self, brain, open_window=None):
    super().__init__(brain)
    self._pending = None
    self._last_time = None
    clear = QPushButton("清空對話", objectName="quiet")
    clear.clicked.connect(self._clear)
    self.header.addWidget(clear)
    if open_window:
      pop = QPushButton(panel_icon("pop"), " 獨立視窗")
      pop.clicked.connect(open_window)
      self.header.addWidget(pop)
    self.body.addWidget(divider())

    self.scroll = QScrollArea()
    self.scroll.setWidgetResizable(True)
    self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    self.scroll.viewport().installEventFilter(self)
    holder = QWidget(objectName="page")
    self.rows = QVBoxLayout(holder)
    self.rows.setContentsMargins(0, 0, 8, 0)
    self.rows.setSpacing(14)
    self.empty = QWidget()
    greeting = QVBoxLayout(self.empty)
    greeting.setAlignment(Qt.AlignmentFlag.AlignCenter)
    greeting.setSpacing(12)
    self.portrait = QLabel(objectName="portrait")
    self.portrait.setFixedSize(96, 96)
    self.portrait.setAlignment(Qt.AlignmentFlag.AlignCenter)
    self.intro = QLabel(objectName="intro")
    self.intro.setTextFormat(Qt.TextFormat.PlainText)
    self.intro.setWordWrap(True)
    self.intro.setAlignment(Qt.AlignmentFlag.AlignCenter)
    tip = hint("從今天發生的一件小事開始吧。")
    tip.setWordWrap(False)
    for widget in (self.portrait, self.intro, tip):
      greeting.addWidget(widget, 0, Qt.AlignmentFlag.AlignHCenter)
    self.rows.addWidget(self.empty, 1)
    self.rows.addStretch()
    self.scroll.setWidget(holder)
    self.scroll.verticalScrollBar().rangeChanged.connect(
        lambda _, bottom: self.scroll.verticalScrollBar().setValue(bottom)
    )
    self.body.addWidget(self.scroll, 1)

    composer = QWidget(objectName="composer")
    row = QHBoxLayout(composer)
    row.setContentsMargins(6, 5, 10, 5)
    self.input = ChatInput()
    self.input.submitted.connect(self._send)
    self.input.textChanged.connect(lambda: self.input.toPlainText() and self.brain.prepare_voice())
    send = QPushButton(panel_icon("send", "white"), " 送出", objectName="primary")
    send.clicked.connect(self._send)
    row.addWidget(self.input, 1)
    row.addWidget(send)
    self.body.addWidget(composer)
    self.body.addWidget(hint("Enter 送出　·　Shift + Enter 換行"))
    self._greeting()

    brain.user_said.connect(lambda text: self._add("mine", text))
    brain.thinking.connect(self._on_thinking)
    brain.partial.connect(self._on_partial)
    brain.replied.connect(lambda text, _: self._finish("theirs", text))
    brain.failed.connect(lambda text: self._finish("problem", text))
    brain.reminder_due.connect(lambda text: self._add("theirs", f"⏰ 提醒：{text}"))
    brain.focus_alert.connect(lambda text: self._add("theirs", text))
    brain.help_offered.connect(lambda text: self._finish("theirs", text))
    brain.character_changed.connect(self._on_character)
    brain.history_cleared.connect(self._clear_rows)

  def _greeting(self):
    name = self.brain.character_name
    self.intro.setText(f"想跟{name}聊點什麼？")
    if self.brain.folder == BUILTIN and name == DEFAULT_CARD["name"]:
      self.portrait.setPixmap(QPixmap(os.path.join(ASSET_DIR, "icon.png")).scaled(
          76, 76, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
      ))
    else:
      self.portrait.setPixmap(panel_icon("chat").pixmap(42, 42))

  def refresh(self):
    self._greeting()
    self.input.setFocus()

  def _on_character(self):
    self._greeting()
    self._discard_pending()
    if self.rows.count() > 2:
      label = hint(f"── 換成「{self.brain.character_name}」了 ──")
      label.setWordWrap(False)
      self.rows.insertWidget(self.rows.count() - 1, label, 0, Qt.AlignmentFlag.AlignHCenter)

  def _send(self):
    text = self.input.toPlainText()
    self.input.clear()
    self.brain.send(text)

  def _mark_time(self):
    """隔一段時間才說話時，在中間標上時間。"""
    now = datetime.now()
    if not self._last_time or (now - self._last_time).total_seconds() > 600:
      label = hint(f"{now:%H:%M}")
      label.setWordWrap(False)
      self.rows.insertWidget(self.rows.count() - 1, label, 0, Qt.AlignmentFlag.AlignHCenter)
    self._last_time = now

  def _add(self, kind, text) -> QLabel:
    self.empty.hide()
    self._mark_time()
    label = QLabel(text, objectName=kind)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    label.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Minimum)
    side = Qt.AlignmentFlag.AlignRight if kind == "mine" else Qt.AlignmentFlag.AlignLeft
    self.rows.insertWidget(self.rows.count() - 1, label, 0, side)
    self._fit(label)  # 要先放進版面套用樣式，量到的字寬才正確
    if self.rows.count() > MAX_CHAT_ROWS + 2:
      old = self.rows.takeAt(1).widget()
      if old:
        if old is self._pending:
          self._pending = None
        old.deleteLater()
    return label

  def _fit(self, label):
    """自動換行的標籤預設會縮得很窄，依內容給它合適的寬度。"""
    label.ensurePolished()
    metrics = label.fontMetrics()
    natural = max(metrics.horizontalAdvance(x) for x in label.text().split("\n")) + 38
    width = min(natural, max(180, int(self.scroll.viewport().width() * 0.8)))
    # 先套用新寬度，否則 Qt 會沿用較寬的舊下限來算高度，縮小時會少一行。
    label.setFixedWidth(width)
    label.setMinimumHeight(0)
    label.setFixedHeight(label.heightForWidth(width))

  def eventFilter(self, watched, event):
    # 獨立視窗第一次打開或捲軸出現時，頁面和實際可用的寬度會先後改變。
    if event.type() == QEvent.Type.Resize and watched is self.scroll.viewport():
      for i in range(self.rows.count()):
        label = self.rows.itemAt(i).widget()
        if label and label.objectName() in ("mine", "theirs", "problem"):
          self._fit(label)
    return super().eventFilter(watched, event)

  def _on_thinking(self, text):
    self._discard_pending()
    if text:
      self._pending = self._add("theirs", text)

  def _on_partial(self, text):
    if not self._pending:
      self._pending = self._add("theirs", text)
    else:
      self._pending.setText(text)
      self._fit(self._pending)

  def _finish(self, kind, text):
    self._discard_pending()
    self._add(kind, text)

  def _discard_pending(self):
    if self._pending:
      self.rows.removeWidget(self._pending)
      self._pending.hide()
      self._pending.deleteLater()
      self._pending = None

  def _clear(self):
    self.brain.clear_history()

  def _clear_rows(self):
    self._pending = self._last_time = None
    while self.rows.count() > 2:
      widget = self.rows.takeAt(1).widget()
      widget.hide()
      widget.deleteLater()
    self.empty.show()


class ChatWindow(QWidget):
  """可以放大、放在旁邊慢慢聊的視窗，內容和聊天頁一樣。"""

  def __init__(self, brain: Brain):
    super().__init__(objectName="panel")
    self.brain = brain
    self.setStyleSheet(PANEL_STYLE)
    self.resize(480, 700)
    self.setMinimumSize(380, 420)
    self.page = ChatPage(brain)
    self.heading = self.page.heading
    layout = QVBoxLayout(self)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(self.page)
    brain.character_changed.connect(self._rename)
    brain.bond_changed.connect(self._rename)

  def _rename(self):
    name = self.brain.character_name
    self.setWindowTitle(f"和{name}聊天")
    level = f"　{self.brain.bond.level[1]}" if self.brain.config["bond_enabled"] else ""
    self.heading.setText(name + level)

  def open(self):
    self._rename()
    if self.isMinimized():
      self.showNormal()
    self.show()
    self.raise_()
    self.activateWindow()
    self.page.refresh()


# ----------------- API 連線 -----------------
class ApiPage(Page):
  title = "API 連線"

  def __init__(self, brain):
    super().__init__(brain)
    self._loading = False
    self._tasks = set()

    self.brain_card = BrainCard(brain)
    self.body.addWidget(self.brain_card)
    brain.brain_changed.connect(lambda: self._reload_list(self.config["chat_profile"]))

    self.body.addWidget(section("使用中的 AI"))
    use = self.form()
    self.chat_combo = QComboBox()
    self.vision_combo = QComboBox()
    self.chat_combo.activated.connect(self._save_usage)
    self.vision_combo.activated.connect(self._save_usage)
    use.addRow("聊天使用", self.chat_combo)
    use.addRow("看螢幕使用", self.vision_combo)
    self.vision_note = hint("")
    use.addRow("", self.vision_note)

    self.body.addWidget(section("我的服務"))
    self.body.addWidget(hint("也可以接上自己的 AI 服務。變更會自動儲存。"))
    self._awaiting_key = ""
    self.groq = QPushButton("用 Groq 聊天（免費金鑰）")
    self.groq.setToolTip("把聊天換成 Groq，只要貼上你的金鑰")
    self.groq.clicked.connect(self.start_with_free_key)
    self.body.addLayout(button_row(self.groq))
    columns = QHBoxLayout()
    columns.setSpacing(18)
    left = QVBoxLayout()
    self.list = QListWidget(objectName="list")
    self.list.setFixedWidth(190)
    self.list.currentRowChanged.connect(self._load_form)
    self.add_button = QPushButton("新增服務")
    menu = QMenu(self.add_button)
    menu.setStyleSheet(MENU_STYLE)
    for key, preset in PROVIDERS.items():
      if key != local_ai.PROVIDER:  # 內建大腦由上面的區塊管理
        menu.addAction(preset["label"], lambda k=key: self._add_profile(k))
    self.add_button.setMenu(menu)
    self.remove_button = QPushButton("刪除")
    self.remove_button.clicked.connect(self._remove_profile)
    left.addWidget(self.list, 1)
    left.addLayout(button_row(self.add_button, self.remove_button))
    columns.addLayout(left)

    self.editor = QWidget()
    form = QFormLayout(self.editor)
    form.setContentsMargins(0, 0, 0, 0)
    form.setHorizontalSpacing(14)
    form.setVerticalSpacing(9)
    self.name = QLineEdit()
    self.kind = QComboBox()
    self.kind.addItem("OpenAI 相容格式", "openai")
    self.kind.addItem("Claude 原生格式", "anthropic")
    self.base_url = QLineEdit(placeholderText="https://...")
    self.key = QLineEdit()
    self.key.setEchoMode(QLineEdit.EchoMode.Password)
    self.forget_key = QPushButton("移除")
    self.forget_key.clicked.connect(self._forget_key)
    self.get_key = QPushButton("取得金鑰")
    self.get_key.setToolTip("用瀏覽器打開這個服務申請金鑰的頁面")
    self.get_key.clicked.connect(self._open_key_page)
    key_row = QHBoxLayout()
    key_row.setSpacing(6)
    key_row.addWidget(self.key, 1)
    key_row.addWidget(self.get_key)
    key_row.addWidget(self.forget_key)
    self.model = QComboBox(editable=True)
    self.model.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
    self.model.lineEdit().setPlaceholderText("按右邊取得列表，或自行輸入")
    self.fetch_button = QPushButton("取得列表")
    self.fetch_button.clicked.connect(self._fetch_models)
    model_row = QHBoxLayout()
    model_row.setSpacing(6)
    model_row.addWidget(self.model, 1)
    model_row.addWidget(self.fetch_button)
    self.extra = QLineEdit(placeholderText="選填，JSON 格式")
    self.extra.setToolTip("會原樣加入請求內容，例如關閉思考模式的參數")
    form.addRow("名稱", self.name)
    form.addRow("格式", self.kind)
    form.addRow("Base URL", self.base_url)
    form.addRow("API 金鑰", key_row)
    form.addRow("模型", model_row)
    form.addRow("額外參數", self.extra)
    self.test_button = QPushButton("測試連線", objectName="primary")
    self.test_button.clicked.connect(self._test)
    form.addRow("", button_row(self.test_button))
    self.status = QLabel()
    self.status.setWordWrap(True)
    self.status.setTextFormat(Qt.TextFormat.PlainText)
    form.addRow("", self.status)
    columns.addWidget(self.editor, 1)
    self.body.addLayout(columns, 1)
    self.body.addWidget(
        hint("金鑰以 Windows 帳號加密後存在 config.json，只有這台電腦的你能解開。")
    )

    for field in (self.name, self.base_url, self.key, self.extra):
      field.editingFinished.connect(self._save_form)
    self.model.lineEdit().editingFinished.connect(self._save_form)
    self.model.activated.connect(self._save_form)
    self.kind.activated.connect(self._save_form)
    self._reload_list(self.config["chat_profile"])

  def _current(self):
    row = self.list.currentRow()
    profiles = self.config["profiles"]
    return profiles[row] if 0 <= row < len(profiles) else None

  def _reload_list(self, select_id=None):
    self._loading = True
    self.list.clear()
    selected = 0
    for i, profile in enumerate(self.config["profiles"]):
      self.list.addItem(profile["name"])
      if profile["id"] == select_id:
        selected = i
    self._loading = False
    if self.config["profiles"]:
      self.list.setCurrentRow(selected)
    else:
      self._load_form()
    self._reload_usage()

  def _reload_usage(self):
    profiles = self.config["profiles"]
    self.chat_combo.clear()
    self.vision_combo.clear()
    if not self.config.chat_profile():
      self.chat_combo.addItem("請選擇", "")
    self.vision_combo.addItem("不使用（關閉看螢幕與陪玩）", "")
    self.vision_combo.addItem("與聊天相同（模型要看得懂圖片）", "same")
    for profile in profiles:
      label = f"{profile['name']} · {profile['model'] or '未選模型'}"
      self.chat_combo.addItem(label, profile["id"])
      if not is_builtin(profile):  # 內建大腦看不懂圖片
        self.vision_combo.addItem(label, profile["id"])
    self.chat_combo.setCurrentIndex(
        max(0, self.chat_combo.findData(self.config["chat_profile"]))
    )
    self.vision_combo.setCurrentIndex(
        max(0, self.vision_combo.findData(self.config["vision_profile"]))
    )
    self._update_vision_note()

  def _update_vision_note(self):
    vision = self.config.vision_profile()
    if not vision:
      note = "桌寵不會擷取你的螢幕。"
    elif is_local(vision["base_url"]):
      note = "截圖只會交給這台電腦上的模型，不會傳到網路。"
    else:
      note = f"注意：看螢幕時，截圖會傳送到「{vision['name']}」的伺服器。"
    self.vision_note.setText(note)

  def _save_usage(self):
    self.config["chat_profile"] = self.chat_combo.currentData() or ""
    self.config["vision_profile"] = self.vision_combo.currentData() or ""
    self.brain.save_soon()
    self._update_vision_note()
    self.brain_card.refresh()
    self.brain.warm_up()

  def _load_form(self, _=None):
    if self._loading:
      return
    profile = self._current()
    self.editor.setEnabled(profile is not None)
    self.remove_button.setEnabled(profile is not None)
    set_status(self.status, "", "busy")
    self._loading = True
    profile = profile or {}
    self.name.setText(profile.get("name", ""))
    self.kind.setCurrentIndex(max(0, self.kind.findData(profile.get("kind"))))
    self.base_url.setText(profile.get("base_url", ""))
    self.model.clear()
    self.model.setEditText(profile.get("model", ""))
    extra = profile.get("extra")
    self.extra.setText(json.dumps(extra, ensure_ascii=False) if extra else "")
    self._show_key_state(profile)
    self.get_key.setVisible(self._key_url(profile) != "")
    editable = not is_builtin(profile)
    for field in (self.name, self.kind, self.base_url, self.key, self.model, self.fetch_button, self.extra):
      field.setEnabled(editable)
    self._loading = False

  def _show_key_state(self, profile):
    self.key.clear()
    stored = profile.get("api_key", "")
    readable = bool(decrypt_key(stored))
    self.forget_key.setEnabled(bool(stored))
    if readable:
      text = "已儲存，輸入新的金鑰即可取代"
    elif stored:
      text = "無法解密（可能換過電腦），請重新輸入"
    elif is_local(profile.get("base_url", "")):
      text = "本機服務不需要金鑰"
    else:
      text = "貼上你的 API 金鑰"
    self.key.setPlaceholderText(text)

  def _key_url(self, profile) -> str:
    return PROVIDERS.get(profile.get("provider"), {}).get("key_url", "")

  def _open_key_page(self):
    QDesktopServices.openUrl(QUrl(self._key_url(self._current() or {})))

  def start_with_free_key(self):
    """用 Groq 聊天：準備好服務，沒有金鑰時只差貼上金鑰。"""
    ready = next((p for p in self.config["profiles"] if p.get("provider") == "groq"), None)
    if ready:
      self._reload_list(ready["id"])
    else:
      ready = self._add_profile("groq")
    if ready["api_key"]:
      self._use_for_chat(ready)
    else:
      self._awaiting_key = ready["id"]  # 貼上金鑰才切換，原本能用的大腦不會中斷
      set_status(self.status, "按「取得金鑰」註冊並建立金鑰，貼到上面就會改用 Groq。免費額度依 Groq 規定而定。", "busy")
    self.key.setFocus()
    QTimer.singleShot(100, lambda: self.window().show_widget(self.status))

  def _use_for_chat(self, profile):
    self._awaiting_key = ""
    self.chat_combo.setCurrentIndex(self.chat_combo.findData(profile["id"]))
    self._save_usage()
    set_status(self.status, f"聊天已改用「{profile['name']}」。可以按「測試連線」確認。", "good")

  def _save_form(self, _=None) -> bool:
    profile = self._current()
    if self._loading or profile is None:
      return False
    if is_builtin(profile):
      return True
    ok = True
    raw_extra = self.extra.text().strip()
    try:
      extra = json.loads(raw_extra) if raw_extra else {}
      if not isinstance(extra, dict):
        raise ValueError
      profile["extra"] = extra
    except ValueError:
      set_status(self.status, '額外參數不是有效的 JSON 物件，例如 {"top_p": 0.9}', "bad")
      ok = False
    profile["name"] = self.name.text().strip() or "未命名"
    profile["kind"] = self.kind.currentData()
    profile["base_url"] = self.base_url.text().strip()
    profile["model"] = self.model.currentText().strip()
    new_key = self.key.text().strip()
    if new_key:
      profile["api_key"] = encrypt_key(new_key)
      self._show_key_state(profile)
    self.list.currentItem().setText(profile["name"])
    self._reload_usage()
    self.brain.save_soon()
    if new_key and self._awaiting_key == profile["id"]:
      self._use_for_chat(profile)
    if ok and profile["base_url"].startswith("http://") and not is_local(profile["base_url"]):
      set_status(self.status, "這個網址沒有加密（http），金鑰與對話可能被攔截", "bad")
    return ok

  def _forget_key(self):
    profile = self._current()
    if profile:
      profile["api_key"] = ""
      self._show_key_state(profile)
      self.brain.save_soon()

  def _add_profile(self, provider) -> dict:
    profile = new_profile(provider)
    self.config["profiles"].append(profile)
    if not self.config.chat_profile():
      self.config["chat_profile"] = profile["id"]
    self.brain.save_soon()
    self._reload_list(profile["id"])
    (self.base_url if provider == "custom" else self.key).setFocus()
    return profile

  def _remove_profile(self):
    profile = self._current()
    if not profile:
      return
    detail = "嗎？下載的模型會保留" if is_builtin(profile) else "和它的金鑰嗎？"
    answer = QMessageBox.question(self, "刪除服務", f"確定要刪除「{profile['name']}」{detail}")
    if answer != QMessageBox.StandardButton.Yes:
      return
    self.config["profiles"].remove(profile)
    for key in ("chat_profile", "vision_profile"):
      if self.config[key] == profile["id"]:
        self.config[key] = ""
    self.brain.save_soon()
    self._reload_list()

  def _run(self, busy_text, function, on_done):
    if not self._save_form():
      return
    profile = dict(self._current())
    set_status(self.status, busy_text, "busy")
    self.test_button.setEnabled(False)
    self.fetch_button.setEnabled(False)
    task = TaskWorker(lambda: function(profile))
    self._tasks.add(task)

    def still_here():
      current = self._current()
      return current is not None and current["id"] == profile["id"]

    def finished():
      self._tasks.discard(task)
      self.test_button.setEnabled(True)
      self.fetch_button.setEnabled(True)

    task.succeeded.connect(lambda result: still_here() and on_done(result))
    task.failed.connect(
        lambda message: still_here() and set_status(self.status, message, "bad")
    )
    task.finished.connect(finished)
    task.start()

  def _fetch_models(self):
    def done(models):
      text = self.model.currentText()
      self.model.clear()
      self.model.addItems(models)
      self.model.setEditText(text)
      set_status(self.status, f"找到 {len(models)} 個模型，請從選單挑選", "good")
      self.model.showPopup()

    self._run("正在取得模型列表...", lambda p: LLMClient(p).list_models(), done)

  def _test(self):
    def check(profile):
      started = time.monotonic()
      reply = LLMClient(profile).chat(
          "你是連線測試助理，請用繁體中文簡短回覆。",
          [{"role": "user", "content": "請打一聲招呼，10 個字以內。"}],
          max_tokens=60,
      )
      return reply.strip(), time.monotonic() - started

    def done(result):
      reply, seconds = result
      set_status(self.status, f"連線成功（{seconds:.1f} 秒）：{reply[:80]}", "good")

    self._run("正在測試...", check, done)


class BrainCard(QWidget):
  """內建大腦的下載、切換與刪除。下載由 Brain 進行，關掉面板也會繼續。"""

  def __init__(self, brain: Brain):
    super().__init__()
    self.brain = brain
    self._message = ("", "busy")
    layout = QVBoxLayout(self)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(8)
    layout.addWidget(section("內建大腦"))
    layout.addWidget(
        hint("不用金鑰、不用註冊。下載一次之後就在你的電腦上執行，對話不會傳到網路，也不用付費。")
    )
    row = QHBoxLayout()
    row.setSpacing(8)
    self.models = QComboBox()
    for key, model in local_ai.MODELS.items():
      self.models.addItem(model.label, key)
    self.models.currentIndexChanged.connect(self._on_model)
    self.main = QPushButton(objectName="primary")
    self.main.clicked.connect(self._on_main)
    self.remove = QPushButton("刪除檔案")
    self.remove.clicked.connect(self._remove)
    row.addWidget(self.models, 1)
    row.addWidget(self.main)
    row.addWidget(self.remove)
    layout.addLayout(row)
    self.note = hint("")
    layout.addWidget(self.note)
    self.gpu = QCheckBox("有合適的獨立顯示卡時使用顯示卡")
    self.gpu.setToolTip("會佔用約 4 GB 顯示卡記憶體。玩遊戲會卡的話可以關掉，改用處理器")
    self.gpu.setChecked(brain.config["builtin_gpu"])
    self.gpu.toggled.connect(brain.set_brain_gpu)
    layout.addWidget(self.gpu)
    self.bar = QProgressBar(textVisible=False)
    self.bar.setRange(0, 1000)
    layout.addWidget(self.bar)
    self.status = QLabel()
    self.status.setWordWrap(True)
    layout.addWidget(self.status)
    brain.brain_changed.connect(self.refresh)
    current = brain.config.chat_profile()
    self.select(current["model"] if is_builtin(current) else local_ai.recommended())
    self.refresh()

  def select(self, model: str):
    self.models.setCurrentIndex(max(0, self.models.findData(model)))

  def _on_model(self, _=None):
    self._message = ("", "busy")
    self.refresh()

  def _in_use(self, model: str) -> bool:
    profile = self.brain.config.chat_profile()
    return is_builtin(profile) and profile["model"] == model and local_ai.installed(model)

  def refresh(self):
    model = self.models.currentData()
    downloading = self.brain.brain_download is not None
    ready = local_ai.installed(model)
    in_use = self._in_use(model)
    if downloading:
      text = "取消下載"
    elif in_use:
      text = "使用中"
    elif ready:
      text = "使用這個"
    else:
      text = f"下載並使用（{max(0.1, local_ai.download_size(model) / 1e9):.1f} GB）"
    self.main.setText(text)
    self.main.setEnabled(downloading or not in_use)
    self.models.setEnabled(not downloading)
    self.remove.setVisible(ready and not downloading)
    self.bar.setVisible(downloading)
    self.note.setText(local_ai.MODELS[model].note)
    set_status(self.status, *self._message)
    self.status.setVisible(bool(self._message[0]))

  def _show(self, text: str, state: str):
    self._message = (text, state)
    self.refresh()

  def _on_main(self):
    download = self.brain.brain_download
    model = self.models.currentData()
    if download:
      download.cancel()
      local_ai.clear_download_request()  # 自己取消的，下次啟動就不要再自動下載
      self._show("正在停止...", "busy")
    elif local_ai.installed(model):
      self.brain.use_brain(model)
      self._show("已經改用內建大腦，第一次載入需要一點時間。", "good")
    else:
      self.start_download(model)

  def start_download(self, model: str):
    if self.brain.brain_download:
      return
    self.select(model)
    self.bar.setValue(0)
    self.brain.install_brain(model)
    download = self.brain.brain_download
    download.progress.connect(self._on_progress)
    download.failed.connect(lambda text: self._show(text, "bad"))
    download.cancelled.connect(lambda: self._show("已暫停，再按一次下載會從這裡繼續。", "busy"))
    download.succeeded.connect(lambda: self._show("下載完成，可以開始聊天了。第一次載入需要一點時間。", "good"))
    self._started = None
    self._show("正在連線...可以關掉這個視窗，會繼續在背景下載。", "busy")

  def _on_progress(self, done, total):
    now = time.monotonic()
    if self._started is None:
      self._started = (now, done)
    self.bar.setValue(int(done * 1000 / total))
    if done >= total:
      text = "正在檢查檔案..."
    else:
      text = f"已下載 {done / 1e9:.2f}／{total / 1e9:.2f} GB"
      speed = (done - self._started[1]) / max(0.1, now - self._started[0])
      if now - self._started[0] > 3 and speed > 0:
        left = (total - done) / speed
        text += f"，大約還要 {left / 60:.0f} 分鐘" if left > 90 else "，快好了"
    self._message = (text, "busy")
    set_status(self.status, *self._message)

  def _remove(self):
    model = self.models.currentData()
    size = local_ai.MODELS[model].file.size / 1e9
    answer = QMessageBox.question(
        self, "刪除內建大腦", f"要刪除這個模型嗎？會空出 {size:.1f} GB，之後要用得重新下載。"
    )
    if answer == QMessageBox.StandardButton.Yes:
      try:
        self.brain.remove_brain(model)
        self._show("已刪除。", "good")
      except OSError:
        self._show("刪除失敗，檔案可能正在使用中，請稍後再試。", "bad")


class WelcomeDialog(QDialog):
  """第一次啟動：三種讓桌寵開口說話的方式。"""

  def __init__(self, parent=None):
    super().__init__(parent, objectName="panel")
    self.setWindowTitle(f"歡迎使用{APP_NAME}")
    self.setStyleSheet(PANEL_STYLE)
    self.setFixedWidth(500)
    self.choice = ""
    layout = QVBoxLayout(self)
    layout.setContentsMargins(26, 22, 26, 20)
    layout.setSpacing(9)
    header = QHBoxLayout()
    header.setSpacing(15)
    header.addWidget(app_logo(58))
    intro = QVBoxLayout()
    intro.addWidget(QLabel(f"歡迎使用{APP_NAME}", objectName="title"))
    intro.addWidget(hint("選擇聊天方式，之後可以在「API 連線」更換。"))
    header.addLayout(intro, 1)
    layout.addLayout(header)
    layout.addWidget(divider())
    model = local_ai.MODELS[local_ai.recommended()]
    size = local_ai.download_size(local_ai.recommended()) / 1e9
    ready = local_ai.installed(local_ai.recommended())
    for choice, title, detail in (
        ("builtin", "使用內建大腦（建議）" if ready else "下載內建大腦（建議）",
         ("可直接離線聊天。" if ready else f"下載 {size:.1f} GB 後可離線聊天。")
         + f"免費免註冊，建議 {model.memory} GB 記憶體。"),
        ("key", "用 Groq 聊天（貼上免費金鑰）",
         "到 Groq 註冊並複製金鑰。對話會傳到 Groq，免費額度依服務規定而定。"),
        ("own", "我已經有 Ollama 或 API",
         "自己填寫服務網址、金鑰和模型。"),
    ):
      layout.addSpacing(4)
      button = QPushButton(title, objectName="primary" if choice == "builtin" else "")
      button.setMinimumHeight(38)
      button.clicked.connect(lambda _, c=choice: self._choose(c))
      layout.addWidget(button)
      layout.addWidget(hint(detail))
    layout.addWidget(hint("初次使用預設只顯示文字。開啟「語音」朗讀後，回覆文字會傳到配音服務。"))
    later = QPushButton("之後再說")
    later.clicked.connect(self.reject)
    row = QHBoxLayout()
    row.addStretch()
    row.addWidget(later)
    layout.addSpacing(6)
    layout.addLayout(row)

  def _choose(self, choice):
    self.choice = choice
    self.accept()


# ----------------- 角色與人設 -----------------
class PersonaPage(Page):
  title = "角色人設"

  def __init__(self, brain):
    super().__init__(brain)
    self._loading = False
    self._folder, self._card = "", {}
    self.owner = hint("")
    self.body.addWidget(self.owner)
    load, save = QPushButton("匯入角色卡"), QPushButton("匯出角色卡")
    reset = QPushButton(f"套用「{DEFAULT_CARD['name']}」的設定")
    load.clicked.connect(self._import)
    save.clicked.connect(self._export)
    reset.clicked.connect(self._reset)
    self.body.addLayout(button_row(load, save, reset))
    self.status = QLabel("", objectName="status")
    self.status.setWordWrap(True)
    self.body.addWidget(self.status)

    self.name = QLineEdit(maxLength=30)
    self.name.textEdited.connect(self._changed)
    self.form().addRow("名字", self.name)
    self.fields = {}
    for key, (label, example) in FIELDS.items():
      self.body.addWidget(section(label))
      self.fields[key] = self._box(example, 120)
    self.length = hint("")
    self.body.addWidget(self.length)

    self.body.addWidget(section("你和他的關係"))
    self.body.addWidget(hint("選一種關係會帶入寫好的內容，可以直接用，也可以改成你要的樣子。"))
    self.kind = QComboBox()
    for key, (label, _) in RELATIONS.items():
      self.kind.addItem(label, key)
    self.kind.currentIndexChanged.connect(self._pick_relation)
    self.body.addWidget(self.kind)
    self.relation_text = self._box("留空就照人設寫的相處", 130, self._relation_edited)
    self.relation_note = hint("")
    self.body.addWidget(self.relation_note)
    restore = QPushButton("還原成範本")
    restore.clicked.connect(lambda: self.relation_text.setPlainText(RELATIONS[self.kind.currentData()][1]))
    self.body.addLayout(button_row(restore))

    self.body.addWidget(section("不同關係階段的態度"))
    self.body.addWidget(hint("好感度到了哪個階段，就用那一段的態度說話。留空會用通用的。"))
    self.stage = QComboBox()
    self.stage.addItems(STAGES)
    self.stage.currentIndexChanged.connect(self._show_parts)
    self.body.addWidget(self.stage)
    self.stage_text = self._box("這個階段的他怎麼對待你", 70)

    self.body.addWidget(section("即時短句"))
    self.body.addWidget(hint("這些情況會直接說，不經過 AI。每行一句，隨機挑一句。留空會用通用的。"))
    self.line = QComboBox()
    for key, label in LINES.items():
      self.line.addItem(label, key)
    self.line.currentIndexChanged.connect(self._show_parts)
    self.body.addWidget(self.line)
    self.line_text = self._box("每行一句", 90)

    self.body.addWidget(section("回覆方式（所有角色共用）"))
    form = self.form()
    form.addRow(
        "回覆長度上限",
        self.spin(self.config["reply_tokens"], 50, 4000, " tokens", self.bind("", "reply_tokens")),
    )
    temperature = QDoubleSpinBox(minimum=0.0, maximum=2.0, singleStep=0.1, decimals=1)
    temperature.setValue(float(self.config["temperature"]))
    temperature.setToolTip("越高越活潑多變，越低越穩定。Claude 不使用這個設定。")
    temperature.valueChanged.connect(
        lambda value: self.bind("", "temperature")(round(value, 1))
    )
    form.addRow("創意程度", temperature)
    form.addRow(
        "記得最近幾輪對話",
        self.spin(self.config["history_turns"], 1, 50, " 輪", self.bind("", "history_turns")),
    )
    brain.character_changed.connect(self.refresh)

  def _box(self, example, height, changed=None):
    box = QTextEdit(acceptRichText=False, placeholderText=example)
    box.setFixedHeight(height)
    box.textChanged.connect(changed or self._changed)
    self.body.addWidget(box)
    return box

  def _show_relation(self):
    loading, self._loading = self._loading, True
    folder = self.brain.folder
    relation, can_love = self.config.relation(folder), self.config.can_choose(folder, "lover")
    self.kind.model().item(self.kind.findData("lover")).setEnabled(can_love)
    self.kind.setCurrentIndex(self.kind.findData(relation["kind"]))
    self._fill(self.relation_text, relation["text"] or RELATIONS[relation["kind"]][1])
    note = ""
    if relation["kind"] == "lover" and not can_love:
      note = "這個角色的基本資料沒有寫明滿 18 歲，「戀人」暫時不會生效。"
    elif folder == BUILTIN:
      note = f"{DEFAULT_CARD['name']}是未成年角色，只有家人和朋友的相處。想要戀人關係，請匯入或建立自己的成年角色。"
    elif not can_love:
      note = "「戀人」只能給成年角色：在上面的「基本資料」寫明年齡（滿 18 歲），就可以選。"
    self.relation_note.setText(note)
    self.relation_note.setVisible(bool(note))
    self._loading = loading

  def _pick_relation(self):
    if self._loading:
      return
    kind = self.kind.currentData()
    self.config.set_relation(self.brain.folder, kind, "")
    self.brain.save_soon()
    self._show_relation()
    self._show_length()

  def _relation_edited(self):
    if self._loading:
      return
    self.config.set_relation(self.brain.folder, self.kind.currentData(), self.relation_text.toPlainText())
    self.brain.save_soon()
    self._show_length()

  def refresh(self):
    self._loading = True
    self.owner.setText(
        f"正在編輯「{self.brain.character_name}」的人設，每個角色各自獨立。"
        "不用每格都填，下一句對話就會生效。"
    )
    if self._folder != self.brain.folder:
      set_status(self.status, "", "")
    self._folder = self.brain.folder
    self._card = card = self.config.card(self._folder)
    self.name.setPlaceholderText(self.brain.character_name)
    self._fill(self.name, card["name"])
    for key, box in self.fields.items():
      self._fill(box, card[key])
    self._show_parts()
    self._show_relation()
    self._loading = False

  @staticmethod
  def _fill(box, text):
    """內容相同時不重設，才不會移動正在打字的游標。"""
    is_line = isinstance(box, QLineEdit)
    if (box.text() if is_line else box.toPlainText()).strip() != text:
      box.setText(text) if is_line else box.setPlainText(text)

  def _show_parts(self):
    loading, self._loading = self._loading, True
    self._fill(self.stage_text, self._card["stages"][self.stage.currentText()])
    self._fill(self.line_text, "\n".join(self._card["lines"][self.line.currentData()]))
    self._loading = loading
    self._show_length()

  def _show_length(self):
    size = len(self.config.persona(self.brain.folder))
    note = "，偏長，本機模型可能會變慢或忘記前面的對話" if size > 2000 else ""
    self.length.setText(f"目前的設定約 {size} 字{note}。")

  def _changed(self):
    if self._loading:
      return
    self._card["name"] = self.name.text()
    for key, box in self.fields.items():
      self._card[key] = box.toPlainText()
    self._card["stages"][self.stage.currentText()] = self.stage_text.toPlainText()
    self._card["lines"][self.line.currentData()] = self.line_text.toPlainText().splitlines()
    self._store()

  def _store(self):
    self.config.set_card(self.brain.folder, self._card)
    self.brain.save_soon()
    self._show_length()
    self._show_relation()  # 年齡改了，能選的關係也會變

  def _replace(self, card, done):
    self._card = card
    self._store()
    self.refresh()
    set_status(self.status, done, "good")

  def _confirm(self, name) -> bool:
    answer = QMessageBox.question(
        self,
        "取代角色設定",
        f"「{self.brain.character_name}」的名字和設定會換成「{name}」，現在的內容會被取代。"
        "想保留的話請先匯出。確定嗎？\n\n外觀、聲音、記憶和日記不會變。",
    )
    return answer == QMessageBox.StandardButton.Yes

  def _reset(self):
    card = clean_card(DEFAULT_CARD)
    if self._confirm(card["name"]):
      self._replace(card, f"已套用「{card['name']}」的設定。")

  def _import(self):
    path, _ = QFileDialog.getOpenFileName(self, "選擇角色卡", "", "角色卡 (*.json)")
    if not path:
      return
    try:
      with open(path, "rb") as f:
        card = from_file(f.read(FILE_LIMIT + 1))
    except (OSError, ValueError) as e:
      set_status(self.status, f"匯入失敗：{e}", "bad")
      return
    name = card["name"] or "檔案裡的角色"
    if self._confirm(name):
      self._replace(card, f"已匯入「{name}」。")

  def _export(self):
    card = {**self.config.card(self.brain.folder), "name": self.brain.character_name}
    filename = re.sub(r'[\\/:*?"<>|]', "_", card["name"])
    path, _ = QFileDialog.getSaveFileName(
        self, "匯出角色卡", f"{filename}.json", "角色卡 (*.json)"
    )
    if not path:
      return
    try:
      write_json(path, to_file(card))
    except OSError as e:
      set_status(self.status, f"匯出失敗：{e}", "bad")
      return
    set_status(self.status, "已匯出。裡面只有角色設定，沒有記憶、日記和金鑰。", "good")


# ----------------- 外觀 -----------------
class LookPage(Page):
  title = "外觀與啟動"

  def __init__(self, brain, reset_position, apply_hotkey):
    super().__init__(brain)
    look = self.config["appearance"]
    changed = brain.appearance_changed.emit
    form = self.form()
    form.addRow(
        "大小", self.slider(look["size"], 60, 250, "%", self.bind("appearance", "size", changed))
    )
    form.addRow(
        "不透明度",
        self.slider(look["opacity"], 30, 100, "%", self.bind("appearance", "opacity", changed)),
    )
    fps = QComboBox()
    for value, label in ((15, "15（最省電）"), (30, "30（建議）"), (60, "60（最流暢）")):
      fps.addItem(label, value)
    fps.setCurrentIndex(max(0, fps.findData(look["fps"])))
    fps.activated.connect(
        lambda: self.bind("appearance", "fps", changed)(fps.currentData())
    )
    form.addRow("每秒畫面數", fps)
    self.body.addWidget(
        self.checkbox("永遠顯示在最上層", look["on_top"], self.bind("appearance", "on_top", changed))
    )
    self.body.addWidget(
        self.checkbox(
            "滑鼠移開時隱藏按鈕與輸入列",
            look["auto_hide_controls"],
            self.bind("appearance", "auto_hide_controls", changed),
        )
    )
    reset = QPushButton("移回右下角")
    reset.clicked.connect(reset_position)
    self.body.addLayout(button_row(reset))

    self.body.addWidget(section("快捷鍵"))
    self.body.addWidget(hint("在任何程式裡都能用，包括全螢幕的遊戲（少數遊戲會擋住快捷鍵）。"))
    self._apply_hotkey = apply_hotkey
    self._keys, self._hotkey_status = {}, {}
    form = self.form()
    for name, label in HOTKEY_LABELS:
      hotkey = self.config[name]
      enabled = QCheckBox(label, checked=hotkey["enabled"])
      enabled.toggled.connect(self.bind(name, "enabled", lambda name=name: self.update_hotkey(name)))
      keys = QKeySequenceEdit(QKeySequence(hotkey["keys"]))
      keys.setMaximumSequenceLength(1)
      keys.editingFinished.connect(lambda name=name: self._set_keys(name))
      form.addRow(enabled, keys)
      self._keys[name] = keys
      self._hotkey_status[name] = QLabel(wordWrap=True, visible=False)
      form.addRow(self._hotkey_status[name])

    self.body.addWidget(section("啟動"))
    self.autostart = QCheckBox("開機時自動啟動桌寵")
    self.autostart.clicked.connect(self._set_autostart)
    self.body.addWidget(self.autostart)
    self.autostart_status = QLabel()
    self.body.addWidget(self.autostart_status)

    self.body.addWidget(section("新版本"))
    self.body.addWidget(self.checkbox("有新版本時提醒我", self.config["updates"]["enabled"], self.bind("updates", "enabled")))
    self.body.addWidget(hint("打開程式時會到 GitHub 查一次版本號，不會傳送你的資料，也不會自動下載或安裝。"))
    self.check = QPushButton("現在檢查")
    self.check.clicked.connect(self._check_update)
    self.download = QPushButton("打開下載頁", objectName="primary")
    self.download.clicked.connect(open_download_page)
    self.body.addLayout(button_row(self.check, self.download))
    self.update_status = QLabel()
    self.body.addWidget(self.update_status)
    brain.update_found.connect(self._on_update)
    self._on_update(brain.new_version)
    set_status(self.update_status, "", "good")
    self.body.addStretch()

  def refresh(self):
    self.autostart.setChecked(autostart_enabled())

  def _check_update(self):
    self.check.setEnabled(False)
    set_status(self.update_status, "正在檢查...", "busy")
    worker = self.brain.find_update()
    worker.failed.connect(lambda text: set_status(self.update_status, text, "bad"))
    worker.finished.connect(lambda: self.check.setEnabled(True))

  def _on_update(self, version):
    self.download.setVisible(bool(version))
    text = f"有新版本 v{version}，你現在用的是 v{VERSION}。" if version else f"v{VERSION} 已經是最新版。"
    set_status(self.update_status, text, "good")

  def _set_keys(self, name: str):
    self.config[name]["keys"] = self._keys[name].keySequence().toString()
    self.brain.save_soon()
    self.update_hotkeys()  # 換掉的組合可能讓另一個快捷鍵能用了

  def update_hotkey(self, name: str):
    ok = self._apply_hotkey(name)
    label = self._hotkey_status[name]
    label.setVisible(not ok)
    set_status(label, "" if ok else "這個組合不能用，請換一個（要包含 Ctrl、Alt 或 Win，且沒被其他程式或另一個快捷鍵占用）", "bad")

  def update_hotkeys(self):
    for name in self._keys:
      self.update_hotkey(name)

  def fix_hotkeys(self) -> list:
    """啟動時快捷鍵被別的程式占走，就換成一組沒人用的，回傳要告訴主人的話。"""
    moved = []
    for name, label in HOTKEY_LABELS:
      hotkey = self.config[name]
      if not hotkey["enabled"] or self._apply_hotkey(name):
        continue
      old = hotkey["keys"]
      for spare in HOTKEY_SPARES[name]:
        hotkey["keys"] = spare
        if self._apply_hotkey(name):
          self._keys[name].setKeySequence(QKeySequence(spare))
          moved.append(f"「{label}」的 {old} 被別的程式占用了，我改成 {spare}")
          break
      else:
        hotkey["keys"] = old  # 備用的也都不能用，保留原本的，讓主人自己換
        self._apply_hotkey(name)
    if moved:
      self.brain.save_soon()
    return moved

  def _set_autostart(self, enabled):
    try:
      set_autostart(enabled)
      set_status(self.autostart_status, "", "good")
    except OSError as e:
      set_status(self.autostart_status, f"設定失敗：{e.strerror or e}", "bad")
    self.refresh()


# ----------------- Live2D 角色 -----------------
class CharacterPage(Page):
  title = "Live2D 角色"

  def __init__(self, brain):
    super().__init__(brain)
    self._loading = False
    self._task = None
    self._data = None
    self._unverified = None  # 剛匯入、還沒確認能不能顯示的角色
    self.setAcceptDrops(True)
    self.body.addWidget(
        hint("匯入你自己的 Live2D 模型（Cubism 3 以上），也可以把資料夾或 ZIP 直接拖進這一頁。")
    )

    columns = QHBoxLayout()
    columns.setSpacing(18)
    left = QVBoxLayout()
    self.list = QListWidget(objectName="list")
    self.list.setFixedWidth(200)
    self.list.currentItemChanged.connect(self._select)
    self.import_button = QPushButton("匯入角色", objectName="primary")
    menu = QMenu(self.import_button)
    menu.setStyleSheet(MENU_STYLE)
    menu.addAction("從資料夾...", self._import_folder)
    menu.addAction("從 ZIP 檔...", self._import_zip)
    self.import_button.setMenu(menu)
    self.remove_button = QPushButton("刪除")
    self.remove_button.clicked.connect(self._remove)
    left.addWidget(self.list, 1)
    left.addLayout(button_row(self.import_button, self.remove_button))
    columns.addLayout(left)

    self.editor = QWidget()
    right = QVBoxLayout(self.editor)
    right.setContentsMargins(0, 0, 0, 0)
    right.setSpacing(9)
    form = self._form(right)
    self.name = QLineEdit()
    self.name.editingFinished.connect(self._rename)
    form.addRow("名稱", self.name)

    right.addWidget(section("構圖"))
    form = self._form(right)
    self.bars = {}
    for key, label, low, high in (
        ("zoom", "縮放", 40, 400),
        ("x", "左右", -100, 100),
        ("y", "上下", -100, 200),
    ):
      box = self.slider(DEFAULT_VIEW[key], low, high, "%", lambda v, k=key: self._set_view(k, v))
      self.bars[key] = box.findChild(QSlider)
      form.addRow(label, box)

    right.addWidget(section("情緒對應"))
    form = self._form(right)
    self.moods = {}
    for mood, label in MOODS.items():
      combo = QComboBox()
      combo.activated.connect(lambda _, m=mood: self._set_mood(m))
      preview = QPushButton("試看")
      preview.clicked.connect(lambda _, m=mood: self._preview(m))
      row = QHBoxLayout()
      row.addWidget(combo, 1)
      row.addWidget(preview)
      self.moods[mood] = (combo, preview)
      form.addRow(label, row)
    reset = QPushButton("還原名稱、構圖與情緒")
    reset.clicked.connect(self._reset)
    right.addLayout(button_row(reset))
    right.addStretch()
    columns.addWidget(self.editor, 1)
    self.body.addLayout(columns, 1)

    self.status = QLabel()
    self.status.setWordWrap(True)
    self.status.setTextFormat(Qt.TextFormat.PlainText)
    self.body.addWidget(self.status)
    brain.model_loaded.connect(self._on_loaded)
    brain.model_failed.connect(self._on_failed)

  @staticmethod
  def _form(parent) -> QFormLayout:
    form = QFormLayout()
    form.setHorizontalSpacing(14)
    form.setVerticalSpacing(7)
    parent.addLayout(form)
    return form

  # ----------------- 清單 -----------------
  @property
  def _current(self) -> str:
    return self.brain.folder

  def _custom(self, create: bool = False) -> dict:
    return self.config.character(self._current, create)

  def refresh(self):
    self._loading = True
    self.list.clear()
    for folder, name in list_characters().items():
      item = QListWidgetItem(self.config.character(folder).get("name") or name)
      item.setData(Qt.ItemDataRole.UserRole, folder)
      self.list.addItem(item)
      if folder == self._current:
        self.list.setCurrentItem(item)
    self._loading = False
    self._load_editor()

  def _select(self, item, _=None):
    if self._loading or item is None:
      return
    set_status(self.status, "", "busy")
    self.brain.select_character(item.data(Qt.ItemDataRole.UserRole))
    self._load_editor()

  def _on_loaded(self):
    if self._unverified == self._current:
      self._unverified = None

  def _on_failed(self, message):
    folder, self._unverified = self._unverified, None
    if folder and folder != self._current:
      # 檔案齊全但顯示不出來：撤銷匯入，否則壞掉的角色會一直留在清單
      if self._trash(folder):
        message = "匯入失敗：這個模型無法顯示，可能已損壞或版本不支援"
    self.refresh()
    set_status(self.status, message, "bad")

  def _load_editor(self):
    item = self.list.currentItem()
    self._data = None
    if item:
      try:
        self._data = build_model(self._current)
      except (ModelError, OSError, ValueError, KeyError, TypeError, AttributeError):
        pass  # 載入失敗的訊息由桌寵視窗統一回報
    self.editor.setEnabled(self._data is not None)
    self.remove_button.setEnabled(item is not None and self._current != BUILTIN)
    if self._data is None:
      return
    data = customize(self._data, self._custom())
    self._loading = True
    builtin = self._current == BUILTIN  # 內建角色的表情是程式畫的，不需要對應
    self.name.setText(item.text())
    for key, bar in self.bars.items():
      bar.setValue(int(data["view"][key]))
    for mood, (combo, preview) in self.moods.items():
      combo.clear()
      fallback = "隨機動作" if self._data["motionGroups"] else "不使用"
      combo.addItem("內建表情" if builtin else fallback, "")
      combo.setEnabled(not builtin)
      for name in self._data["expressions"]:
        combo.addItem(f"表情 · {name}", f"exp:{name}")
      for name in self._data["motionGroups"]:
        combo.addItem(f"動作 · {name}", f"motion:{name}")
      combo.setCurrentIndex(max(0, combo.findData(data["moods"].get(mood, ""))))
      preview.setEnabled(bool(combo.currentData()))
    self._loading = False

  # ----------------- 調整 -----------------
  def _changed(self):
    self.brain.save_soon()
    self.brain.appearance_changed.emit()

  def _rename(self):
    item, name = self.list.currentItem(), self.name.text().strip()
    if self._data is None or item is None:
      return
    if name:
      self._custom(create=True)["name"] = name
    else:
      self._custom().pop("name", None)
      name = list_characters()[self._current]
      self.name.setText(name)
    item.setText(name)
    self.brain.save_soon()

  def _set_view(self, key, value):
    if not self._loading:
      self._custom(create=True).setdefault("view", {})[key] = value
      self._changed()

  def _set_mood(self, mood):
    combo, preview = self.moods[mood]
    effect = combo.currentData()
    self._custom(create=True).setdefault("moods", {})[mood] = effect
    preview.setEnabled(bool(effect))
    self._changed()
    if effect:
      self._preview(mood)

  def _preview(self, mood):
    self.brain.effect_requested.emit(self.moods[mood][0].currentData())

  def _reset(self):
    # 人設與聲音在別的頁面，這裡只還原這一頁的內容
    for key in ("name", "view", "moods"):
      self._custom().pop(key, None)
    self.refresh()
    self._changed()

  # ----------------- 匯入與刪除 -----------------
  def _import_folder(self):
    path = QFileDialog.getExistingDirectory(self, "選擇 Live2D 模型資料夾")
    if path:
      self.import_path(path)

  def _import_zip(self):
    path, _ = QFileDialog.getOpenFileName(self, "選擇 Live2D 模型 ZIP", "", "ZIP 壓縮檔 (*.zip)")
    if path:
      self.import_path(path)

  def dragEnterEvent(self, event):
    if any(url.isLocalFile() for url in event.mimeData().urls()):
      event.acceptProposedAction()

  def dropEvent(self, event):
    paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
    if paths:
      event.acceptProposedAction()
      self.import_path(paths[0])

  def import_path(self, path):
    if self._task:
      return
    set_status(self.status, "正在匯入...", "busy")
    self.import_button.setEnabled(False)

    def work():
      try:
        return import_models(path)
      except ModelError as e:
        return e

    self._task = TaskWorker(work)
    self._task.succeeded.connect(self._on_imported)
    self._task.failed.connect(lambda text: set_status(self.status, f"匯入失敗：{text}", "bad"))
    self._task.finished.connect(self._on_import_done)
    self._task.start()

  def _on_imported(self, result):
    if isinstance(result, ModelError):
      set_status(self.status, f"匯入失敗：{result}", "bad")
      return
    characters, models = self.config["characters"], list_models()
    for folder in result:
      used = {
          (characters.get(f) or {}).get("name") or name
          for f, name in models.items()
          if f != folder
      }
      name, number = models[folder], 2
      while name in used:
        name, number = f"{models[folder]} ({number})", number + 1
      if number > 2:
        characters.setdefault(folder, {})["name"] = name
    self._unverified = result[0]
    self.brain.select_character(result[0])
    self.refresh()
    count = f"{len(result)} 個角色" if len(result) > 1 else f"「{self.list.currentItem().text()}」"
    set_status(self.status, f"已匯入{count}。", "good")
    self._changed()

  def _on_import_done(self):
    self._task = None
    self.import_button.setEnabled(True)

  def _trash(self, folder) -> bool:
    # PyQt 的靜態版本會回傳 (是否成功, 回收筒路徑)
    if not QFile.moveToTrash(os.path.join(MODEL_DIR, folder))[0]:
      return False
    self.brain.forget_character(folder)
    return True

  def _remove(self):
    item = self.list.currentItem()
    if item is None or self._current == BUILTIN:
      return
    folder, name = item.data(Qt.ItemDataRole.UserRole), item.text()
    answer = QMessageBox.question(
        self, "刪除角色", f"確定要刪除「{name}」嗎？模型檔案會移到資源回收筒，"
        "他的人設、記憶和好感度會一起刪除，無法復原。"
    )
    if answer != QMessageBox.StandardButton.Yes:
      return
    if not self._trash(folder):
      set_status(self.status, "刪除失敗，檔案可能正在使用中", "bad")
      return
    self.brain.select_character(next(iter(list_characters())))
    self.refresh()
    set_status(self.status, f"已刪除「{name}」。", "good")


# ----------------- 語音 -----------------
class HearingCard(QWidget):
  """語音輸入在哪裡辨識。下載由 Brain 進行，關掉面板也會繼續。"""

  def __init__(self, brain: Brain):
    super().__init__()
    self.brain = brain
    layout = QVBoxLayout(self)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(8)
    layout.addWidget(section("語音輸入"))
    self.note = hint("")
    self.note.setOpenExternalLinks(True)
    layout.addWidget(self.note)
    self.places = QComboBox()
    self.places.addItem("Google 語音辨識（要連網）", "google")
    self.places.addItem("在這台電腦辨識（聲音不外傳）", "local")
    self.places.activated.connect(self._choose)
    self.main = QPushButton(objectName="primary")
    self.main.clicked.connect(self._on_main)
    self.remove = QPushButton("刪除檔案")
    self.remove.clicked.connect(self._remove)
    row = QHBoxLayout()
    row.setSpacing(8)
    row.addWidget(self.places, 1)
    row.addWidget(self.main)
    row.addWidget(self.remove)
    layout.addLayout(row)
    self.stays = QCheckBox("按一次麥克風就一直聽，再按一次才關")
    self.stays.setToolTip("講完一句停頓一下就會送出。10 分鐘沒說話會自動關掉，也可以說「關掉麥克風」")
    self.stays.setChecked(brain.config["mic_stays_on"])
    self.stays.toggled.connect(brain.keep_mic_on)
    layout.addWidget(self.stays)
    short = QCheckBox("用說的時候，他會回得短一點", checked=brain.config["short_spoken"])
    short.setToolTip("回一兩句就好，一來一往比較像在講話。打字聊天不受影響")
    short.toggled.connect(brain.set_short_spoken)
    layout.addWidget(short)
    self.bar = QProgressBar(textVisible=False)
    self.bar.setRange(0, 1000)
    layout.addWidget(self.bar)
    self.status = QLabel()
    self.status.setWordWrap(True)
    layout.addWidget(self.status)
    brain.hearing_changed.connect(self.refresh)
    self._show("", "good")

  def refresh(self):
    ready, downloading = hearing.installed(), self.brain.hearing_download is not None
    local = self.brain.config["listening"] == "local"
    self.places.setCurrentIndex(self.places.findData("local" if local else "google"))
    self.places.setVisible(ready or local)
    self.main.setVisible(downloading or not ready)
    self.main.setText("取消下載" if downloading else f"下載本機語音輸入（{hearing.ARCHIVE.size / 1e6:.0f} MB）")
    self.remove.setVisible(ready and not downloading)
    self.stays.setVisible(ready and local)
    self.bar.setVisible(downloading)
    if ready and local:
      text = "按桌寵的麥克風按鈕，直接說話就會送出。聲音只在這台電腦裡辨識，不會傳出去。用耳機的話，他說話時也能直接插話。"
    elif ready:
      text = "按桌寵的麥克風按鈕，說一句話就會送出，錄音會傳給 Google。改在這台電腦辨識，就能按一次一直聊。"
    else:
      text = (
          "按桌寵的麥克風按鈕，說一句話就會送出。"
          + ("本機語音輸入的檔案不見了，要重新下載才能用。" if local else "現在會把這句話的錄音傳給 Google。下載後可以改在這台電腦上辨識，按一次就能一直聊，沒有網路也能用。")
          + "裝好約佔 240 MB。模型是阿里巴巴 FunASR 的 SenseVoiceSmall，下載代表你同意"
          f"<a href='{hearing.LICENSE_URL}'>它的使用條款</a>。"
      )
    self.note.setText(text)
    self.status.setVisible(bool(self.status.text()))

  def _show(self, text: str, state: str):
    set_status(self.status, text, state)
    self.refresh()

  def _choose(self):
    self.brain.use_local_hearing(self.places.currentData() == "local")
    self._show("", "good")

  def _on_main(self):
    download = self.brain.hearing_download
    if download:
      download.cancel()
      self._show("正在停止...", "busy")
      return
    self.bar.setValue(0)
    download = self.brain.install_hearing()
    download.progress.connect(self._on_progress)
    download.failed.connect(lambda text: self._show(text, "bad"))
    download.cancelled.connect(lambda: self._show("已暫停，再按一次下載會從這裡繼續。", "busy"))
    download.succeeded.connect(lambda: self._show("裝好了，之後說的話只在這台電腦裡辨識。", "good"))
    self._show("正在連線...可以關掉這個視窗，會繼續在背景下載。", "busy")

  def _on_progress(self, done, total):
    self.bar.setValue(int(done * 1000 / total))
    text = f"已下載 {done / 1e6:.0f}／{total / 1e6:.0f} MB" if done < total else "正在檢查和解壓縮，大約半分鐘..."
    set_status(self.status, text, "busy")

  def _remove(self):
    answer = QMessageBox.question(
        self, "刪除本機語音輸入", "要刪除下載的檔案嗎？會空出約 240 MB，語音輸入會改回 Google，錄音會傳給它。"
    )
    if answer == QMessageBox.StandardButton.Yes:
      try:
        self.brain.remove_hearing()
        self._show("已刪除，語音輸入改回 Google。", "good")
      except OSError:
        self._show("刪除失敗，檔案可能正在使用中，請稍後再試。", "bad")


class VoicevoxCard(QWidget):
  """選了 VOICEVOX 的角色時顯示：有沒有裝好、一鍵下載、選資料夾、刪除，和規定的標示。"""

  def __init__(self, brain: Brain):
    super().__init__()
    self.brain = brain
    self._style = None
    layout = QVBoxLayout(self)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(8)
    self.note = QLabel(wordWrap=True, openExternalLinks=True)
    self.note.setTextFormat(Qt.TextFormat.RichText)
    layout.addWidget(self.note)
    self.main = QPushButton(objectName="primary")
    self.main.clicked.connect(self._on_main)
    self.choose = QPushButton("選擇 VOICEVOX 的資料夾...")
    self.choose.setToolTip("已經自己裝過 VOICEVOX，但放在別的地方")
    self.choose.clicked.connect(self._choose)
    self.remove = QPushButton("刪除 VOICEVOX")
    self.remove.clicked.connect(self._remove)
    layout.addLayout(button_row(self.main, self.choose, self.remove))
    self.bar = QProgressBar(textVisible=False)
    self.bar.setRange(0, 1000)
    layout.addWidget(self.bar)
    self.status = QLabel(wordWrap=True)
    layout.addWidget(self.status)
    set_status(self.status, "", "good")

  def show_for(self, style):
    self._style = style
    self.refresh()

  def refresh(self):
    downloading = self.brain.voicevox_download is not None
    chosen = self.brain.config["voicevox_folder"]
    folder = "" if downloading else voicevox.runner.folder(chosen)
    own = voicevox.installed() and not downloading
    self.main.setVisible(downloading or not folder)
    size = voicevox.download_size() / 1e9
    self.main.setText("取消下載" if downloading else f"下載並安裝 VOICEVOX（{size:.1f} GB）")
    self.choose.setVisible(not downloading and not own)
    self.remove.setVisible(own)
    self.bar.setVisible(downloading)
    if folder:
      place = f"VOICEVOX 已經可以用了，會自動啟動，不用自己打開。<br>位置：{html.escape(folder)}"
    elif downloading:
      place = "正在下載 VOICEVOX，可以關掉這個視窗，會在背景繼續。"
    else:
      place = (
          "這個聲音要用 VOICEVOX（免費的日文配音軟體）在這台電腦上配音。"
          "按下面的按鈕會從 VOICEVOX 官方下載，只留下這 5 個角色需要的檔案，裝好約佔 400 MB。念的時候約用 300～400 MB 記憶體，沒在用 5 分鐘會自動關掉。"
          f"下載代表你同意 <a href='{voicevox.TERMS_PAGE}'>VOICEVOX 的使用規約</a>。"
      )
    place += "<br>它只會說日文，每句會先請聊天用的 AI 翻成日文，所以會多等一下。"
    credit = f"<br>角色由聲優錄音授權，官方規定要標示：<b>{html.escape(voicevox.credit(self._style))}</b>" if self._style is not None else ""
    self.note.setText(place + credit)
    self.status.setVisible(bool(self.status.text()))

  def _show(self, text: str, state: str):
    set_status(self.status, text, state)
    self.refresh()

  def _on_main(self):
    download = self.brain.voicevox_download
    if download:
      download.cancel()
      self._show("正在停止...", "busy")
      return
    self.bar.setValue(0)
    download = self.brain.install_voicevox()
    download.progress.connect(self._on_progress)
    download.failed.connect(lambda text: self._show(text, "bad"))
    download.cancelled.connect(lambda: self._show("已暫停，再按一次下載會從這裡繼續。", "busy"))
    download.succeeded.connect(lambda: self._show("裝好了，按上面的「試聽」聽聽看。", "good"))
    download.finished.connect(self.refresh)
    self._show("正在連線...", "busy")

  def _on_progress(self, done, total):
    self.bar.setValue(int(done * 1000 / total))
    text = f"已下載 {done / 1e6:.0f}／{total / 1e6:.0f} MB" if done < total else "正在檢查和解壓縮，大約一兩分鐘..."
    set_status(self.status, text, "busy")
    self.status.setVisible(True)

  def _choose(self):
    start = self.brain.config["voicevox_folder"] or os.path.expanduser("~")
    folder = QFileDialog.getExistingDirectory(self, "選擇 VOICEVOX 的資料夾", start)
    if not folder:
      return
    found = voicevox.resolve(folder)
    if not found:
      self._show("這個資料夾裡沒有 VOICEVOX（找不到 vv-engine\\run.exe）", "bad")
      return
    self.brain.config["voicevox_folder"] = found
    voicevox.runner.stop()  # 下一句改用新的位置
    self.brain.save_soon()
    self._show("", "good")

  def _remove(self):
    answer = QMessageBox.question(self, "刪除 VOICEVOX", "要刪除下載的 VOICEVOX 嗎？會空出約 400 MB，選了它的角色會暫時不出聲。")
    if answer == QMessageBox.StandardButton.Yes:
      self.brain.remove_voicevox()
      self._show("已刪除。", "good")


class VoicePage(Page):
  title = "語音"

  def __init__(self, brain):
    super().__init__(brain)
    self._loading = False
    self.enabled = self.checkbox(
        "朗讀回覆", self.config["voice"]["enabled"], self._set_enabled
    )
    self.body.addWidget(self.enabled)
    self.body.addWidget(hint("朗讀會把回覆文字傳送給微軟或你選擇的配音服務。想要文字不離開電腦，可以「用錄音做音色」，選擇本機配音。"))
    form = self.form()
    form.addRow(
        "音量",
        self.slider(self.config["voice"]["volume"], 0, 100, "%", self.bind("voice", "volume")),
    )
    self.owner = section("")
    self.body.addWidget(self.owner)
    form = self.form()
    self.roles = QComboBox()
    self.roles.activated.connect(self._choose)
    form.addRow("聲音", self.roles)
    self.language = QComboBox()
    self.language.addItem("中文", "zh")
    self.language.addItem("日文（畫面還是中文）", "ja")
    self.language.activated.connect(self._set_language)
    form.addRow("說的語言", self.language)
    self.ja_roles = QComboBox()
    for role, label in JA_VOICES.items():
      self.ja_roles.addItem(label, role)
    self.ja_roles.activated.connect(lambda: self._set_voice_field("ja_role", self.ja_roles.currentData()))
    self.ja_label = QLabel("日文聲音")
    form.addRow(self.ja_label, self.ja_roles)
    self.voicevox_box = VoicevoxCard(brain)
    self.body.addWidget(self.voicevox_box)
    self.ja_note = hint(
        "選日文時，每句話會先請聊天用的 AI 翻成日文再念，會多等一下，也會多用一些 AI 服務的額度。"
        "用微軟語音時改用「日文聲音」選的聲音，音調、語速和少女感只調中文聲音。匯入的音色要本身會說日文才念得好。"
    )
    self.body.addWidget(self.ja_note)
    self.bars = {}
    for key, label, low, high, suffix in (
        ("pitch", "音調", -50, 50, " Hz"),
        ("rate", "語速", -50, 100, "%"),
        ("tone", "少女感", 0, 30, "%"),
    ):
      box = self.slider(0, low, high, suffix, lambda v, k=key: self._set(k, v))
      self.bars[key] = box.findChild(QSlider)
      form.addRow(label, box)
    preview = QPushButton("試聽")
    preview.clicked.connect(self._preview)
    self.import_button = QPushButton("匯入音色...", objectName="primary")
    self.import_button.clicked.connect(self._import)
    reset = QPushButton("恢復預設")
    reset.setToolTip("把音調、語速和少女感恢復成這個聲音的預設值")
    reset.clicked.connect(self._reset_tuning)
    self.body.addLayout(button_row(preview, reset, self.import_button))
    self.record_button = QPushButton("用錄音做音色...")
    self.record_button.setToolTip("用自己的一段錄音，在這台電腦上配音")
    self.record_button.clicked.connect(self._from_recording)
    self.remove_local = QPushButton("刪除本機配音檔案")
    self.remove_local.clicked.connect(self._remove_local)
    self.body.addLayout(button_row(self.record_button, self.remove_local))
    self.status = QLabel()
    self.status.setWordWrap(True)
    self.status.setTextFormat(Qt.TextFormat.PlainText)
    self.body.addWidget(self.status)

    self.body.addWidget(HearingCard(brain))

    self.body.addWidget(section("我匯入的音色"))
    self.voices = QListWidget(objectName="list")
    self.voices.setFixedHeight(120)
    self.voices.itemDoubleClicked.connect(self._use_selected)
    self.body.addWidget(self.voices)
    use, rename, remove = QPushButton("給目前角色使用"), QPushButton("改名"), QPushButton("刪除")
    self.edit_spoken = QPushButton("修改內容")
    self.edit_spoken.setToolTip("修改錄音裡說了什麼")
    self.edit_spoken.clicked.connect(self._edit_spoken)
    use.clicked.connect(self._use_selected)
    rename.clicked.connect(self._rename)
    remove.clicked.connect(self._remove)
    self.voice_buttons = (use, rename, remove)
    self.voices.currentRowChanged.connect(self._update_buttons)
    self.body.addLayout(button_row(use, self.edit_spoken, rename, remove))

    self.body.addWidget(section("配音服務"))
    self.body.addWidget(
        hint("微軟音色免費，不用設定。要用其他雲端配音，先新增服務並貼上你的金鑰。電腦裡已經有的 GPT-SoVITS 也在這裡設定，會自動啟動。")
    )
    row = QHBoxLayout()
    row.setSpacing(8)
    self.services = QComboBox()
    self.services.currentIndexChanged.connect(self._load_service)
    add = QPushButton("新增服務")
    menu = QMenu(add)
    menu.setStyleSheet(MENU_STYLE)
    for kind, preset in tts.PROVIDERS.items():
      menu.addAction(preset["label"], lambda k=kind: self._add_service(k))
    add.setMenu(menu)
    self.remove_service = QPushButton("刪除")
    self.remove_service.clicked.connect(self._remove_service)
    row.addWidget(self.services, 1)
    row.addWidget(add)
    row.addWidget(self.remove_service)
    self.body.addLayout(row)
    self.service_form = QWidget()
    form = QFormLayout(self.service_form)
    form.setContentsMargins(0, 0, 0, 0)
    form.setHorizontalSpacing(14)
    form.setVerticalSpacing(9)
    self.service_name = QLineEdit()
    self.key = QLineEdit()
    self.key.setEchoMode(QLineEdit.EchoMode.Password)
    self.model = QComboBox(editable=True)
    self.model.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
    self.base_url = QLineEdit(placeholderText="https://...")
    form.addRow("名稱", self.service_name)
    form.addRow("API 金鑰", self.key)
    form.addRow("模型", self.model)
    form.addRow("Base URL", self.base_url)
    self.place = SovitsFolder(brain)
    form.addRow("它的資料夾", self.place)
    self.service_note = QLabel()
    self.service_note.setWordWrap(True)
    form.addRow("", self.service_note)
    self.service_rows = form
    self.body.addWidget(self.service_form)
    for field in (self.service_name, self.key, self.base_url, self.model.lineEdit()):
      field.editingFinished.connect(self._save_service)
    self.model.activated.connect(self._save_service)

    self.body.addWidget(
        hint(
            "朗讀的文字會傳給你選的配音服務，付費服務依字數計費。本機配音和同一台電腦的 GPT-SoVITS 不會。"
            "請只使用你有權使用的聲音，不要複製沒有同意的真人聲音。"
        )
    )
    self.body.addStretch()
    self._reload_services()
    self._reload_voices()
    brain.speech.failed.connect(lambda text: set_status(self.status, text, "bad"))
    brain.speech.fell_back.connect(lambda text: set_status(self.status, text, "bad"))
    brain.speech.started_speaking.connect(lambda _: set_status(self.status, "", "good"))
    brain.character_changed.connect(self.refresh)
    brain.voice_changed.connect(self.refresh)

  def refresh(self):
    self._loading = True
    self.remove_local.setVisible(local_voice.installed())
    voice = self.config.voice(self.brain.folder)
    self.enabled.setChecked(voice["enabled"])  # 右鍵選單也能開關語音
    self.owner.setText(f"「{self.brain.character_name}」的聲音")
    self.roles.clear()
    for role, label in VOICES.items():
      self.roles.addItem(label, role)
    for style, (label, _, _) in voicevox.CHARACTERS.items():
      self.roles.addItem(f"{label}・VOICEVOX 日文", voicevox.role(style))
    for item in self.config["voices"]:
      self.roles.addItem(self._voice_label(item), CUSTOM_VOICE + item["id"])
    selected = voice["selected"]
    if self.roles.findData(selected) < 0:
      # 音色已被刪除時顯示替代的聲音；設定檔裡手動填的微軟音色則保留
      selected = voice["role"]
      if self.roles.findData(selected) < 0:
        self.roles.addItem(selected, selected)
    self.roles.setCurrentIndex(self.roles.findData(selected))
    style = voicevox.style_of(voice["selected"])
    self.voicevox_box.setVisible(style is not None)
    if style is not None:
      self.voicevox_box.show_for(style)
    self.language.setEnabled(style is None)  # VOICEVOX 只會說日文
    japanese = voice.get("language") == "ja" or style is not None
    self.language.setCurrentIndex(self.language.findData("ja" if japanese else "zh"))
    self.ja_roles.setCurrentIndex(max(0, self.ja_roles.findData(voice.get("ja_role"))))
    for widget in (self.ja_label, self.ja_roles):
      widget.setVisible(japanese and "custom" not in voice)
    self.ja_note.setVisible(japanese and style is None)  # VOICEVOX 的說明寫在它自己的區塊
    for key, bar in self.bars.items():
      bar.setValue(int(voice[key]))
    for key in ("pitch", "tone"):
      self.bars[key].setEnabled("custom" not in voice)
      self.bars[key].setToolTip("" if "custom" not in voice else "只有微軟語音可以調整")
    speed = "custom" not in voice or tts.supports_speed(voice["custom"]["service"])
    self.bars["rate"].setEnabled(speed)
    self.bars["rate"].setToolTip("" if speed else "這個音色不支援調整語速")
    self._loading = False

  def _set(self, key, value):
    if not self._loading:
      character = self.config.character(self.brain.folder, create=True)
      voice = character.setdefault("voice", {})
      if "tone" not in voice:  # 先固定其他兩項，才不會跟著預設值一起改變
        now = self.config.voice(self.brain.folder)
        voice.update({k: now[k] for k in TUNING})
      voice[key] = value
      self.brain.save_soon()

  def _set_voice_field(self, key, value):
    self.config["voice"][key] = value
    self.brain.save_soon()
    self.refresh()

  def _set_language(self):
    self._set_voice_field("language", self.language.currentData())

  def _reset_tuning(self):
    self.brain.reset_tuning()
    self.refresh()

  def _set_enabled(self, enabled):
    self.bind("voice", "enabled")(enabled)
    if not enabled:
      self.brain.speech.stop_speaking()

  def _preview(self):
    set_status(self.status, "正在產生語音...", "busy")
    self.brain.speech.say(PREVIEW_LINE, self.brain.voice_settings(), fallback=False)

  # ----------------- 音色 -----------------
  def _voice_label(self, item) -> str:
    service = tts.service_name(self.config["tts_services"], item["service"])
    return f"{item['name']}（{service}）"

  def _choose(self):
    self.brain.use_voice(self.roles.currentData())
    self.refresh()

  def _reload_voices(self):
    row = self.voices.currentRow()
    self.voices.clear()
    self.voices.addItems([self._voice_label(v) for v in self.config["voices"]])
    self.voices.setCurrentRow(min(max(row, 0), self.voices.count() - 1))
    self._update_buttons()

  def _update_buttons(self, _=None):
    for button in self.voice_buttons:
      button.setEnabled(self.voices.currentRow() >= 0)
    item = self._selected()
    self.edit_spoken.setVisible(bool(item and "text" in item and item["service"] != LOCAL_VOICE))

  def _selected(self):
    row = self.voices.currentRow()
    return self.config["voices"][row] if row >= 0 else None

  def _use_selected(self, _=None):
    item = self._selected()
    if item:
      self.brain.use_voice(CUSTOM_VOICE + item["id"])
      self.refresh()
      self._preview()

  def _rename(self):
    item = self._selected()
    if not item:
      return
    name, ok = QInputDialog.getText(self, "改名", "音色名稱", text=item["name"])
    if ok and name.strip():
      item["name"] = name.strip()[:60]
      self.brain.save_soon()
      self._reload_voices()
      self.refresh()

  def _edit_spoken(self):
    item = self._selected()
    dialog = SpokenTextDialog(item, self)
    if dialog.exec() == QDialog.DialogCode.Accepted:
      item.update(text=dialog.text.text().strip(), lang=dialog.language.currentData())
      self.brain.speech.forget()
      self.brain.save_soon()
      self.refresh()

  def _remove(self):
    item = self._selected()
    if not item:
      return
    answer = QMessageBox.question(
        self, "刪除音色", f"要從清單移除「{item['name']}」嗎？使用它的角色會換回內建聲音。"
        + ("程式存的那一小段錄音也會刪除，你原本的檔案不受影響。" if "text" in item else ""),
    )
    if answer == QMessageBox.StandardButton.Yes:
      self.brain.remove_voices([item])
      self._reload_voices()
      self.refresh()

  def _import(self):
    self._save_service()
    dialog = ImportVoiceDialog(self.brain, self.services.currentData(), self)
    if dialog.exec() == QDialog.DialogCode.Accepted:
      self.imported(dialog.service_id, dialog.imported)

  def _from_recording(self):
    self._save_service()
    dialog = RecordingVoiceDialog(self.brain, self)
    if dialog.exec() == QDialog.DialogCode.Accepted:
      self.imported(dialog.service_id, dialog.imported)
    self._reload_services(self.services.currentData() or "")

  def _remove_local(self):
    using = sum(v["service"] == LOCAL_VOICE for v in self.config["voices"])
    answer = QMessageBox.question(
        self, "刪除本機配音", "要刪除下載的配音檔案嗎？會空出約 1.5 GB，之後要用得重新下載。"
        + (f"有 {using} 個音色需要它，刪除後暫時不會出聲。" if using else ""),
    )
    if answer == QMessageBox.StandardButton.Yes:
      try:
        self.brain.remove_local_voice()
      except OSError:
        set_status(self.status, "刪除失敗，檔案可能正在使用中，請稍後再試。", "bad")

  def imported(self, service_id, item):
    self.brain.use_voice(self.brain.add_voice(service_id, item))
    self._reload_voices()
    self.voices.setCurrentRow(self.voices.count() - 1)
    self.refresh()
    self._preview()

  # ----------------- 配音服務 -----------------
  def _service(self):
    return self.config.tts_service(self.services.currentData() or "")

  def _reload_services(self, select_id=""):
    self.services.blockSignals(True)
    self.services.clear()
    for service in self.config["tts_services"]:
      self.services.addItem(service["name"], service["id"])
    self.services.setCurrentIndex(max(0, self.services.findData(select_id)))
    self.services.blockSignals(False)
    self._load_service()

  def _load_service(self, _=None):
    service = self._service()
    self.services.setEnabled(service is not None)
    self.remove_service.setEnabled(service is not None)
    self.service_form.setVisible(service is not None)
    if not service:
      return
    self.service_name.setText(service["name"])
    self.key.clear()
    self.key.setPlaceholderText(
        "已儲存，輸入新的金鑰即可取代" if decrypt_key(service["api_key"]) else "貼上你的 API 金鑰"
    )
    self.model.clear()
    self.model.addItems(tts.PROVIDERS[service["kind"]]["models"])
    self.model.setEditText(service["model"])
    self.base_url.setText(service["base_url"])
    own = service["kind"] == "gptsovits"
    for field in (self.key, self.model):  # GPT-SoVITS 不用金鑰，模型在它自己那邊選
      self.service_rows.setRowVisible(field, not own)
    self.service_rows.setRowVisible(self.place, own)
    if own:
      self.place.load(service)
    self._check_url(service)

  def _check_url(self, service):
    url = service["base_url"]
    unsafe = url.startswith("http://") and not is_local(url)
    text = "這個網址沒有加密（http），金鑰與文字可能被攔截" if unsafe else ""
    set_status(self.service_note, text, "bad")

  def _save_service(self, _=None):
    service = self._service()
    if not service:
      return
    name = self.service_name.text().strip() or service["name"]
    renamed = name != service["name"]
    service.update(
        name=name, model=self.model.currentText().strip(), base_url=self.base_url.text().strip()
    )
    if self.key.text().strip():
      service["api_key"] = encrypt_key(self.key.text().strip())
      self.key.clear()
      self.key.setPlaceholderText("已儲存，輸入新的金鑰即可取代")
    self._check_url(service)
    self.brain.save_soon()
    if renamed:
      self.services.setItemText(self.services.currentIndex(), name)
      self._reload_voices()
    self.refresh()  # 換模型後，能不能調語速也會改變

  def _add_service(self, kind):
    service = tts.new_service(kind)
    self.config["tts_services"].append(service)
    self.brain.save_soon()
    self._reload_services(service["id"])
    (self.key if service["base_url"] and kind != "gptsovits" else self.base_url).setFocus()

  def _remove_service(self):
    service = self._service()
    if not service:
      return
    voices = [v for v in self.config["voices"] if v["service"] == service["id"]]
    extra = f"，從它匯入的 {len(voices)} 個音色也會移除" if voices else ""
    answer = QMessageBox.question(
        self, "刪除配音服務", f"確定要刪除「{service['name']}」和它的金鑰嗎{extra}？"
    )
    if answer == QMessageBox.StandardButton.Yes:
      self.config["tts_services"].remove(service)
      self.brain.remove_voices(voices)
      self._reload_services()
      self._reload_voices()
      self.refresh()


# ----------------- 互動與作息 -----------------
class ActivityPage(Page):
  title = "互動與作息"

  def __init__(self, brain):
    super().__init__(brain)
    idle, presence = self.config["idle_chat"], self.config["presence"]
    restart = brain.restart_idle_timer
    self._weather_task = None

    self.body.addWidget(section("主動搭話"))
    self.body.addWidget(
        self.checkbox("主動找我聊天", idle["enabled"], self.bind("idle_chat", "enabled", restart))
    )
    self.body.addWidget(
        self.checkbox(
            "全螢幕玩遊戲、看影片時不打擾",
            idle["quiet_fullscreen"],
            self.bind("idle_chat", "quiet_fullscreen"),
        )
    )
    self.body.addWidget(
        self.checkbox("搭話時可以偷看我的螢幕", idle["allow_screen"], self.bind("idle_chat", "allow_screen"))
    )
    form = self.form()
    form.addRow(
        "間隔", self.spin(idle["minutes"], 1, 600, " 分鐘", self.bind("idle_chat", "minutes", restart))
    )
    self.body.addWidget(hint("時間到了會等你停下手邊的動作才開口。他會先關心你提過的事，再分享自己的生活。"))

    self.body.addWidget(section("重要的日子"))
    form = self.form()
    self.birthday = QLineEdit(self.config["birthday"], placeholderText="例如：3月15日")
    self.birthday.editingFinished.connect(self._save_birthday)
    form.addRow("你的生日", self.birthday)
    self.birthday_note = QLabel()
    self.birthday_note.setWordWrap(True)
    form.addRow("", self.birthday_note)
    self.body.addWidget(hint("生日、認識的紀念日、過年過節，他都會記得。沒填的話，會從你跟他說過的話裡找。"))

    self.body.addWidget(section("陪玩模式"))
    self.companion = QCheckBox("看著我的螢幕即興點評")
    self.companion.setChecked(brain.companion_on)
    self.companion.clicked.connect(brain.set_companion)
    brain.companion_changed.connect(self.companion.setChecked)
    self.body.addWidget(self.companion)
    form = self.form()
    form.addRow(
        "每隔", self.spin(self.config["companion_seconds"], 10, 600, " 秒", self.bind("", "companion_seconds"))
    )
    self.body.addWidget(hint("間隔變更會在下次開啟陪玩時生效。畫面沒有變化時不會送出請求。"))

    self.body.addWidget(section("作息"))
    self.body.addWidget(
        self.checkbox("我離開時打瞌睡，回來時打招呼", presence["enabled"], self.bind("presence", "enabled"))
    )
    form = self.form()
    form.addRow(
        "離開多久算不在",
        self.spin(presence["away_minutes"], 1, 240, " 分鐘", self.bind("presence", "away_minutes")),
    )
    self.body.addWidget(
        self.checkbox("太晚時提醒我睡覺", presence["bedtime_enabled"], self.bind("presence", "bedtime_enabled"))
    )
    form = self.form()
    bedtime = QTimeEdit(QTime.fromString(presence["bedtime"], "HH:mm"))
    bedtime.setDisplayFormat("HH:mm")
    bedtime.timeChanged.connect(
        lambda value: self.bind("presence", "bedtime")(value.toString("HH:mm"))
    )
    form.addRow("就寢時間", bedtime)

    self.body.addWidget(section("每日簡報"))
    briefing = self.config["briefing"]
    self.body.addWidget(
        self.checkbox("每天第一次見面時，告訴我天氣、提醒和昨天聊過的事", briefing["enabled"], self.bind("briefing", "enabled"))
    )
    form = self.form()
    self.city = QLineEdit(briefing["city"], placeholderText="例如：台中、東京（留空就不報天氣）")
    self.city.editingFinished.connect(
        lambda: self.bind("briefing", "city")(self.city.text().strip())
    )
    self.city.returnPressed.connect(self._check_weather)
    self.check = QPushButton("查詢")
    self.check.clicked.connect(self._check_weather)
    row = QHBoxLayout()
    row.setSpacing(8)
    row.addWidget(self.city, 1)
    row.addWidget(self.check)
    form.addRow("所在城市", row)
    self.weather = QLabel()
    self.weather.setWordWrap(True)
    form.addRow("", self.weather)
    now = QPushButton("現在聽簡報")
    now.clicked.connect(brain.brief)
    self.body.addLayout(button_row(now))
    self.body.addWidget(hint("城市名稱只會傳給天氣服務 Open-Meteo。每天的簡報會使用一次 AI 請求。"))
    self.body.addStretch()

  def refresh(self):
    self._show_birthday()

  def _save_birthday(self):
    self.bind("", "birthday")(self.birthday.text().strip())
    self._show_birthday()

  def _show_birthday(self):
    text = self.birthday.text().strip()
    found = companion.parse_birthday(text) or companion.find_birthday(self.brain.memory["profile"])
    if text and not companion.parse_birthday(text):
      set_status(self.birthday_note, "看不懂這個日期，請寫成「3月15日」", "bad")
    elif found:
      set_status(self.birthday_note, f"記住了，{found[0]} 月 {found[1]} 日", "good")
    else:
      set_status(self.birthday_note, "還不知道你的生日", "busy")

  def _check_weather(self):
    city = self.city.text().strip()
    if not city or self._weather_task:
      return
    set_status(self.weather, "查詢中...", "busy")

    def work():
      try:
        return fetch_weather(city), "good"
      except WeatherError as e:
        return str(e), "bad"

    def finished():
      self._weather_task = None

    self._weather_task = TaskWorker(work)
    self._weather_task.succeeded.connect(lambda r: set_status(self.weather, *r))
    self._weather_task.finished.connect(finished)
    self._weather_task.start()


# ----------------- 專注與提醒 -----------------
class FocusPage(Page):
  title = "專注與提醒"

  def __init__(self, brain):
    super().__init__(brain)
    focus = self.config["focus"]
    self.body.addWidget(section("專注模式"))
    self.body.addWidget(hint("專注時他會安靜陪著你，不搭話也不看螢幕，時間到再叫你休息。"))
    form = self.form()
    form.addRow("專注", self.spin(focus["work"], 1, 180, " 分鐘", self.bind("focus", "work")))
    form.addRow("休息", self.spin(focus["rest"], 1, 60, " 分鐘", self.bind("focus", "rest")))
    form.addRow("輪數", self.spin(focus["rounds"], 1, 12, " 輪", self.bind("focus", "rounds")))
    self.toggle = QPushButton("開始專注", objectName="primary")
    self.toggle.clicked.connect(self._toggle)
    self.clock = QLabel()
    self.body.addLayout(button_row(self.toggle, self.clock))
    brain.focus_changed.connect(self._on_focus)

    self.body.addWidget(section("陪讀聲音"))
    ambience = self.config["ambience"]
    form = self.form()
    self.sound = QComboBox()
    for key, label in SOUNDS.items():
      self.sound.addItem(label, key)
    self.sound.setCurrentIndex(max(0, self.sound.findData(ambience["sound"])))
    self.sound.currentIndexChanged.connect(self._pick_sound)
    form.addRow("聲音", self.sound)
    form.addRow(
        "音量", self.slider(ambience["volume"], 5, 100, "%", self.bind("ambience", "volume", brain.ambience.set_volume))
    )
    self.play = QPushButton("播放")
    self.play.clicked.connect(self._toggle_sound)
    self.body.addLayout(button_row(self.play))
    self.body.addWidget(
        self.checkbox("專注時自動播放，結束就停", ambience["with_focus"], self.bind("ambience", "with_focus"))
    )
    brain.ambience.changed.connect(self._show_sound)

    self.body.addWidget(section("提醒事項"))
    self.list = QListWidget(objectName="list")
    self.list.setMinimumHeight(130)
    self.body.addWidget(self.list, 1)
    row = QHBoxLayout()
    self.repeat = QComboBox()
    for key, label in (
        ("later", "幾分鐘後"),
        ("", "指定時間"),
        ("daily", "每天"),
        ("weekdays", "平日"),
        ("weekly", "每週"),
    ):
      self.repeat.addItem(label, key)
    self.repeat.currentIndexChanged.connect(self._update_fields)
    self.minutes = QSpinBox(minimum=1, maximum=60 * 24 * 7)
    self.minutes.setSuffix(" 分鐘")
    self.minutes.setValue(10)
    self.weekday = QComboBox()
    self.weekday.addItems([f"週{d}" for d in "一二三四五六日"])
    self.time = QTimeEdit(QTime(8, 0))
    self.time.setDisplayFormat("HH:mm")
    self.content = QLineEdit(placeholderText="提醒內容，例如：喝水")
    self.content.returnPressed.connect(self._add)
    add = QPushButton("新增")
    add.clicked.connect(self._add)
    for widget in (self.repeat, self.weekday, self.minutes, self.time):
      row.addWidget(widget)
    row.addWidget(self.content, 1)
    row.addWidget(add)
    self.body.addLayout(row)
    remove = QPushButton("刪除選取")
    remove.clicked.connect(self._remove)
    self.body.addLayout(button_row(remove))
    self.body.addWidget(hint("也可以直接跟他說「十分鐘後提醒我喝水」或「每天早上八點叫我起床」。"))
    self._update_fields()
    brain.reminder_due.connect(lambda _: self.refresh())
    brain.replied.connect(lambda *_: self.refresh())

  def _toggle(self):
    if self.brain.focus_phase:
      self.brain.stop_focus()
    else:
      self.brain.start_focus()

  def _pick_sound(self):
    self.bind("ambience", "sound")(self.sound.currentData())
    if self.brain.ambience.playing:
      self.brain.ambience.play()

  def _toggle_sound(self):
    ambience = self.brain.ambience
    ambience.stop() if ambience.playing else ambience.play()

  def _show_sound(self):
    self.play.setText("停止" if self.brain.ambience.playing else "播放")

  def _on_focus(self, phase, seconds):
    self.toggle.setText("結束專注" if phase else "開始專注")
    label = {"work": "專注中", "rest": "休息中"}.get(phase)
    self.clock.setText(f"{label} {seconds // 60:02d}:{seconds % 60:02d}" if label else "")

  def _update_fields(self, _=None):
    repeat = self.repeat.currentData()
    self.minutes.setVisible(repeat == "later")
    self.time.setVisible(repeat != "later")
    self.weekday.setVisible(repeat == "weekly")

  def refresh(self):
    selected = self.list.currentItem()
    selected_id = selected.data(Qt.ItemDataRole.UserRole) if selected else None
    self.list.clear()
    for item in self.brain.reminders.items():
      due = datetime.fromisoformat(item["due"])
      when = f"{due:%m/%d}（{'一二三四五六日'[due.weekday()]}）{due:%H:%M}"
      repeat = f"　{REPEATS[item['repeat']]}" if item["repeat"] else ""
      row = QListWidgetItem(f"{when}{repeat}　{item['text']}")
      row.setData(Qt.ItemDataRole.UserRole, item["id"])
      self.list.addItem(row)
      if item["id"] == selected_id:
        self.list.setCurrentItem(row)

  def _add(self):
    text, repeat = self.content.text(), self.repeat.currentData()
    if not text.strip():
      return
    if repeat == "later":
      self.brain.reminders.add(text, self.minutes.value())
    else:
      weekday = self.weekday.currentIndex() + 1 if repeat == "weekly" else None
      due = first_due(self.time.time().toString("HH:mm"), repeat, weekday)
      self.brain.reminders.add_at(text, due, repeat)
    self.content.clear()
    self.refresh()

  def _remove(self):
    item = self.list.currentItem()
    if item:
      self.brain.reminders.remove(item.data(Qt.ItemDataRole.UserRole))
      self.refresh()


# ----------------- 記憶 -----------------
class MemoryPage(Page):
  title = "關係與記憶"

  def __init__(self, brain):
    super().__init__(brain)
    self.total = QLabel(objectName="badge")
    self.header.addWidget(self.total)
    self.owner = hint("")
    self.body.addWidget(self.owner)
    card = QWidget(objectName="card")
    inside = QVBoxLayout(card)
    inside.setContentsMargins(16, 12, 16, 12)
    inside.setSpacing(8)
    self.body.addWidget(card)
    options = QHBoxLayout()
    options.addWidget(
        self.checkbox(
            "好感與心情會影響他的語氣",
            self.config["bond_enabled"],
            self.bind("", "bond_enabled", self._show_bond),
        )
    )
    options.addStretch()
    restart = QPushButton("重新認識", objectName="quiet")
    restart.clicked.connect(self._reset_bond)
    options.addWidget(restart)
    inside.addLayout(options)
    form = QFormLayout()
    form.setHorizontalSpacing(14)
    inside.addLayout(form)
    self.affinity, self.affinity_text = QProgressBar(textVisible=False), QLabel()
    self.mood, self.mood_text = QProgressBar(textVisible=False), QLabel()
    for label, bar, text in (
        ("好感", self.affinity, self.affinity_text),
        ("心情", self.mood, self.mood_text),
    ):
      row = QHBoxLayout()
      row.setSpacing(12)
      row.addWidget(bar, 1)
      text.setFixedWidth(110)
      row.addWidget(text)
      form.addRow(label, row)
    self.story = hint("")
    inside.addWidget(self.story)
    brain.bond_changed.connect(self._show_bond)
    self.body.addWidget(hint("寫日記時會自動整理印象。每行一件事，點進去就能修改。"))
    self._edits = {}
    self._loading = False
    self._timer = QTimer(self, singleShot=True, interval=700)
    self._timer.timeout.connect(self._save)
    grid = QGridLayout()
    grid.setHorizontalSpacing(16)
    grid.setVerticalSpacing(7)
    self.body.addLayout(grid)
    for index, (field, (label, _)) in enumerate(MEMORY_FIELDS.items()):
      row, column = divmod(index, 2)
      grid.addWidget(section(label), row * 2, column)
      edit = QTextEdit(acceptRichText=False)
      edit.setAccessibleName(label)
      edit.setPlaceholderText("尚未記錄")
      edit.setFixedHeight(104)
      edit.textChanged.connect(self._changed)
      self._edits[field] = edit
      grid.addWidget(edit, row * 2 + 1, column)
    forget = QPushButton("全部遺忘", objectName="quiet")
    forget.clicked.connect(self._forget)
    self.body.addLayout(button_row(forget))

    self.body.addWidget(section("備份與搬家"))
    self.body.addWidget(hint(
        "把設定、每個角色的記憶和日記、提醒和你的錄音存成一個檔案，換電腦或重灌之後可以還原。"
        "API 金鑰不會放進去，換電腦後要重新貼上；內建大腦、本機配音和語音輸入要重新下載。"
        "備份裡有你們聊過的私人內容，請不要傳給別人。"
    ))
    self.with_models = QCheckBox()
    self.body.addWidget(self.with_models)
    save = QPushButton("備份到檔案", objectName="primary")
    save.clicked.connect(self._save_backup)
    load = QPushButton("從備份還原")
    load.clicked.connect(self._load_backup)
    self.body.addLayout(button_row(save, load))
    self.backup_status = QLabel(wordWrap=True)
    self.backup_status.hide()
    self.body.addWidget(self.backup_status)
    self.body.addStretch(1)
    brain.memory_edit_finishing.connect(self.flush)
    brain.memory_changed.connect(self.refresh)
    brain.character_changed.connect(self._on_character)
    self.refresh()

  def _read(self) -> dict:
    return {
        field: [x.strip() for x in edit.toPlainText().splitlines() if x.strip()]
        for field, edit in self._edits.items()
    }

  def _show_bond(self):
    bond, enabled = self.brain.bond, self.config["bond_enabled"]
    self.affinity.setValue(bond.affinity)
    self.affinity_text.setText(f"{bond.level[1]}　{bond.affinity}")
    self.mood.setValue(bond.mood)
    self.mood_text.setText(bond.mood_label)
    for widget in (self.affinity, self.affinity_text, self.mood, self.mood_text):
      widget.setEnabled(enabled)

  def _reset_bond(self):
    answer = QMessageBox.question(self, "重新認識", "好感和心情會回到剛認識的時候，確定嗎？")
    if answer == QMessageBox.StandardButton.Yes:
      self.brain.reset_bond()

  def _on_character(self):
    self._timer.stop()  # 舊角色的內容已在切換前存好
    self.refresh()

  def refresh(self):
    met = date.fromisoformat(self.brain.state["met"])
    days = (date.today() - met).days
    self.total.setText(f"{sum(map(len, self.brain.memory.values()))} 則印象")
    self.owner.setTextFormat(Qt.TextFormat.PlainText)
    self.owner.setText(f"你和{self.brain.character_name}認識的第 {max(1, days + 1)} 天　·　每個角色的記憶各自保存")
    self.story.setText(
        stories.progress_text(self.brain.state["story"]) + "。每天會發生一件小事，可以問他今天過得怎麼樣。"
        "關係變近會有新的故事，也會在日記裡寫下心裡話。沒空來的日子不會扣好感。"
    )
    self._show_bond()
    if self._timer.isActive() or self._read() == self.brain.memory:
      return  # 正在編輯，或內容相同時不要移動游標
    self._loading = True
    for field, edit in self._edits.items():
      edit.setPlainText("\n".join(self.brain.memory.get(field, [])))
    self._loading = False

  def _changed(self):
    if not self._loading:
      self._timer.start()

  def _save(self):
    self.brain.set_memory(self._read())

  def flush(self):
    if self._timer.isActive():
      self._timer.stop()
      self._save()

  def showEvent(self, event):
    super().showEvent(event)
    size = backup.models_size()  # 角色可能是剛匯入的，每次打開都重算
    self.with_models.setText(f"一起備份匯入的 Live2D 角色（{size / 1e6:.0f} MB）")
    self.with_models.setVisible(size > 0)
    if not self.with_models.property("asked"):
      self.with_models.setChecked(True)
      self.with_models.setProperty("asked", True)

  def _backup_note(self, text: str, state: str):
    set_status(self.backup_status, text, state)
    self.backup_status.setVisible(bool(text))

  def _save_backup(self):
    self.flush()
    name = f"曉妤日記備份_{date.today():%Y%m%d}.zip"
    path, _ = QFileDialog.getSaveFileName(
        self, "備份到檔案", os.path.join(os.path.expanduser("~"), "Documents", name), "備份檔 (*.zip)"
    )
    if not path:
      return
    self._backup_note("正在備份...", "busy")
    QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
    try:
      removed = self.brain.export_backup(path, self.with_models.isVisible() and self.with_models.isChecked())
    except (OSError, backup.BackupError) as e:
      self._backup_note(f"備份失敗：{getattr(e, 'strerror', None) or e}", "bad")
      return
    finally:
      QApplication.restoreOverrideCursor()
    self._backup_note(
        f"已備份到 {path}" + (f"。有 {removed} 個金鑰沒有放進去，還原後要重新貼上。" if removed else "。"), "good"
    )

  def _load_backup(self):
    path, _ = QFileDialog.getOpenFileName(
        self, "選擇備份檔", os.path.join(os.path.expanduser("~"), "Documents"), "備份檔 (*.zip)"
    )
    if not path:
      return
    try:
      info = backup.inspect(path)
    except backup.BackupError as e:
      self._backup_note(str(e), "bad")
      return
    parts = [f"{info.characters} 個角色的記憶", f"{info.diary_days} 天的日記"]
    if info.voices:
      parts.append(f"{info.voices} 段錄音")
    if info.models:
      parts.append(f"{len(info.models)} 個 Live2D 角色")
    answer = QMessageBox.question(
        self, "從備份還原",
        f"要還原 {info.created} 的備份嗎？（v{info.version}，裡面有{'、'.join(parts)}）\n\n"
        "現在的設定、記憶、日記和提醒會換成備份裡的內容。原本的資料會先另存一份，不會不見。\n\n"
        "按「是」之後曉妤日記會關掉，還原好會自己重新打開。",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
    )
    if answer == QMessageBox.StandardButton.Yes:
      self.brain.request_restore(path)

  def _forget(self):
    answer = QMessageBox.question(self, "全部遺忘", "他會忘記所有對你的印象、日記和聊過的事，無法復原。確定嗎？")
    if answer == QMessageBox.StandardButton.Yes:
      self._timer.stop()
      self.brain.forget_all()


# ----------------- 日記 -----------------
class DiaryPage(Page):
  title = "日記"

  def __init__(self, brain):
    super().__init__(brain)
    self.total = QLabel(objectName="badge")
    self.header.addWidget(self.total)
    self.owner = hint("")
    self.body.addWidget(self.owner)
    self.body.addWidget(
        self.checkbox(
            "讓他寫日記",
            self.config["diary_enabled"],
            brain.set_diary_enabled,
        )
    )
    self.body.addWidget(hint("關閉後不會再寫日記和更新印象本，已經寫好的聊天時仍會參考。"))
    self.query = QLineEdit(placeholderText="搜尋日記，例如：奶茶")
    self.query.setClearButtonEnabled(True)
    self.query.textChanged.connect(self._fill)
    self.body.addWidget(self.query)
    row = QHBoxLayout()
    row.setSpacing(12)
    self.list = QListWidget(objectName="list")
    self.list.setFixedWidth(180)
    self.list.currentItemChanged.connect(self._show_day)
    self.text = QTextEdit(acceptRichText=False, objectName="entry")
    self.text.setMinimumHeight(260)
    self.text.textChanged.connect(self._edited)
    row.addWidget(self.list)
    row.addWidget(self.text, 1)
    self.body.addLayout(row, 1)
    self.status = hint("")
    self.body.addWidget(self.status)
    self.write = QPushButton("現在寫日記", objectName="primary")
    self.write.clicked.connect(brain.write_diary)
    self.remove = QPushButton("刪除這一天", objectName="quiet")
    self.remove.clicked.connect(self._remove)
    self.body.addLayout(button_row(self.write, self.remove))
    self._loading = False
    brain.diary_changed.connect(self.refresh)
    brain.memory_changed.connect(self.refresh)
    brain.character_changed.connect(self._on_character)
    self.refresh()

  def _day(self) -> str:
    item = self.list.currentItem()
    return item.data(Qt.ItemDataRole.UserRole) if item else ""

  def _on_character(self):
    self.query.clear()
    self.list.clear()
    self.refresh()

  def refresh(self):
    self.total.setText(f"{len(self.brain.journal)} 天日記")
    self.owner.setTextFormat(Qt.TextFormat.PlainText)
    self.owner.setText(
        f"「{self.brain.character_name}」會把和你聊的事寫成日記，聊天時再翻出相關的部分。可以直接修改。"
    )
    count, enabled = self.brain.unwritten, self.config["diary_enabled"]
    if not enabled:
      text = f"已暫停寫日記。保留先前的 {count} 句，重新開啟後再整理。" if count else "已暫停寫日記。"
    elif self.brain.is_writing:
      text = "正在寫日記..."
    elif count:
      text = f"還有 {count} 句話沒寫進日記，聊天停下來後就會寫。"
    else:
      text = "聊過的事都寫好了。" if self.brain.journal else "還沒有日記，先跟他聊聊天吧。"
    self.status.setText(text)
    self.write.setEnabled(enabled and bool(count) and not self.brain.is_writing and self.config.can_chat())
    self.write.setVisible(enabled)
    self._fill()

  def _fill(self, _=None):
    selected, words = self._day(), self.query.text().lower().split()
    journal = self.brain.journal
    days = [
        day
        for day in sorted(journal, reverse=True)
        if all(word in f"{day} {journal[day]}".lower() for word in words)
    ]
    shown = [self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count())]
    if days != shown:
      self.list.blockSignals(True)
      self.list.clear()
      for day in days:
        weekday = "一二三四五六日"[date.fromisoformat(day).weekday()]
        item = QListWidgetItem(f"{day}（{weekday}）")
        item.setData(Qt.ItemDataRole.UserRole, day)
        self.list.addItem(item)
      if days:
        self.list.setCurrentRow(days.index(selected) if selected in days else 0)
      self.list.blockSignals(False)
    self._show_day()

  def _show_day(self, *_):
    day = self._day()
    text = self.brain.journal.get(day, "")
    self.text.setEnabled(bool(day))
    self.remove.setEnabled(bool(day))
    if self.text.toPlainText() == text:
      return  # 正在編輯時不要移動游標
    cursor = self.text.textCursor().position() if self.text.hasFocus() else 0
    self._loading = True
    self.text.setPlainText(text)
    self._loading = False
    if cursor:  # 他只會在最後面加一段，原本的位置不變
      moved = self.text.textCursor()
      moved.setPosition(min(cursor, len(text)))
      self.text.setTextCursor(moved)

  def _edited(self):
    text = self.text.toPlainText()
    if not self._loading and self._day() and text.strip():  # 清空不算刪除，避免誤刪
      self.brain.edit_diary(self._day(), text)

  def _remove(self):
    day = self._day()
    answer = QMessageBox.question(self, "刪除日記", f"{day} 的日記會被刪除，無法復原。確定嗎？")
    if answer == QMessageBox.StandardButton.Yes:
      self.brain.edit_diary(day, "")
      self.refresh()


# ----------------- 應用程式 -----------------
class AppsPage(Page):
  title = "應用程式"

  def __init__(self, brain):
    super().__init__(brain)
    self.body.addWidget(
        hint(
            "跟他說「幫我開 Apex」時會從這裡找。已安裝在開始功能表的程式不用加也能開。"
            "目標可以是檔案路徑，或 steam://run/遊戲編號。"
        )
    )
    self.table = QTableWidget(0, 2)
    self.table.setHorizontalHeaderLabels(["名稱", "路徑或網址"])
    self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
    self.table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft)
    self.table.verticalHeader().hide()
    self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    self.table.setColumnWidth(0, 160)
    for name, target in self.config["apps"].items():
      self._append(name, target)
    self.table.itemChanged.connect(self._save)
    self.body.addWidget(self.table, 1)
    browse = QPushButton("選擇程式...")
    browse.clicked.connect(self._browse)
    add = QPushButton("手動新增")
    add.clicked.connect(self._add_manual)
    remove = QPushButton("刪除選取")
    remove.clicked.connect(self._remove)
    self.body.addLayout(button_row(browse, add, remove))

  def _append(self, name, target):
    row = self.table.rowCount()
    self.table.blockSignals(True)
    self.table.insertRow(row)
    self.table.setItem(row, 0, QTableWidgetItem(name))
    self.table.setItem(row, 1, QTableWidgetItem(target))
    self.table.blockSignals(False)

  def _save(self, _=None):
    apps = {}
    for row in range(self.table.rowCount()):
      name = self.table.item(row, 0).text().strip()
      target = self.table.item(row, 1).text().strip()
      if name and target:
        apps[name] = target
    self.config["apps"] = apps
    self.brain.save_soon()

  def _browse(self):
    path, _ = QFileDialog.getOpenFileName(
        self, "選擇程式", "", "程式與捷徑 (*.exe *.lnk *.url);;所有檔案 (*)"
    )
    if path:
      name = path.replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0]
      self._append(name.lower(), path.replace("/", "\\"))
      self._save()

  def _add_manual(self):
    name, ok = QInputDialog.getText(self, "新增應用程式", "你會怎麼稱呼它？")
    if not ok or not name.strip():
      return
    target, ok = QInputDialog.getText(self, "新增應用程式", "路徑或網址（例如 steam://run/730）")
    if ok and target.strip():
      self._append(name.strip(), target.strip())
      self._save()

  def _remove(self):
    for row in sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True):
      self.table.removeRow(row)
    self._save()


# ----------------- 匯入音色 -----------------
class ImportVoiceDialog(QDialog):
  """搜尋音色庫，或貼上音色 ID、網址來匯入。"""

  def __init__(self, brain: Brain, service_id: str = "", parent=None):
    super().__init__(parent, objectName="panel")
    self.brain = brain
    self.config = brain.config
    self.imported = None
    self._items = []
    self._token = 0
    self.setWindowTitle("匯入音色")
    self.setStyleSheet(PANEL_STYLE)
    self.resize(620, 600)
    layout = QVBoxLayout(self)
    layout.setContentsMargins(24, 20, 24, 20)
    layout.setSpacing(10)

    self.service = QComboBox()
    self.service.addItem(f"{tts.EDGE_NAME}，不需要金鑰", tts.EDGE)
    for service in self.config["tts_services"]:
      if service["kind"] not in tts.SAMPLED:  # 那種要用錄音做
        self.service.addItem(service["name"], service["id"])
    self.service.setCurrentIndex(max(0, self.service.findData(service_id)))
    self.service.currentIndexChanged.connect(self._search)
    self.keyword = QLineEdit(placeholderText="搜尋名稱、風格或語言，例如：少女、溫柔、ja")
    self.keyword.returnPressed.connect(self._search)
    search = QPushButton("搜尋", autoDefault=False)
    search.clicked.connect(self._search)
    row = QHBoxLayout()
    row.setSpacing(8)
    row.addWidget(self.service)
    row.addWidget(self.keyword, 1)
    row.addWidget(search)
    layout.addLayout(row)

    self.list = QListWidget(objectName="list")
    self.list.setWordWrap(True)
    self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    self.list.currentRowChanged.connect(self._update_buttons)
    self.list.itemDoubleClicked.connect(self._preview)
    layout.addWidget(self.list, 1)
    self.preview = QPushButton("試聽", autoDefault=False)
    self.preview.clicked.connect(self._preview)
    self.use = QPushButton("匯入並使用", objectName="primary", autoDefault=False)
    self.use.clicked.connect(self._use)
    layout.addLayout(button_row(self.preview, self.use))

    self.link = QLineEdit(placeholderText="或貼上在網站上找到的音色 ID 或網址")
    self.link.returnPressed.connect(self._use_link)
    self.paste = QPushButton("用 ID 匯入", autoDefault=False)
    self.paste.clicked.connect(self._use_link)
    row = QHBoxLayout()
    row.setSpacing(8)
    row.addWidget(self.link, 1)
    row.addWidget(self.paste)
    layout.addLayout(row)
    self.status = QLabel()
    self.status.setWordWrap(True)
    self.status.setTextFormat(Qt.TextFormat.PlainText)
    layout.addWidget(self.status)
    self.note = hint("")
    layout.addWidget(self.note)
    brain.speech.failed.connect(self._on_speech_failed)
    brain.speech.started_speaking.connect(self._on_speech_started)
    self._search()

  @property
  def service_id(self) -> str:
    return self.service.currentData()

  def _service(self):
    return self.config.tts_service(self.service_id)  # 微軟音色為 None

  def _run(self, busy_text, function, on_done):
    self._token += 1  # 換了服務或重新搜尋後，忽略較舊的結果
    token = self._token
    service = self._service()
    service = dict(service) if service else None
    set_status(self.status, busy_text, "busy")

    def work():
      try:
        return function(service), ""
      except tts.TTSError as e:
        return None, str(e)

    worker = TaskWorker(work)
    worker.succeeded.connect(lambda result: self._finish(token, result, on_done))
    worker.failed.connect(lambda message: self._finish(token, (None, message), on_done))
    self.brain.launch(worker)

  def _finish(self, token, result, on_done):
    if token != self._token:
      return
    value, error = result
    set_status(self.status, error, "bad")
    if not error:
      on_done(value)
    self._update_buttons()

  def _search(self, _=None):
    self.list.clear()
    self._items = []
    self._update_buttons()
    service = self._service()
    self.note.setText(
        "音色庫的聲音匯入時，會加入你 ElevenLabs 帳號的 My Voices。"
        if service and service["kind"] == "elevenlabs"
        else ""
    )
    keyword = self.keyword.text()
    self._run("正在搜尋...", lambda s: tts.search(s, keyword), self._show)

  def _show(self, items):
    self._items = items
    for item in items:
      self.list.addItem(f"{item['name']}\n{item['detail']}")
    if items:
      self.list.setCurrentRow(0)
      set_status(self.status, f"找到 {len(items)} 個音色", "good")
    else:
      set_status(self.status, "沒有找到，換個關鍵字試試", "busy")

  def _current(self):
    row = self.list.currentRow()
    return self._items[row] if 0 <= row < len(self._items) else None

  def _update_buttons(self, _=None):
    for button in (self.preview, self.use):
      button.setEnabled(self._current() is not None)

  def _preview(self, _=None):
    item, service = self._current(), self._service()
    if not item:
      return
    set_status(self.status, "正在載入試聽...", "busy")
    voice = self.config.voice(self.brain.folder)
    if item["sample"]:
      self.brain.speech.play_sample(item["sample"], voice["volume"])
      return
    if service:
      voice["custom"] = {"service": dict(service), "voice": item["voice"]}
    else:
      voice.pop("custom", None)
      voice.update(PLAIN_TUNING, role=item["voice"])
    self.brain.speech.say(PREVIEW_LINE, voice, fallback=False)

  def _on_speech_failed(self, text):
    set_status(self.status, text, "bad")

  def _on_speech_started(self, _):
    set_status(self.status, "播放中", "good")

  def _use(self):
    item = self._current()
    if item:
      self._run("正在匯入...", lambda s: tts.adopt(s, item), self._done)

  def _use_link(self):
    text = self.link.text()
    self._run("正在匯入...", lambda s: tts.adopt(s, tts.resolve(s, text)), self._done)

  def _done(self, item):
    self.imported = item
    self.accept()

  def done(self, result):
    self._token += 1
    self.brain.speech.stop_speaking()
    self.brain.speech.failed.disconnect(self._on_speech_failed)
    self.brain.speech.started_speaking.disconnect(self._on_speech_started)
    super().done(result)


class SovitsFolder(QWidget):
  """GPT-SoVITS 裝在哪裡。知道位置才能自動啟動，找得到就先幫忙填好。"""

  changed = pyqtSignal()

  def __init__(self, brain: Brain):
    super().__init__()
    self.brain = brain
    self.service = None
    row = QHBoxLayout(self)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(8)
    self.path = QLineEdit(readOnly=True, placeholderText="還沒找到，請按「選擇」")
    choose = QPushButton("選擇...", autoDefault=False)
    choose.clicked.connect(self._choose)
    row.addWidget(self.path, 1)
    row.addWidget(choose)

  def load(self, service: dict) -> None:
    self.service = service
    if not service.get("folder") and (found := sovits.find()):
      service["folder"] = found
      self.brain.save_soon()
    self._show()

  def _show(self) -> None:
    self.path.setText(self.service.get("folder", ""))
    self.path.setToolTip(self.path.text())

  def _choose(self) -> None:
    folder = QFileDialog.getExistingDirectory(self, "選擇 GPT-SoVITS 的資料夾", self.path.text())
    if not folder:
      return
    found = sovits.resolve(folder)
    if not found:
      QMessageBox.information(
          self, "不是這個資料夾",
          "這裡面找不到 api_v2.py 和 runtime 資料夾。請選 GPT-SoVITS 整合包解壓縮後，放著 go-webui.bat 的那個資料夾。",
      )
      return
    self.service["folder"] = found
    self.brain.save_soon()
    self._show()
    self.changed.emit()


class SpokenTextDialog(QDialog):
  """修改已經加入的音色，錄音裡說了什麼。"""

  def __init__(self, item: dict, parent=None):
    super().__init__(parent, objectName="panel")
    self.setWindowTitle(f"「{item['name']}」的錄音內容")
    self.setStyleSheet(PANEL_STYLE)
    self.setMinimumWidth(460)
    layout = QVBoxLayout(self)
    layout.setContentsMargins(24, 20, 24, 20)
    layout.setSpacing(10)
    layout.addWidget(hint("一字不漏打出錄音裡說的話，語氣會更像。不確定的話就留空。"))
    form = QFormLayout()
    form.setHorizontalSpacing(14)
    form.setVerticalSpacing(9)
    self.text = QLineEdit(item["text"])
    self.language = language_box(item["lang"])
    form.addRow("說了什麼", self.text)
    form.addRow("錄音的語言", self.language)
    layout.addLayout(form)
    cancel, save = QPushButton("取消", autoDefault=False), QPushButton("儲存", objectName="primary")
    cancel.clicked.connect(self.reject)
    save.clicked.connect(self.accept)
    layout.addLayout(button_row(cancel, save))


def language_box(selected: str = "zh") -> QComboBox:
  box = QComboBox()
  for code, name in tts.LANGUAGES.items():
    box.addItem(name, code)
  box.setCurrentIndex(max(0, box.findData(selected)))
  return box


class RecordingVoiceDialog(QDialog):
  """用自己的一段錄音做音色，在自己的電腦上配音。"""

  def __init__(self, brain: Brain, parent=None):
    super().__init__(parent, objectName="panel")
    self.brain = brain
    self.config = brain.config
    self._clip = None
    self._recorder = None
    self._draft = ""  # 試聽時存下來、還沒正式加入的錄音
    self.setWindowTitle("用錄音做音色")
    self.setStyleSheet(PANEL_STYLE)
    self.setMinimumWidth(560)
    layout = QVBoxLayout(self)
    layout.setContentsMargins(24, 20, 24, 20)
    layout.setSpacing(10)
    layout.addWidget(hint(
        "選一段只有一個人說話、沒有音樂和雜音的錄音，他就會用那個聲音說話。"
        "錄音越清楚，聲音就越像。"
    ))
    form = self.form = QFormLayout()
    form.setHorizontalSpacing(14)
    form.setVerticalSpacing(9)
    self.engines = QComboBox()
    self.engines.addItem("內建的本機配音（不用另外安裝程式）", LOCAL_VOICE)
    for service in self.config["tts_services"]:
      if service["kind"] == "gptsovits":
        self.engines.addItem(f"{service['name']}（{service['base_url']}）", service["id"])
    if self.engines.count() == 1:
      self.engines.addItem("GPT-SoVITS（這台電腦已經有的人用）", "")
    else:
      self.engines.setCurrentIndex(1)
    self.engines.currentIndexChanged.connect(self._refresh)
    form.addRow("配音方式", self.engines)
    self.place = SovitsFolder(brain)
    self.place.changed.connect(self._refresh)
    form.addRow("它的資料夾", self.place)
    choose, self.record = QPushButton("選擇檔案...", autoDefault=False), QPushButton("用麥克風錄", autoDefault=False)
    choose.clicked.connect(self._choose)
    self.record.clicked.connect(self._toggle_record)
    self.source = QLabel("還沒有錄音")
    self.source.setTextFormat(Qt.TextFormat.PlainText)
    row = QHBoxLayout()
    row.setSpacing(8)
    row.addWidget(choose)
    row.addWidget(self.record)
    row.addWidget(self.source, 1)
    form.addRow("錄音", row)
    self.start, self.length = QDoubleSpinBox(), QDoubleSpinBox()
    for box in (self.start, self.length):
      box.setDecimals(1)
      box.setSingleStep(0.5)
      box.setSuffix(" 秒")
    self.length.setRange(recording.MIN_SECONDS, recording.MAX_SECONDS)
    self.length.setValue(5)
    self.start.valueChanged.connect(self._changed)
    self.length.valueChanged.connect(self._changed)
    self.listen = QPushButton("聽這一段", autoDefault=False)
    self.listen.clicked.connect(self._listen)
    row = QHBoxLayout()
    row.setSpacing(8)
    for widget in (QLabel("從"), self.start, QLabel("開始，取"), self.length, self.listen):
      row.addWidget(widget)
    row.addStretch()
    form.addRow("使用哪一段", row)
    self.text = QLineEdit(placeholderText="可以不填。一字不漏打出來的話，語氣會更像")
    self.text.textChanged.connect(self._changed)
    form.addRow("說了什麼", self.text)
    self.language = language_box()
    self.language.currentIndexChanged.connect(self._changed)
    form.addRow("錄音的語言", self.language)
    self.name = QLineEdit(placeholderText="例如：我的聲音")
    form.addRow("音色名稱", self.name)
    layout.addLayout(form)
    self.consent = QCheckBox("這是我自己的聲音，或聲音的主人同意我這樣使用")
    self.consent.toggled.connect(self._refresh)
    layout.addWidget(self.consent)
    self.note = hint("")
    layout.addWidget(self.note)
    self.bar = QProgressBar(textVisible=False)
    self.bar.setRange(0, 1000)
    layout.addWidget(self.bar)
    self.status = QLabel()
    self.status.setWordWrap(True)
    self.status.setTextFormat(Qt.TextFormat.PlainText)
    layout.addWidget(self.status)
    self.get = QPushButton(objectName="primary", autoDefault=False)
    self.get.clicked.connect(self._download)
    self.preview = QPushButton("試聽效果", autoDefault=False)
    self.preview.clicked.connect(self._preview)
    self.use = QPushButton("加入並使用", objectName="primary", autoDefault=False)
    self.use.clicked.connect(self._use)
    layout.addLayout(button_row(self.get, self.preview, self.use))
    brain.speech.failed.connect(self._on_speech_failed)
    brain.speech.started_speaking.connect(self._on_speech_started)
    brain.voice_changed.connect(self._refresh)
    if brain.voice_download:
      self._follow(brain.voice_download)
    self._refresh()

  # ----------------- 狀態 -----------------
  @property
  def local(self) -> bool:
    return self.engines.currentData() == LOCAL_VOICE

  def _refresh(self, _=None):
    missing = self.local and not local_voice.installed()
    downloading = self.brain.voice_download is not None
    self.get.setText("取消下載" if downloading else f"下載本機配音（{local_voice.DOWNLOAD_GB} GB）")
    self.get.setVisible(missing)
    self.bar.setVisible(missing and downloading)
    for field in (self.place, self.text, self.language):  # 內建的直接聽聲音，不用知道說了什麼
      self.form.setRowVisible(field, not self.local)
    if not self.local:
      service = self.config.tts_service(self.engines.currentData()) or self.place.service or tts.new_service("gptsovits")
      if service is not self.place.service:
        self.place.load(service)
    ready = bool(self._clip and self.consent.isChecked() and not missing)
    for button in (self.preview, self.use):
      button.setVisible(not missing)
      button.setEnabled(ready)
    self.listen.setEnabled(self._clip is not None)
    self.note.setText(self._local_note() if self.local else self._sovits_note())

  @staticmethod
  def _local_note() -> str:
    text = ("下載一次之後不用網路，文字和錄音都不會離開這台電腦。有獨立顯示卡時一句約等 1～4 秒，"
            "只用處理器會慢一些。說話時約用 3 GB 記憶體。")
    memory = local_ai.memory_gb()
    if memory <= 12:  # 8 GB 的電腦加上內建大腦，再開本機配音就不夠了
      text += f"這台電腦只有 {round(memory)} GB 記憶體，和內建大腦一起用可能會很卡，建議先用微軟語音或 VOICEVOX。"
    return text

  def _sovits_note(self) -> str:
    text = self.text.text().strip()
    if self._clip and text and not tts.matches(text, self._selected().seconds):
      return "這一段的文字看起來沒有打完整，會當作沒填。請一字不漏打出來，或留空。"
    if self.place.path.text():
      return "要說話時會自動在背景啟動它，第一次約等半分鐘，閒置 10 分鐘就關閉。不用自己開任何程式。"
    return "選好資料夾就會自動啟動它。電腦裡沒有 GPT-SoVITS 的話，請改用內建的本機配音。"

  def _changed(self, _=None):
    self._discard()
    self._refresh()

  def _discard(self):
    recording.remove(self._draft)
    self._draft = ""

  # ----------------- 錄音 -----------------
  def _choose(self):
    path, _ = QFileDialog.getOpenFileName(self, "選擇錄音", "", recording.FILE_TYPES)
    if not path:
      return
    try:
      clip = recording.load(path)
    except recording.RecordingError as e:
      set_status(self.status, str(e), "bad")
      return
    self._set_clip(clip, os.path.basename(path))

  def _set_clip(self, clip, name):
    if clip.seconds < recording.MIN_SECONDS:
      set_status(self.status, f"只有 {clip.seconds:.1f} 秒，至少要 {recording.MIN_SECONDS:.0f} 秒", "bad")
      return
    self._clip = clip
    self.source.setText(f"{name[:28]}（{clip.seconds:.1f} 秒）")
    self.start.setRange(0, max(0.0, clip.seconds - recording.MIN_SECONDS))
    self.start.setValue(0)
    self.length.setValue(min(clip.seconds, recording.MAX_SECONDS) if clip.seconds < 6 else 5)
    set_status(self.status, "", "good")
    self._changed()

  def _toggle_record(self):
    if self._recorder:
      self._recorder.stop()
      return
    self.brain.speech.stop_speaking()
    recorder = self._recorder = recording.Recorder()
    recorder.recorded.connect(self._on_recorded)
    recorder.failed.connect(lambda text: set_status(self.status, text, "bad"))
    recorder.finished.connect(self._record_over)
    self.record.setText("停止錄音")
    set_status(self.status, "錄音中，請說話。最多 10 秒", "busy")
    self.brain.launch(recorder)

  def _on_recorded(self, clip):
    set_status(self.status, "", "good")
    self._set_clip(clip, "麥克風錄音")

  def _record_over(self):
    self._recorder = None
    self.record.setText("用麥克風錄")

  def _selected(self):
    return self._clip.cut(self.start.value(), self.length.value())

  def _listen(self):
    output = io.BytesIO()
    self._selected().wav(output)
    self.brain.speech.play_audio(output.getvalue(), self.config["voice"]["volume"])

  # ----------------- 下載 -----------------
  def _download(self):
    if self.brain.voice_download:
      self.brain.voice_download.cancel()
      return
    self._follow(self.brain.install_voice())
    set_status(self.status, "正在連線...可以關掉視窗，會繼續在背景下載。", "busy")
    self._refresh()

  def _follow(self, download):
    download.progress.connect(self._on_progress)
    download.failed.connect(lambda text: set_status(self.status, text, "bad"))
    download.cancelled.connect(lambda: set_status(self.status, "已暫停，再按一次會從這裡繼續。", "busy"))
    download.succeeded.connect(lambda: set_status(self.status, "下載完成，可以試聽了。", "good"))

  def _on_progress(self, done, total):
    self.bar.setValue(int(done * 1000 / total))
    text = f"已下載 {done / 1e9:.2f}／{total / 1e9:.2f} GB" if done < total else "正在檢查檔案..."
    set_status(self.status, text, "busy")

  # ----------------- 使用 -----------------
  def _service(self):
    """選了 GPT-SoVITS 又還沒有這項服務時，順便新增。"""
    service = self.config.tts_service(self.engines.currentData())
    if not service:
      service = self.place.service
      self.config["tts_services"].append(service)
      self.engines.setItemData(self.engines.currentIndex(), service["id"])
      self.brain.save_soon()
    return service

  def _save_draft(self) -> bool:
    if not self._draft:
      try:
        self._draft = recording.save(self._selected())
      except (recording.RecordingError, OSError) as e:
        set_status(self.status, str(e), "bad")
        return False
    return True

  def _item(self) -> dict:
    return {
        "name": self.name.text().strip()[:60] or "我的音色",
        "voice": self._draft,
        "text": self.text.text().strip(),
        "lang": self.language.currentData(),
    }

  def _preview(self):
    if self._save_draft():
      set_status(self.status, "正在產生語音，第一次會比較久...", "busy")
      voice = self.config.voice(self.brain.folder)
      voice["custom"] = self.config.custom_source(self._service(), self._item())
      self.brain.speech.say(PREVIEW_LINE, voice, fallback=False)

  def _use(self):
    if self._save_draft():
      self.service_id, self.imported = self._service()["id"], self._item()
      self._draft = ""  # 已經交給音色清單
      self.accept()

  def _on_speech_failed(self, text):
    set_status(self.status, text, "bad")

  def _on_speech_started(self, _):
    set_status(self.status, "播放中", "good")

  def done(self, result):
    if self._recorder:
      self._recorder.recorded.disconnect(self._on_recorded)
      self._recorder.finished.disconnect(self._record_over)
      self._recorder.stop()
    self.brain.speech.stop_speaking()
    self._discard()
    self.brain.speech.failed.disconnect(self._on_speech_failed)
    self.brain.speech.started_speaking.disconnect(self._on_speech_started)
    self.brain.voice_changed.disconnect(self._refresh)
    super().done(result)


# ----------------- 傳送檔案 -----------------
class SendFileDialog(QDialog):
  """傳送前先確認檔案、要求，以及內容會送到哪個服務。"""

  def __init__(self, brain: Brain, attachment, parent=None):
    super().__init__(parent, objectName="panel")
    self.setWindowTitle("給他看檔案")
    self.setStyleSheet(PANEL_STYLE)
    self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
    self.setMinimumWidth(460)
    layout = QVBoxLayout(self)
    layout.setContentsMargins(24, 20, 24, 20)
    layout.setSpacing(10)
    name = QLabel(attachment.name, objectName="section")
    name.setTextFormat(Qt.TextFormat.PlainText)
    name.setWordWrap(True)
    layout.addWidget(name)
    layout.addWidget(hint(attachment.summary))
    if attachment.kind == "text":
      preview = QTextEdit(readOnly=True)
      preview.setPlainText(attachment.data[:600])
      preview.setFixedHeight(110)
      layout.addWidget(preview)

    self.request = QComboBox(editable=True)
    choices = ["摘要重點", "翻譯成繁體中文", "用簡單的話解釋"]
    if attachment.kind == "image":
      choices = ["描述這張圖片", "讀出圖片裡的文字並翻譯成繁體中文", "說說你的感想"]
    self.request.addItems(choices)
    layout.addWidget(QLabel("要他做什麼（可以自己輸入）"))
    layout.addWidget(self.request)

    profiles = [brain.config.chat_profile()]
    if attachment.kind == "image":
      profiles.insert(0, brain.config.vision_profile())
    services = list(dict.fromkeys(p["name"] for p in profiles if p))
    remote = any(p and not is_local(p["base_url"]) for p in profiles)
    if services:
      where = "、".join(services)
      layout.addWidget(
          hint(
              f"內容會傳送給：{where}"
              + ("，請不要傳送機密資料。" if remote else "（在這台電腦上執行）。")
          )
      )
    send = QPushButton("傳送", objectName="primary")
    send.setDefault(True)
    send.clicked.connect(self.accept)
    cancel = QPushButton("取消")
    cancel.clicked.connect(self.reject)
    layout.addLayout(button_row(send, cancel))


# ----------------- 主視窗 -----------------
class ControlPanel(QWidget):

  def __init__(self, brain: Brain, reset_position, apply_hotkey):
    super().__init__(objectName="panel")
    self.brain = brain
    self.setWindowTitle(f"{APP_NAME}　控制面板")
    self.setStyleSheet(PANEL_STYLE)
    self.resize(880, 660)
    self.setMinimumSize(760, 520)

    self.memory_page = MemoryPage(brain)
    self.chat_window = ChatWindow(brain)
    self.game = None
    self.pages = {
        "chat": ChatPage(brain, self.chat_window.open),
        "diary": DiaryPage(brain),
        "memory": self.memory_page,
        "focus": FocusPage(brain),
        "activity": ActivityPage(brain),
        "persona": PersonaPage(brain),
        "character": CharacterPage(brain),
        "look": LookPage(brain, reset_position, apply_hotkey),
        "voice": VoicePage(brain),
        "api": ApiPage(brain),
        "apps": AppsPage(brain),
    }
    layout = QHBoxLayout(self)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(0)
    rail = QWidget(objectName="rail")
    rail.setFixedWidth(180)
    side = QVBoxLayout(rail)
    side.setContentsMargins(12, 18, 12, 16)
    side.setSpacing(12)
    brand = QHBoxLayout()
    brand.setContentsMargins(7, 0, 0, 6)
    brand.setSpacing(10)
    brand.addWidget(app_logo(36))
    brand.addWidget(QLabel(APP_NAME, objectName="brand"), 1)
    side.addLayout(brand)
    self.nav = QListWidget(objectName="nav")
    self.nav.setIconSize(QSize(19, 19))
    self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    self.nav.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    side.addWidget(self.nav, 1)
    side.addWidget(divider())
    footer = hint(f"v{VERSION}　·　自動儲存")
    footer.setAlignment(Qt.AlignmentFlag.AlignCenter)
    self.update_button = QPushButton(objectName="primary")
    self.update_button.setToolTip("打開 GitHub 的下載頁")
    self.update_button.clicked.connect(open_download_page)
    side.addWidget(self.update_button)
    side.addWidget(footer)
    brain.update_found.connect(self._show_update)
    self._show_update(brain.new_version)
    self.stack = QStackedWidget()
    self._guard = WheelGuard(self)
    for key, page in self.pages.items():
      item = QListWidgetItem(panel_icon(key), "  " + page.title)
      item.setSizeHint(QSize(140, 43))
      self.nav.addItem(item)
      if key == "chat":  # 聊天頁自己會捲動
        self.stack.addWidget(page)
      else:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(page)
        self.stack.addWidget(scroll)
      for kind in (QComboBox, QAbstractSpinBox, QSlider):
        for widget in page.findChildren(kind):
          widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
          widget.installEventFilter(self._guard)
    self.ensurePolished()
    align_labels(self)
    self.nav.currentRowChanged.connect(self._switch)
    layout.addWidget(rail)
    layout.addWidget(self.stack, 1)
    self.nav.setCurrentRow(0)

  def _show_update(self, version: str):
    self.update_button.setText(f"有新版 v{version}")
    self.update_button.setVisible(bool(version))

  def _switch(self, row):
    self.stack.setCurrentIndex(row)
    list(self.pages.values())[row].refresh()

  def open(self, page: str = ""):
    if page == "talk":
      self.chat_window.open()
      return
    if page == "gomoku":
      self.game = self.game or GomokuWindow(self.brain)
      self.game.showNormal()
      self.game.raise_()
      self.game.activateWindow()
      return
    if page:
      self.nav.setCurrentRow(list(self.pages).index(page))
    if self.isMinimized():
      self.showNormal()
    self.show()
    self.raise_()
    self.activateWindow()
    self._switch(self.nav.currentRow())

  def show_widget(self, widget):
    self.stack.currentWidget().ensureWidgetVisible(widget)

  def welcome(self):
    dialog = WelcomeDialog()
    dialog.exec()
    if not dialog.choice:
      return
    self.open("api")
    page = self.pages["api"]
    if dialog.choice == "builtin":
      self.start_brain()
    elif dialog.choice == "key":
      page.start_with_free_key()

  def start_brain(self):
    """改用內建大腦，還沒下載就開始下載並顯示進度。"""
    self.open("api")
    model = local_ai.recommended()
    if local_ai.installed(model):
      self.brain.use_brain(model)
    else:
      self.pages["api"].brain_card.start_download(model)

  def confirm_file(self, attachment):
    dialog = SendFileDialog(self.brain, attachment)
    if dialog.exec() == QDialog.DialogCode.Accepted:
      self.brain.send_file(attachment, dialog.request.currentText())

  def flush(self):
    """結束前把還在編輯中的欄位存下來。"""
    self.pages["api"]._save_form()
    self.memory_page.flush()
