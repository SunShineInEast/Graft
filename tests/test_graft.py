"""Exercise the template directly. Every project has private settings, logs and state."""

import io
import json
import os
import re
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

TEMPLATE = Path(__file__).resolve().parents[1] / "Template" / ".graft"
sys.path.insert(0, str(TEMPLATE))

import graft
from core import config, rules_spec, runner, session, state
from core.attachments import resolve_references
from core.inspector import inspect_project
from core.parser import ParseError, contains_action_tag, parse_response
from core.repo_map import build_repo_map
from core.repl import Repl
from core.shell import ShellCommands
from core.work import ChatHistory, ConsoleBroker
from drivers import composer, selectors
from drivers.auto import AutoDriver, ContextWindowFull
from drivers.cdp import AutoTurnError, CDPConnectionError, CDPTimeoutError, ChatResponseTimeout, PromptSubmissionError
from drivers.dom_scripts import load_script
from drivers.provider_ui import READ_UI, RETRY_UI
from drivers.targets import PROVIDER_PAGES
from drivers.composer import prompt_chunks, insertion_status, CHATGPT_END, CLICK_SEND


ASK = "@@@ASK@@@\nChọn màu nào?\n@@@END@@@"
DONE = "@@@DONE@@@"
WRITE = "@@@WRITE: note.txt@@@\nhello\n@@@END@@@"
UPDATE = "@@@UPDATE_GRAFT@@@\n## [TRACE]\n- saved note\n@@@END@@@"


class ReleaseTests(unittest.TestCase):
    def test_unsupported_platform_stops_before_cli_or_browser(self):
        for platform in ("linux", "darwin"):
            with self.subTest(platform=platform), patch.object(sys, "platform", platform), \
                    patch.object(sys, "argv", ["graft.py", "--help"]), \
                    patch.object(graft, "BrowserManager") as browser, redirect_stderr(io.StringIO()) as err:
                self.assertEqual(graft.main(), 1)
                browser.assert_not_called()
                for part in ("v0.9.0", "Windows 10/11", "Edge CDP", "Windows Console APIs"):
                    self.assertIn(part, err.getvalue())

    def test_dom_assets_are_utf8_and_used_in_composed_steps(self):
        folder = TEMPLATE / "drivers" / "dom"
        scripts = {
            "provider_status": (READ_UI, RETRY_UI),
            "context_window": (READ_UI, RETRY_UI),
            "editor": (CLICK_SEND, CHATGPT_END, insertion_status("chatgpt")),
            "chatgpt_buttons": (composer.CHATGPT_SEND, insertion_status("chatgpt")),
            "gemini_buttons": (CLICK_SEND, insertion_status("gemini")),
            "open_upload": (composer.OPEN_UPLOAD,),
        }
        for path in folder.glob("*.js"):
            with self.subTest(path=path.name):
                source = load_script(path.stem)
                self.assertTrue(source.strip())
                self.assertFalse(source.startswith("\ufeff"))
                self.assertEqual(source, path.read_text(encoding="utf-8"))
        for name, steps in scripts.items():
            with self.subTest(script=name):
                for step in steps:
                    self.assertIn(load_script(name), step)

    def test_provider_selectors_and_response_scripts_reach_cdp(self):
        self.assertEqual(set(selectors.PROVIDERS), {"chatgpt", "gemini"})
        self.assertEqual(selectors.PROVIDERS["chatgpt"]["primary"], "#prompt-textarea")
        self.assertIn("assistant", selectors.PROVIDERS["chatgpt"]["responses"])
        self.assertEqual(selectors.PROVIDERS["gemini"]["responses"], "model-response")
        for provider, spec in selectors.PROVIDERS.items():
            with self.subTest(provider=provider), patch("drivers.auto.page_targets", return_value=[]), \
                    patch("drivers.auto.load_settings", return_value={**config.DEFAULT_SETTINGS, "provider": provider}), \
                    patch("drivers.auto.evaluate_value") as evaluate, AutoDriver() as driver:
                self.assertEqual(spec["hosts"], PROVIDER_PAGES[provider][1])
                self.assertEqual(spec["editor"], composer.PROVIDER_EDITORS[provider])
                for key in ("send", "stop", "responses", "upload"):
                    self.assertTrue(spec[key])
                driver._connection = Mock()
                response = driver._response_script()
                prepare = composer.locate_chatgpt if provider == "chatgpt" else composer.prepare_composer
                driver._evaluate(prepare(response))
                expression = evaluate.call_args.args[1]
                self.assertIn(load_script("evaluate"), expression)
                self.assertIn(json.dumps(spec), expression)
                self.assertIn(load_script(f"{provider}_response"), expression)
                self.assertIn(load_script("provider_status"), expression)
                send = composer.CHATGPT_SEND if provider == "chatgpt" else CLICK_SEND
                steps = prepare(response) + send + composer.OPEN_UPLOAD + insertion_status(provider)
                keys = set(re.findall(r"\bprovider\.(\w+)", steps))
                # Shared code checks primary before using ChatGPT-only fields.
                if provider == "gemini":
                    keys -= {"primary", "editable", "ignoreContext", "contextBanner"}
                self.assertFalse(keys - spec.keys())


