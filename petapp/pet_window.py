"""桌面上的桌寵視窗：Live2D、對話泡泡、互動按鈕與系統匣圖示。"""

import json
import os
import time

from PyQt6.QtCore import QEvent, QPoint, QRect, QSize, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QCursor, QGuiApplication, QIcon
from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from . import APP_NAME
from .ambience import SOUNDS
from .brain import Brain
from .companion import HELP
from .config import ASSET_DIR, HTML_PATH
from .files import AttachmentError, load_attachment, text_attachment
from .live2d import BUILTIN, ModelError, build_model, customize, list_characters
from .theme import MENU_STYLE, PET_STYLE

BASE_SIZE = QSize(230, 270)
MIN_WIDTH = 270
BUBBLE_LIMIT = 220
BUBBLE_SECONDS = 20
PONDER_MS = 1500  # 回覆比這個時間還慢，才做出思考的動作
DRAG_THRESHOLD = 6


# Live2D 載入失敗的原因（網頁的 console 會寫出代號）
LOAD_FAILED = {
    "offline": "Live2D 角色要連上網路才能顯示（每次都要從 Live2D 官網載入元件），現在連不上",
    "no-webgl": "這台電腦不能用顯示卡加速（像是遠端桌面或顯示卡驅動程式太舊），Live2D 角色需要它",
    "model": "這個角色載入失敗，模型檔可能不完整或版本不支援",
}


def load_failed_reason(message: str) -> str:
  reason = message.removeprefix("[Live2D] load failed:").split()[:1]
  return LOAD_FAILED.get(reason[0] if reason else "", LOAD_FAILED["model"])


class PetPage(QWebEnginePage):
  """把網頁錯誤印到主控台，方便排查模型載入問題。"""

  model_ready = pyqtSignal()
  model_failed = pyqtSignal(str)

  def javaScriptConsoleMessage(self, level, message, line, source):
    if message.startswith("[Live2D] ready"):
      self.model_ready.emit()
    elif message.startswith("[Live2D] load failed"):
      self.model_failed.emit(message)
    if level == QWebEnginePage.JavaScriptConsoleMessageLevel.ErrorMessageLevel:
      print(f"[網頁錯誤] {message} ({line})")


