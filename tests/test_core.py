"""核心邏輯測試，使用本機假伺服器，不會連到任何真正的 AI 服務。

執行：python -m unittest discover tests
"""

from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import zipfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")  # 測試時不要真的跳出視窗
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image
from PyQt6.QtWebEngineWidgets import QWebEngineView  # noqa: F401  要在 QApplication 之前匯入
from PyQt6 import sip
from PyQt6.QtCore import QPoint, QRect
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QWidget
import requests

from petapp import llm, local_ai, panel, system, tts, weather
from petapp.bond import DAILY_CAP, Bond
from petapp import companion, gomoku, relation, stories
from petapp.brain import Brain, is_bedtime
from petapp.config import (
    BUILTIN_CHARACTER,
    DEFAULTS,
    GIRL_TUNING,
    Config,
    decrypt_key,
    encrypt_key,
    new_profile,
)
from petapp.files import MAX_TEXT_CHARS, AttachmentError, load_attachment
from petapp.live2d import (
    BUILTIN,
    ModelError,
    build_model,
    customize,
    import_models,
    list_characters,
    list_models,
)
from petapp.llm import Cancelled, LLMClient, LLMError, is_ollama
from petapp import diary
from petapp.memory import ReminderStore, check_changes, first_due, memory_prompt, merge_memory, parse_diary, select_memory
from petapp.pet_window import LOAD_FAILED, PetWindow, load_failed_reason
from petapp.persona import CHAT_NOTE, DEFAULT_CARD, clean_card, doing, from_file, to_file
from petapp.state import StateStore
from petapp.text import (
    SentenceSplitter,
    clean_reply,
    delivery,
    for_history,
    speakable,
    to_traditional,
    with_mood,
)
from petapp.tools import TOOL_NOTE, TOOLS, ToolRunner, may_need_tool, obvious_tools, spoken_repeat, wants_action, wants_focus
from petapp.workers import ChatWorker
from petapp.voice import MAX_SPOKEN, TOO_LONG, Line, brighten, mouth_envelope


class FakeServer:
  """依序回傳預先準備的回應，並記下收到的請求。"""

  def __init__(self, *replies):
    self.requests = []
    self.replies = replies = list(replies)
    outer = self

    class Handler(BaseHTTPRequestHandler):

      def log_message(self, *args):
        pass

      def do_GET(self):
        self.do_POST()

      def do_POST(self):
        size = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(size) or b"null")
        outer.requests.append((self.path, dict(self.headers), body))
        status, events = replies.pop(0)
        self.send_response(status)
        self.end_headers()
        if isinstance(events, bytes):
          self.wfile.write(events)
          return
        if status != 200 or isinstance(events, dict):
          self.wfile.write(json.dumps(events).encode())
          return
        for event in events:
          if isinstance(event, float):
            time.sleep(event)
            continue
          try:
            self.wfile.write(b"data: " + json.dumps(event).encode() + b"\n\n")
            self.wfile.flush()
          except OSError:
            return

    self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    self.server.daemon_threads = True
    self.url = f"http://127.0.0.1:{self.server.server_port}"
    threading.Thread(target=self.server.serve_forever, daemon=True).start()

  def close(self):
    self.server.shutdown()
    self.server.server_close()


def openai_text(*parts, finish="stop"):
  return [{"choices": [{"delta": {"content": p}}]} for p in parts] + [
      {"choices": [{"delta": {}, "finish_reason": finish}]}
  ]


class LLMTest(unittest.TestCase):

  def test_short_keyword_request(self):
    for provider in ("openai", "anthropic", "ollama"):
      client = LLMClient(new_profile(provider, model="m", api_key="測試"))
      with mock.patch.object(client, "_request", return_value={"text": "昆蟲、甲蟲"}) as request:
        self.assertEqual(client.keywords("那次在哪找到的？"), "昆蟲、甲蟲")
        body = request.call_args.args[0]
        self.assertNotIn("tools", body)
        self.assertEqual(body["messages"][-1]["content"], "那次在哪找到的？")
        self.assertNotIn("曉妤", str(body))
        self.assertIn("同義詞", str(body))
        options = body.get("options", body)
        self.assertEqual(options["temperature"], 0)
        self.assertEqual(options.get("num_predict", options.get("max_tokens")), 40)

  def test_keyword_context_matches_long_chat(self):
    profile = new_profile("ollama", model="m")
    short = LLMClient(profile)
    messages = [{"role": "user", "content": "歷史訊息" * 2400}]
    short.match_chat_context("原本人設", messages, 300, None)
    with mock.patch.object(short, "_request", return_value={"text": "烘焙"}) as request:
      short.keywords("以前學過什麼？")
      body = request.call_args.args[0]
      self.assertEqual(body["options"]["num_ctx"], 16384)
      self.assertNotIn("歷史訊息", str(body))
      self.assertNotIn("原本人設", str(body))
      self.assertNotIn("num_ctx", str(profile))

  def test_rewrite_fallback(self):
    for case in ("成功", "取消改寫", "連線失敗", "逾時", "取消對話"):
      with self.subTest(case=case):
        query = "我上次去哪裡看小生物？"
        today = date(2026, 3, 4)
        journal = {"2025-02-02": "在林場發現獨角仙", "2025-02-03": "洗了窗簾"}
        entries = [(f"2026-02-0{i}", f"[09:00] 試種花草第{i}次") for i in range(1, 7)]
        journal.update(entries)
        notes = diary.Notes([("", "原有資料")], entries, [], 6)
        initial = "（現在是 下午）\n" + notes.prompt(query, today, journal)
        words = "獨角仙、瓢蟲、觀察、昆蟲、甲蟲、捉蟲"
        request = (query, journal, today, notes)
        worker = ChatWorker({}, "人設", [], initial, None, 90, 0.7, remember=query, recall_request=request)
        worker._client = mock.Mock()
        worker._client.chat.return_value = "好的"
        entered, release = threading.Event(), threading.Event()

        def rewrite(text):
          entered.set()
          if case in ("逾時", "取消對話"):
            release.wait(2)
          if case == "取消改寫":
            raise Cancelled()
          if case == "連線失敗":
            raise LLMError("離線")
          return words

        with mock.patch("petapp.workers.LLMClient") as client, mock.patch(
            "petapp.workers.RECALL_TIMEOUT", 0.08 if case == "逾時" else 2):
          short = client.return_value
          short.keywords.side_effect = rewrite
          short.cancel.side_effect = release.set
          worker.start()
          if case == "取消對話":
            self.assertTrue(entered.wait(1))
            worker.cancel()
          self.assertTrue(worker.wait(1000))
          release.set()
          short.keywords.assert_called_once_with(query)
          short.pick_diary.assert_not_called()
          if case in ("逾時", "取消對話"):
            short.cancel.assert_called_once()
          if case == "取消對話":
            worker._client.chat.assert_not_called()
            continue
          worker._client.chat.assert_called_once()
          prompt = worker._client.chat.call_args.args[1][-1]["content"]
          if case == "成功":
            self.assertTrue(prompt.startswith("（現在是 下午）\n【你記得的主人的事】\n"))
            self.assertIn("- 原有資料\n", prompt)
            self.assertIn("- 395 天前，在林場發現獨角仙\n", prompt)
            self.assertEqual(prompt.count("試種花草"), 5)
            self.assertNotIn("[09:00]", prompt)
            self.assertEqual(prompt.partition("\n\n")[2], initial.partition("\n\n")[2])
            self.assertNotIn("瓢蟲", prompt)
            self.assertNotIn("窗簾", prompt)
          else:
            self.assertEqual(prompt, initial)
          self.assertEqual(worker.remember, query)

  def serve(self, *replies, **profile):
    llm._quirks.clear()
    server = FakeServer(*replies)
    self.addCleanup(server.close)
    data = {"kind": "openai", "base_url": server.url, "model": "m", "api_key": "k"}
    data.update(profile)
    return server, LLMClient(data)

  def ask(self, client, **kwargs):
    return client.chat("系統", [{"role": "user", "content": "嗨"}], **kwargs)

  def test_openai_stream(self):
    server, client = self.serve((200, openai_text("你", "好")))
    seen = []
    self.assertEqual(self.ask(client, on_text=seen.append), "你好")
    self.assertEqual(seen, ["你", "你好"])
    path, headers, body = server.requests[0]
    self.assertEqual(path, "/chat/completions")
    self.assertEqual(headers["Authorization"], "Bearer k")
    self.assertEqual(body["messages"][0], {"role": "system", "content": "系統"})

  def test_openai_tool_loop(self):
    calls = [
        {"choices": [{"delta": {"tool_calls": [
            {"index": 0, "id": "a", "function": {"name": "set_reminder", "arguments": ""}}]}}]},
        {"choices": [{"delta": {"tool_calls": [
            {"index": 0, "function": {"arguments": '{"minutes":'}}]}}]},
        {"choices": [{"delta": {"tool_calls": [
            {"index": 0, "function": {"arguments": " 5}"}}]}, "finish_reason": "tool_calls"}]},
    ]
    server, client = self.serve((200, calls), (200, openai_text("好了")))
    ran = []
    reply = self.ask(client, tools=TOOLS, run_tool=lambda n, a: ran.append((n, a)) or "ok")
    self.assertEqual(reply, "好了")
    self.assertEqual(ran, [("set_reminder", {"minutes": 5})])
    messages = server.requests[1][2]["messages"]
    self.assertEqual(messages[-2]["tool_calls"][0]["id"], "a")
    self.assertEqual(messages[-1], {"role": "tool", "tool_call_id": "a", "content": "ok"})

  def ollama(self, *replies, **profile):
    """假的伺服器不在 11434，所以直接指定格式。"""
    server, client = self.serve(*[
        (status, "\n".join(map(json.dumps, events)).encode() if isinstance(events, list) else events)
        for status, events in replies
    ], extra={"reasoning_effort": "none"}, **profile)
    client.kind = "ollama"
    return server, client

  def test_ollama_native(self):
    call = {"function": {"name": "set_reminder", "arguments": {"minutes": 5}}}
    server, client = self.ollama(
        (200, [{"message": {"content": "", "tool_calls": [call]}}, {"done": True, "done_reason": "stop"}]),
        (200, [{"message": {"content": "設"}}, {"message": {"content": "好了"}}, {"done": True}]),
    )
    seen, ran = [], []
    reply = self.ask(
        client, tools=TOOLS, run_tool=lambda n, a: ran.append((n, a)) or "ok", on_text=seen.append
    )
    self.assertEqual((reply, seen), ("設好了", ["設", "設好了"]))
    self.assertEqual(ran, [("set_reminder", {"minutes": 5})])
    path, _, body = server.requests[0]
    self.assertEqual(path, "/api/chat")
    self.assertEqual(body["options"]["num_ctx"], 8192)
    self.assertIs(body["think"], False)
    self.assertNotIn("reasoning_effort", body)
    messages = server.requests[1][2]["messages"]
    self.assertEqual(messages[-2]["tool_calls"], [call])
    self.assertEqual(messages[-1], {"role": "tool", "tool_name": "set_reminder", "content": "ok"})

  def test_ollama_long_text_and_images(self):
    server, client = self.ollama(*[(200, [{"message": {"content": "好"}, "done": True}])] * 2)
    client.chat("系統", [{"role": "user", "content": "字" * 12000}])
    self.assertEqual(server.requests[0][2]["options"]["num_ctx"], 16384)
    client.chat("系統", [{"role": "user", "content": [
        {"type": "image", "data": "QUJD"}, {"type": "text", "text": "這是什麼"}]}])
    self.assertEqual(
        server.requests[1][2]["messages"][1],
        {"role": "user", "content": "這是什麼", "images": ["QUJD"]},
    )

  def test_ollama_errors(self):
    _, client = self.ollama((404, {"error": "model 'm' not found"}))
    with self.assertRaisesRegex(LLMError, "找不到這個模型"):
      self.ask(client)
    _, client = self.ollama((200, [{"message": {"content": "嗨"}}, {"error": "out of memory"}]))
    with self.assertRaisesRegex(LLMError, "out of memory"):
      self.ask(client)
    server, client = self.ollama(
        (400, {"error": "m does not support tools"}), (200, [{"message": {"content": "好"}}])
    )
    self.assertEqual(self.ask(client, tools=TOOLS, run_tool=lambda n, a: "ok"), "好")
    self.assertNotIn("tools", server.requests[1][2])

  def test_ollama_retries_when_stuck(self):
    server, client = self.ollama(
        (200, [{"message": {"content": "啊啊啊"}}, {"error": "prediction aborted, token repeat limit reached"}]),
        (200, [{"message": {"content": "好"}}]),
    )
    self.assertEqual(self.ask(client), "好")
    self.assertEqual(len(server.requests), 2)

  def test_tools_are_picked_first(self):
    call = {"function": {"name": "set_reminder", "arguments": {"minutes": 10, "content": "洗衣服"}}}
    server, client = self.ollama(
        (200, [{"message": {"tool_calls": [call]}}]),
        (200, [{"message": {"content": "", "tool_calls": [call]}}]),
        (200, [{"message": {"content": "設好了[開心]"}}]),
    )
    ran, said = [], []

    class Runner:
      definitions = staticmethod(lambda: TOOLS)

      def __call__(self, name, arguments):
        ran.append((name, arguments))
        return "提醒已設定"

    worker = ChatWorker({}, "人設", [], "提醒我洗衣服", Runner(), 99, 0.7, tool_request="提醒我洗衣服")
    worker._client = client
    worker.succeeded.connect(lambda *reply: said.append(reply))
    worker.run()
    self.assertEqual(said, [("設好了", "happy")])
    self.assertEqual(ran, [("set_reminder", {"minutes": 10, "content": "洗衣服"})])  # 不會重複設定
    self.assertNotIn("人設", server.requests[0][2]["messages"][0]["content"])
    self.assertNotIn("look_at_screen", json.dumps(server.requests[0][2]["tools"]))
    self.assertIn("提醒已設定", server.requests[1][2]["messages"][-1]["content"])
    self.assertTrue(may_need_tool("你看我螢幕") and not may_need_tool("你好可愛"))

  def test_ollama_detection(self):
    url = lambda base, kind="openai": {"kind": kind, "base_url": base}
    self.assertTrue(is_ollama(url("http://localhost:11434/v1")))
    self.assertEqual(LLMClient(url("http://localhost:11434/v1/")).base_url, "http://127.0.0.1:11434")
    for profile in (url("http://localhost:1234/v1"), url("https://ollama.com/v1"),
                    url("http://localhost:x/v1"), url(""), url("http://localhost:11434", "anthropic"), None):
      self.assertFalse(is_ollama(profile))

  def test_tool_loop_is_bounded(self):
    call = [{"choices": [{"delta": {"tool_calls": [
        {"index": 0, "id": "a", "function": {"name": "x", "arguments": "{}"}}]},
        "finish_reason": "tool_calls"}]}]
    server, client = self.serve(*[(200, call)] * 5)
    self.ask(client, tools=TOOLS, run_tool=lambda n, a: "ok")
    self.assertEqual(len(server.requests), 5)
    self.assertEqual(server.requests[-1][2]["tool_choice"], "none")

  def test_anthropic_tool_loop_keeps_blocks(self):
    first = [
        {"type": "message_start", "message": {}},
        {"type": "content_block_start", "index": 0,
         "content_block": {"type": "thinking", "thinking": "", "signature": ""}},
        {"type": "content_block_delta", "index": 0,
         "delta": {"type": "signature_delta", "signature": "sig"}},
        {"type": "content_block_stop", "index": 0},
        {"type": "content_block_start", "index": 1,
         "content_block": {"type": "tool_use", "id": "t", "name": "open_browser", "input": {}}},
        {"type": "content_block_delta", "index": 1,
         "delta": {"type": "input_json_delta", "partial_json": '{"url": "a.com"}'}},
        {"type": "message_delta", "delta": {"stop_reason": "tool_use"}},
    ]
    second = [
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "開好了"}},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}},
    ]
    server, client = self.serve((200, first), (200, second), kind="anthropic")
    self.assertEqual(self.ask(client, tools=TOOLS, run_tool=lambda n, a: "ok"), "開好了")
    path, headers, body = server.requests[0]
    self.assertEqual(path, "/v1/messages")
    self.assertEqual(headers["x-api-key"], "k")
    self.assertNotIn("temperature", body)
    self.assertIn("input_schema", body["tools"][0])
    messages = server.requests[1][2]["messages"]
    self.assertEqual(messages[1]["content"][0]["signature"], "sig")
    self.assertEqual(messages[1]["content"][1]["input"], {"url": "a.com"})
    self.assertEqual(messages[2]["content"][0]["tool_use_id"], "t")

  def test_unsupported_parameters_are_learned(self):
    server, client = self.serve(
        (400, {"error": {"message": "Use 'max_completion_tokens' instead of 'max_tokens'"}}),
        (400, {"error": {"message": "Unsupported value: 'temperature'"}}),
        (200, openai_text("好")),
        (200, openai_text("好")),
    )
    self.assertEqual(self.ask(client, max_tokens=99), "好")
    self.ask(client, max_tokens=99)
    body = server.requests[3][2]
    self.assertEqual(body["max_completion_tokens"], 99)
    self.assertNotIn("max_tokens", body)
    self.assertNotIn("temperature", body)

  def test_retry_when_thinking_uses_all_tokens(self):
    server, client = self.serve(
        (200, openai_text(finish="length")), (200, openai_text("好"))
    )
    self.assertEqual(self.ask(client, max_tokens=50), "好")
    self.assertGreater(server.requests[1][2]["max_tokens"], 2000)

  def test_errors_are_readable(self):
    _, client = self.serve((401, {"error": {"message": "bad key"}}))
    with self.assertRaisesRegex(LLMError, "金鑰無效"):
      self.ask(client)
    with self.assertRaisesRegex(LLMError, "還沒有設定 API 金鑰"):
      self.ask(LLMClient({"base_url": "https://example.com", "model": "m"}))
    with self.assertRaisesRegex(LLMError, "還沒有選擇模型"):
      self.ask(LLMClient({"base_url": "http://localhost:1"}))
    with self.assertRaisesRegex(LLMError, "Ollama"):
      self.ask(LLMClient({"base_url": "http://127.0.0.1:1", "model": "m"}))

  def test_localhost_skips_slow_ipv6(self):
    url = lambda text: LLMClient({"base_url": text}).base_url
    self.assertEqual(url("http://localhost:1234/v1/"), "http://127.0.0.1:1234/v1")
    self.assertEqual(url("http://localhost.example.com/v1"), "http://localhost.example.com/v1")

  def test_cancel_interrupts_stream(self):
    _, client = self.serve((200, openai_text("a") [:1] + [3.0] + openai_text("b")))
    threading.Timer(0.4, client.cancel).start()
    with self.assertRaises(Cancelled):
      self.ask(client)

  def test_list_models(self):
    _, client = self.serve((200, {"data": [{"id": "models/b"}, {"id": "a"}]}))
    self.assertEqual(client.list_models(), ["a", "b"])


