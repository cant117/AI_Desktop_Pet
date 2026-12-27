"""五子棋的規則和對手。棋盤是 15×15，0 是空的、1 是主人（黑）、2 是角色（白）。"""

import random

SIZE = 15
YOU, PET = 1, 2
LEVELS = ("讓我", "普通", "認真")
_DIRECTIONS = ((1, 0), (0, 1), (1, 1), (1, -1))
_OWN = (7, 35, 800, 15000, 800000)  # 五格裡已經有幾顆自己的棋
_BLOCK = (7, 15, 400, 1800, 100000)
# 每個難度會在前幾名的走法裡挑，以及挑錯的機率
_SLIPS = ((6, 0.55), (3, 0.2), (1, 0.0))


class Board:

  def __init__(self):
    self.cells = [[0] * SIZE for _ in range(SIZE)]
    self.moves = []
    self.line = []  # 連成五顆的位置
    self.winner = 0

  @property
  def is_over(self) -> bool:
    return bool(self.winner) or len(self.moves) == SIZE * SIZE

  def place(self, x: int, y: int, who: int) -> bool:
    if self.is_over or not (0 <= x < SIZE and 0 <= y < SIZE) or self.cells[y][x]:
      return False
    self.cells[y][x] = who
    self.moves.append((x, y))
    for dx, dy in _DIRECTIONS:
      line = [(x, y)]
      for sign in (1, -1):
        cx, cy = x + dx * sign, y + dy * sign
        while 0 <= cx < SIZE and 0 <= cy < SIZE and self.cells[cy][cx] == who:
          line.append((cx, cy))
          cx, cy = cx + dx * sign, cy + dy * sign
      if len(line) >= 5:
        self.line, self.winner = line, who
    return True

  def undo(self, count: int = 1) -> None:
    for x, y in self.moves[-count:]:
      self.cells[y][x] = 0
    del self.moves[-count:]
    self.line, self.winner = [], 0


def _scores(board: Board, who: int) -> dict:
  """每個空格的分數：看所有經過它的五格，算能連成幾顆、能擋掉幾顆。"""
  cells, scores = board.cells, {}
  for y in range(SIZE):
    for x in range(SIZE):
      for dx, dy in _DIRECTIONS:
        ex, ey = x + dx * 4, y + dy * 4
        if not (0 <= ex < SIZE and 0 <= ey < SIZE):
          continue
        window = [(x + dx * i, y + dy * i) for i in range(5)]
        stones = [cells[cy][cx] for cx, cy in window]
        mine = stones.count(who)
        theirs = 5 - mine - stones.count(0)
        if mine and theirs or mine + theirs == 5:
          continue
        value = _BLOCK[theirs] if theirs else _OWN[mine]
        for (cx, cy), stone in zip(window, stones):
          if not stone:
            scores[cx, cy] = scores.get((cx, cy), 0) + value
  return scores


def choose(board: Board, level: int, rng=random) -> tuple:
  if not board.moves:
    return SIZE // 2, SIZE // 2
  scores = _scores(board, PET)
  if not scores:
    return rng.choice([(x, y) for y in range(SIZE) for x in range(SIZE) if not board.cells[y][x]])
  ranked = sorted(scores, key=lambda cell: (scores[cell], rng.random()), reverse=True)
  among, chance = _SLIPS[level]
  # 自己差一顆就贏時不放水，才不會太假
  if scores[ranked[0]] < _OWN[4] and rng.random() < chance:
    return rng.choice(ranked[:among])
  return ranked[0]
