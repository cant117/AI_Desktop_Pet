"""各模組共用的例外。"""


class LLMError(Exception):
  """可以直接顯示給使用者看的錯誤。"""


class Cancelled(Exception):
  pass