class ProtocolTests(unittest.TestCase):
    def test_rules_examples_are_complete_turns(self):
        examples = re.findall(r"(?ms)^\x60{4}text\n.*?^\x60{4}$", rules_spec.RULES)
        expected = [
            ["TREE", "READ", "SLICE", "TAIL", "FIND"],
            ["WRITE", "UPDATE_GRAFT", "SAY", "DONE"],
            ["PATCH", "UPDATE_GRAFT"], ["RUN"], ["ASK"],
        ]
        self.assertEqual(len(examples), len(expected))
        for example, kinds in zip(examples, expected):
            with self.subTest(kinds=kinds):
                actions = parse_response(example, enforce_workflow=True)
                self.assertEqual([item["type"] for item in actions], kinds)
                self.assertEqual(session._validated_actions(example), actions)
                if kinds[0] == "PATCH":
                    self.assertEqual(len(actions[0]["hunks"]), 2)

    def test_distributed_rules_match_source_exactly(self):
        document = (TEMPLATE / "GRAFT.md").read_text(encoding="utf-8")
        prefix, marker, _ = document.partition("## [SPEC] Project Goal & Constraints")
        self.assertTrue(marker)
        self.assertEqual(prefix, "# GRAFT\n\n" + rules_spec.RULES + "\n")
        self.assertEqual(config.load_settings()["protected_paths"], config.DEFAULT_SETTINGS["protected_paths"])

    def test_old_action_delimiters_rejected(self):
        legacy = "<<<WRITE: a.py>>>\nhello\n<<<END>>>"
        self.assertFalse(contains_action_tag(legacy))
        for text in (legacy, legacy + "\n" + DONE, "<<<TREE>>>", "<<<RUN>>>\ntest\n<<<END>>>"):
            with self.subTest(text=text), self.assertRaises(ParseError):
                parse_response(text, enforce_workflow=True)
        with self.assertRaisesRegex(ParseError, "UPDATE_GRAFT"):
            parse_response(WRITE, enforce_workflow=True)

    def test_inspection_arguments_rejected_at_parse_time(self):
        for tag in ("READ: a.py extra", 'READ: "a.py" extra', "TREE: . 0", "TREE: -1", "TREE: . -5",
                    "TAIL: x 0", "TAIL: x -1", "TAIL: x 201", "TAIL: x\t999"):
            with self.subTest(tag=tag), self.assertRaises(ParseError):
                parse_response(f"@@@{tag}@@@")
        actions = parse_response('@@@READ: "a b.py"@@@\n@@@TREE: . 1@@@\n@@@TAIL: "a b.py" 200@@@')
        self.assertEqual(actions[0]["path"], "a b.py")
        self.assertEqual(actions[1]["depth"], 1)
        self.assertEqual(actions[2]["count"], 200)

    def test_empty_handoff_rejected(self):
        for content in ("## [RULES]\nprotocol only", "## [TRACE]\n  ", "## [RULES]\nold\n## [PLAN]\n "):
            with self.subTest(content=content), self.assertRaisesRegex(state.StateError, "non-empty"):
                state.parse_state_update(content)
        self.assertEqual(state.parse_state_update("## [RULES]\nold\n## [TRACE]\nactual"), {"TRACE": "actual"})

    def test_legacy_headings_do_not_overwrite_project_state(self):
        with self.assertRaises(state.StateError):
            state.parse_state_update("## 1. Tổng quan dự án\nOld goal")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            path = root / ".graft" / "GRAFT.md"
            path.parent.mkdir()
            legacy = "## 1. Tổng quan dự án\nSaved goal\n## Giao thức phản hồi\n"
            path.write_text(legacy, encoding="utf-8")
            with self.assertRaises(state.StateError):
                state.start_task(root, "task")
            self.assertEqual(path.read_text(encoding="utf-8"), legacy)

    def test_patch_aliases_and_canonical_hunks(self):
        def hunks(body):
            text = f"@@@PATCH: mod.py@@@\n{body}\n@@@END@@@\n{UPDATE}"
            return parse_response(text, enforce_workflow=True)[0]["hunks"]

        standard = "<<<SEARCH\n    old\n===\n    new\n>>>"
        tagged = "@@@SEARCH@@@\n    old\n@@@REPLACE@@@\n    new"
        expected = [{"search": "    old", "replacement": "    new"}]
        self.assertEqual(hunks(standard), expected)
        self.assertEqual(hunks(tagged), expected)
        self.assertEqual(hunks(tagged + "\n" + standard), expected * 2)
        self.assertEqual(hunks(tagged + "\n>>>"), expected)
        for broken in ("<<<SEARCH\nold\n===\nnew", "@@@SEARCH@@@\nold", "<<<SEARCH\n===\nnew\n>>>"):
            with self.subTest(broken=broken), self.assertRaises(ParseError):
                hunks(broken)

    def test_chunk_boundaries_and_lossless_unicode(self):
        for text in ("", "a" * 3000, "b" * 3001, "😀" * 2999 + "\r\nend",
                     "nội dung\n" * 2400, "a\n" + "c" * 8000):
            chunks = list(prompt_chunks(text))
            self.assertEqual("".join(chunks), text)
            self.assertTrue(all(0 < len(part) <= 3000 for part in chunks))
        self.assertEqual(list(prompt_chunks("line\n" + "x" * 3000)), ["line\n", "x" * 3000])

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
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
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

    def test_large_insert_uses_sequential_cdp_calls(self):
        d = self.driver
        d._connection = Mock()
        text = "file contents\n" * 1500
        d._evaluate = Mock(side_effect=lambda script, **kw: True if script == CHATGPT_END else {"innerText": text})
        with patch("drivers.auto.time.sleep") as sleep:
            self.assertEqual(d._insert_prompt(text), text)
        calls = d._connection.call.call_args_list
        self.assertEqual([c.kwargs["text"] for c in calls], list(prompt_chunks(text)))
        self.assertTrue(all(c.args == ("Input.insertText",) and c.kwargs["response_timeout"] >= 30 for c in calls))
        self.assertEqual(sum(c.args == (0.05,) for c in sleep.call_args_list), len(calls) - 1)
        self.assertEqual([c.args[0] for c in d._evaluate.call_args_list[:-1]], [CHATGPT_END] * (len(calls) - 1))

    def test_timeout_reconnects_and_sends_recovered_draft(self):
        for provider in ("chatgpt", "gemini"):
            for size in (800, 1000):
                with self.subTest(provider=provider, size=size):
                    d = self.driver
                    d.provider = provider
                    d._page_path = "/devtools/page/original"
                    old = d._connection = Mock()
                    old.call.side_effect = CDPTimeoutError("Input.insertText: CDP timed out")
                    ready = {"ready": True, "draft": False, "baseline": {"busy": False, "count": 0, "text": ""}}
                    d._settled_chatgpt_composer = Mock(return_value=ready)
                    d._focus_chatgpt = Mock()
                    d._wait_chatgpt_send = Mock(return_value={"state": "ready"})
                    d._verify_chatgpt_send = Mock(return_value=True)
                    clicked = []
                    def evaluate(script, prompt=None, **options):
                        if script == insertion_status(provider):
                            return {"ready": True, "draft": "x" * size}
                        if script == CLICK_SEND:
                            clicked.append(provider)
                            return {"ready": True}
                        if isinstance(prompt, dict) and prompt.get("mode"):
                            self.assertEqual(prompt["draft"], "x" * size)
                            clicked.append(provider)
                            return {"state": "clicked"}
                        return ready
                    d._evaluate = Mock(side_effect=evaluate)
                    with patch("drivers.auto.CDPConnection") as reopen:
                        d.send_prompt("x" * 1000)
                        reopen.assert_called_once_with(d.port, d._page_path)
                    self.assertEqual(clicked, [provider])
                    old.call.assert_called_once()
                    old.close.assert_called_once()

    def test_intermediate_timeout_continues_without_duplicate(self):
        d = self.driver
        old = d._connection = Mock()
        old.call.side_effect = CDPTimeoutError("slow")
        d._page_path = "/devtools/page/one"
        text = "a" * 3000 + "last"
        d._evaluate = Mock(side_effect=[{"draft": "a" * 3000, "ready": True}, True, {"draft": text}])
        with patch("drivers.auto.CDPConnection") as reopen, patch("drivers.auto.time.sleep"):
            self.assertEqual(d._insert_prompt(text), text)
            self.assertEqual(reopen.return_value.call.call_args.kwargs["text"], "last")

    def test_short_or_disabled_draft_cleared_before_one_retry(self):
        for size, enabled in ((79, True), (749, False)):
            d = self.driver
            d._connection = Mock()
            d._connection.call.side_effect = CDPTimeoutError("slow")
            d._page_path = "/devtools/page/one"
            clock = [0.0]
            d._clock = lambda: clock[0]
            d._diagnose_failure = Mock()
            d._settled_chatgpt_composer = Mock(side_effect=[
                {"draft": flag, "baseline": {"count": 0, "text": "", "busy": False}} for flag in (False, True)])
            d._focus_chatgpt = Mock()
            def sample(*args, **kwargs):
                clock[0] += 0.5
                return {"ready": enabled, "draft": "x" * (size if clock[0] <= 1.5 else 1000)}
            d._evaluate = Mock(side_effect=sample)
            d._wait_chatgpt_send = Mock(return_value={"state": "submitted", "started": True})
            with patch("drivers.auto.CDPConnection") as reopened, patch("drivers.auto.time.sleep"):
                d.send_prompt("x" * 1000)
                self.assertEqual(d._settled_chatgpt_composer.call_count, 2)
                self.assertEqual([c.args[0] for c in reopened.return_value.key.call_args_list], ["a", "Backspace"])
                self.assertEqual(d._evaluate.call_args.args[0], insertion_status("chatgpt"))

    def test_prosemirror_late_inner_text_with_empty_value(self):
        d = self.driver
        d._connection = Mock()
        prompt = " first line\r\nsecond line "
        rendered = "first line\n\nsecond line"
        d._evaluate = Mock(side_effect=[{"innerText": "", "value": ""},
                                        {"innerText": rendered, "value": "", "ready": False}])
        with patch("drivers.auto.time.sleep") as sleep:
            self.assertEqual(d._insert_prompt(prompt), rendered)
            sleep.assert_called_once_with(0.15)
        d._connection.call.assert_called_once()

    def test_retention_thresholds(self):
        d = self.driver
        for size, enabled in ((750, False), (80, True)):
            d._evaluate = Mock(return_value={"innerText": "x" * size, "value": "", "ready": enabled})
            self.assertEqual(d._retained_chatgpt_draft("x" * 1000), "x" * size)

    def test_failed_retention_logs_lengths_after_retry(self):
        d = self.driver
        d._diagnose_failure = Mock()
        d._submit = Mock(side_effect=d._retained_chatgpt_draft)
        d._evaluate = Mock(return_value={"innerText": "short", "value": "", "sendDisabled": True})
        ticks = iter(range(100))
        d._clock = lambda: next(ticks)
        with patch("drivers.auto.time.sleep"), self.assertRaises(PromptSubmissionError):
            d.send_prompt("secret" * 100)
        self.assertEqual(d._submit.call_count, 2)
        data = json.loads((self.folder / "logs/chatgpt_poll_debug.json").read_text(encoding="utf-8"))
        for name, value in {"expected_length": 600, "innerText_length": 5, "value_length": 0,
                            "send_disabled": True}.items():
            self.assertEqual(data[name], value)
            self.assertIn(f"{name}={value}", self.logs())
        self.assertNotIn("secret", self.logs())

    def test_retry_exhaustion_and_ambiguous_send(self):
        d = self.driver
        d._diagnose_failure = Mock()
        d._submit = Mock(side_effect=CDPConnectionError("failed"))
        with self.assertRaises(CDPConnectionError):
            d.send_prompt("task")
        self.assertEqual(d._submit.call_count, 2)
        d._submit = Mock(side_effect=AutoTurnError("ambiguous"))
        with self.assertRaises(AutoTurnError):
            d.send_prompt("task")
        d._submit.assert_called_once()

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

    def test_references_ignore_protocol_and_email(self):
        request = "@@@ASK@@@, @@literal @@@DONE@@@ user@domain.com\nabc123@file @@@READ: a.txt@@@ (@not-a-file)"
        self.assertEqual(resolve_references(self.root, request), (request, []))

    def test_protected_attachments_and_read_share_scope(self):
        for name in (".env", ".env.local", "sub/.ENV.production", "a.pem", "b.KEY", "sub/c.PFX", "d.p12",
                     "sub/test.sqlite", "sub/test.db", ".git-credentials", "sub/id_rsa", "sub/.npmrc"):
            with self.subTest(name=name):
                path = self.root / name
                path.parent.mkdir(exist_ok=True)
                path.write_text("sample", encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "protected"):
                    resolve_references(self.root, "@" + name)
                self.assertFalse(inspect_project(self.root, dict(type="READ", path=name))["ok"])
        config.set_setting("protected_paths", ["private/*.png"])
        (self.root / "private").mkdir()
        (self.root / "private/image.png").touch()
        with self.assertRaisesRegex(ValueError, "protected"):
            resolve_references(self.root, '@"private/image.png"')
        for path in ("../image.png", str(TEMPLATE / "GRAFT.md"), ".graft/settings.json"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                resolve_references(self.root, f'@"{path}"')

    def test_heavy_directories_pruned_before_inventory(self):
        for folder in ("node_modules", "nested/DIST", "build", ".next", "target", ".pytest_cache", ".mypy_cache"):
            path = self.root / folder / "ignored.py"
            path.parent.mkdir(parents=True)
            path.write_text("def skipped(): pass", encoding="utf-8")
        (self.root / "app.py").write_text("def main(): pass", encoding="utf-8")
        tree = inspect_project(self.root, dict(type="TREE", path=".", depth=4))
        self.assertTrue(tree["ok"])
        for text in (tree["content"], build_repo_map(self.root), state.sync_project_tree(self.root)):
            self.assertIn("app.py", text)
            self.assertNotIn("ignored.py", text)
            self.assertNotIn("node_modules", text)

    def test_empty_handoff_prevents_write(self):
        response = WRITE + "\n@@@UPDATE_GRAFT@@@\n## [RULES]\nignored\n@@@END@@@"
        reports, done = session._apply_actions(self.root, response, False)
        self.assertFalse(done)
        self.assertEqual(reports[0]["type"], "PARSE")
        self.assertFalse((self.root / "note.txt").exists())

    def test_windows_command_environment(self):
        with patch.object(runner.os, "name", "nt"):
            self.assertEqual(runner._command_env()["NoDefaultCurrentDirectoryInExePath"], "1")
        with patch.object(runner, "_command_env", return_value={"sample": "1"}), \
                patch.object(runner.subprocess, "run", return_value=Mock(returncode=0)) as run:
            self.assertEqual(runner.run_command(self.root, "test")["exit_code"], 0)
            self.assertEqual(run.call_args.kwargs["env"], {"sample": "1"})

    def test_say_with_explicit_done_still_checks_plan(self):
        state.update_project_state(self.root, "## [PLAN]\n- [ ] pending")
        self.exchange(["@@@SAY@@@\nready\n@@@END@@@\n" + DONE,
                       "@@@UPDATE_GRAFT@@@\n## [PLAN]\n- [x] finished\n@@@END@@@\n" + DONE])
        self.assertEqual(session.run_session(self.root, "finish", None, commands=self.shell), 0)
        self.assertEqual(self.driver.send_prompt.call_count, 2)
        self.assertIn("Finish and check all steps", self.driver.send_prompt.call_args.args[0])

    def test_references_keep_valid_paths_with_punctuation(self):
        (self.root / "note.txt").write_text("nội dung", encoding="utf-8")
        (self.root / "two words.txt").write_text("quoted", encoding="utf-8")
        image = self.root / "diagram.png"
        image.touch()
        for punctuation in (",", ".", ";", ")", ")."):
            with self.subTest(punctuation=punctuation):
                text, images = resolve_references(
                    self.root, f'@note.txt{punctuation} @@@DONE@@@ user@domain.com\n@"two words.txt", @diagram.png;')
                self.assertIn("@@@DONE@@@ user@domain.com", text)
                self.assertIn("## Referenced file: note.txt\n\nnội dung", text)
                self.assertIn("## Referenced file: two words.txt\n\nquoted", text)
                self.assertEqual(images, [image])
        with self.assertRaises(FileNotFoundError):
            resolve_references(self.root, "@missing.txt,")

    def test_repo_map_docs_methods_and_exclusions(self):
        code = ('"""First line\nSecond line\nHidden third line\n"""\n'
                'class Model:\n    async def save(self):\n        pass\n'
                'def run():\n    def nested(): pass\n    return nested')
        (self.root / "mod.py").write_text(code, encoding="utf-8")
        for folder in (".graft", ".git", "__pycache__", "env/venv", ".venv"):
            path = self.root / folder / "private.py"
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_text("def secret(): pass", encoding="utf-8")
        config.set_setting("protected_paths", ["credentials.py"])
        (self.root / "credentials.py").write_text("def secret(): pass", encoding="utf-8")
        (self.root / "broken.py").write_text("def invalid(", encoding="utf-8")
        index = build_repo_map(self.root)
        for part in ("[REPO_MAP]", "mod.py (10 lines)", "First line", "Second line", "class Model L5-L7",
                     "async def Model.save L6-L7", "def run L8-L10", "broken.py (1 lines)"):
            self.assertIn(part, index)
        for part in ("nested", "Hidden third", "private.py", "credentials.py", "secret"):
            self.assertNotIn(part, index)

    def test_repo_map_line_budget_and_recency(self):
        for number in range(45):
            path = self.root / f"mod{number:02}.py"
            path.write_text("def run(): pass\n", encoding="utf-8")
            os.utime(path, (1700000000 + number,) * 2)
        index = build_repo_map(self.root)
        self.assertLessEqual(len(index.splitlines()), 80)
        self.assertIn("mod44.py", index.splitlines()[1])
        self.assertNotIn("mod00.py", index)

    def test_tree_line_counts_and_read_limit(self):
        (self.root / "executor.py").write_text("x\n" * 247 + "end", encoding="utf-8")
        (self.root / "small.py").write_text("x\n" * 200, encoding="utf-8")
        tree = inspect_project(self.root, dict(type="TREE", path=".", depth=2))["content"]
        self.assertIn("executor.py (248 lines - use SLICE)", tree)
        self.assertIn("small.py (200 lines)", tree)
        error = inspect_project(self.root, dict(type="READ", path="executor.py"))
        self.assertEqual(error["error"], "File exceeds 200 lines (248 lines). Use SLICE: executor.py:1-200")
        self.assertTrue(inspect_project(self.root, dict(type="READ", path="small.py"))["ok"])

    def test_chat_limit_defaults_to_ten_and_can_change(self):
        self.assertEqual(config.get_setting("chat_turn_limit"), 10)
        self.exchange(["@@@TREE@@@"] * 10 + [DONE])
        self.assertEqual(session.run_session(self.root, "long", None, commands=self.shell), 0)
        self.driver.page_command.assert_called_once()
        self.assertIn("Turn limit (10)", self.logs())
        prompts = [c.args[0] for c in self.driver.send_prompt.call_args_list]
        self.assertIn("## [REPO_MAP]", prompts[0])
        self.assertNotIn("## [REPO_MAP]", prompts[1])
        self.assertIn("## [SHIFT_HANDOFF]", prompts[10])
        self.assertIn("## [REPO_MAP]", prompts[10])
        with redirect_stdout(io.StringIO()):
            self.shell.dispatch("/config set chat_turn_limit 12")
        self.assertEqual(config.get_setting("chat_turn_limit"), 12)

    def test_handoff_includes_files_run_errors_and_active_plan(self):
        config.set_setting("chat_turn_limit", 2)
        self.shell.assume_yes = True
        write = WRITE.replace("note.txt", "new.py").replace("hello", "def fresh(): pass")
        plan = "@@@UPDATE_GRAFT@@@\n## [PLAN]\n- [x] start\n- [ ] later\n- [->] fix current\n@@@END@@@"
        run = "@@@RUN@@@\ncheck\n@@@END@@@"
        self.exchange([write + "\n" + plan, run, "@@@SAY@@@\nok\n@@@END@@@"])
        with patch.object(session, "_run_logged", return_value={"exit_code": 5, "stderr": "failed check\n"}):
            self.assertEqual(session.run_session(self.root, "build", None, commands=self.shell), 0)
        prompt = self.driver.send_prompt.call_args.args[0]
        handoff, index = prompt.split("## [SHIFT_HANDOFF]")[1].split("## [REPO_MAP]")
        self.assertLessEqual(len(handoff.strip().splitlines()) + 1, 25)
        for part in ("WRITE OK: new.py", "exit 5", "failed check", "Next [PLAN]: fix current", "SLICE"):
            self.assertIn(part, handoff)
        self.assertIn("def fresh L1-L1", index)

    def test_manual_newchat_refreshes_map_mid_task(self):
        self.exchange([])

        def responses():
            (self.root / "extra.py").write_text("def added(): pass", encoding="utf-8")
            with patch("core.shell.AutoDriver") as factory:
                factory.return_value.__enter__.return_value = self.driver
                self.shell.dispatch("/newchat")
            yield "@@@READ: extra.py@@@"
            yield "@@@READ: extra.py@@@"
            yield DONE
        self.driver.receive_response.side_effect = responses()
        self.assertEqual(session.run_session(self.root, "manual", None, commands=self.shell), 0)
        prompt = self.driver.send_prompt.call_args_list[1].args[0]
        self.assertIn("def added L1-L1", prompt)
        self.assertNotIn("## [SHIFT_HANDOFF]", prompt)
        self.assertNotIn("\n[READ_WATCHDOG]", self.driver.send_prompt.call_args.args[0])

    def test_handoff_budget_and_provider_isolation(self):
        state.update_project_state(self.root, "## [PLAN]\n- [x] completed\n- [ ] next step")
        history = self.shell.turns.history("chatgpt")
        history.record([dict(type="WRITE", path=f"module_{i}_{'a' * 120}.py", ok=True) for i in range(50)])
        history.record([dict(type="PATCH", path="failed.py", ok=False, error="missing hunk"),
                        dict(type="RUN", command="test", exit_code=0, ok=True, stdout="line\n" * 200)])
        for _ in range(3):
            history.record([dict(type="TREE", ok=True)])
        handoff = history.handoff(self.root)
        self.assertLessEqual(len(handoff.splitlines()), 25)
        for expected in ("module_49_", "missing hunk", "exit 0", "next step", "[READ_WATCHDOG]"):
            self.assertIn(expected, handoff)
        self.assertNotIn("PATCH OK: failed.py", handoff)
        self.assertEqual(self.shell.turns.history("gemini").reminder(), "")
        self.shell.turns.reset_chat("chatgpt")
        self.assertFalse(self.shell.turns.history("chatgpt").changed)

    def test_second_read_warns_on_next_turn_only(self):
        (self.root / "m.py").write_text("a\n", encoding="utf-8")
        self.exchange(["@@@READ: m.py@@@", "@@@READ: m.py@@@", WRITE + "\n" + UPDATE, DONE])
        self.assertEqual(session.run_session(self.root, "fix", None, commands=self.shell), 0)
        prompts = [c.args[0] for c in self.driver.send_prompt.call_args_list]
        self.assertEqual(["\n[READ_WATCHDOG]" in p for p in prompts], [False, False, True, False])

    def test_read_streak_and_repeated_slice(self):
        (self.root / "m.py").write_text("a\nb\n", encoding="utf-8")
        self.exchange(["@@@TREE@@@", "@@@READ: m.py@@@", "@@@SLICE: m.py:1-1@@@", DONE])
        self.assertEqual(session.run_session(self.root, "inspect", None, commands=self.shell), 0)
        prompts = [c.args[0] for c in self.driver.send_prompt.call_args_list]
        self.assertFalse(any("\n[READ_WATCHDOG]" in p for p in prompts[:3]))
        self.assertIn("\n[READ_WATCHDOG]", prompts[3])
        history = ChatHistory()
        read = dict(type="SLICE", path="m.py", start=1, end=2, ok=True)
        history.record([read])
        history.record([dict(read, path="./M.py")])
        self.assertEqual(history.consecutive_read_turns, 2)
        self.assertIn("PATCH/WRITE", history.reminder())
        history.record([dict(type="PATCH", path="m.py", ok=True)])
        self.assertEqual(history.reminder(), "")
        self.assertEqual(history.consecutive_read_turns, 0)

    def test_context_full_rebuilds_current_turn_after_navigation(self):
        self.exchange(["@@@TREE@@@", DONE])
        self.driver.send_prompt.side_effect = [None, ContextWindowFull("Context window full"), None]
        def refresh(*args):
            state.record_clarification(self.root, "update", "added during rotation")
        self.driver.wait_for_page.side_effect = refresh
        self.assertEqual(session.run_session(self.root, "project", None, 2, commands=self.shell), 0)
        self.driver.page_command.assert_called_once_with("Page.navigate", url="https://chatgpt.com/")
        self.assertEqual(self.shell.turns.task_turn, 2)
        self.assertEqual(self.shell.turns.count("chatgpt"), 1)
        self.assertEqual(self.driver.send_prompt.call_count, 3)
        before, after = [call.args[0] for call in self.driver.send_prompt.call_args_list[-2:]]
        self.assertNotIn("added during rotation", before)
        self.assertIn("added during rotation", after)
        self.assertIn("## [SHIFT_HANDOFF]", after)
        self.assertIn("## [REPO_MAP]", after)
        self.assertIn(self.document().strip(), after)
        self.assertIn('"type": "TREE"', after)
        self.assertIn("[CHAT] Context window full -> rotated to new chat", self.logs())
        self.assertEqual(self.logs().count("Turn 2 started"), 1)

    def test_context_detected_before_and_immediately_after_send(self):
        d = self.driver
        d._connection = Mock()
        d._evaluate = Mock(return_value={"issue": "context_full"})
        with self.assertRaises(ContextWindowFull):
            d.attach_images([self.root / "diagram.png"])
        d._connection.set_file_inputs.assert_not_called()
        with self.assertRaises(ContextWindowFull):
            d.send_prompt("prompt")
        d._connection.click.assert_not_called()
        d._settled_chatgpt_composer = Mock(return_value={
            "baseline": {"count": 1, "text": "", "busy": False}, "draft": False})
        d._focus_chatgpt = Mock()
        d._paste_chatgpt = Mock()
        d._evaluate.side_effect = [{"state": "ready"}, {"state": "ready", "x": 12, "y": 34},
                                   {"issue": "context_full", "ready": True}]
        with self.assertRaises(ContextWindowFull):
            d.send_prompt("prompt")
        d._connection.click.assert_called_once()

    def test_late_context_notice_retries_even_with_zero_chat_history(self):
        self.exchange([ContextWindowFull("Context window full"), DONE])
        image = self.root / "diagram.png"
        image.touch()
        self.assertEqual(session.run_session(self.root, "draw @diagram.png", None, 1, commands=self.shell), 0)
        self.assertEqual(self.driver.send_prompt.call_count, 2)
        self.assertEqual([c.args[0] for c in self.driver.attach_images.call_args_list], [[image], [image]])
        self.assertEqual(self.shell.turns.count("chatgpt"), 1)
        self.assertEqual(self.shell.turns.task_turn, 1)

    def test_blocked_send_on_existing_chat_recovers_once(self):
        self.shell.turns.sent("chatgpt")
        self.exchange([DONE])
        self.driver.send_prompt.side_effect = [PromptSubmissionError("blocked"), None]
        self.assertEqual(session.run_session(self.root, "retry", None, 1, commands=self.shell), 0)
        self.driver.page_command.assert_called_once()
        self.assertIn("[CHAT] Send blocked -> rotated to new chat", self.logs())
        self.assertEqual(self.shell.turns.count("chatgpt"), 1)

    def test_context_during_protocol_nudge_preserves_task_in_new_chat(self):
        self.exchange(["plain prose", DONE])
        self.driver.send_prompt.side_effect = [None, ContextWindowFull("Context window full"), None]
        self.assertEqual(session.run_session(self.root, "original request", None, 1, commands=self.shell), 0)
        replay = self.driver.send_prompt.call_args.args[0]
        self.assertIn(self.document().strip(), replay)
        self.assertIn("original request", replay)
        self.assertIn(session._PROTOCOL_NUDGE, replay)
        self.assertEqual(self.shell.turns.count("chatgpt"), 1)

    def test_proactive_rotation_already_used_this_turn(self):
        self.exchange([])
        config.set_setting("chat_turn_limit", 1)
        self.shell.turns.sent("chatgpt")
        self.driver.send_prompt.side_effect = ContextWindowFull("Context window full")
        with self.assertRaises(ContextWindowFull):
            session.run_session(self.root, "test", None, commands=self.shell)
        self.driver.page_command.assert_called_once()
        self.driver.send_prompt.assert_called_once()

    def test_context_full_reported_by_response_poll(self):
        driver = self.ui_driver("chatgpt", ["context_full"])
        with self.assertRaises(ContextWindowFull):
            driver.receive_response()
        driver._read_response.assert_called_once()
        driver._evaluate.assert_not_called()

    def test_no_unbounded_rotation_or_retry_on_ambiguous_submission(self):
        self.exchange([])
        self.driver.send_prompt.side_effect = PromptSubmissionError("blocked")
        with self.assertRaises(PromptSubmissionError):
            session.run_session(self.root, "first", None, commands=self.shell)
        self.driver.page_command.assert_not_called()
        self.shell.turns.sent("chatgpt")
        self.driver.send_prompt.side_effect = AutoTurnError("ambiguous")
        with self.assertRaisesRegex(AutoTurnError, "ambiguous"):
            session.run_session(self.root, "second", None, commands=self.shell)
        self.driver.page_command.assert_not_called()
        self.driver.send_prompt.side_effect = ContextWindowFull("Context window full")
        with self.assertRaises(ContextWindowFull):
            session.run_session(self.root, "third", None, commands=self.shell)
        self.driver.page_command.assert_called_once()
        self.assertEqual(self.driver.send_prompt.call_count, 4)

    def test_done_ignored_until_failed_patch_is_fixed(self):
        target = self.root / "note.txt"
        target.write_text("old\n", encoding="utf-8")
        bad = "@@@PATCH: note.txt@@@\n@@@SEARCH@@@\nmissing\n@@@REPLACE@@@\nnew\n@@@END@@@"
        first = "\n".join((bad, UPDATE, DONE))
        self.exchange([first, first.replace("missing", "old")])
        self.assertEqual(session.run_session(self.root, "fix", None, commands=self.shell), 0)
        self.assertEqual(target.read_text(encoding="utf-8"), "new\n")
        self.assertIn("SEARCH block was not found", self.driver.send_prompt.call_args.args[0])
        self.assertEqual(self.logs().count("[DONE] Ignored because an action failed in this turn"), 1)
        self.assertEqual(self.logs().count("[DONE] OK"), 1)
        journal = next((self.folder / "logs").glob("run-*-turn-01.json"))
        results = json.loads(journal.read_text(encoding="utf-8"))["results"]
        self.assertEqual([(r["type"], r["ok"]) for r in results],
                         [("PATCH", False), ("UPDATE_GRAFT", True), ("DONE", False)])

    def test_failed_write_and_run_each_block_done(self):
        self.shell.assume_yes = True
        failed_write = "\n".join((WRITE.replace("note.txt", "../outside.txt"), UPDATE, DONE))
        failed_run = f'@@@RUN@@@\n"{sys.executable}" -c "raise SystemExit(7)"\n@@@END@@@\n{DONE}'
        self.exchange([failed_write, failed_run, DONE])
        self.assertEqual(session.run_session(self.root, "fix", None, commands=self.shell), 0)
        self.assertEqual(self.logs().count("[DONE] Ignored because an action failed in this turn"), 2)
        self.assertIn('"exit_code": 7', self.driver.send_prompt.call_args.args[0])
        self.assertEqual(self.shell.turns.task_turn, 3)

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
        with patch.object(sys, "platform", "win32"), patch.object(sys, "argv", ["graft.py", "--afk", "run", "design"]), \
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

    def test_slow_success_does_not_dump_poll_snapshot(self):
        driver = self.ui_driver("chatgpt", [])
        driver._project_dir = self.root
        busy = dict(count=0, busy=True, text="")
        reply = dict(count=1, assistantIndex=0, busy=False, text=DONE)
        driver._read_response.side_effect = [busy] * 12 + [reply, reply]
        self.assertIn(DONE, driver.receive_response())
        self.assertGreater(driver._clock(), 5)
        self.assertNotIn("poll snapshot", self.logs())
        self.assertFalse((self.folder / "logs/chatgpt_poll_debug.json").exists())

    def test_parse_exception_still_writes_diagnostics(self):
        driver = self.ui_driver("chatgpt", [])
        driver._project_dir = self.root
        reply = dict(count=1, assistantIndex=0, busy=False, text="@@@ASK@@@\nmissing end")
        driver._read_response.return_value = reply
        driver._read_response.side_effect = None
        driver.receive_response()
        debug = json.loads((self.folder / "logs/chatgpt_poll_debug.json").read_text(encoding="utf-8"))
        self.assertEqual(debug["reason"], "parse exception")

    def test_timeout_still_writes_diagnostics(self):
        driver = self.ui_driver("chatgpt", [])
        driver._project_dir = self.root
        driver.start_timeout = 7
        driver._read_response.side_effect = None
        driver._read_response.return_value = dict(count=0, busy=False, text="")
        with self.assertRaises(ChatResponseTimeout):
            driver.receive_response()
        debug = json.loads((self.folder / "logs/chatgpt_poll_debug.json").read_text(encoding="utf-8"))
        self.assertEqual(debug["reason"], "response timeout")
        self.assertNotIn("poll snapshot", self.logs())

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