class VoiceTest(unittest.TestCase):

  def serve(self, kind, *replies, key="secret", model="m"):
    server = FakeServer(*replies)
    self.addCleanup(server.close)
    return server, {
        "id": "s", "name": "測試", "kind": kind, "base_url": server.url, "model": model, "api_key": key,
    }

  def test_fish(self):
    voice = "a" * 32
    item = {
        "_id": voice, "title": "貓娘", "type": "tts", "state": "trained", "source": "voice_design",
        "samples": [{"audio": "https://x/a.mp3"}], "tags": ["cute"], "languages": ["zh"],
    }
    server, service = self.serve(
        "fish", (200, b"mp3"), (200, item), (200, {"items": [item, {**item, "_id": "b", "dmca_taken_down": True}]}),
        (200, {"items": []}),
    )
    self.assertEqual(tts.synthesize(service, voice, "你好", 300), b"mp3")
    path, headers, body = server.requests[0]
    self.assertEqual((path, headers["model"], headers["Authorization"]), ("/v1/tts", "m", "Bearer secret"))
    self.assertEqual((body["reference_id"], body["prosody"]["speed"]), (voice, 2.0))
    server.replies.insert(0, (200, b"mp3"))
    tts.synthesize({**service, "model": "s3-pro-free"}, voice, "你好", 6)
    self.assertNotIn("prosody", server.requests[1][2])  # 免費模型帶語速會回傳 400
    found = tts.resolve(service, f"https://fish.audio/zh-CN/m/{voice}/?x=1")
    self.assertEqual((found["voice"], found["name"]), (voice, "貓娘"))
    self.assertIn("原創設計", found["detail"])
    self.assertEqual([i["voice"] for i in tts.search(service, "貓")], [voice])
    with self.assertRaisesRegex(tts.TTSError, "看不出"):
      tts.resolve(service, "https://fish.audio/")

  def test_elevenlabs(self):
    owner, voice = "f" * 64, "sB1b5zUrxQVAFl2PhZFp"
    server, service = self.serve(
        "elevenlabs", (200, b"mp3"), (200, {"voices": [{"voice_id": "mine", "name": "A"}]}),
        (200, {"voices": [{"voice_id": voice, "name": "Alita", "public_owner_id": owner}]}),
        (200, {"voice_id": "added"}),
    )
    tts.synthesize(service, voice, "嗨", 50)
    path, headers, body = server.requests[0]
    self.assertTrue(path.startswith(f"/v1/text-to-speech/{voice}?"))
    self.assertEqual(headers["xi-api-key"], "secret")
    self.assertNotIn("Authorization", headers)
    self.assertEqual(body["voice_settings"]["speed"], 1.2)
    mine, shared = tts.search(service, "x")
    self.assertEqual(tts.adopt(service, mine)["voice"], "mine")
    self.assertEqual(tts.adopt(service, shared)["voice"], "added")
    self.assertEqual(server.requests[-1][0], f"/v1/voices/add/{owner}/{voice}")
    link = tts.resolve(service, f"https://elevenlabs.io/app/voice-lab/share/{owner}/{voice}")
    self.assertEqual((link["owner"], link["voice"]), (owner, voice))
    with self.assertRaisesRegex(tts.TTSError, "看不出"):
      tts.resolve(service, "../../v1/user")

  def test_minimax(self):
    name = "Chinese (Mandarin)_News_Anchor"
    server, service = self.serve(
        "minimax", (200, {"data": {"audio": b"mp3".hex()}, "base_resp": {"status_code": 0}}),
        (200, {"base_resp": {"status_code": 1004, "status_msg": "bad"}}),
        (200, {"data": None, "base_resp": {"status_code": 0}}),
        (200, {"system_voice": [{"voice_id": name, "voice_name": "Anchor"}], "base_resp": {"status_code": 0}}),
    )
    self.assertEqual(tts.synthesize(service, name, "嗨", 0), b"mp3")
    self.assertEqual(server.requests[0][2]["voice_setting"]["voice_id"], name)
    with self.assertRaisesRegex(tts.TTSError, "金鑰無效"):
      tts.synthesize(service, name, "嗨", 0)
    with self.assertRaisesRegex(tts.TTSError, "沒有回傳聲音"):
      tts.synthesize(service, name, "嗨", 0)
    self.assertEqual(tts.search(service, "anchor")[0]["voice"], name)

  def test_openai_compatible(self):
    server, service = self.serve("openai", (200, b"mp3"), (404, {}), key="")
    self.assertEqual(tts.synthesize(service, "alloy", "嗨", 0), b"mp3")  # 本機服務不需要金鑰
    self.assertNotIn("Authorization", server.requests[0][1])
    with self.assertRaisesRegex(tts.TTSError, "貼上音色"):
      tts.search(service, "")
    self.assertEqual(tts.resolve(service, "alloy")["voice"], "alloy")
    server, service = self.serve(
        "siliconflow", (200, {"result": [{"uri": "speech:me:a:b", "customName": "me"}]})
    )
    voices = tts.search(service, "")
    self.assertEqual((voices[0]["voice"], voices[1]["voice"]), ("speech:me:a:b", "m:anna"))

  def test_errors(self):
    server, service = self.serve(
        "fish", (401, {"message": "Invalid Token"}), (302, {}), (402, {"detail": {"message": "quota"}})
    )
    for message in ("金鑰無效.*Invalid Token", "302", "餘額不足.*quota"):
      with self.assertRaisesRegex(tts.TTSError, message) as caught:
        tts.synthesize(service, "v", "嗨", 0)
      self.assertNotIn("secret", str(caught.exception))
    remote = {**service, "base_url": "https://example.com", "api_key": ""}
    with self.assertRaisesRegex(tts.TTSError, "請先填寫"):
      tts.synthesize(remote, "v", "嗨", 0)
    with self.assertRaisesRegex(tts.TTSError, "https"):
      tts.synthesize({**service, "base_url": ""}, "v", "嗨", 0)
    with self.assertRaisesRegex(tts.TTSError, "沒有可以試聽"):
      tts.download_sample("file:///C:/x.mp3")


class LegacyZipInfo(zipfile.ZipInfo):
  """模擬舊壓縮軟體：檔名用本地編碼寫入，也不標示 UTF-8。"""

  def _encodeFilenameFlags(self):
    return self.raw_name, 0


