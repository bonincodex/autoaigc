"""LLM 生成器测试：本地 mock HTTP server，不调用任何真实/付费 API。"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from autoaigc.core import PipelineError, Project  # noqa: E402
from autoaigc.generators import (  # noqa: E402
    AI_GENERATED_MARKER, GeneratorError, LLMGenerator)

SECRET = "sk-test-secret-do-not-leak"
INP = {"topic": "测试主题", "audience": "读者", "style": "务实",
       "channel": "Markdown"}


class MockHandler(BaseHTTPRequestHandler):
    mode = "ok"
    seen = []

    def log_message(self, *args):  # 静默
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        type(self).seen.append({
            "path": self.path,
            "authorization": self.headers.get("Authorization"),
            "payload": json.loads(body.decode("utf-8")),
        })
        mode = type(self).mode
        if mode == "slow":
            time.sleep(1.0)
        if mode == "http500":
            data = json.dumps(
                {"error": f"boom {SECRET}"}).encode("utf-8")
            self.send_response(500)
        elif mode == "malformed":
            data = b'{"unexpected": true}'
            self.send_response(200)
        elif mode == "empty":
            data = json.dumps({"choices": [{"message": {
                "content": "  "}}]}).encode("utf-8")
            self.send_response(200)
        else:
            text = "# AI 大纲\n\n1. 开头\n2. 主体\n3. 结尾\n"
            data = json.dumps({"choices": [{"message": {
                "content": text}}]}, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass  # 超时测试中客户端已断开


class LLMGeneratorTest(unittest.TestCase):
    def setUp(self):
        MockHandler.mode = "ok"
        MockHandler.seen = []
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), MockHandler)
        self.thread = threading.Thread(
            target=lambda: self.server.serve_forever(poll_interval=0.05),
            daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}/v1"
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name) / "proj"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def env(self, **kw):
        base = {"AUTOAIGC_LLM_BASE_URL": self.base,
                "AUTOAIGC_LLM_MODEL": "mock-model"}
        base.update(kw)
        return base

    def test_localhost_no_key_ok_and_request_shape(self):
        gen = LLMGenerator(env=self.env())
        out = gen.generate_outline(INP)
        self.assertIn(AI_GENERATED_MARKER, out)
        self.assertIn("mock-model", out)
        seen = MockHandler.seen[-1]
        self.assertEqual(seen["path"], "/v1/chat/completions")
        self.assertIsNone(seen["authorization"])  # 本地无 key 不发鉴权头
        self.assertEqual(seen["payload"]["model"], "mock-model")
        self.assertIn("测试主题",
                      seen["payload"]["messages"][1]["content"])

    def test_auth_header_sent_but_never_persisted(self):
        env = self.env(AUTOAIGC_LLM_API_KEY=SECRET)
        with mock.patch.dict(os.environ, env, clear=False):
            proj = Project.init(self.dir, "测试主题", generator="llm")
            proj.run_outline()
            proj.approve("outline")
            proj.run_draft()
        self.assertEqual(MockHandler.seen[-1]["authorization"],
                         f"Bearer {SECRET}")
        for path in self.dir.rglob("*"):
            if path.is_file():
                self.assertNotIn(SECRET, path.read_text(
                    encoding="utf-8", errors="ignore"), str(path))
        stage = proj.state["stages"]["draft"]
        self.assertEqual(stage["origin"], "openai")
        self.assertTrue(stage["ai_generated"])
        self.assertFalse(stage["simulated"])

    def test_remote_without_key_rejected(self):
        gen = LLMGenerator(env={
            "AUTOAIGC_LLM_BASE_URL": "https://api.example.com/v1",
            "AUTOAIGC_LLM_MODEL": "m"})
        with self.assertRaises(GeneratorError) as cm:
            gen.generate_outline(INP)
        self.assertIn("AUTOAIGC_OPENAI_API_KEY", str(cm.exception))

    def test_remote_http_rejected_and_missing_config(self):
        gen = LLMGenerator(env={
            "AUTOAIGC_LLM_BASE_URL": "http://api.example.com/v1",
            "AUTOAIGC_LLM_MODEL": "m",
            "AUTOAIGC_LLM_API_KEY": SECRET})
        with self.assertRaises(GeneratorError):
            gen.generate_outline(INP)
        with self.assertRaises(GeneratorError):
            LLMGenerator(env={}).generate_outline(INP)
        with self.assertRaises(GeneratorError):
            LLMGenerator(env={"AUTOAIGC_LLM_BASE_URL": self.base}
                         ).generate_outline(INP)

    def test_http_error_sanitized_and_stage_failed(self):
        MockHandler.mode = "http500"
        env = self.env(AUTOAIGC_LLM_API_KEY=SECRET)
        with mock.patch.dict(os.environ, env, clear=False):
            proj = Project.init(self.dir, "测试主题", generator="llm")
            with self.assertRaises(PipelineError) as cm:
                proj.run_outline()
        self.assertNotIn(SECRET, str(cm.exception))
        self.assertIn("[已脱敏]", str(cm.exception))
        stage = proj.state["stages"]["outline"]
        self.assertEqual(stage["status"], "failed")
        self.assertIsNone(stage["artifact"])
        self.assertNotIn(SECRET, json.dumps(proj.state, ensure_ascii=False))

    def test_malformed_and_empty_response(self):
        for mode in ("malformed", "empty"):
            MockHandler.mode = mode
            with self.assertRaises(GeneratorError, msg=mode):
                LLMGenerator(env=self.env()).generate_draft(INP, "大纲")

    def test_timeout(self):
        MockHandler.mode = "slow"
        gen = LLMGenerator(env=self.env(
            AUTOAIGC_GENERATOR_MAX_RETRIES="0"), timeout=0.2)
        with self.assertRaises(GeneratorError):
            gen.generate_outline(INP)

    def test_llm_draft_still_needs_gates_and_evidence(self):
        with mock.patch.dict(os.environ, self.env(), clear=False):
            proj = Project.init(self.dir, "测试主题", generator="llm")
            proj.run_outline()
            with self.assertRaises(PipelineError):
                proj.run_draft()  # 大纲门未过
            proj.approve("outline")
            proj.run_draft()
            claim = proj.add_claim("未决事实说法")
            proj.approve("fact_rights", confirm_facts=True,
                         confirm_rights=True)
            with self.assertRaises(PipelineError):
                proj.approve("export")  # 证据 blocked
            proj.resolve_claim(claim["id"], "waived",
                               note="演示：观点性内容")
            with self.assertRaises(PipelineError):
                proj.run_export()  # 导出门未批
            proj.approve("export")
            out = proj.run_export()
        text = out.read_text(encoding="utf-8")
        self.assertIn("ai_generated: true", text)
        self.assertIn("draft_origin: openai", text)
        self.assertIn(AI_GENERATED_MARKER, text)

    def test_cli_generator_llm(self):
        env = {"PYTHONPATH": str(ROOT / "src"), "PATH": "/usr/bin:/bin",
               **self.env()}

        def cli(*argv):
            return subprocess.run(
                [sys.executable, "-m", "autoaigc",
                 "--project", str(self.dir), *argv],
                capture_output=True, text=True, env=env)

        r = cli("init", "--topic", "CLI 主题", "--generator", "llm")
        self.assertEqual(r.returncode, 0, r.stderr)
        r = cli("run", "outline", "--generator", "llm")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.dir / "artifacts" / "outline.md").exists())


if __name__ == "__main__":
    unittest.main()
