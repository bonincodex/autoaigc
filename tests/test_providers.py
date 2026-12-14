"""双 provider 生产级行为测试：本地 mock，不调用真实/付费 API。"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from autoaigc.core import PipelineError, Project  # noqa: E402
from autoaigc.generators import (  # noqa: E402
    GeminiGenerator, GenerationParams, GeneratorError,
    OpenAICompatGenerator)

SECRET = "sk-provider-secret-do-not-leak"
INP = {"topic": "测试主题", "audience": "读者", "style": "务实",
       "channel": "Markdown"}


class Handler(BaseHTTPRequestHandler):
    # mode 可为字符串，或按请求序号返回的列表
    modes = ["ok"]
    seen = []

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        type(self).seen.append({
            "path": self.path,
            "authorization": self.headers.get("Authorization"),
            "x_goog_api_key": self.headers.get("x-goog-api-key"),
            "payload": json.loads(body.decode("utf-8")),
        })
        idx = min(len(type(self).seen) - 1, len(type(self).modes) - 1)
        mode = type(self).modes[idx]
        headers = {}
        if mode == "429":
            data, code = b'{"error":"rate limited"}', 429
            headers["Retry-After"] = "0"
        elif mode == "500":
            data, code = b'{"error":"server boom"}', 500
        elif mode == "401":
            data, code = json.dumps(
                {"error": f"bad key {SECRET}"}).encode(), 401
        elif mode == "gemini_block":
            data = json.dumps({"promptFeedback": {
                "blockReason": "SAFETY"}}).encode()
            code = 200
        elif mode == "gemini_safety_finish":
            data = json.dumps({"candidates": [{
                "finishReason": "SAFETY",
                "content": {"parts": [{"text": "x"}]}}]}).encode()
            code = 200
        elif mode == "gemini_empty":
            data, code = b'{"candidates": []}', 200
        elif mode == "gemini_max":
            data = json.dumps({"candidates": [{
                "finishReason": "MAX_TOKENS",
                "content": {"parts": [{"text": "半截"}]}}]}).encode()
            code = 200
        elif mode == "openai_length":
            data = json.dumps({"choices": [{
                "finish_reason": "length",
                "message": {"content": "半截"}}]}).encode()
            code = 200
        elif ":generateContent" in self.path:
            data = json.dumps({"candidates": [{
                "finishReason": "STOP",
                "content": {"role": "model", "parts": [
                    {"text": "# Gemini 大纲\n\n"}, {"text": "1. 开头\n"}]},
            }]}, ensure_ascii=False).encode()
            code = 200
        else:
            data = json.dumps({"choices": [{
                "finish_reason": "stop",
                "message": {"content": "# OpenAI 大纲\n\n1. 开头\n"}}]},
                ensure_ascii=False).encode()
            code = 200
        self.send_response(code)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass


class ProvidersTest(unittest.TestCase):
    def setUp(self):
        Handler.modes = ["ok"]
        Handler.seen = []
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(
            target=lambda: self.server.serve_forever(poll_interval=0.05),
            daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name) / "proj"
        self.sleeps = []

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def openai(self, **env_kw):
        env = {"AUTOAIGC_OPENAI_BASE_URL": self.base + "/v1",
               "AUTOAIGC_OPENAI_MODEL": "mock-openai",
               "AUTOAIGC_OPENAI_API_KEY": SECRET,
               "AUTOAIGC_GENERATOR_RETRY_BACKOFF_SECONDS": "0"}
        env.update(env_kw)
        return OpenAICompatGenerator(env=env, sleeper=self.sleeps.append)

    def gemini(self, **env_kw):
        env = {"AUTOAIGC_GEMINI_BASE_URL": self.base + "/v1beta",
               "AUTOAIGC_GEMINI_MODEL": "gemini-mock",
               "AUTOAIGC_GEMINI_API_KEY": SECRET,
               "AUTOAIGC_GENERATOR_RETRY_BACKOFF_SECONDS": "0"}
        env.update(env_kw)
        return GeminiGenerator(env=env, sleeper=self.sleeps.append)

    def test_openai_env_precedence_and_params(self):
        gen = OpenAICompatGenerator(
            params=GenerationParams(temperature=0.2, max_tokens=123),
            env={"AUTOAIGC_LLM_BASE_URL": "https://alias.example.com/v1",
                 "AUTOAIGC_OPENAI_BASE_URL": self.base + "/v1",
                 "AUTOAIGC_LLM_MODEL": "alias-model",
                 "AUTOAIGC_OPENAI_MODEL": "mock-openai",
                 "AUTOAIGC_LLM_API_KEY": "alias-key",
                 "AUTOAIGC_OPENAI_API_KEY": SECRET},
            sleeper=self.sleeps.append)
        out = gen.generate_outline(INP)
        self.assertIn("OpenAI 兼容", out)
        seen = Handler.seen[-1]
        self.assertEqual(seen["payload"]["model"], "mock-openai")
        self.assertEqual(seen["payload"]["temperature"], 0.2)
        self.assertEqual(seen["payload"]["max_tokens"], 123)
        self.assertEqual(seen["authorization"], f"Bearer {SECRET}")

    def test_retry_429_and_500_then_ok(self):
        Handler.modes = ["429", "500", "ok"]
        out = self.openai().generate_outline(INP)
        self.assertIn("OpenAI 大纲", out)
        self.assertEqual(len(Handler.seen), 3)
        self.assertEqual(len(self.sleeps), 2)

    def test_no_retry_on_401_and_secret_redacted(self):
        Handler.modes = ["401", "ok"]
        with self.assertRaises(GeneratorError) as cm:
            self.openai().generate_outline(INP)
        self.assertEqual(len(Handler.seen), 1)  # 4xx 不重试
        self.assertNotIn(SECRET, str(cm.exception))
        self.assertIn("[已脱敏]", str(cm.exception))

    def test_retry_exhausted(self):
        Handler.modes = ["500"]
        gen = self.openai(AUTOAIGC_GENERATOR_MAX_RETRIES="1")
        with self.assertRaises(GeneratorError):
            gen.generate_outline(INP)
        self.assertEqual(len(Handler.seen), 2)  # 首次 + 1 次重试

    def test_openai_length_finish_rejected(self):
        Handler.modes = ["openai_length"]
        with self.assertRaises(GeneratorError):
            self.openai().generate_outline(INP)

    def test_gemini_request_shape_and_key_header_only(self):
        out = self.gemini().generate_outline(INP)
        self.assertIn("Google Gemini", out)
        self.assertIn("Gemini 大纲", out)
        seen = Handler.seen[-1]
        self.assertEqual(
            seen["path"],
            "/v1beta/models/gemini-mock:generateContent")
        self.assertNotIn(SECRET, seen["path"])  # key 不进 URL
        self.assertEqual(seen["x_goog_api_key"], SECRET)
        self.assertIsNone(seen["authorization"])
        payload = seen["payload"]
        self.assertIn("systemInstruction", payload)
        self.assertIn("测试主题",
                      payload["contents"][0]["parts"][0]["text"])
        self.assertEqual(
            payload["generationConfig"]["maxOutputTokens"], 4096)

    def test_gemini_key_aliases_and_remote_no_key(self):
        gen = GeminiGenerator(env={
            "AUTOAIGC_GEMINI_BASE_URL": self.base + "/v1beta",
            "AUTOAIGC_GEMINI_MODEL": "gemini-mock",
            "GOOGLE_API_KEY": SECRET})
        gen.generate_outline(INP)
        self.assertEqual(Handler.seen[-1]["x_goog_api_key"], SECRET)
        remote = GeminiGenerator(env={
            "AUTOAIGC_GEMINI_MODEL": "gemini-mock"})
        with self.assertRaises(GeneratorError):
            remote.generate_outline(INP)

    def test_gemini_block_empty_max_tokens(self):
        for mode in ("gemini_block", "gemini_safety_finish",
                     "gemini_empty", "gemini_max"):
            Handler.modes = [mode]
            with self.assertRaises(GeneratorError, msg=mode):
                self.gemini().generate_outline(INP)

    def test_gemini_pipeline_gates_and_no_secret_on_disk(self):
        env = {"AUTOAIGC_GEMINI_BASE_URL": self.base + "/v1beta",
               "AUTOAIGC_GEMINI_MODEL": "gemini-mock",
               "AUTOAIGC_GEMINI_API_KEY": SECRET}
        with mock.patch.dict(os.environ, env, clear=False):
            proj = Project.init(self.dir, "测试主题", generator="gemini")
            proj.run_outline()
            proj.approve("outline")
            proj.run_draft()
            with self.assertRaises(PipelineError):
                proj.run_export()  # 人工门未齐，不可绕过
            proj.approve("fact_rights", confirm_facts=True,
                         confirm_rights=True)
            proj.approve("export")
            out = proj.run_export()
        text = out.read_text(encoding="utf-8")
        self.assertIn("draft_origin: gemini", text)
        self.assertIn("ai_generated: true", text)
        for path in self.dir.rglob("*"):
            if path.is_file():
                self.assertNotIn(SECRET, path.read_text(
                    encoding="utf-8", errors="ignore"), str(path))

    def test_param_validation(self):
        gen = OpenAICompatGenerator(
            params=GenerationParams(temperature=3),
            env={"AUTOAIGC_OPENAI_BASE_URL": self.base + "/v1",
                 "AUTOAIGC_OPENAI_MODEL": "m"})
        with self.assertRaises(GeneratorError):
            gen.generate_outline(INP)

    def test_doctor_never_echoes_secret(self):
        env = {"PYTHONPATH": str(ROOT / "src"), "PATH": "/usr/bin:/bin",
               "AUTOAIGC_OPENAI_MODEL": "m",
               "AUTOAIGC_OPENAI_API_KEY": SECRET,
               "AUTOAIGC_GEMINI_MODEL": "gemini-mock",
               "AUTOAIGC_GEMINI_API_KEY": SECRET}
        r = subprocess.run([sys.executable, "-m", "autoaigc", "doctor"],
                           capture_output=True, text=True, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn(SECRET, r.stdout + r.stderr)
        report = json.loads(r.stdout)
        self.assertTrue(report["openai"]["configured"])
        self.assertTrue(report["gemini"]["configured"])
        self.assertTrue(report["template"]["configured"])


if __name__ == "__main__":
    unittest.main()