class LocalTest(unittest.TestCase):

  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.folder = folder.name

  def path(self, name):
    return os.path.join(self.folder, name)

  def test_key_encryption(self):
    stored = encrypt_key("sk-test")
    self.assertNotIn("sk-test", stored)
    self.assertEqual(decrypt_key(stored), "sk-test")
    self.assertEqual(decrypt_key("dpapi:broken"), "")

  def test_migration_keeps_persona_and_key(self):
    with open(self.path("config.json"), "w", encoding="utf-8") as f:
      json.dump({
          "persona": "芽衣",
          "voice": {"role": "zh-TW-HsiaoYuNeural", "pitch": 9, "volume": 40},
          "appearance": {"model": "fish"},
      }, f)
    with open(self.path("key.txt"), "w", encoding="utf-8") as f:
      f.write("sk-old\n")
    config = Config(self.path("config.json"), self.path("key.txt"))
    self.assertEqual(config.persona("fish"), "芽衣")
    self.assertIn("女僕小貓娘", config.persona("other"))
    self.assertNotIn("2 月 22 日", config.persona("other"))
    self.assertNotIn(DEFAULT_CARD["name"], json.dumps(config.card("other"), ensure_ascii=False))
    self.assertIn(DEFAULT_CARD["name"], config.persona(BUILTIN_CHARACTER))
    self.assertEqual(config.voice("fish")["pitch"], 9)
    self.assertEqual(config.voice("other")["pitch"], GIRL_TUNING["pitch"])
    self.assertEqual(config.voice("other")["volume"], 40)  # 音量是共用的
    self.assertEqual(decrypt_key(config.chat_profile()["api_key"]), "sk-old")
    with open(self.path("config.json"), encoding="utf-8") as f:
      self.assertNotIn("sk-old", f.read())
    config["profiles"] = []
    config["apps"] = {}
    config.save()
    again = Config(self.path("config.json"), self.path("key.txt"))
    self.assertEqual(again.persona("fish"), "芽衣")
    self.assertEqual(again["profiles"], [])
    self.assertEqual(again["apps"], {})

  def test_fresh_install_has_no_service(self):
    config = Config(self.path("new.json"), self.path("none.txt"))
    self.assertEqual(config["profiles"], [])
    self.assertFalse(config.can_chat())
    config["profiles"] = [{"id": "a", "base_url": "https://x.com", "api_key": ""}]
    config["chat_profile"] = "a"
    self.assertFalse(config.can_chat())
    config["profiles"][0]["base_url"] = "http://localhost:11434/v1"
    self.assertTrue(config.can_chat())

  def test_sentences(self):
    def stream(text):
      splitter, out = SentenceSplitter(), []
      for end in range(1, len(text) + 1):
        out += splitter.feed(clean_reply(text[:end], streaming=True)[0])
      return out + splitter.feed(clean_reply(text)[0], final=True)

    self.assertEqual(
        stream("哼！才不是等你呢。今天外面很冷，記得多穿一點喔！晚安[害羞]"),
        ["哼！才不是等你呢。", "今天外面很冷，記得多穿一點喔！", "晚安"],
    )
    self.assertEqual(stream("（轉頭。偷看）你回來啦？！我等好久。"), ["你回來啦？！", "我等好久。"])
    self.assertEqual(stream("*跳起來！* 太好了呢！"), ["太好了呢！"])
    self.assertEqual(stream("版本是 3.5.1 喔，看 https://a.b/c?d=1 吧"), ["版本是 3.5.1 喔，看  吧"])
    self.assertEqual(stream("<think>先想。再想。</think>你好呀主人。"), ["你好呀主人。"])
    self.assertNotIn("print", "".join(stream("給你程式碼。\n```\nprint(1)。\n```\n這樣就可以了。")))
    # 使用工具後重新開始寫，前一段不會重複念
    splitter = SentenceSplitter()
    self.assertEqual(splitter.feed("我看一下喔。好"), ["我看一下喔。"])
    self.assertEqual(splitter.feed("現在是晴天。", final=True), ["現在是晴天。"])

  def test_delivery(self):
    self.assertEqual(speakable("（笑）欸嘿嘿～～曉妤在喵～"), "欸嘿嘿～，曉妤在喵～")
    slow, normal, quick = (delivery(x) for x in ("嗚…", "好喔。」", "太好了！！"))
    self.assertLess(slow[0], normal[0])
    self.assertLess(normal[0], quick[0])
    self.assertGreater(slow[2], quick[2])
    self.assertEqual(delivery("沒有標點")[:2], (0, 0))
    self.assertEqual(for_history("（抖耳朵）好喔（笑）！"), "好喔！")
    self.assertEqual(for_history("（點頭）"), "（點頭）")
    self.assertEqual(for_history("欸？嗯…主人累了嗎"), "主人累了嗎")
    self.assertEqual([for_history(x) for x in ("嗯…", "欸嘿嘿，好呀", "啊哈哈")], ["嗯…", "欸嘿嘿，好呀", "啊哈哈"])
    self.assertEqual(to_traditional("想吃什么？十分鐘后，皇后和老么"), "想吃什麼？十分鐘後，皇后和老么")
    self.assertEqual(clean_reply("加油！[鼓勵]"), ("加油！", ""))
    for raw, text in (("「好的，主人。」[開心]", "好的，主人。"), ("（抬頭）\n「好～」", "（抬頭）\n好～"),
                      ("「甲」是乙", "「甲」是乙"), ("「甲」和「乙」", "「甲」和「乙」"), ("「他說「好」喔」", "他說「好」喔")):
      self.assertEqual(clean_reply(raw)[0], text)
    self.assertEqual(clean_reply("曉妤：「好喔」", name="曉妤")[0], "好喔")
    self.assertEqual(clean_reply("曉妤好開心", name="曉妤")[0], "曉妤好開心")
    self.assertEqual(clean_reply("曉妤", streaming=True, name="曉妤")[0], "")
    self.assertEqual(clean_reply("（抬頭）「好的，主", streaming=True)[0], "（抬頭）好的，主")
    self.assertEqual(clean_reply("歡迎回來～（開心）"), ("歡迎回來～", "happy"))
    self.assertEqual(clean_reply("設好了\\[開心\\]"), ("設好了", "happy"))
    for end in ("\\", "\\[", "\\[開", "\\[開心", "\\[開心\\"):
      self.assertEqual(clean_reply("設好了" + end, streaming=True)[0], "設好了")
    now = datetime(2026, 12, 27, 21, 10)
    self.assertEqual(doing(now), doing(now.replace(minute=50)))
    self.assertTrue(all(doing(now.replace(hour=h)) for h in range(24)))

  def test_speech_line(self):
    gate = threading.Event()

    def make(text):
      if text.startswith("第一"):
        gate.wait(5)  # 第一句比較慢，播放順序也不能亂
      return text.encode(), "", 0

    line = Line(make, 2)
    line.feed("第一句話在這裡。第二句話也寫好了，跟著準備。還沒")
    clips = [line.ready.get(timeout=2), line.ready.get(timeout=2)]
    self.assertTrue(clips[1].done.wait(2))
    self.assertFalse(clips[0].done.is_set())
    gate.set()
    self.assertTrue(clips[0].done.wait(2))
    self.assertEqual([c.audio.decode()[:2] for c in clips], ["第一", "第二"])
    line.cancel()
    line.feed("第一句話在這裡。第二句話也寫好了，跟著準備。還沒說完。", final=True)
    self.assertIsNone(line.ready.get(timeout=2))
    self.assertTrue(line.ready.empty())

    line = Line(lambda text: (b"", "", 0), 2)
    line.feed("這是一句剛好有十五個字的話喔。" * 40, final=True)
    said = [clip.item for clip in iter(line.ready.get, None)]
    self.assertEqual((said[-1], said.count(TOO_LONG)), (TOO_LONG, 1))
    self.assertLessEqual(sum(map(len, said[:-1])), MAX_SPOKEN)

  def test_girl_voice(self):
    config = Config(self.path("g.json"), self.path("none.txt"))
    default, other = DEFAULTS["voice"]["role"], "zh-TW-HsiaoYuNeural"
    for folder, voice in (("a", {}), ("b", {"role": default}), ("c", {"role": other}),
                          ("d", {"role": default, "pitch": 5})):
      config.character(folder, create=True)["voice"] = voice
    tuning = lambda folder: tuple(config.voice(folder)[k] for k in ("pitch", "rate", "tone"))
    self.assertEqual((tuning("a"), tuning("b")), (tuple(GIRL_TUNING[k] for k in ("pitch", "rate", "tone")),) * 2)
    self.assertEqual(tuning("c"), (10, 6, 0))  # 其他聲音維持原樣
    self.assertEqual(tuning("d"), (5, 6, 0))  # 自己調過的不改

    raw = b"\x00\x10" * 44100  # 立體聲半秒
    self.assertAlmostEqual(len(brighten(raw, 44100, 2, 16)) / len(raw), 1 / 1.16, places=2)

  def test_custom_voice(self):
    config = Config(self.path("v.json"), self.path("none.txt"))
    service = {"id": "s1", "name": "F", "kind": "fish", "base_url": "https://x", "model": "m", "api_key": ""}
    config["tts_services"] = [service]
    config["voices"] = [
        {"id": "a", "name": "貓娘", "service": "s1", "voice": "id1"},
        {"id": "b", "name": "七海", "service": "edge", "voice": "ja-JP-NanamiNeural"},
    ]
    for role, folder in (("custom:a", "x"), ("custom:b", "y"), ("custom:gone", "z")):
      config.character(folder, create=True)["voice"] = {"role": role}
    self.assertEqual(config.voice("x")["custom"], {"service": service, "voice": "id1"})
    self.assertEqual(config.voice("y")["role"], "ja-JP-NanamiNeural")
    self.assertNotIn("custom", config.voice("y"))
    self.assertEqual(config.voice("z")["role"], DEFAULTS["voice"]["role"])  # 音色已刪除
    config["tts_services"] = []
    self.assertNotIn("custom", config.voice("x"))

  def test_memory(self):
    text, add, remove = parse_diary(
        '好的 {"diary": "主人養了貓\n叫布丁", "add": {"profile": ["養了一隻貓叫布丁"], "x": 1}, "remove": ["愛喝咖啡"]}'
    )
    self.assertIn("布丁", text)
    memory = {"profile": ["養了一隻貓"], "habits": ["愛喝咖啡", "熬夜"], "games": [], "notes": []}
    merged = merge_memory(memory, add, remove)
    self.assertEqual(merged["profile"], ["養了一隻貓叫布丁"])  # 較完整的取代舊的
    self.assertEqual(merged["habits"], ["熬夜"])
    self.assertEqual(merge_memory(merged, add, []), merged)  # 不重複
    many = merge_memory(merged, {"notes": [f"計畫{i}" for i in range(20)]}, [])
    self.assertEqual(many["notes"][-1], "計畫19")
    self.assertEqual(len(many["notes"]), 20)  # 只限制提示詞，不刪除原始記憶
    self.assertEqual(len(select_memory(many, date.today())["notes"]), 6)
    broken = '{"diary": "他說\\"好\\"", "add": {"profile": ["a" "b"]}}'
    self.assertEqual(parse_diary(broken), ('他說"好"', {k: [] for k in merged}, []))
    for bad in ('{"diary": ""}', "沒有 JSON", '{"diary": ["x"]}'):
      with self.assertRaises(ValueError):
        parse_diary(bad)

  def test_diary_keeps_only_what_was_said(self):
    day = date(2026, 12, 25)
    turns = [
        ["2026-12-25T20:00:00", "我生日是三月八號，明天要交報告", "你生日是十二月喔"],
        ["2026-12-25T20:01:00", "我不喝咖啡了，改喝奶茶", "好"],
    ]
    _, add, _ = parse_diary(
        '{"diary": "x", "add": {"profile": [{"生日": "三月八號"}, "1998年12月16日出生"], '
        '"habits": "改喝奶茶", "notes": ["明天要交報告", "想去日本旅行"]}}'
    )
    text, add, remove = check_changes(turns, day, "明天要交報告", add, ["愛喝咖啡", "養了一隻貓"])
    self.assertEqual(text, "明天（12月26日）要交報告")
    self.assertEqual(add["profile"], ["生日：三月八號"])
    self.assertCountEqual(add["habits"], ["改喝奶茶", "不喝咖啡了"])
    self.assertEqual(add["notes"], ["明天（12月26日）要交報告"])
    self.assertEqual(remove, ["愛喝咖啡"])
    self.assertEqual(check_changes(turns[:1], day, "x", {}, ["愛喝咖啡"])[2], [])
    memory = merge_memory({}, add, [])
    self.assertNotIn("已經過了", memory_prompt(memory, date(2026, 12, 26)))
    self.assertIn("報告（已經過了）", memory_prompt(memory, date(2026, 12, 27)))

  def test_diary_dates(self):
    today = date(2026, 12, 26)  # 星期六
    pinned = diary.pin_dates("明天考試", today)
    self.assertEqual(pinned, "明天（12月27日）考試")
    self.assertEqual(diary.pin_dates(pinned, today), pinned)
    self.assertEqual(diary.pin_dates("明天3點", today), "明天（12月27日）3點")
    self.assertEqual(diary.pin_dates("明天（12 月 27 日）", today), "明天（12月27日）")
    self.assertEqual(diary.pin_dates("大後天和下週三", today), "大後天（12月29日）和下週三（12月30日）")
    for text, first, last in (
        ("昨天聊了什麼", (12, 25), (12, 25)),
        ("上週五我說了什麼", (12, 18), (12, 18)),
        ("上週我們聊什麼", (12, 14), (12, 20)),
        ("三天前", (12, 23), (12, 23)),
        ("12/20 那天", (12, 20), (12, 20)),
        ("上個月", (11, 1), (11, 30)),
    ):
      self.assertEqual(
          diary.mentioned_days(text, today), (date(2026, *first), date(2026, *last)), text
      )
    self.assertEqual(diary.mentioned_days("12月30日", today)[0], date(2025, 12, 30))
    for text in ("明天要考試", "你好", "99/99", "1.5 加 2"):
      self.assertIsNone(diary.mentioned_days(text, today), text)

  def test_diary_recall(self):
    def recalled(*args):
      return "\n".join(s for _, s in diary.recall_rows(*args, notes=False))

    today = date(2026, 12, 26)
    journal = {}
    for day, text in (
        ("2026-11-02", "主人說家裡的貓咪叫布丁，今年三歲。"),
        ("2026-12-10", "主人在玩 Minecraft，蓋了一座城堡。"),
        ("2026-12-18", "主人和小美去看電影，哭得很慘。"),
        ("2026-12-25", "主人今天很累，明天（12月26日）要交報告。"),
    ):
      diary.add_entry(journal, day, "20:00", text)
    for text, answer in (
        ("我的貓叫什麼名字？", "布丁"),
        ("minecraft 好好玩", "城堡"),
        ("上週五我去幹嘛？", "小美"),
        ("我今天要做什麼？", "報告"),
        ("昨天聊了什麼", "報告"),
    ):
      self.assertIn(answer, recalled(journal, text, today), text)
    diary.add_entry(journal, "2026-12-10", "20:30", "屋頂用紅色的磚。")
    self.assertIn("磚", recalled(journal, "minecraft 好好玩", today))  # 同一天的下一段
    self.assertEqual(recalled(journal, "你好呀", today), "")
    facts = ["12月30日要交專題報告", "養過一隻倉鼠"]
    for text, known, answer in (
        ("你記得我的手機型號嗎", facts, ""), ("昨天聊了什麼", facts, ""),
        ("我生日是哪一天", facts, ""), ("我生日是哪一天", ["生日是5月3日"], "5月3日"),
        ("我專題什麼時候要交", facts, "12月30日"), ("我養過什麼動物你記得嗎", facts, "倉鼠"),
    ):
      self.assertEqual(recalled({}, text, today), "")
      self.assertTrue(diary.asks_owner(text))
      prompt = diary.Notes([("", s) for s in known], [], [], 6).prompt(text, today, {})
      self.assertIn("上面真的沒寫才說不記得，不能猜", prompt)
      if answer:
        self.assertIn(answer, prompt.partition("主人問：")[0])
    for text in ("今天是我生日", "你生日是哪一天", "你好呀"):
      self.assertFalse(diary.asks_owner(text))
    self.assertIn("報告", diary.recent(journal, today))
    self.assertNotIn("布丁", diary.recent(journal, today))
    for i in range(400):
      diary.add_entry(journal, "2026-12-26", "21:00", f"第{i}段" + "字" * 20)
    self.assertEqual(len(journal["2026-12-26"].splitlines()), 400)
    self.assertIn("第0段", journal["2026-12-26"])
    self.assertLess(len(diary.recent(journal, today)), diary.RECENT_CHARS + 80)
    self.assertTrue(journal["2026-12-26"].endswith("第399段" + "字" * 20))
    self.assertLess(len(recalled(journal, "今天聊了什麼", today)), 900)

  def test_state_is_separate_for_each_character(self):
    store = StateStore(self.path("s.json"))
    with open(self.path("memory.json"), "w", encoding="utf-8") as f:
      json.dump({"habits": ["喝茶"]}, f)
    store.adopt_legacy_memory("a", self.path("memory.json"))
    self.assertEqual(store.get("a")["memory"]["habits"], ["喝茶"])
    self.assertEqual(store.get("b")["memory"]["habits"], [])
    for day in range(1, 10):
      diary.add_entry(store.get("a")["journal"], f"2026-01-0{day}", "12:00", "x")
    store.get("a")["journal"]["壞掉的日期"] = "x"
    store.get("a")["pending"] = [["2026-01-09T12:00:00", "嗨", "你好"], "壞掉"]
    store.save()
    again = StateStore(self.path("s.json"))
    self.assertEqual(sorted(again.get("a")["journal"])[0], "2026-01-01")  # 日記長期保留
    self.assertEqual(len(again.get("a")["journal"]), 9)
    self.assertEqual(len(again.get("a")["pending"]), 1)
    self.assertEqual(again.get("a")["memory"]["habits"], ["喝茶"])
    open(self.path("empty.json"), "w").close()  # 空白檔案不能讓程式壞掉
    store.adopt_legacy_memory("c", self.path("empty.json"))
    self.assertEqual(StateStore(self.path("empty.json")).get("c")["journal"], {})

  def test_first_run_voice_is_opt_in_and_existing_choice_survives(self):
    path, key = self.path("new.json"), self.path("none.txt")
    config = Config(path, key)
    self.assertFalse(config["voice"]["enabled"])
    config["voice"]["enabled"] = True
    config.save()
    self.assertTrue(Config(path, key)["voice"]["enabled"])

  def test_invalid_settings_are_preserved(self):
    path = self.path("bad.json")
    for value in ('{', '{"profiles":{}}', '{"appearance":null}'):
      with open(path, "w", encoding="utf8") as f:
        f.write(value)
      with self.assertRaises(OSError):
        Config(path, self.path("none.txt"))
      with open(path, encoding="utf8") as f:
        self.assertEqual(f.read(), value)

  def test_recovery_prompt_defaults_to_preserving_the_file(self):
    import pet
    path = self.path("broken.json")
    store = StateStore(path)
    store.get("a")["memory"]["notes"] = ["虛構的讀書會"]
    store.save()
    with open(path, "w", encoding="utf8") as f:
      f.write("{")
    store = StateStore(path)
    buttons = pet.QMessageBox.StandardButton
    with mock.patch.object(pet, "StateStore", return_value=store), \
         mock.patch.object(pet.QMessageBox, "question", side_effect=[buttons.No, buttons.Yes]) as question, \
         mock.patch.object(pet.QMessageBox, "information"):
      self.assertIsNone(pet.open_states())
      self.assertEqual(question.call_args.args[-1], buttons.No)
      with open(path, encoding="utf8") as f:
        self.assertEqual(f.read(), "{")
      self.assertEqual(pet.open_states().get("a")["memory"]["notes"], ["虛構的讀書會"])

  def test_simplified_leak_is_converted(self):
    self.assertEqual(clean_reply("买东西要花钱，别记错块数[開心]")[0], "買東西要花錢，別記錯塊數")
    self.assertEqual(to_traditional("皇后在公里外的台灣"), "皇后在公里外的台灣")  # 繁體也有的字不動
    for text in ("「学校」念作がっこう", "这是一段主人特别要求写成简体中文的说明文字请不要转换它们"):
      self.assertEqual(to_traditional(text), text)

  def test_mood_goes_back_into_history(self):
    for raw in ("好呀[開心]", "嗯[平靜]"):
      self.assertEqual(with_mood(*clean_reply(raw)), raw)

  def test_character_card(self):
    card = clean_card(DEFAULT_CARD)
    self.assertEqual(card, DEFAULT_CARD)  # 內建設定沒有超過長度或缺欄位
    self.assertEqual(from_file(json.dumps(to_file(card)).encode()), card)
    other = from_file(json.dumps({"spec": "chara_card_v2", "data": {
        "name": "小夜", "description": "{{char}}是{{user}}的同學", "mes_example": "<START>{{user}}：嗨",
        "extensions": {"ai_desktop_pet": "壞掉"}, "personality": 3,
    }}).encode())
    self.assertEqual((other["profile"], other["examples"]), ("小夜是主人的同學", "主人：嗨"))
    self.assertEqual((other["personality"], other["lines"]["shy"]), ("", []))
    for bad in (b"[]", b"{}", b"\xff\xfe", b'{"data": {"prompts": {}}}', b" " * (1024 * 1024 + 1)):
      with self.assertRaises(ValueError):
        from_file(bad)

  def test_character_card_in_config(self):
    config = Config(self.path("config.json"), self.path("none.txt"))
    config.character("fish", create=True).update(name="小魚", persona="原本的人設")
    self.assertEqual(config.persona("fish"), "原本的人設")
    self.assertEqual(config.card("fish")["extra"], "原本的人設")
    config.set_card("fish", DEFAULT_CARD)
    config.save()
    config = Config(self.path("config.json"), self.path("none.txt"))
    self.assertEqual(config.card("fish"), DEFAULT_CARD)
    self.assertNotIn("persona", config.character("fish"))
    self.assertNotIn("對話範例", config.persona("fish", brief=True))
    bond = Bond({"affinity": 50})
    self.assertIn("討摸頭", bond.prompt(config.card("fish")["stages"]))
    self.assertIn("偶爾撒嬌", bond.prompt(clean_card({})["stages"]))

  def test_bond(self):
    now = datetime(2026, 1, 1, 12)
    bond = Bond({})
    bond.settle(now)
    for _ in range(50):
      bond.react("chat", now)
    self.assertEqual(bond.affinity, 20 + DAILY_CAP)
    self.assertEqual(bond.mood, 100)
    bond.data["affinity"] = 44
    self.assertEqual(bond.react("chat", now + timedelta(days=1)), "親近")
    level = bond.affinity
    bond.react("head", now + timedelta(days=1, seconds=1))
    bond.react("head", now + timedelta(days=1, seconds=5))  # 冷卻中不重複計算
    self.assertEqual(bond.affinity, level + 1)
    for _ in range(9):
      bond.react("annoy", now + timedelta(days=1, seconds=9))
    self.assertTrue(bond.is_sulking)
    before = bond.affinity
    bond.settle(now + timedelta(days=30))
    self.assertEqual(bond.settle(now + timedelta(days=30, hours=30)), 1)
    self.assertEqual(bond.affinity, before)  # 沒空來不扣好感，也不會鬧彆扭
    self.assertFalse(bond.is_sulking)

  def test_reminders(self):
    store = ReminderStore(self.path("r.json"))
    store.add("喝水", 60)
    store.add("現在", 0.0001)
    time.sleep(0.05)
    self.assertEqual([i["text"] for i in store.pop_due()], ["現在"])
    self.assertEqual([i["text"] for i in ReminderStore(self.path("r.json")).items()], ["喝水"])
    with self.assertRaises(ValueError):
      store.add("x", -1)

  def test_repeating_reminders(self):
    friday = datetime(2026, 1, 2, 9)
    self.assertEqual(first_due("08:00", "", now=friday), datetime(2026, 1, 3, 8))
    self.assertEqual(first_due("08:00", "weekdays", now=friday), datetime(2026, 1, 5, 8))
    self.assertEqual(first_due("08:00", "weekly", 5, friday), datetime(2026, 1, 9, 8))
    self.assertEqual(first_due("10:00", "weekly", 5, friday), datetime(2026, 1, 2, 10))
    with self.assertRaises(ValueError):
      first_due("25:00")
    store = ReminderStore(self.path("r.json"))
    store.add_at("站立會議", datetime(2026, 1, 2, 10), "weekdays")
    self.assertEqual(store.pop_due(friday), [])
    self.assertEqual(len(store.pop_due(datetime(2026, 1, 13, 12))), 1)  # 補提醒一次就好
    self.assertEqual(store.items()[0]["due"], "2026-01-14T10:00:00")

  def test_reminder_tool(self):
    store = ReminderStore(self.path("r.json"))
    started = []
    runner = ToolRunner({}, None, store, started.append)
    self.assertIn("每天重複", runner("set_reminder", {"time": "08:00", "repeat": "daily", "content": "起床"}))
    self.assertIn("每天）起床", runner("list_reminders", {}))
    runner("start_focus", {"minutes": 40})
    self.assertEqual(started, [40])

  def test_bedtime(self):
    for clock, bedtime, expected in (
        ("23:29", "23:30", False), ("23:30", "23:30", True), ("03:00", "23:30", True),
        ("05:00", "23:30", False), ("00:10", "00:30", False), ("00:40", "00:30", True),
    ):
      now = datetime.strptime(f"2026-01-01 {clock}", "%Y-%m-%d %H:%M")
      self.assertEqual(is_bedtime(now, bedtime), expected, (clock, bedtime))

  def test_hotkey_parsing(self):
    self.assertEqual(system.parse_hotkey("Ctrl+Alt+P"), (3, ord("P")))
    self.assertEqual(system.parse_hotkey("Meta+F12"), (8, 0x7B))
    self.assertEqual(system.parse_hotkey("Ctrl+Space"), (2, 0x20))
    for bad in ("", "P", "Shift+P", "Ctrl+?", "Ctrl+Alt+Del", "Ctrl+F99"):
      self.assertIsNone(system.parse_hotkey(bad), bad)

  def test_autostart(self):
    with mock.patch.object(system, "RUN_NAME", "AI_Desktop_Pet_Test"):
      self.assertFalse(system.autostart_enabled())
      try:
        system.set_autostart(True)
        self.assertTrue(system.autostart_enabled())
        with mock.patch.object(system, "autostart_command", return_value='"C:\\new\\pet.exe"'):
          self.assertFalse(system.autostart_enabled())
          system.refresh_autostart()  # 換了位置，改指向新的
          self.assertTrue(system.autostart_enabled())
      finally:
        system.set_autostart(False)
      self.assertFalse(system.autostart_enabled())
      system.set_autostart(False)  # 重複關閉不能出錯
      system.refresh_autostart()  # 本來沒開的不會被打開
      self.assertFalse(system.autostart_enabled())

  def test_installer_matches_program(self):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, "installer", "setup.iss"), encoding="utf-8-sig") as f:
      script = f.read()
    self.assertIn(f"AppMutex={system.MUTEX_NAME}\n", script)
    self.assertIn(f'#define DataName "{system.RUN_NAME}"', script)
    folder, flag = os.path.split(local_ai.DOWNLOAD_FLAG)
    self.assertEqual(os.path.basename(folder), system.RUN_NAME)
    self.assertIn(f"DataDir + '\\{flag}'", script)

  def test_download_request(self):
    with mock.patch.object(local_ai, "DOWNLOAD_FLAG", self.path("download_brain")):
      self.assertFalse(local_ai.download_requested())
      local_ai.clear_download_request()  # 沒有記號也不能出錯
      open(local_ai.DOWNLOAD_FLAG, "w").close()
      self.assertTrue(local_ai.download_requested())
      local_ai.clear_download_request()
      self.assertFalse(local_ai.download_requested())

  def test_attachments(self):
    def write(name, content):
      with open(self.path(name), "wb") as f:
        f.write(content)
      return self.path(name)

    self.assertEqual(load_attachment(write("a.txt", "你好，世界".encode("cp950"))).data, "你好，世界")
    self.assertEqual(load_attachment(write("b.md", "\ufeff你好".encode("utf-8"))).data, "你好")
    long = load_attachment(write("c.txt", b"x" * 30000))
    self.assertEqual((len(long.data), long.truncated), (MAX_TEXT_CHARS, True))
    Image.new("RGBA", (3000, 100)).save(self.path("d.png"))
    self.assertEqual(load_attachment(self.path("d.png")).kind, "image")
    for path, message in (
        (write("e.pdf", b"%PDF\0\0"), "文字檔和圖片"), (write("f.txt", b"  "), "沒有文字"),
        (write("g.png", b"nope"), "打不開"), (self.folder, "資料夾"),
        (self.path("none.txt"), "讀不到"),
    ):
      with self.assertRaisesRegex(AttachmentError, message):
        load_attachment(path)

  def test_weather(self):
    day = {
        "weather_code": [61], "temperature_2m_max": [24.6], "temperature_2m_min": [18.2],
        "precipitation_probability_max": [70],
    }
    with mock.patch.object(weather, "_get", return_value={"daily": day}) as get:
      self.assertEqual(weather.fetch_weather("臺中市"), "台灣台中：小雨，18~25°C，降雨機率 70%")
      self.assertEqual(get.call_count, 1)
    with mock.patch.object(weather, "_get", return_value={}):
      with self.assertRaisesRegex(weather.WeatherError, "找不到"):
        weather.fetch_weather("不存在")

  def test_builtin_character(self):
    self.assertEqual(list(list_characters())[-1], BUILTIN)
    self.assertTrue(build_model(BUILTIN)["builtin"])

  def test_tools_reject_unsafe_input(self):
    runner = ToolRunner({}, None, ReminderStore(self.path("r.json")))
    self.assertIn("只能開啟", runner("open_browser", {"url": "file:///C:/Windows"}))
    self.assertIn("找不到", runner("open_application", {"app_name": '" & calc & "'}))
    self.assertNotIn("look_at_screen", [t["name"] for t in runner.definitions()])
    self.assertIn("提醒已設定", runner("set_reminder", {"minutes": 5, "content": "休息"}))

  def test_text(self):
    self.assertEqual(clean_reply("<think>嗯</think>好喔[害羞]"), ("好喔", "shy"))
    self.assertEqual(clean_reply("好喔[害", streaming=True)[0], "好喔")
    self.assertEqual(clean_reply("<think>還在想", streaming=True)[0], "")
    self.assertEqual(speakable("（臉紅）你好🐱 https://a.b/c"), "你好")
    self.assertEqual(speakable("🐱"), "")

  def test_mouth_envelope(self):
    silent = b"\0\0" * 4410
    loud = b"\x00\x40" * 4410
    levels = mouth_envelope(silent + loud, 44100, 1)
    self.assertEqual(len(levels), 4)
    self.assertEqual((levels[0], levels[-1]), (0, 1.0))
    self.assertEqual(mouth_envelope(b"", 44100, 2), [])

  @unittest.skipUnless(
      all(m in list_models() for m in ("model", "model_1", "model_2")), "需要作者自己的模型"
  )
  def test_models(self):
    models = list_models()
    self.assertIn("model", models)
    fish = build_model("model")
    self.assertEqual(fish["moods"]["shy"], "exp:脸红")
    self.assertEqual(fish["eyeX"], "EyeBallX")
    self.assertEqual(build_model("model_2")["mouth"], "ParamMouthOpen")
    self.assertIn("TapBody", build_model("model_1")["motionGroups"])
    custom = customize(fish, {"view": {"zoom": 150}, "moods": {"shy": "", "sad": "exp:不存在"}})
    self.assertEqual(custom["view"], {"zoom": 150, "x": 0, "y": 0})
    self.assertEqual(custom["moods"], {"angry": "exp:生气"})

  def make_model(self, folder, name="小魚", **extra):
    os.makedirs(os.path.join(folder, "表情"))
    references = {"Moc": f"{name}.moc3", "Textures": ["貼圖#1.png"], "Physics": "missing.json"}
    files = {
        f"{name}.model3.json": json.dumps({"FileReferences": {**references, **extra}}).encode(),
        f"{name}.moc3": b"MOC3....",
        "貼圖#1.png": b"png",
        "表情/哭哭.exp3.json": b"{}",
        "setup.exe": b"MZ",
    }
    for path, content in files.items():
      with open(os.path.join(folder, path), "wb") as f:
        f.write(content)
    return files

  def test_import_folder(self):
    web = self.path("web")
    os.mkdir(web)
    self.make_model(self.path("下載/內層"))
    self.assertEqual(import_models(self.path("下載"), web), ["小魚"])
    self.assertEqual(import_models(self.path("下載"), web), ["小魚_2"])
    self.assertFalse(os.path.exists(os.path.join(web, "小魚", "setup.exe")))
    data = build_model("小魚", web)
    references = data["settings"]["FileReferences"]
    self.assertNotIn("Physics", references)
    self.assertIn("%231.png", references["Textures"][0])
    self.assertEqual(data["moods"]["sad"], "exp:哭哭")
    with self.assertRaisesRegex(ModelError, "已經在"):
      import_models(os.path.join(web, "小魚"), web)

  def test_import_zip_with_legacy_names(self):
    web = self.path("web")
    os.mkdir(web)
    files = self.make_model(self.path("src"))
    for encoding in ("gbk", "big5", "utf-8"):
      path = self.path(encoding + ".zip")
      with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("../../evil.json", "{}")
        for name, content in files.items():
          info = LegacyZipInfo(name.encode(encoding).decode("cp437"))
          info.raw_name = name.encode(encoding)
          archive.writestr(info, content)
      folder = import_models(path, web)[0]
      self.assertEqual(build_model(folder, web)["expressions"], ["哭哭"])
    self.assertEqual(len(os.listdir(web)), 3)
    self.assertFalse(os.path.exists(self.path("evil.json")))

  def test_import_rejects_bad_models(self):
    web = self.path("web")
    os.mkdir(web)
    self.make_model(self.path("a"), Textures=["../secret.png"])
    self.make_model(self.path("b"), Moc="none.moc3")
    os.mkdir(self.path("old"))
    open(self.path("old/x.model.json"), "w").close()
    open(self.path("bad.zip"), "w").close()
    for name, message in (
        ("a", "缺少檔案"), ("b", "缺少檔案"), ("old", "Cubism 2"),
        ("bad.zip", "損壞"), ("x.rar", "解壓縮"),
    ):
      with self.assertRaisesRegex(ModelError, message):
        import_models(self.path(name), web)
    self.assertEqual(os.listdir(web), [])


