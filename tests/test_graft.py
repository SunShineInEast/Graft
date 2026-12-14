"""Exercise the distributed copy. Every case has private settings, logs and state."""

import io
import json
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

SANDBOX = Path(__file__).resolve().parents[1] / "sandbox"
sys.path.insert(0, str(SANDBOX / ".graft"))

import graft
from core import config, session, state
from core.parser import ParseError, parse_response
from core.repl import Repl
from core.shell import ShellCommands
from core.work import ConsoleBroker
from drivers.auto import AutoDriver
from drivers.cdp import AutoTurnError, CDPConnectionError, CDPTimeoutError, ChatResponseTimeout
from drivers.provider_ui import READ_UI, RETRY_UI


ASK = "@@@ASK@@@\nChọn màu nào?\n@@@END@@@"
DONE = "@@@DONE@@@"
WRITE = "@@@WRITE: note.txt@@@\nhello\n@@@END@@@"
UPDATE = "@@@UPDATE_GRAFT@@@\n## [TRACE]\n- saved note\n@@@END@@@"


class ProtocolTests(unittest.TestCase):
    def test_chatgpt_fences(self):
        for count in (3, 4):
            raw = chr(96) * 4 + "text\r\n" + ASK + "\r\n" + chr(96) * count
            self.assertEqual(parse_response(raw), [{"type": "ASK", "content": "Chọn màu nào?"}])

    def test_ask_must_be_last_and_complete(self):
        for raw in (ASK + "\n" + DONE, DONE + "\n" + ASK, ASK + "\n@@@TREE@@@", "@@@ASK@@@\nq"):
            with self.subTest(raw=raw), self.assertRaises(ParseError):
                parse_response(raw)


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        self.server.requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        result = self.server.reply
        body = json.dumps({"choices": [{"message": {"content": result}}]}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class Project(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=SANDBOX)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / ".graft"
        self.folder.mkdir()
        self.replace(config, "SETTINGS_PATH", self.folder / "settings.json")
        config.set_setting("mode", "auto")
        config.set_setting("provider", "chatgpt")
        self.shell = ShellCommands(self.root, browser=Mock())
        self.shell.notify = Mock()
        self.waiting = threading.Event()
        terminal = Mock()
        terminal.notify.side_effect = lambda msg: self.waiting.set()
        self.shell.broker = ConsoleBroker(terminal)
        self.replace(sys.modules["drivers.auto"], "page_targets", Mock(return_value=[]))
        self.replace(sys.modules["builtins"], "input", Mock(side_effect=AssertionError("Unexpected stdin")))
        self.driver = AutoDriver(project_dir=self.root, progress=self.shell.log.write)

    def replace(self, obj, name, value):
        change = patch.object(obj, name, value)
        self.addCleanup(change.stop)
        return change.start()

    def server(self, reply, offline=False):
        http = HTTPServer(("127.0.0.1", 0), Handler)
        http.requests = []
        http.reply = reply
        config.set_setting("local_supervisor_url", f"http://127.0.0.1:{http.server_port}/v1/chat/completions")
        if offline:
            http.server_close()
        else:
            self.addCleanup(http.server_close)
            thread = threading.Thread(target=http.serve_forever, args=(0.02,), daemon=True)
            thread.start()
            self.addCleanup(thread.join)
            self.addCleanup(http.shutdown)
        return http

    def logs(self):
        return self.shell.log.path.read_text(encoding="utf-8")

    def document(self):
        return (self.folder / "GRAFT.md").read_text(encoding="utf-8")

    def exchange(self, replies):
        d = self.driver
        d.attach_images = Mock()
        d.send_prompt = Mock()
        d.receive_response = Mock(side_effect=replies)
        d.page_command = Mock(return_value={"loaderId": "ready"})
        d.wait_for_page = Mock()
        self.replace(session, "_select_driver", Mock(return_value=d))

    def begin_ask(self):
        self.exchange(["@@@TREE@@@\n" + ASK, DONE])
        def task(request, control):
            return session.run_session(self.root, request, None, commands=self.shell, control=control)
        self.repl = Repl(self.shell, task)
        self.addCleanup(self.repl.close)
        self.repl.dispatch("design")
        self.assertTrue(self.waiting.wait(4), self.logs())
        self.assertTrue(self.repl.main.running)
        pending = self.shell.pending_ask
        self.assertEqual((pending.question, pending.request, pending.turn), ("Chọn màu nào?", "design", 1))
        self.assertEqual(self.driver.send_prompt.call_count, 1)
        self.assertIn("[TREE] OK", self.logs())
        self.assertIn("[ASK] Waiting for user answer", self.logs())
        self.assertNotIn("Task finished", self.logs())
        self.assertNotIn("Turn 2", self.logs())

    def finish(self, line):
        self.repl.dispatch(line)
        self.repl.main.thread.join(4)
        self.assertFalse(self.repl.main.running)
        self.assertIsNone(self.shell.pending_ask)

    def test_wait_status_answer_then_rollover(self):
        config.set_setting("chat_turn_limit", 1)
        self.begin_ask()
        with redirect_stdout(io.StringIO()) as out:
            self.repl.dispatch("/status")
        self.assertIn("Waiting for user answer (turn 1): Chọn màu nào?", out.getvalue())
        self.repl.dispatch("")
        self.assertIsNotNone(self.shell.pending_ask)
        self.finish("xanh")
        self.assertIn("Task finished (exit 0)", self.logs())
        self.driver.wait_for_page.assert_called_once_with("https://chatgpt.com/", "ready")
        prompt = self.driver.send_prompt.call_args.args[0]
        self.assertIn(self.document().strip(), prompt)
        self.assertIn('"answer": "xanh"', prompt)
        self.assertIn('"type": "TREE"', prompt)
        state.update_project_state(self.root, "## [TRACE]\nchanged\n## [SPEC]\nchanged")
        self.assertEqual(self.document().count("Chọn màu nào? | Đáp: xanh"), 2)

    def test_explicit_reply(self):
        self.begin_ask()
        self.repl.dispatch("/reply")
        self.assertIsNotNone(self.shell.pending_ask)
        self.finish("/reply /a literal answer")
        self.assertEqual(self.document().count("Đáp: /a literal answer"), 2)

    def test_cancel_pending(self):
        self.begin_ask()
        self.finish("/cancel")
        self.assertEqual(self.driver.send_prompt.call_count, 1)
        self.assertIn("Task cancelled", self.logs())
        self.assertNotIn("User Clarification:", self.document())

    def test_rollovers_use_same_driver(self):
        config.set_setting("max_turns", 0)
        config.set_setting("chat_turn_limit", 2)
        self.exchange(["@@@TREE@@@"] * 64 + [DONE])
        with patch("drivers.browser.subprocess.Popen") as launch:
            self.assertEqual(session.run_session(self.root, "long", None, commands=self.shell), 0)
            launch.assert_not_called()
        self.assertEqual(self.driver.page_command.call_count, 32)
        self.assertEqual(self.driver.wait_for_page.call_count, 32)
        self.assertEqual(self.shell.turns.count("chatgpt"), 1)
        for call in self.driver.page_command.call_args_list:
            self.assertEqual(call.args, ("Page.navigate",))
        for call in self.driver.send_prompt.call_args_list[2::2]:
            self.assertIn(self.document().strip(), call.args[0])
            self.assertIn('"type": "TREE"', call.args[0])
            self.assertIn("Continue the current task", call.args[0])

    def test_failed_rollover_stops_before_submit(self):
        self.exchange(["@@@TREE@@@", DONE])
        config.set_setting("chat_turn_limit", 1)
        self.driver.wait_for_page.side_effect = CDPConnectionError("bad navigation")
        with self.assertRaisesRegex(AutoTurnError, "new chat|new chatgpt"):
            session.run_session(self.root, "test", None, commands=self.shell)
        self.assertEqual(self.shell.turns.count("chatgpt"), 1)
        self.assertEqual(self.driver.send_prompt.call_count, 1)

    def test_navigation_timeout_reopens_only_same_target(self):
        d = self.driver
        d._page_path = "/devtools/page/same"
        d._connection = Mock()
        d._connection.call.side_effect = CDPTimeoutError("Page.navigate")
        connection = Mock()
        connection.call.return_value = {"loaderId": "ready"}
        d.wait_for_page = Mock()
        with patch("drivers.auto.CDPConnection", return_value=connection) as reopen, patch("drivers.auto.time.sleep"):
            self.shell.new_chat(d)
        reopen.assert_called_once_with(d.port, "/devtools/page/same")
        d.wait_for_page.assert_called_once_with("https://chatgpt.com/", "ready")

    def test_cli_afk_uses_local_server(self):
        server = self.server("xanh lá")
        config.set_setting("local_supervisor_model", "local-test")
        self.exchange([ASK, DONE])
        with patch.object(sys, "argv", ["graft.py", "--afk", "run", "design"]), \
                patch.object(graft, "__file__", str(self.folder / "graft.py")), redirect_stdout(io.StringIO()):
            self.assertEqual(graft.main(), 0)
        self.assertEqual(len(server.requests), 1)
        data = server.requests[0]
        self.assertEqual(data["model"], "local-test")
        context = json.loads(data["messages"][-1]["content"])
        self.assertEqual(context["task"], "design")
        self.assertTrue({"SPEC", "CONTRACTS", "PLAN"} <= context["state"].keys())
        self.assertEqual(self.document().count("Đáp: xanh lá"), 2)
        self.assertIn("[SUPERVISOR] Auto-answered ASK", self.logs())
        self.assertIn("xanh lá", self.driver.send_prompt.call_args.args[0])
        self.assertFalse(config.get_setting("afk_auto_ask"))

    def test_afk_offline_falls_back_to_human(self):
        self.server("", offline=True)
        with redirect_stdout(io.StringIO()):
            self.shell.dispatch("/afk on")
        self.begin_ask()
        self.finish("đỏ")
        self.assertIn("Đáp: đỏ", self.document())
        self.assertNotIn("Auto-answered", self.logs())

    def test_afk_config(self):
        with redirect_stdout(io.StringIO()):
            self.shell.dispatch("/afk on")
            self.assertTrue(self.shell.settings()["afk_auto_ask"])
            self.shell.dispatch("/afk off")
            self.assertFalse(self.shell.settings()["afk_auto_ask"])
            self.shell.dispatch("/config set afk_auto_ask true")
            self.assertTrue(config.get_setting("afk_auto_ask"))
            self.assertTrue(self.shell.settings()["afk_auto_ask"])
        with self.assertRaises(config.ConfigError):
            config.set_setting("local_supervisor_model", 42)

    def test_repair_missing_update_in_same_turn(self):
        server = self.server("\n".join((WRITE, UPDATE, DONE)))
        state.update_project_state(self.root, "## [TRACE]\n- earlier work")
        self.exchange([WRITE + "\n" + DONE])
        self.assertEqual(session.run_session(self.root, "write", None, commands=self.shell), 0)
        self.assertEqual(len(server.requests), 1)
        self.assertEqual(self.driver.send_prompt.call_count, 1)
        self.assertEqual((self.root / "note.txt").read_text(encoding="utf-8"), "hello\n")
        self.assertIn("saved note", self.document())
        self.assertIn("earlier work", self.document())

    def test_repair_patch_separator(self):
        target = self.root / "note.txt"
        target.write_text("old\n", encoding="utf-8")
        response = "@@@PATCH: note.txt@@@\n@@@SEARCH@@@\nold\n@@@REPLACE@@@\nnew\n@@@END@@@\n" + UPDATE
        self.server(response)
        reports, _ = session._apply_actions(self.root, response.replace("@@@SEARCH@@@", "@@@SEARCH@@"), False)
        self.assertTrue(all(item["ok"] for item in reports), reports)
        self.assertEqual(target.read_text(encoding="utf-8"), "new\n")

    def test_bad_repair_is_rejected_once(self):
        server = self.server(WRITE.replace("hello", "different") + "\n" + UPDATE)
        reports, _ = session._apply_actions(self.root, WRITE, False)
        self.assertEqual(len(server.requests), 1)
        self.assertEqual(reports[0]["type"], "PARSE")
        self.assertFalse((self.root / "note.txt").exists())

    def test_offline_repair_returns_original_parse_error(self):
        self.server("", offline=True)
        reports, done = session._apply_actions(self.root, WRITE, False)
        self.assertFalse(done)
        self.assertIn("UPDATE_GRAFT", reports[0]["error"])
        self.assertFalse((self.root / "note.txt").exists())

    def test_unusable_answer_pauses_for_user(self):
        self.server(None)
        config.set_setting("afk_auto_ask", True)
        self.begin_ask()
        self.finish("blue")
        self.assertIn("Đáp: blue", self.document())

    def test_ask_survives_next_turn_parse_failure(self):
        self.begin_ask()
        config.set_setting("max_turns", 2)
        self.driver.receive_response.side_effect = ["@@@ASK@@@\nunfinished"]
        self.finish("blue")
        self.assertIn("[PARSE]", self.logs())
        self.assertEqual(self.document().count("Đáp: blue"), 2)
        self.assertIsNone(self.shell.pending_ask)

    def test_rollover_not_triggered_after_task_limit(self):
        config.set_setting("max_turns", 1)
        config.set_setting("chat_turn_limit", 1)
        self.exchange(["@@@TREE@@@"])
        self.assertEqual(session.run_session(self.root, "bounded", None, commands=self.shell), 1)
        self.driver.page_command.assert_not_called()
        self.assertEqual(self.driver.send_prompt.call_count, 1)

    def ui_driver(self, provider, issues):
        config.set_setting("provider", provider)
        clock = Mock()
        clock.now = 0
        def sleep(seconds):
            clock.now += seconds
        self.replace(sys.modules["time"], "sleep", Mock(side_effect=sleep))
        driver = AutoDriver(clock=lambda: clock.now, progress=self.shell.log.write)
        snapshots = [dict(count=0, text="", busy=False, issue=issue) for issue in issues]
        snapshots.extend([dict(count=1, assistantIndex=0, text=DONE, busy=False)] * 6)
        driver._read_response = Mock(side_effect=snapshots)
        driver._evaluate = Mock(return_value={"issue": "", "buttons": ["Retry", "Upgrade"]})
        return driver

    def test_retry_then_success_both_providers(self):
        for provider in ("chatgpt", "gemini"):
            with self.subTest(provider=provider):
                driver = self.ui_driver(provider, ["network_error", "regenerate_needed"])
                self.assertEqual(parse_response(driver.receive_response()), [{"type": "DONE"}])
                self.assertEqual([call.args[0] for call in driver._evaluate.call_args_list], [RETRY_UI] * 2)
                self.assertIn("retry 1/2 in 1s", self.logs())
                self.assertIn("retry 2/2 in 2s", self.logs())

    def test_retry_limit(self):
        driver = self.ui_driver("gemini", ["network_error"] * 3)
        with self.assertRaisesRegex(AutoTurnError, "after 2 retries"):
            driver.receive_response()
        self.assertEqual([call.args[0] for call in driver._evaluate.call_args_list], [RETRY_UI] * 2 + [READ_UI])

    def test_reconnect_after_transient_cdp_error(self):
        for provider in ("chatgpt", "gemini"):
            with self.subTest(provider=provider):
                driver = self.ui_driver(provider, [])
                driver._read_response.side_effect = [CDPConnectionError("disconnect"),
                                                      *driver._read_response.side_effect]
                driver.send_prompt = Mock()
                self.assertEqual(parse_response(driver.receive_response()), [{"type": "DONE"}])
                driver.send_prompt.assert_not_called()
                self.assertIn("CDP connection error, retry 1/2", self.logs())

    def test_quota_stops_immediately(self):
        driver = self.ui_driver("chatgpt", ["rate_limited"])
        with self.assertRaisesRegex(AutoTurnError, "rate_limited.*provider gemini"):
            driver.receive_response()
        self.assertEqual(driver._read_response.call_count, 1)
        self.assertEqual(driver._evaluate.call_args.args[0], READ_UI)

    def test_supervisor_classifies_ui(self):
        server = self.server("rate_limited")
        driver = self.ui_driver("gemini", [])
        driver._receive_response = Mock(side_effect=ChatResponseTimeout("empty"))
        with self.assertRaisesRegex(AutoTurnError, "provider chatgpt"):
            driver.receive_response()
        self.assertEqual(len(server.requests), 1)
        detail = json.loads(server.requests[0]["messages"][-1]["content"])
        self.assertEqual(detail, {"provider": "gemini", "buttons": ["Retry", "Upgrade"]})
        self.assertIn("[SUPERVISOR] gemini: rate_limited", self.logs())
