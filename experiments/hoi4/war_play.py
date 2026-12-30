"""實驗：和角色一起玩鋼鐵雄心 IV，各帶一個國家。執行：python -X utf8 war_play.py

Minecraft 陪玩也在同一個選單裡。用的是平常那一份設定和記憶，所以平常的曉妤日記要先關掉。
"""

from pathlib import Path
import sys

if not getattr(sys, "frozen", False):
  HERE = Path(__file__).resolve().parent
  sys.path[:0] = [str(HERE.parent / "minecraft"), str(HERE)]

import play  # noqa: E402  要最先匯入，它會設定資料的位置
from PyQt6.QtWidgets import QMenu  # noqa: E402

import war_brain  # noqa: E402
import war_orders as orders  # noqa: E402


class WarPetWindow(play.GamePetWindow):

  def __init__(self, brain):
    super().__init__(brain)
    self.companion_button.setToolTip("看畫面點評，或一起玩遊戲")

  def _countries(self, title: str, callback) -> QMenu:
    menu = QMenu(title, self)
    menu.setStyleSheet(play.MENU_STYLE)
    for tag in orders.HERS:
      menu.addAction(orders.name_of(tag), lambda tag=tag: callback(tag))
    return menu

  def _fill_play(self, menu: QMenu) -> None:
    brain = self.brain
    if brain.at_war:
      menu.addAction("不玩了（遊戲不會關掉）", brain.leave_game)
      menu.addAction("關閉麥克風" if brain.mic else "打開麥克風，一直聽我說話", self._toggle_mic)
      self._add_talk_menu(menu)
      menu.addMenu(self._countries(f"換一個國家給我帶（現在是{orders.name_of(brain.war.her)}）", brain.change_country))
      return
    super()._fill_play(menu)
    if not brain.game:
      menu.insertMenu(menu.actions()[1], self._countries("玩鋼鐵雄心 IV（實驗），我來帶…", brain.enter_war))


if __name__ == "__main__":
  sys.exit(play.main(war_brain.WarBrain, WarPetWindow))