class FileServer:
  """會支援續傳的假下載網站。limit：第一次連線送到一半就斷線。"""

  def __init__(self, files, limit=None):
    outer = self
    self.ranges = []

    class Handler(BaseHTTPRequestHandler):

      def do_GET(self):
        data = files[self.path]
        wanted = self.headers.get("Range")
        outer.ranges.append(wanted)
        start = int(wanted[6:-1]) if wanted else 0
        self.send_response(206 if wanted else 200)
        self.send_header("Content-Length", str(len(data) - start))
        self.end_headers()
        nonlocal limit
        cut = None
        if limit and len(data) > limit:
          cut, limit = limit, None
        self.wfile.write(data[start:cut])

      def log_message(self, *_):
        pass

    self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    self.url = f"http://127.0.0.1:{self.server.server_port}"
    threading.Thread(target=self.server.serve_forever, daemon=True).start()


class LocalAITest(unittest.TestCase):

  def prepare(self, limit=None, spoil=False):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as z:
      z.writestr("bin/llama-server.exe", "exe")
      z.writestr("../ggml.dll", "dll")  # 不能寫到資料夾外面
      z.writestr("bin/other.exe", "no")
    files = {"/e.zip": packed.getvalue(), "/m.gguf": os.urandom(3 << 20)}
    site = FileServer(files, limit)
    self.addCleanup(site.server.server_close)
    self.addCleanup(site.server.shutdown)

    def item(name, path):
      return local_ai.Download(
          name, site.url + path, len(files[path]), hashlib.sha256(files[path]).hexdigest()
      )

    model = local_ai.Model("M", item("m.gguf", "/m.gguf"), 8, 4000, "")
    if spoil:
      files["/m.gguf"] = bytes(3 << 20)
    for name, value in (
        ("BRAIN_DIR", os.path.join(folder.name, "大腦")),
        ("VOICE_DIR", os.path.join(folder.name, "配音")),
        ("ENGINE", item("engine", "/e.zip")),
        ("MODELS", {"m": model}),
    ):
      patch = mock.patch.object(local_ai, name, value)
      patch.start()
      self.addCleanup(patch.stop)
    return site, files

  def test_install_resumes_and_removes(self):
    site, files = self.prepare(limit=(2 << 20) + 100)
    seen = []
    self.assertFalse(local_ai.installed("m"))
    local_ai.install("m", lambda done, total: seen.append((done, total)))
    self.assertTrue(local_ai.installed("m"))
    self.assertIn(f"bytes={2 << 20}-", site.ranges)  # 斷線後從中斷的地方繼續
    total = sum(map(len, files.values()))
    self.assertEqual(seen[-1], (total, total))
    engine = os.path.join(local_ai.BRAIN_DIR, "engine")
    self.assertEqual(sorted(os.listdir(engine)), ["ggml.dll", "llama-server.exe"])
    self.assertEqual(local_ai.download_size("m"), 0)
    local_ai.remove("m")
    self.assertFalse(os.path.exists(local_ai.BRAIN_DIR))

  def test_cancel_keeps_progress(self):
    self.prepare()
    state = {"done": 0}
    with self.assertRaises(Cancelled):
      local_ai.install(
          "m", lambda done, total: state.update(done=done), lambda: state["done"] > 1 << 20
      )
    self.assertLess(local_ai.download_size("m"), 3 << 20)
    local_ai.install("m")
    self.assertTrue(local_ai.installed("m"))

  def test_wrong_content_is_rejected(self):
    self.prepare(spoil=True)
    with self.assertRaisesRegex(LLMError, "內容不正確"):
      local_ai.install("m")
    self.assertFalse(local_ai.installed("m"))
    self.assertEqual(os.listdir(local_ai.BRAIN_DIR), ["engine"])

  def test_choose_device(self):
    listing = (
        "Available devices:\n"
        "  Vulkan0: AMD Radeon(TM) 610M (16238 MiB, 15426 MiB free)\n"
        "  Vulkan1: NVIDIA GeForce RTX 5060 Laptop GPU (7899 MiB, 7131 MiB free)\n"
    )
    self.assertEqual(local_ai.choose_device(listing, 4500), "Vulkan1")
    self.assertEqual(local_ai.choose_device(listing, 7500), "none")  # 顯示卡記憶體不夠
    self.assertEqual(local_ai.choose_device("", 0), "none")

  def test_profile_needs_download(self):
    self.prepare()
    config = Config(os.path.join(local_ai.BRAIN_DIR, "c.json"), "none.txt")
    profile = new_profile("builtin", model="m")
    config["profiles"] = [profile]
    config["chat_profile"] = profile["id"]
    config["vision_profile"] = "same"
    self.assertFalse(config.can_chat())
    self.assertIsNone(config.vision_profile())
    with self.assertRaisesRegex(LLMError, "還沒有下載"):
      LLMClient(profile).chat("s", [{"role": "user", "content": "嗨"}])
    local_ai.install("m")
    self.assertTrue(config.can_chat())

  def test_repeat_comes_from_the_request(self):
    for text, repeat in (("每天早上八點叫我起床", "daily"), ("平日七點叫我", "weekdays"), ("明天八點叫我", ""), ("每週三三點提醒我", "weekly")):
      self.assertEqual(spoken_repeat(text), repeat)
    with tempfile.TemporaryDirectory() as folder:
      store = ReminderStore(os.path.join(folder, "r.json"))
      ToolRunner({}, None, store, request="每天早上八點叫我")(
          "set_reminder", {"content": "起床", "time": "08:00"}
      )
      self.assertEqual(store.items()[0]["repeat"], "daily")

      def due(request, **arguments):
        for item in store.items():
          store.remove(item["id"])
        ToolRunner({}, None, store, request=request)("set_reminder", {"content": "x", "time": "15:00", **arguments})
        item = store.items()[0]
        return datetime.fromisoformat(item["due"]), item["repeat"]

      when, repeat = due("每週三下午三點提醒我開會", weekday=3)  # 模型沒有填 repeat
      self.assertEqual((when.isoweekday(), repeat), (3, "weekly"))
      when, repeat = due("星期天下午三點提醒我")
      self.assertEqual((when.isoweekday(), repeat), (7, ""))
      when, _ = due("明天下午三點提醒我", weekday=5)  # 主人沒說過星期，不採用
      self.assertLessEqual(when - datetime.now(), timedelta(days=2))
      when, _ = due("下週三下午三點提醒我")
      self.assertEqual(when.isoweekday(), 3)
      self.assertNotEqual(when.isocalendar()[:2], datetime.now().isocalendar()[:2])

  def test_tomorrow_is_not_today(self):
    def due(now, request, clock):
      class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
          return cls.fromisoformat(now)
      with (
          tempfile.TemporaryDirectory() as folder,
          mock.patch("petapp.tools.datetime", Clock), mock.patch("petapp.memory.datetime", Clock),
      ):
        store = ReminderStore(os.path.join(folder, "r.json"))
        ToolRunner({}, None, store, request=request)("set_reminder", {"content": "x", "time": clock})
        return store.items()[0]["due"][:16]

    for now, request, clock, expected in (
        ("2026-12-30T10:00", "明天晚上八點提醒我倒垃圾", "20:00", "2026-12-31T20:00"),
        ("2026-12-30T10:00", "幫我記得明晚8點倒垃圾", "20:00", "2026-12-31T20:00"),
        ("2026-12-30T22:00", "明天早上九點叫我", "09:00", "2026-12-31T09:00"),
        ("2026-12-30T10:00", "後天提醒我下午三點看牙醫", "15:00", "2027-01-01T15:00"),
        ("2026-12-30T10:00", "大後天下午三點提醒我", "15:00", "2027-01-02T15:00"),
        ("2026-12-30T02:00", "明天早上九點提醒我", "09:00", "2026-12-30T09:00"),  # 還沒睡，指睡醒之後
        ("2026-12-30T10:00", "今晚八點提醒我準備明天的便當", "20:00", "2026-12-30T20:00"),
        ("2026-12-30T10:00", "晚上八點提醒我明天要交作業", "20:00", "2026-12-30T20:00"),
        ("2026-12-30T10:00", "每天早上八點叫我", "08:00", "2026-12-31T08:00"),
    ):
      self.assertEqual(due(now, request, clock), expected, (now, request))

  def test_obvious_requests_do_not_depend_on_the_model(self):
    for text, calls in (
        ("我要專心 40 分鐘", [("start_focus", {"minutes": 40})]),
        ("我要專心讀書了", [("start_focus", {})]),
        ("陪我專心工作一下", [("start_focus", {})]),
        ("看看我的螢幕", [("look_at_screen", {})]),
        ("你幫我看一下螢幕", [("look_at_screen", {})]),
        ("不要看我的螢幕", []), ("我看螢幕看到眼睛痛", []), ("你看得到我的螢幕嗎", []),
        ("我今天很專心", []), ("我想專心可是做不到", []), ("我要專心讀書，十分鐘後提醒我喝水", []), ("謝謝你的提醒", []),
    ):
      self.assertEqual(obvious_tools(text), calls, text)
    self.assertTrue(wants_focus("陪我專心工作") and not wants_focus("我今天很專心喔"))

  def test_answers_again_after_the_model_crashes(self):
    lines = b'data: {"choices":[{"delta":{"content":"\xe5\xa5\xbd"},"finish_reason":"stop"}]}\n'
    class Reply:
      status_code = 200
      def __init__(self, *parts): self.parts = parts
      def close(self): pass
      def iter_lines(self, chunk_size=1):
        for part in self.parts:
          if part is None:
            raise requests.exceptions.ChunkedEncodingError()
          yield part.strip()
    client = LLMClient({"provider": "builtin", "kind": "openai", "model": "m", "base_url": "http://127.0.0.1"})
    ask = lambda *replies: mock.patch.object(client, "_http", side_effect=list(replies))
    talk = lambda: client.chat("s", [{"role": "user", "content": "嗨"}], on_text=lambda text: None)
    with mock.patch.object(local_ai.server, "crashed", return_value=True):
      with ask(Reply(None), Reply(lines)):
        self.assertEqual(talk(), "好")
      partly = lines.replace(b',"finish_reason":"stop"', b"")
      with ask(Reply(partly, None), Reply(lines)), self.assertRaisesRegex(LLMError, "中斷"):
        talk()  # 已經說出一半就不重來，免得重複念

  def test_wants_action(self):
    for text in (
        "十分鐘後提醒我喝水", "幫我打開 YouTube", "我要專心讀書", "電腦好卡",
        "幫我記得晚上八點倒垃圾", "幫我記一下 20:30 要開會", "記得明天早上九點要交作業", "曉妤，記得半小時後關火",
        "別讓我忘了三點要吃藥", "我怕會忘記十分鐘後關瓦斯",
    ):
      self.assertTrue(wants_action(text), text)
    for text in (
        "你好", "今天好累", "台灣最高的山是哪座？", "幫我記得我喜歡貓", "你還記得我幾點睡嗎",
        "你記得我昨天八點在做什麼嗎", "我記得八點有節目", "幫我記得我昨天八點就睡了",
    ):
      self.assertFalse(wants_action(text), text)