class PetWindow(QWidget):
  panel_requested = pyqtSignal(str)
  file_dropped = pyqtSignal(object)

  def __init__(self, brain: Brain):
    super().__init__()
    self.brain = brain
    self.config = brain.config
    self._page_ready = False
    self._shown_model = None
    self._good_model = None
    self._model_data = None
    self._press_pos = None
    self._dragging = False
    self._stand = None  # 他站的位置（底邊中點）。泡泡變高變矮都以這裡為準
    self._last_focus = None

    self.setWindowTitle(APP_NAME)
    self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    self.setAcceptDrops(True)
    self.setStyleSheet(PET_STYLE)
    self._build_ui()
    self._build_tray()
    self._connect_brain()

    self._bubble_timer = QTimer(self, singleShot=True)
    self._bubble_timer.timeout.connect(self._hide_bubble)
    self._ponder_timer = QTimer(self, singleShot=True)
    self._ponder_timer.timeout.connect(self._ponder)
    self._pondering = False

    self._track_timer = QTimer(self, interval=50)
    self._track_timer.timeout.connect(self._track_cursor)
    self._last_cursor = None
    self._moving_until = self._check_cover = 0
    self._background = False
    self._fullscreen = self._game_idle = False
    self._check_fullscreen = 0

    self.apply_appearance()
    self._restore_position()
    self._watch_screens()
    self.say("我來囉！雙擊我可以打開控制面板")

  # ----------------- 建立介面 -----------------
  def _build_ui(self):
    layout = QVBoxLayout(self)
    layout.setContentsMargins(4, 4, 4, 4)
    layout.setSpacing(5)

    self.bubble = QLabel(objectName="bubble")
    self.bubble.setTextFormat(Qt.TextFormat.PlainText)
    self.bubble.setWordWrap(True)

    self.web = QWebEngineView()
    page = PetPage(self.web)
    page.setBackgroundColor(Qt.GlobalColor.transparent)
    page.settings().setAttribute(
        QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True
    )
    page.settings().setAttribute(
        QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, True
    )
    page.model_ready.connect(self._on_model_ready)
    page.model_failed.connect(lambda message: self._on_model_failed(load_failed_reason(message)))
    self.web.setPage(page)
    self.web.setStyleSheet("background: transparent;")
    self.web.setAcceptDrops(False)  # 交給外層視窗處理，否則網頁會直接打開檔案
    self.web.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
    self.web.loadFinished.connect(self._on_page_loaded)
    self.web.load(QUrl.fromLocalFile(HTML_PATH))

    self.focus_chip = QLabel(objectName="focus")
    self.focus_chip.hide()

    self.controls = QWidget()
    policy = self.controls.sizePolicy()
    policy.setRetainSizeWhenHidden(True)  # 自動隱藏時不要讓桌寵跳動
    self.controls.setSizePolicy(policy)
    controls = QVBoxLayout(self.controls)
    controls.setContentsMargins(0, 0, 0, 0)
    controls.setSpacing(4)

    actions = QHBoxLayout()
    actions.setSpacing(3)
    for label, action in (
        ("摸頭", "head"),
        ("戳戳", "poke"),
        ("生氣", "annoy"),
        ("可憐", "cry"),
    ):
      button = QPushButton(label)
      button.clicked.connect(lambda _, a=action: self._act(a))
      actions.addWidget(button)
    self.companion_button = QPushButton("陪玩", checkable=True)
    self.companion_button.setToolTip("定時看你的螢幕並即興點評")
    self.companion_button.clicked.connect(self.brain.set_companion)
    actions.addWidget(self.companion_button)

    row = QHBoxLayout()
    row.setSpacing(4)
    self.input = QLineEdit(placeholderText="跟我說點什麼...")
    self.input.returnPressed.connect(self._send)
    self.input.textEdited.connect(lambda text: text and self.brain.prepare_voice())
    self.mic_button = QPushButton("🎙️", checkable=True, toolTip="語音輸入")
    self.mic_button.setFixedWidth(32)
    self.mic_button.clicked.connect(self._toggle_mic)
    settings_button = QPushButton("⚙️", toolTip="控制面板")
    settings_button.setFixedWidth(32)
    settings_button.clicked.connect(lambda: self.panel_requested.emit(""))
    row.addWidget(self.input)
    row.addWidget(self.mic_button)
    row.addWidget(settings_button)

    controls.addLayout(actions)
    controls.addLayout(row)

    layout.addWidget(self.bubble, 0, Qt.AlignmentFlag.AlignHCenter)
    layout.addWidget(self.web, 0, Qt.AlignmentFlag.AlignHCenter)
    layout.addWidget(self.focus_chip, 0, Qt.AlignmentFlag.AlignHCenter)
    layout.addWidget(self.controls)

  def _build_tray(self):
    custom_icon = os.path.join(ASSET_DIR, "pet.png")  # 打包版不含這張圖
    icon = QIcon(
        custom_icon if os.path.exists(custom_icon) else os.path.join(ASSET_DIR, "icon.png")
    )
    QApplication.instance().setWindowIcon(icon)
    self.tray = QSystemTrayIcon(icon, self)
    self.tray.setToolTip(APP_NAME)
    # 選單要每次重新產生，才能反映目前狀態
    self.tray_menu = QMenu()
    self.tray_menu.setStyleSheet(MENU_STYLE)
    self.tray_menu.aboutToShow.connect(lambda: self._fill_menu(self.tray_menu))
    self._fill_menu(self.tray_menu)
    self.tray.setContextMenu(self.tray_menu)
    self.tray.activated.connect(self._on_tray_activated)
    self.tray.show()

  def _connect_brain(self):
    brain = self.brain
    brain.thinking.connect(self._on_thinking)
    brain.history_cleared.connect(self._clear_chat)
    brain.partial.connect(self._on_partial)
    brain.replied.connect(self._on_reply)
    brain.failed.connect(self._on_failed)
    brain.notice.connect(self.say)
    brain.help_offered.connect(self._on_help)
    brain.reminder_due.connect(self._on_reminder)
    brain.companion_changed.connect(self.companion_button.setChecked)
    brain.listening_changed.connect(self.mic_button.setChecked)
    brain.appearance_changed.connect(self.apply_appearance)
    brain.mood_requested.connect(lambda mood: self._js(f"setMood({json.dumps(mood)})"))
    brain.focus_changed.connect(self._on_focus)
    brain.focus_alert.connect(self._on_focus_alert)
    brain.sleep_changed.connect(self._on_sleep)
    brain.voice_problem.connect(
        lambda text: self.tray.showMessage(
            "雲端配音失敗", text, QSystemTrayIcon.MessageIcon.Warning
        )
    )
    brain.effect_requested.connect(
        lambda effect: self._js(f"playEffect({json.dumps(effect)}, 3000)")
    )
    brain.speech.started_speaking.connect(
        lambda levels: self._js(f"startSpeaking({json.dumps(levels)})")
    )
    brain.speech.finished_speaking.connect(lambda: self._js("stopSpeaking()"))

  # ----------------- 外觀 -----------------
  def apply_appearance(self):
    look = self.config["appearance"]
    flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
    if look["on_top"]:
      flags |= Qt.WindowType.WindowStaysOnTopHint
    if self.windowFlags() != flags:
      visible = self.isVisible()
      self.setWindowFlags(flags)  # 變更旗標會讓視窗隱藏
      self.setVisible(visible)

    self.setWindowOpacity(look["opacity"] / 100)
    size = BASE_SIZE * (look["size"] / 100)
    if self.web.size() != size:
      self.web.setFixedSize(size)
      self.controls.setFixedWidth(max(MIN_WIDTH, min(size.width(), 360)))
      self._relayout()
    self._update_controls()
    self._load_model()

  def _load_model(self):
    if not self._page_ready:
      return
    look = self.config["appearance"]
    self._js(f"setFps({int(look['fps'])})")
    if look["model"] == self._shown_model:
      if self._model_data:
        data = customize(self._model_data, self._custom(self._shown_model))
        self._js(f"updatePet({json.dumps(data['view'])}, {json.dumps(data['moods'])})")
      return
    if look["model"] not in list_characters():
      self.brain.select_character(BUILTIN)  # 會再觸發一次 apply_appearance
      return
    name = self._shown_model = look["model"]
    try:
      self._model_data = build_model(name)
    except (ModelError, OSError, ValueError, KeyError, TypeError, AttributeError) as e:
      self._on_model_failed(f"角色「{name}」無法使用：{e}")
      return
    data = customize(self._model_data, self._custom(name))
    self._js(f"loadPet({json.dumps(data)}, {int(look['fps'])})")

  def _custom(self, model: str) -> dict:
    return self.config.character(model)

  def _on_model_ready(self):
    self._last_focus = None
    self._js(f"setBackground({json.dumps(self._background)})")
    self._game_idle = False
    self._js("setGameIdle(false)")
    self._good_model = self._shown_model
    self.brain.model_loaded.emit()

  def _on_model_failed(self, message: str):
    """載入失敗時換回上一個正常的角色，避免桌面上什麼都沒有。"""
    failed, good = self._shown_model, self._good_model
    if good == failed or good not in list_characters():
      good = BUILTIN
    if good != failed:
      message += "，已換回" + ("內建角色" if good == BUILTIN else "原本的角色")
      self.brain.select_character(good)
    self.say(message, error=True)
    self.brain.model_failed.emit(message)

  def _on_page_loaded(self, ok: bool):
    # 滑鼠事件是由網頁的內層元件收到，載入後才會存在
    for child in self.web.findChildren(QWidget):
      child.installEventFilter(self)
    self._page_ready = ok
    self._shown_model = None
    if ok:
      self._load_model()
    else:
      self.say("桌寵畫面載入失敗", error=True)

  def _js(self, code: str):
    if self._page_ready:
      self.web.page().runJavaScript(code)

  # ----------------- 位置 -----------------
  def _default_position(self) -> QPoint:
    area = QGuiApplication.primaryScreen().availableGeometry()
    return QPoint(area.right() - self.width() - 20, area.bottom() - self.height() - 10)

  def _restore_position(self):
    """position 記錄的是左下角，泡泡高度改變時桌寵才不會移位。"""
    self._relayout()
    saved = self.config["appearance"]["position"]
    if isinstance(saved, list) and len(saved) == 2:
      self._stand_at(QPoint(int(saved[0]), int(saved[1])) + QPoint(self.width() // 2, 0))
      self._keep_on_screen()
    else:
      self._stand_at_default()

  def _watch_screens(self):
    """開著的時候拔掉螢幕、改解析度或縮放，也要把桌寵搬回看得到的地方。"""
    app = QGuiApplication.instance()
    app.screenAdded.connect(self._watch_screen)
    app.screenRemoved.connect(lambda _: QTimer.singleShot(500, self._keep_on_screen))
    for screen in QGuiApplication.screens():
      self._watch_screen(screen)

  def _watch_screen(self, screen):
    screen.availableGeometryChanged.connect(lambda _: QTimer.singleShot(500, self._keep_on_screen))

  def _keep_on_screen(self):
    """超出螢幕四分之一以上才搬。只超出一點（自己放在邊緣）就不動。"""
    if self._stand is None:
      return
    rect = QRect(self._stand.x() - self.width() // 2, self._stand.y() - self.height(), self.width(), self.height())
    screen = QGuiApplication.screenAt(rect.center())
    if screen is None:  # 原本的螢幕不見了
      self._stand_at_default()
      self._save_position()
      return
    area = screen.availableGeometry()
    shown = rect.intersected(area)
    if shown.width() * 4 >= rect.width() * 3 and shown.height() * 4 >= rect.height() * 3:
      return
    x = min(max(rect.left(), area.left()), area.right() + 1 - rect.width())
    y = min(max(rect.top(), area.top()), area.bottom() + 1 - rect.height())
    self._stand_at(QPoint(x + rect.width() // 2, y + rect.height()))
    self._save_position()

  def _stand_at(self, point: QPoint):
    self._stand = point
    self._place()

  def _stand_at_default(self):
    corner = self._default_position()
    self._stand_at(corner + QPoint(self.width() // 2, self.height()))

  def _place(self):
    """依站的位置擺放視窗。不能用視窗目前的位置推算，泡泡變高時視窗會先往下長。"""
    if self._stand is None:
      return
    x, y = self._stand.x() - self.width() // 2, self._stand.y() - self.height()
    if not self.bubble.isHidden():
      screen = QGuiApplication.screenAt(self._stand - QPoint(0, self.web.height() // 2))
      if screen:  # 站在螢幕最上面時先讓一點，才看得到字，說完會回到原位
        y = max(y, screen.availableGeometry().top())
    self.move(x, y)

  def reset_position(self):
    self.config["appearance"]["position"] = None
    self._stand_at_default()
    self.brain.save_soon()

  def _save_position(self):
    self.config["appearance"]["position"] = [self._stand.x() - self.width() // 2, self._stand.y()]
    self.brain.save_soon()

  def _relayout(self):
    self.layout().activate()
    self.setFixedSize(self.layout().sizeHint())
    self._place()

  # ----------------- 泡泡 -----------------
  def say(self, text: str, error: bool = False, hold: bool = False):
    important = HELP in text  # 求助專線要完整顯示，也留久一點
    if len(text) > BUBBLE_LIMIT and not important:
      text = text[:BUBBLE_LIMIT].rstrip() + "...（雙擊我看全文）"
    if self.bubble.property("error") != error:
      self.bubble.setProperty("error", error)
      self.bubble.style().unpolish(self.bubble)
      self.bubble.style().polish(self.bubble)
    self.bubble.setText(text)

    limit = max(MIN_WIDTH, self.web.width()) - 4
    self.bubble.ensurePolished()
    metrics = self.bubble.fontMetrics()
    natural = max(metrics.horizontalAdvance(line) for line in text.split("\n")) + 38
    width = min(limit, natural)
    self.bubble.setMinimumHeight(0)  # 先放掉上一句的高度，否則短句也會佔一大塊
    self.bubble.setFixedWidth(width)
    self.bubble.setFixedHeight(self.bubble.heightForWidth(width))
    self.bubble.show()
    self._relayout()
    if hold:
      self._bubble_timer.stop()
    else:
      self._bubble_timer.start(BUBBLE_SECONDS * (6 if important else 1) * 1000)

  def _hide_bubble(self):
    if self.brain.speech.busy:
      self._bubble_timer.start(3000)
      return
    self.bubble.hide()
    self._relayout()

  def _on_thinking(self, hint: str):
    """等回覆時不顯示提示文字，等久一點才用動作表示他在想。"""
    self._ponder_timer.start(PONDER_MS)
    if hint:
      self.say(hint, hold=True)
    else:
      self._bubble_timer.stop()
      self.bubble.hide()
      self._relayout()

  def _clear_chat(self):
    self._stop_pondering()
    self._bubble_timer.stop()
    self.bubble.clear()
    self.bubble.hide()
    self._relayout()

  def _on_partial(self, text: str):
    self._stop_pondering()
    self.say(text, hold=True)

  def _on_failed(self, message: str):
    self._stop_pondering()
    self.say(message, error=True)

  def _on_help(self, text: str):
    self._stop_pondering()
    self.say(text)

  def _stop_pondering(self):
    if self._ponder_timer.isActive():
      self._ponder_timer.stop()
    elif self._pondering:
      self._js("ponder(false)")
    self._pondering = False

  def _ponder(self):
    self._pondering = True
    self._js("ponder(true)")

  def _on_reply(self, text: str, mood: str):
    self._stop_pondering()
    self.say(text)
    self._js(f"reply({json.dumps(text)}, {json.dumps(mood)})")

  def _on_focus(self, phase: str, seconds: int):
    if phase:
      label = "專注中" if phase == "work" else "休息中"
      self.focus_chip.setText(f"{label}　{seconds // 60:02d}:{seconds % 60:02d}")
      resting = phase == "rest"
      if self.focus_chip.property("rest") != resting:
        self.focus_chip.setProperty("rest", resting)
        self.focus_chip.style().unpolish(self.focus_chip)
        self.focus_chip.style().polish(self.focus_chip)
    if self.focus_chip.isHidden() == bool(phase):
      self.focus_chip.setVisible(bool(phase))
      self._relayout()

  def _on_focus_alert(self, text: str):
    self.say(text)
    self._js("setMood('happy')")
    self.tray.showMessage(self.brain.character_name, text, QSystemTrayIcon.MessageIcon.Information)

  def _on_sleep(self, sleeping: bool):
    self._js(f"setSleeping({json.dumps(sleeping)})")
    self._last_focus = None
    if sleeping:
      self._bubble_timer.stop()
      self._hide_bubble()

  def _on_reminder(self, text: str):
    self.say(f"⏰ 時間到了！\n{text}")
    self._js("setMood('happy')")
    self.tray.showMessage(f"{self.brain.character_name}的提醒", text, QSystemTrayIcon.MessageIcon.Information)

  # ----------------- 互動 -----------------
  def _act(self, action: str):
    mood = self.brain.act(action)
    if mood:
      self._js(f"setMood({json.dumps(mood)})")

  def _send(self):
    text = self.input.text()
    self.input.clear()
    self.brain.send(text)

  def _toggle_mic(self):
    self.mic_button.setChecked(True)  # 結束時由 listening_changed 還原
    self.brain.press_mic()

  def press_mic(self):
    """全域快捷鍵：開關麥克風。"""
    self._toggle_mic()

  def hideEvent(self, event):
    self._track_timer.stop()
    super().hideEvent(event)

  def showEvent(self, event):
    super().showEvent(event)
    self._check_cover = 0
    self._last_cursor = None
    self._track_timer.start(50)

  def _track_cursor(self):
    if not self.isVisible():
      return
    now = time.monotonic()
    if now >= self._check_cover:
      if now >= self._check_fullscreen:
        self._fullscreen = self.brain.is_fullscreen()
        self._check_fullscreen = now + 1
      handle = self.windowHandle()
      covered = bool(handle and not handle.isExposed()) or (
          not self.config["appearance"]["on_top"] and self._fullscreen
      )
      if covered != self._background:
        self._background = covered
        self._js(f"setBackground({json.dumps(covered)})")
      self._check_cover = now + (0.25 if covered else 1)
    cursor = QCursor.pos()
    self._update_controls(cursor)
    if cursor != self._last_cursor:
      self._last_cursor = cursor
      self._moving_until = now + 0.8
    delay = 250 if self._background else 50 if now < self._moving_until else 80
    if delay != self._track_timer.interval():
      self._track_timer.setInterval(delay)
    if self._background:
      return
    origin = self.web.mapToGlobal(QPoint(0, 0))
    far = not self.web.rect().adjusted(-60, -60, 60, 60).contains(cursor - origin)
    game_idle = self._fullscreen and self.config["appearance"]["model"] == BUILTIN and far
    if game_idle != self._game_idle:
      self._game_idle = game_idle
      self._js(f"setGameIdle({json.dumps(game_idle)})")
    x = (cursor.x() - origin.x() - self.web.width() / 2) / 320
    y = -(cursor.y() - origin.y() - self.web.height() * 0.35) / 320
    focus = (
        round(max(-1.0, min(1.0, x)), 2),
        round(max(-1.0, min(1.0, y)), 2),
    )
    if focus != self._last_focus:  # 滑鼠沒動就不必呼叫網頁
      self._last_focus = focus
      self._js(f"setGlobalFocus({focus[0]}, {focus[1]})")

  def _update_controls(self, cursor: QPoint = None):
    show = (
        not self.config["appearance"]["auto_hide_controls"]
        or self.geometry().contains(cursor or QCursor.pos())
        or self.input.hasFocus()
        or bool(self.input.text())
        or self.mic_button.isChecked()
    )
    if show == self.controls.isHidden():
      self.controls.setVisible(show)

  def summon(self):
    """全域快捷鍵：不管在哪個程式，直接叫出輸入框。"""
    self.show()
    self.raise_()
    self.activateWindow()
    self.controls.show()
    self.input.setFocus()

  # ----------------- 拖放檔案 -----------------
  def dragEnterEvent(self, event):
    mime = event.mimeData()
    if any(url.isLocalFile() for url in mime.urls()) or mime.hasText():
      event.acceptProposedAction()
      self.say("要給我看這個嗎？放開就可以了")

  def dropEvent(self, event):
    mime = event.mimeData()
    paths = [url.toLocalFile() for url in mime.urls() if url.isLocalFile()]
    event.acceptProposedAction()
    try:
      attachment = load_attachment(paths[0]) if paths else text_attachment(mime.text())
    except AttachmentError as e:
      self.say(str(e), error=True)
      return
    # 等拖放動作結束再開對話框，否則來源程式會卡住
    QTimer.singleShot(0, lambda: self.file_dropped.emit(attachment))

  # ----------------- 拖曳與點擊 -----------------
  def eventFilter(self, watched, event):
    kind = event.type()
    if kind == QEvent.Type.MouseButtonPress:
      self.mousePressEvent(event)
      return True
    if kind == QEvent.Type.MouseMove:
      self.mouseMoveEvent(event)
      return True
    if kind == QEvent.Type.MouseButtonRelease:
      self.mouseReleaseEvent(event)
      return True
    if kind == QEvent.Type.MouseButtonDblClick:
      self.mouseDoubleClickEvent(event)
      return True
    if kind == QEvent.Type.Wheel:
      return True
    return super().eventFilter(watched, event)

  def mousePressEvent(self, event):
    if event.button() == Qt.MouseButton.LeftButton:
      self._press_pos = event.globalPosition().toPoint()
      self._stand_start = QPoint(self.x() + self.width() // 2, self.y() + self.height())
      self._dragging = False
      self.input.clearFocus()

  def mouseMoveEvent(self, event):
    if self._track_timer.interval() > 50:
      self._check_cover = 0
      self._track_cursor()
    if self._press_pos is None or not event.buttons() & Qt.MouseButton.LeftButton:
      return
    delta = event.globalPosition().toPoint() - self._press_pos
    if self._dragging or delta.manhattanLength() > DRAG_THRESHOLD:
      self._dragging = True
      self._stand_at(self._stand_start + delta)

  def mouseReleaseEvent(self, event):
    if event.button() == Qt.MouseButton.RightButton:
      self.show_menu(event.globalPosition().toPoint())
      return
    if event.button() != Qt.MouseButton.LeftButton or self._press_pos is None:
      return
    self._press_pos = None
    if self._dragging:
      self._dragging = False
      self._save_position()
      return
    point = self.web.mapFromGlobal(event.globalPosition().toPoint())
    if self.web.rect().contains(point):
      mood = "shy" if point.y() < self.web.height() * 0.45 else "shock"
      if not self.brain.is_thinking:
        self._js(f"setMood({json.dumps(mood)}, 3000)")
      self.brain.touch(mood)

  def mouseDoubleClickEvent(self, event):
    if event.button() == Qt.MouseButton.LeftButton:
      self._press_pos = None
      self.panel_requested.emit("")

  # ----------------- 選單 -----------------
  def _fill_menu(self, menu: QMenu):
    menu.clear()
    menu.addAction("打開控制面板", lambda: self.panel_requested.emit(""))
    menu.addAction("聊天視窗", lambda: self.panel_requested.emit("talk"))
    menu.addAction("API 連線設定", lambda: self.panel_requested.emit("api"))
    menu.addSeparator()
    if self.brain.focus_phase:
      menu.addAction("結束專注模式", self.brain.stop_focus)
    else:
      menu.addAction("開始專注模式", lambda: self.brain.start_focus())
    self._fill_sounds(menu.addMenu("陪讀聲音"))
    menu.addAction("下五子棋", lambda: self.panel_requested.emit("gomoku"))
    menu.addAction("聽今天的簡報", self.brain.brief)
    menu.addAction("隨機搭話", self.brain.idle_chat)
    menu.addAction("清空本輪對話", self.brain.clear_history)
    voice = menu.addAction("語音朗讀")
    voice.setCheckable(True)
    voice.setChecked(self.config["voice"]["enabled"])
    voice.triggered.connect(self._set_voice)
    menu.addSeparator()
    label = "隱藏桌寵" if self.isVisible() else "顯示桌寵"
    menu.addAction(label, lambda: self.setVisible(not self.isVisible()))
    menu.addAction("結束", QApplication.quit)

  def _fill_sounds(self, menu: QMenu):
    ambience, settings = self.brain.ambience, self.config["ambience"]

    def choose(kind):
      if not kind:
        ambience.stop()
        return
      settings["sound"] = kind
      self.brain.save_soon()
      ambience.play()

    for kind, label in {"": "關閉", **SOUNDS}.items():
      action = menu.addAction(label)
      action.triggered.connect(lambda _, k=kind: choose(k))
      action.setCheckable(True)
      action.setChecked(kind == (settings["sound"] if ambience.playing else ""))

  def show_menu(self, position: QPoint):
    menu = QMenu(self)
    menu.setStyleSheet(MENU_STYLE)
    menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    self._fill_menu(menu)
    menu.popup(position)

  def _set_voice(self, enabled: bool):
    self.config["voice"]["enabled"] = enabled
    self.brain.save_soon()
    if enabled:
      self.say("語音已開啟")
      self.brain.speak("語音已開啟")
    else:
      self.brain.speech.stop_speaking()
      self.say("我閉嘴囉...")

  def _on_tray_activated(self, reason):
    if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
      self.panel_requested.emit("")
    elif reason == QSystemTrayIcon.ActivationReason.Trigger:
      self.show()
      self.raise_()