class CompanionTest(unittest.TestCase):

  def test_crisis(self):
    for text in ("我想死", "我不想活了", "活著好像沒意義", "想傷害自己", "朋友說他想自殺", "真想消失算了", "好想去死"):
      self.assertTrue(companion.in_crisis(text), text)
    for text in ("笑死我了", "好想死你了", "作業多到累死", "隊友一直自殺", "我還不想死", "這部電影的主角自殺了", "檔案消失了"):
      self.assertFalse(companion.in_crisis(text), text)

  def test_cares_are_mentioned_once_per_stage(self):
    cares, note = {}, "12月30日要交專題報告"
    notes = [note, "12月1日看了電影", "5月3日是媽媽生日", "想學吉他"]
    companion.track(cares, notes, date(2026, 12, 27))
    self.assertEqual(cares, {note: ""})
    self.assertEqual(companion.due_cares(cares, date(2026, 12, 28)), [])
    for day, stage in ((29, "before"), (30, "today"), (31, "after")):
      due = companion.due_cares(cares, date(2026, 12, day))
      self.assertEqual(due, [(note, stage)])
      cares.update(due)
      self.assertEqual(companion.due_cares(cares, date(2026, 12, day)), [])
    self.assertEqual(companion.due_cares({note: "today"}, date(2027, 1, 2)), [(note, "after")])  # 跨年
    self.assertEqual(companion.due_cares({note: ""}, date(2027, 1, 9)), [])  # 太久以前就不問了
    companion.track(cares, [], date(2026, 12, 31))
    self.assertEqual(cares, {})

  def test_special_days(self):
    self.assertEqual(companion.find_birthday(["媽媽生日是5月3日", "主人的生日是 3月15日"]), (3, 15))
    self.assertIsNone(companion.find_birthday(["貓的生日是5月3日", "喜歡 3/15 這個數字"]))
    self.assertIsNone(companion.parse_birthday("13月40日"))
    self.assertEqual(companion.own_birthday(DEFAULT_CARD["profile"]), (2, 22))
    met = date(2026, 1, 1)

    def days(*day, **known):
      return "".join(companion.special_days(date(*day), met, **known))

    self.assertIn("主人的生日", days(2026, 3, 15, birthday=(3, 15)))
    self.assertIn("主人的生日", days(2027, 2, 28, birthday=(2, 29)))
    self.assertIn("媽媽", days(2026, 5, 3, facts=["媽媽生日是5月3日", "姊姊生日不知道"]))
    self.assertIn("滿 100 天", days(2026, 4, 11))
    self.assertIn("滿 1 年", days(2027, 1, 1))
    self.assertEqual(days(2026, 3, 16, birthday=(3, 15)), "")
    for day, name in (((2026, 2, 16), "除夕"), ((2026, 2, 17), "農曆新年"), ((2027, 9, 15), "中秋節"), ((2050, 12, 25), "聖誕節")):
      self.assertEqual(companion.festival(date(*day)), name)

  def test_stories(self):
    progress, day, seen = stories.new_progress(), date(2026, 1, 1), []
    for i in range(60):
      stories.advance(progress, day + timedelta(days=i), 20, False)
      before = dict(progress)
      stories.advance(progress, day + timedelta(days=i), 20, False)  # 同一天不會前進
      self.assertEqual(progress, before)
      if progress["id"] and progress["id"] not in seen:
        seen.append(progress["id"])
    self.assertEqual(progress["id"], "")
    self.assertTrue(all(stories.STORIES[key][1] <= 20 and not stories.STORIES[key][2] for key in seen))
    stories.advance(progress, day + timedelta(days=61), 100, True)  # 關係變近，又有新的故事
    self.assertTrue(progress["id"])
    self.assertIn("今天：", stories.about_life(progress, "你今天過得怎麼樣？"))
    self.assertEqual(stories.about_life(progress, "今天天氣如何"), "")
    self.assertIn("小綠", stories.about_life(progress, "你的盆栽還好嗎"))
    self.assertEqual(stories.clean_progress({"id": "plant", "part": 99, "done": [1, "x"]})["part"], 3)
    self.assertEqual(stories.clean_progress("壞掉"), stories.new_progress())

  def test_relation(self):
    def card(profile, **more):
      return clean_card({"name": "小夜", "profile": profile, **more})

    def can_love(card, builtin=False):
      return relation.allowed("lover", card, builtin, DEFAULT_CARD["name"])

    for profile in ("25 歲的插畫家", "二十五歲，10 歲時搬到台北", "年齡：30", "24歲，有一個10歲的弟弟", "24 years old", "26歲的高中老師，妹妹 12 歲"):
      self.assertTrue(can_love(card(profile)), profile)
    for profile in ("", "17 歲", "十七歲", "插畫家", "300 歲，外表 12 歲", "20 歲的高中生", "18歲，未成年", "16 years old"):
      self.assertFalse(can_love(card(profile)), profile)
    self.assertFalse(can_love(card("25 歲", extra="其實只有 15 歲")))
    self.assertFalse(can_love(card("25 歲"), builtin=True))
    self.assertFalse(can_love(clean_card({**DEFAULT_CARD, "profile": "25 歲", "extra": ""})))

  def test_relation_in_config(self):
    with tempfile.TemporaryDirectory() as folder:
      path = os.path.join(folder, "config.json")
      config = Config(path, os.path.join(folder, "none.txt"))
      self.assertIn("妹妹", config.persona(BUILTIN_CHARACTER))
      config.set_relation(BUILTIN_CHARACTER, "lover", "你們在交往")  # 直接改設定檔也一樣不行
      self.assertNotIn("交往", config.persona(BUILTIN_CHARACTER))
      config.set_relation(BUILTIN_CHARACTER, "sister", "你是主人的情人")
      self.assertIn("都不談戀愛", config.persona(BUILTIN_CHARACTER))
      config.set_card("fox", {"name": "阿狐", "profile": "25 歲的書店老闆"})
      config.set_relation("fox", "lover", relation.RELATIONS["lover"][1])
      self.assertEqual(config.relation("fox")["text"], "")  # 和範本一樣就不另外存
      self.assertIn("正在交往", config.persona("fox"))
      config.set_relation("fox", "lover", "剛開始交往，還很害羞")
      config.save()
      config = Config(path, os.path.join(folder, "none.txt"))
      self.assertIn("還很害羞", config.persona("fox"))
      config.set_card("fox", {"name": "阿狐", "profile": "16 歲的高中生"})
      self.assertNotIn("害羞", config.persona("fox"))
      self.assertIn("都不談戀愛", config.persona("fox"))

  def test_gomoku(self):
    board = gomoku.Board()
    for i in range(4):
      board.place(3 + i, 7, gomoku.YOU)
      board.place(3 + i, 2, gomoku.PET)
    self.assertFalse(board.place(3, 7, gomoku.PET))
    self.assertIn(gomoku.choose(board, 0), ((2, 2), (7, 2)))  # 能贏就會贏
    board.cells[2][3] = 0
    self.assertIn(gomoku.choose(board, 2), ((2, 7), (7, 7)))  # 對方差一顆就要擋
    board.place(7, 7, gomoku.YOU)
    self.assertEqual((board.winner, len(board.line)), (gomoku.YOU, 5))
    self.assertFalse(board.place(0, 0, gomoku.PET))
    board.undo()
    self.assertFalse(board.is_over)


class BrainTest(unittest.TestCase):
  """開口的時機與話題，不會真的呼叫 AI。"""

  @classmethod
  def setUpClass(cls):
    cls.app = QApplication.instance() or QApplication(["test"])  # 網頁元件需要程式名稱

  def setUp(self):
    self.temp = tempfile.TemporaryDirectory()
    folder = self.temp.name
    config = Config(os.path.join(folder, "config.json"), os.path.join(folder, "none.txt"))
    config["profiles"].append(new_profile("ollama", id="x", model="m"))
    config["chat_profile"] = "x"
    config["voice"]["enabled"] = False
    config["briefing"]["enabled"] = False
    config["presence"]["bedtime_enabled"] = False
    config["appearance"]["model"] = BUILTIN_CHARACTER
    self.brain = Brain(
        config, ReminderStore(os.path.join(folder, "r.json")), StateStore(os.path.join(folder, "s.json"))
    )
    self.brain.state["celebrated"] = diary.logical_day(datetime.now()).isoformat()
    self.idle, self.full, self.asked = 0, False, []
    self.brain.idle_seconds = lambda: self.idle
    self.brain.is_fullscreen = lambda: self.full
    self.brain._ask = lambda prompt, hint, **extra: self.asked.append((prompt, extra))

  def tearDown(self):
    self.brain.close()
    self.temp.cleanup()

  def test_taken_hotkeys_move_to_spares(self):
    taken = {"Ctrl+Alt+P", "Ctrl+Alt+M", "Ctrl+Alt+F9"}
    config = self.brain.config
    config["hotkey"].update(enabled=True, keys="Ctrl+Alt+P")
    config["mic_hotkey"].update(enabled=True, keys="Ctrl+Alt+M")
    page = panel.LookPage(self.brain, lambda: None, lambda name: config[name]["keys"] not in taken)
    moved = page.fix_hotkeys()
    self.assertEqual(config["hotkey"]["keys"], "Ctrl+Shift+F9")  # 第一個備用的也被占了，再換下一個
    self.assertEqual(config["mic_hotkey"]["keys"], "Ctrl+Alt+F10")
    self.assertEqual(page._keys["hotkey"].keySequence().toString(), "Ctrl+Shift+F9")
    self.assertEqual(len(moved), 2)
    self.assertIn("Ctrl+Alt+P", moved[0])
    # 備用的全都不能用，就保留原本的，讓主人自己換
    config["hotkey"]["keys"] = "Ctrl+Alt+P"
    page = panel.LookPage(self.brain, lambda: None, lambda name: False)
    config["mic_hotkey"]["enabled"] = False
    self.assertEqual(page.fix_hotkeys(), [])
    self.assertEqual(config["hotkey"]["keys"], "Ctrl+Alt+P")
    page.deleteLater()

  def test_curious_questions_are_rare(self):
    """還不認識主人時偶爾順口問一句：隔幾句、一天最多兩次，主人問問題或心情不好時不問。"""
    self.brain._recall = lambda text, today: ("", False, None)
    self.brain.config["idle_chat"]["enabled"] = True
    for i in range(20):
      self.brain.send(f"今天吃了第{i}碗麵")
    hinted = [i for i, (prompt, _) in enumerate(self.asked) if "你還不知道" in prompt]
    self.assertEqual(len(hinted), 2)
    self.assertGreaterEqual(hinted[0], 5)
    self.assertGreaterEqual(hinted[1] - hinted[0], 6)
    self.assertEqual(len(self.brain.state["curious"]["asked"]), 2)
    self.brain.state["curious"]["count"] = 0
    self.asked.clear()
    for text in ("你喜歡吃什麼？", "我今天好難過，被罵了", "我好累喔今天上班"):
      self.brain._since_curious = 99
      self.brain.send(text)
    self.assertFalse(any("你還不知道" in p for p, _ in self.asked))
    self.brain.config["idle_chat"]["enabled"] = False
    self.brain._since_curious = 99
    self.brain.send("今天天氣很好出去走走")
    self.assertNotIn("你還不知道", self.asked[-1][0])

  def test_groq_button_switches_only_after_key(self):
    self.brain.warm_up = lambda: None
    page = panel.ApiPage(self.brain)
    with mock.patch("petapp.panel.QTimer.singleShot"):
      page.groq.click()
      groq = self.brain.config["profiles"][-1]
      self.assertEqual(groq["provider"], "groq")
      self.assertEqual(self.brain.config["chat_profile"], "x")  # 還沒有金鑰，先維持原本的大腦
      page.key.setText("test-key")
      page._save_form()
      self.assertEqual(self.brain.config["chat_profile"], groq["id"])
      self.assertEqual(page.chat_combo.currentData(), groq["id"])
      page.chat_combo.setCurrentIndex(page.chat_combo.findData("x"))
      page._save_usage()
      page.groq.click()  # 已經有金鑰就直接換，也不會重複新增
      self.assertEqual(self.brain.config["chat_profile"], groq["id"])
      self.assertEqual(len(self.brain.config["profiles"]), 2)

  def test_waits_for_a_pause(self):
    self.brain._on_idle()
    self.idle = 1
    self.brain.check_presence()
    self.assertEqual(self.asked, [])  # 還在打字
    self.idle, self.full = 20, True
    self.brain.check_presence()
    self.assertEqual(self.asked, [])  # 全螢幕
    self.full = False
    self.brain.check_presence()
    self.assertEqual(len(self.asked), 1)
    self.brain.check_presence()
    self.assertEqual(len(self.asked), 1)  # 說過就等下一次

  def test_warm_up_and_chat_share_prefix(self):
    brain = self.brain
    del brain._ask
    brain.bond.data["mood"] = 51  # 六輪對話都在同一心情區間，跨區間另測。
    brain.set_memory({**brain.memory, "habits": ["喜歡吃金桔", "不喜歡吃柚子"]})
    brain.journal["2026-03-04"] = "在南投種金桔"
    brain._remember("我在練字", "好呀")
    history = list(brain.history)
    with mock.patch.object(brain, "launch") as launch, mock.patch.object(LLMClient, "warm_up") as warm, \
        mock.patch("petapp.brain._logical_day", return_value=date(2026, 3, 6)), \
        mock.patch("petapp.brain.now_text", return_value="測試時間"):
      brain.warm_up()
      launch.call_args.args[0].run()
      system, tools = warm.call_args.args
      for provider in ("ollama", "openai", "anthropic"):
        brain.config["profiles"][0] = new_profile(provider, id="x", model="m", api_key="測試")
        brain.send("記得我喜歡吃金桔嗎？")
        worker = brain._chat
        self.assertEqual(worker._system, system)
        self.assertEqual(worker._runner.definitions(), tools)
        self.assertEqual(worker._history, history)
        self.assertIn("金桔", system)
        self.assertIn("柚子", system)
        self.assertIn("【目前關係】", system)
        self.assertNotIn("【目前關係】", worker._prompt)
        self.assertIn("喜歡吃金桔", worker._prompt)
        self.assertIn("南投", worker._prompt)
        self.assertEqual(worker._prompt, (
            "（現在是 測試時間）\n【你記得的主人的事】\n- 喜歡吃金桔\n- 不喜歡吃柚子\n"
            "- 前天，在南投種金桔\n\n主人問：「記得我喜歡吃金桔嗎？」\n"
            "（「我」是主人。答案在上面就直接說出來，上面真的沒寫才說不記得，不能猜。"
            "用你平常的語氣說一兩句，全部用台灣繁體中文，最後加一個神情標記。）"
        ))
        self.assertEqual(worker.remember, "記得我喜歡吃金桔嗎？")
        brain.send("嗨嗨")
        self.assertEqual(brain._chat._system, system)
        self.assertNotIn("背景資料", brain._chat._prompt)
        self.assertNotIn(diary.NOTE_TITLE, brain._chat._prompt)
        self.assertEqual(CHAT_NOTE in brain._chat._prompt, provider == "ollama")
        self.assertNotIn("金桔", brain._chat._prompt)
        self.assertEqual(brain.history, history)

  def test_stable_core_and_mood(self):
    b = self.brain
    day = date(2026, 4, 9)
    b.journal.update({"2026-04-06": "登上大雪山", "2026-04-01": "看見黑熊"})
    b.memory["profile"][:] = ["我叫季風", "弟弟是記者", "對螃蟹過敏"]
    b.memory["habits"][:] = ["愛喝冬瓜茶"]
    b.memory["notes"][:] = ["打算練書法"]
    with mock.patch("petapp.brain._logical_day", return_value=day) as clock:
      core = b._system_prompt()
      for phrase in ("季風", "記者", "螃蟹", "冬瓜茶", "練書法", "大雪山"):
        self.assertIn(phrase, core)
      self.assertNotIn("黑熊", core)
      self.assertNotIn("/100", core)
      b.bond.data.update(affinity=38, mood=61)
      self.assertEqual(core, b._system_prompt())
      b.bond.data["mood"] = 85
      happy = b._system_prompt()
      self.assertNotEqual(happy, core)
      b.bond.data["affinity"] = 50
      self.assertNotEqual(b._system_prompt(), happy)
      b.memory["games"].append("練太極")
      self.assertIn("練太極", b._system_prompt())
      b.journal["2026-04-09"] = "澆花"
      self.assertIn("澆花", b._system_prompt())
      clock.return_value = day + timedelta(days=1)
      self.assertNotIn("大雪山", b._system_prompt())

  def test_question_context_and_rewrite_gate(self):
    b = self.brain
    b.memory["profile"][:] = ["名字叫文欣", "手工製作木笛"]
    b.memory["habits"][:] = ["喜歡聽民謠"]
    b.journal["2025-01-01"] = "搭夜車去山裡看流星"
    for text in ("嗨嗨", "我該吃什麼好呢", "替我打開瀏覽器", "你喜歡聽什麼"):
      b.send(text)
      prompt, extra = self.asked[-1]
      self.assertNotIn("背景資料", prompt)
      self.assertNotIn(diary.NOTE_TITLE, prompt)
      self.assertEqual(CHAT_NOTE in prompt, not wants_action(text))
      self.assertFalse(extra.get("recall_request"))
    b.send("還記得我喜歡聽哪種音樂嗎？")
    prompt, extra = self.asked[-1]
    self.assertIn("民謠", prompt)
    self.assertIn("- 名字叫文欣\n", prompt)
    self.assertNotIn(CHAT_NOTE, prompt)
    self.assertFalse(extra.get("recall_request"))
    b.send("我上次搭夜車去哪？")
    self.assertIn("流星", self.asked[-1][0])
    self.assertFalse(self.asked[-1][1].get("recall_request"))
    b.send("我擅長哪種工藝？")
    prompt, extra = self.asked[-1]
    self.assertIn("木笛", prompt)
    self.assertIn("文欣", prompt)
    self.assertIn("民謠", prompt)
    self.assertNotIn("沒有紀錄", prompt)
    self.assertTrue(extra["recall_request"])
    b.send("我上次觀星去了哪座高地？")
    prompt, extra = self.asked[-1]
    self.assertIn("不能猜。", prompt)
    self.assertIn("木笛", prompt)
    self.assertTrue(extra["recall_request"])
    b.journal.clear()
    self.assertTrue(extra["recall_request"][1])

  def test_weak_recall_keeps_best_diary_and_all_fields(self):
    b = self.brain
    b.memory["profile"][:] = ["我是潛水教練"]
    b.memory["notes"][:] = ["準備考船照"]
    b.journal.update({"2025-10-01": "爸爸去郊遊", "2025-10-02": "爸爸烤了麵包"})
    b.send("我爸之前去哪裡修理東西？")
    prompt, extra = self.asked[-1]
    self.assertIn("教練", prompt)
    self.assertIn("船照", prompt)
    self.assertIn("麵包", prompt)
    self.assertIn("郊遊", prompt)
    self.assertTrue(extra["recall_request"])
    self.assertIn("上面真的沒寫才說不記得", prompt)
    self.assertNotIn("沒有紀錄", prompt)
    b.journal.clear()
    b.memory["profile"].clear()
    b.memory["notes"].clear()
    b.send("我曾搭飛機幾次？")
    prompt, extra = self.asked[-1]
    self.assertNotIn("背景資料", prompt)
    self.assertIn("不記得", prompt)
    self.assertFalse(extra["recall_request"])

  def test_notes_recent_conversation_and_history(self):
    b = self.brain
    b._remember("我剛吃了米糕", "好吃嗎？")
    b.journal["2026-01-01"] = "元旦去踏青"
    question = "我剛剛說我吃了什麼"
    del b._ask
    with mock.patch.object(b, "launch"):
      b.send(question)
      worker = b._chat
      self.assertIsNone(worker._recall_request)
      self.assertIn("米糕", worker._history[-2]["content"])
      self.assertEqual(worker._prompt.split("\n", 1)[1], (
          "【你記得的主人的事】\n\n主人問：「我剛剛說我吃了什麼」\n"
          "（「我」是主人。答案在上面就直接說出來，上面或剛才的對話裡真的沒有才說不記得，不能猜。"
          "用你平常的語氣說一兩句，全部用台灣繁體中文，最後加一個神情標記。）"
      ))
      b._on_reply(worker, "你剛吃了米糕。", "")
      self.assertEqual(b.history[-2]["content"], question)
      self.assertEqual(b.state["pending"][-1][1], question)

  def test_notes_limits_and_dates(self):
    b = self.brain
    day = date(2026, 5, 1)
    for i in range(8):
      b.journal[(day - timedelta(days=i)).isoformat()] = f"[11:11] 爸爸照顧蘭花第{i}盆"
    prompt, owner, request = b._recall("爸爸的蘭花在哪？", day)
    self.assertTrue(owner)
    self.assertIsNone(request)
    self.assertEqual(prompt.count("照顧蘭花"), 4)
    for i, label in enumerate(("今天", "昨天", "前天", "3 天前")):
      self.assertIn(f"- {label}，爸爸照顧蘭花第{i}盆\n", prompt)
    self.assertNotIn("[11:11]", prompt)
    prompt, _, request = b._recall("爸爸上次修了什麼？", day)
    self.assertEqual(prompt.count("照顧蘭花"), 6)
    self.assertIsNotNone(request)
    self.assertNotIn("第6盆", prompt)

  def test_chat_hint_is_selective(self):
    b = self.brain
    b.memory["profile"][:] = ["生日是6月5日", "喜歡參加陶藝展"]
    b.memory["habits"][:] = ["喜歡上陶藝課", "陶藝課習慣穿圍裙"]
    b.journal["2026-01-01"] = "晚餐炒了四季豆"
    for text in ("晚餐要吃什麼好呢", "你喜歡陶藝嗎", "幫我打開陶藝網站", "午安"):
      b.send(text)
      prompt, extra = self.asked[-1]
      self.assertEqual(CHAT_NOTE in prompt, not wants_action(text))
      self.assertNotIn("主人相關印象", prompt)
      self.assertNotIn(diary.NOTE_TITLE, prompt)
      self.assertFalse(extra.get("recall_request"))
    b.send("今天去陶藝教室了")
    prompt = self.asked[-1][0]
    self.assertIn("主人相關印象", prompt)
    self.assertIn(CHAT_NOTE, prompt)
    self.assertNotIn("生日", prompt)
    self.assertEqual(prompt.count("陶藝"), 3)

  def test_cursor_timer_and_cover(self):
    with mock.patch.object(QWebEngineView, "load"):
      window = PetWindow(self.brain)
    self.addCleanup(sip.delete, window)
    self.addCleanup(window.tray.hide)
    window.show()
    handle = mock.Mock()
    handle.isExposed.return_value = True
    with mock.patch.object(window, "windowHandle", return_value=handle), mock.patch.object(window, "_js") as js, \
         mock.patch("petapp.pet_window.QCursor.pos", return_value=QPoint(5, 8)) as pos:
      window._track_cursor()
      self.assertEqual(window._track_timer.interval(), 50)
      js.reset_mock()
      window._moving_until = 0
      window._track_cursor()
      self.assertGreater(window._track_timer.interval(), 50)
      js.assert_not_called()
      pos.return_value = QPoint(55, 88)
      window._track_cursor()
      self.assertEqual(window._track_timer.interval(), 50)
      handle.isExposed.return_value = False
      window._check_cover = 0
      window._track_cursor()
      js.assert_called_with("setBackground(true)")
      self.assertGreaterEqual(window._track_timer.interval(), 200)
      handle.isExposed.return_value = True
      window._check_cover = 0
      window._track_cursor()
      js.assert_any_call("setBackground(false)")
      window.hide()
      self.assertFalse(window._track_timer.isActive())
      window.show()
      self.assertTrue(window._track_timer.isActive())
    window.close()

  def test_diary_waits_for_current_batch(self):
    brain = self.brain
    brain._remember("我有一把小提琴", "好")
    brain._last_turn = 0
    with mock.patch.object(brain, "write_diary") as write, mock.patch("petapp.brain.time.monotonic", return_value=300):
      brain._diary_worker = object()
      brain._check_diary()
      write.assert_not_called()
      brain._diary_worker = None
      brain._check_diary()
      write.assert_called_once_with()

  def test_memory_connects_turns_and_forgets(self):
    brain = self.brain
    brain.config["history_turns"] = 1
    brain._remember("我在用 Blender 做貓咪模型", "我以為是機器人")
    brain._remember("今天要買晚餐", "好")
    brain.send("之前的作品呢？")
    prompt, extra = self.asked[-1]
    self.assertIn("Blender", prompt)
    self.assertNotIn("機器人", prompt)
    self.assertEqual(extra["remember"], "之前的作品呢？")
    brain.clear_history()
    brain.send("之前的作品呢？")
    self.assertNotIn("Blender", self.asked[-1][0])

  def test_recent_correction_precedes_saved_memory(self):
    brain = self.brain
    brain.memory["profile"].append("我住在海港鎮")
    brain.journal["2026-01-01"] = "主人說「我住在海港鎮」"
    brain._remember("我現在住在松葉村嗎？", "應該住在沙丘鎮")
    brain.send("我住在哪裡？")
    self.assertIn("海港鎮", self.asked[-1][0])
    brain._remember("我現在搬到松葉村了", "好")
    brain.send("我住在哪裡？")
    prompt = self.asked[-1][0]
    self.assertEqual(prompt.count("海港鎮"), 1)
    self.assertIn("海港鎮」（之前）", prompt)
    self.assertLess(prompt.index("海港鎮"), prompt.index("松葉村"))
    self.assertNotIn("沙丘鎮", prompt)
    self.assertIn("松葉村", brain.history[-2]["content"])
    self.assertEqual(brain.memory["profile"], ["我住在海港鎮"])

  def test_config_failure_does_not_drop_memory(self):
    b = self.brain
    notices = []
    b.failed.connect(notices.append)
    b._remember("測試中", "好")
    with mock.patch.object(b.config, "save", side_effect=OSError("busy")):
      b._save_now()
    self.assertIn("設定", notices[0])
    self.assertEqual(StateStore(b.states.path).get(b.folder)["pending"][0][1], "測試中")

  def test_clear_while_reply_streaming(self):
    from petapp.panel import ChatPage
    b = self.brain
    page = ChatPage(b)
    try:
      b._remember("上一句", "好")
      b._save_now()
      b._chat = worker = mock.Mock()
      b.partial.emit("說到一半")
      page._clear()
      worker.cancel.assert_called_once()
      b._on_reply(worker, "不應該出現", "")
      self.assertFalse(b.history or b.is_thinking or b.unwritten)
      self.assertFalse(b.states.recovery_data()[b.folder]["pending"])
      self.assertEqual(page.rows.count(), 2)
    finally:
      sip.delete(page)

  def test_pause_diary_ignores_late_results_even_after_reenabling(self):
    b = self.brain
    b._remember("我想學水彩", "好呀")
    with mock.patch.object(b, "launch") as launch:
      b.write_diary()
      worker = b._diary_worker
      b.set_diary_enabled(False)
      b.set_diary_enabled(True)
      worker.written.emit("不應寫入", {}, [])
      worker.finished.emit()
      b.set_diary_enabled(False)
      b.write_diary()
      launch.assert_called_once()
    self.assertEqual(b.unwritten, 1)
    self.assertFalse(b.journal)

  def test_forget_removes_snapshot_for_one_character(self):
    b = self.brain
    b._remember("待整理", "好")
    b.states.get("other")["memory"]["profile"].append("另一角色")
    b.edit_diary("2026-12-01", "測試")
    b._save_now()
    b.forget_all()
    backup = b.states.recovery_data()
    self.assertEqual(backup["other"]["memory"]["profile"], ["另一角色"])
    self.assertFalse(backup[b.folder]["journal"] or backup[b.folder]["pending"])

  def test_diary_updates_are_isolated_and_clearable(self):
    brain = self.brain
    brain.set_memory({"profile": ["生日是5月3日"], "habits": ["喜歡喝咖啡"], "games": [], "notes": []})
    brain._remember("我現在戒咖啡了，改喝奶茶", "好")
    today = diary.logical_day(datetime.now())
    turns, state, folder = list(brain.state["pending"]), brain.state, brain.folder
    brain.select_character("other")
    brain._on_diary(state, turns, today.isoformat(), "主人改喝奶茶", {"habits": ["改喝奶茶"]}, [])
    self.assertFalse(brain.state["memory_stats"])
    self.assertNotIn("奶茶", brain._system_prompt())
    brain.select_character(folder)
    self.assertNotIn("喜歡喝咖啡", brain.memory["habits"])
    self.assertIn("改喝奶茶", brain.memory["habits"])
    self.assertIn("生日是5月3日", brain.memory["profile"])
    self.assertEqual(brain.state["memory_stats"]["改喝奶茶"]["count"], 1)
    brain._remember("我喜歡草莓", "好")
    late = list(brain.state["pending"])
    brain.forget_all()
    brain._on_diary(state, late, today.isoformat(), "主人喜歡草莓", {"habits": ["喜歡草莓"]}, [])
    self.assertFalse(state["memory_stats"] or brain.journal or any(brain.memory.values()))

  def test_event_resolution_during_chat(self):
    brain = self.brain
    today = diary.logical_day(datetime.now())
    note = f"{diary.day_label(today)}要面試"
    brain.set_memory({**brain.memory, "notes": [note]})
    brain._remember("我的面試結束了", "好")
    self.assertEqual(brain._due_cares(), [])
    self.assertNotIn(note, brain._system_prompt())
    brain._cared([(note, "today")])
    self.assertEqual(brain.state["cares"][note], "done")
    self.assertIn(note, brain.memory["notes"])

  def test_no_saved_summary_with_diary_disabled(self):
    brain = self.brain
    brain.config["diary_enabled"] = False
    brain._remember("我喜歡布丁", "好")
    self.assertFalse(brain.state["pending"])
    brain.history.clear()
    brain.send("剛才呢")
    self.assertNotIn("布丁", self.asked[-1][0])

  def test_diary_batches_keep_unsummarized_turns(self):
    brain = self.brain
    for i in range(14):
      brain._remember(f"對話{i}", "收到")
    turns = list(brain.state["pending"])
    with mock.patch.object(brain, "launch"):
      brain.write_diary()
      worker = brain._diary_worker
      self.assertNotIn("對話10", worker._prompt)
      worker.written.emit("整理前十輪", {}, [])
      worker.finished.emit()
      self.assertEqual(brain.state["pending"], turns[10:])

  def test_clear_both_chat_windows(self):
    from petapp.panel import ChatPage, ChatWindow
    brain = self.brain
    main = ChatPage(brain)
    pop = ChatWindow(brain)
    try:
      brain.user_said.emit("這是測試訊息")
      brain.replied.emit("聽到了", "happy")
      self.assertGreater(pop.page.rows.count(), 2)
      main._clear()
      self.assertEqual(pop.page.rows.count(), 2)
      self.assertEqual(main.rows.count(), 2)
      brain.user_said.emit("另一則測試")
      brain.forget_all()
      self.assertEqual(main.rows.count(), 2)
      self.assertEqual(pop.page.rows.count(), 2)
    finally:
      sip.delete(main)
      sip.delete(pop)

  def test_pending_memory_edit_survives_switch_and_diary(self):
    from petapp.panel import MemoryPage
    brain = self.brain
    page = MemoryPage(brain)
    try:
      folder = brain.folder
      page._edits["profile"].setPlainText("我叫小宇")
      brain.select_character("other")
      self.assertFalse(brain.memory["profile"])
      brain.select_character(folder)
      self.assertEqual(brain.memory["profile"], ["我叫小宇"])
      page._edits["games"].setPlainText("玩拼圖")
      brain._remember("我喜歡紅茶", "好")
      brain._on_diary(brain.state, list(brain.state["pending"]), date.today().isoformat(), "喝茶", {}, [])
      page.flush()
      self.assertIn("喜歡紅茶", brain.memory["habits"])
      self.assertIn("玩拼圖", brain.memory["games"])
    finally:
      sip.delete(page)

  def test_topics_care_about_the_user_first(self):
    today = diary.logical_day(datetime.now())
    note = f"{diary.day_label(today)}要面試"
    self.brain.set_memory({**self.brain.memory, "notes": [note]})
    self.brain.state["celebrated"] = ""
    self.brain.config["birthday"] = diary.day_label(today)
    for expected in (note, "主人的生日", "你自己的生活"):
      prompt, _, done = self.brain._topic()
      self.assertIn(expected, prompt)
      done()
    prompt, _, _ = self.brain._topic()
    self.assertNotIn("把你忘了", prompt)

  def test_crisis_always_shows_help(self):
    self.brain.send("我不想活了")
    prompt, extra = self.asked[-1]
    self.assertIn("1925", extra["help_text"])
    self.assertFalse(extra["tools"])
    self.assertEqual(extra["remember"], "我不想活了")
    self.brain.send("沒有人懂我")
    self.assertIn("繼續認真", self.asked[-1][0])
    del self.brain._ask
    shown = []
    self.brain.help_offered.connect(shown.append)
    self.brain.config["chat_profile"] = ""  # 沒有設定 AI 也要看得到
    self.brain.send("我不想活了")
    self.assertEqual(shown, [companion.HELP])

  def test_character_stays_put_while_talking(self):
    window = PetWindow(self.brain)
    window._stand_at(QPoint(400, 560))
    window.show()

    def feet():
      self.app.processEvents()
      return window.y() + window.height()

    for text in ("主人歡迎回來" * 25, "嗯", "今天過得好嗎" * 12):
      self.brain.thinking.emit("")  # 泡泡先消失再出現，以前就是這時候往下掉
      for end in range(1, len(text) + 1, 7):
        self.brain.partial.emit(text[:end])
        self.assertEqual(feet(), 560)
      self.brain.replied.emit(text, "")
      self.assertEqual(feet(), 560)
    self.brain.replied.emit("主人歡迎回來" * 25, "")
    tall = window.bubble.height()
    self.brain.replied.emit("嗯", "")
    self.assertLess(window.bubble.height(), tall / 2)  # 短句不沿用上一句的高度
    window._hide_bubble()
    self.assertEqual(feet(), 560)
    window.tray.hide()
    window.close()
    sip.delete(window)  # 網頁元件要在程式結束前刪掉，否則會當掉

  def test_pet_comes_back_when_screens_change(self):
    area = QGuiApplication.primaryScreen().availableGeometry()
    screen = QGuiApplication.primaryScreen()
    before = screen.receivers(screen.availableGeometryChanged)
    window = PetWindow(self.brain)
    self.assertEqual(screen.receivers(screen.availableGeometryChanged), before + 1)
    window.show()
    self.app.processEvents()
    w, h = window.width(), window.height()

    def shown():
      self.app.processEvents()
      frame = QRect(window.x(), window.y(), w, window.height())
      part = frame.intersected(area)
      return part.width() * part.height() / (frame.width() * frame.height())

    window._stand = QPoint(area.right() + 3000, area.bottom())  # 原本在拔掉的螢幕上
    window._keep_on_screen()
    self.assertEqual(shown(), 1)
    self.assertEqual(self.brain.config["appearance"]["position"][1], window._stand.y())
    window._stand = QPoint(area.right() - w // 6, area.bottom())  # 改了縮放，右半邊被切掉
    window._keep_on_screen()
    self.assertEqual(shown(), 1)
    edge = QPoint(area.right() - w // 2 + w // 10, area.bottom())  # 自己放在邊緣，只超出一點
    window._stand = edge
    window._keep_on_screen()
    self.assertEqual(window._stand, edge)
    window.tray.hide()
    window.close()
    sip.delete(window)

  def test_small_computers_get_lighter_choices(self):
    with mock.patch.object(local_ai, "memory_gb", return_value=7.8):
      self.assertEqual(local_ai.recommended(), "gemma-4-e2b")
      self.assertIn("只有 8 GB 記憶體", panel.RecordingVoiceDialog._local_note())
    with mock.patch.object(local_ai, "memory_gb", return_value=31.2):
      self.assertEqual(local_ai.recommended(), "qwen3.5-4b")
      self.assertNotIn("只有", panel.RecordingVoiceDialog._local_note())

  def test_live2d_failures_say_why(self):
    self.assertEqual(load_failed_reason("[Live2D] load failed: offline PIXI is not defined"), LOAD_FAILED["offline"])
    self.assertEqual(load_failed_reason("[Live2D] load failed: no-webgl Could not create context"), LOAD_FAILED["no-webgl"])
    self.assertEqual(load_failed_reason("[Live2D] load failed: model bad moc"), LOAD_FAILED["model"])
    self.assertEqual(load_failed_reason("[Live2D] load failed: 奇怪的訊息"), LOAD_FAILED["model"])
    self.assertEqual(load_failed_reason("[Live2D] load failed:"), LOAD_FAILED["model"])

  def test_big_windows_fit_small_screens(self):
    area = QGuiApplication.primaryScreen().availableGeometry()
    window = QWidget()
    window.setMinimumSize(300, 200)
    window.resize(area.width() + 400, area.height() + 400)
    window.move(area.left() + 200, area.top() + 100)
    fitter = panel.FitToScreen()
    self.app.installEventFilter(fitter)
    try:
      window.show()
      QTest.qWait(200)
      self.assertTrue(area.contains(window.frameGeometry()), (area, window.frameGeometry()))
      self.assertGreaterEqual(window.width(), 300)
    finally:
      self.app.removeEventFilter(fitter)
      window.close()

  def test_letter_is_written_once(self):
    self.brain.bond.data["affinity"] = 44.5
    self.brain._react("chat")
    self.assertIn("心裡話", "".join(self.brain.journal.values()))
    self.assertFalse(self.brain._write_letter("親近"))


if __name__ == "__main__":
  unittest.main()
