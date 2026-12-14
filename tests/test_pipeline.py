"""autoaigc 小核心测试：检查点续跑、篡改失效、三道门、证据硬规则。"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from autoaigc.core import PipelineError, Project  # noqa: E402

REAL_DRAFT = "# 示例成稿\n\n这是用户自己写的真实成稿正文，观点性内容。\n"


class PipelineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name) / "proj"
        self.proj = Project.init(self.dir, "测试主题", "读者", "务实", "Markdown")
        self.draft_file = Path(self.tmp.name) / "my-draft.md"
        self.draft_file.write_text(REAL_DRAFT, encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def to_real_draft(self):
        self.proj.run_outline()
        self.proj.approve("outline")
        self.proj.run_draft(import_file=self.draft_file)

    def test_gates_block_in_order(self):
        with self.assertRaises(PipelineError):
            self.proj.run_draft()  # 大纲未批准
        self.proj.run_outline()
        with self.assertRaises(PipelineError):
            self.proj.run_draft()  # 大纲已生成但未批准
        self.proj.approve("outline")
        self.proj.run_draft(import_file=self.draft_file)
        with self.assertRaises(PipelineError):
            self.proj.approve("fact_rights")  # 缺显式确认
        with self.assertRaises(PipelineError):
            self.proj.approve("export")  # 事实权利门未过
        with self.assertRaises(PipelineError):
            self.proj.run_export()  # 门未齐
        self.proj.approve("fact_rights", confirm_facts=True,
                          confirm_rights=True)
        with self.assertRaises(PipelineError):
            self.proj.run_export()  # 导出门未批
        self.proj.approve("export")
        out = self.proj.run_export()
        self.assertTrue(out.exists())
        self.assertTrue(self.proj.state["publishable"])
        self.assertIn("evidence_status: not_required",
                      out.read_text(encoding="utf-8"))

    def test_simulated_draft_not_publishable(self):
        self.proj.run_outline()
        self.proj.approve("outline")
        self.proj.run_draft()  # 模板占位
        self.assertTrue(self.proj.state["stages"]["draft"]["simulated"])
        self.proj.approve("fact_rights", confirm_facts=True,
                          confirm_rights=True)
        with self.assertRaises(PipelineError):
            self.proj.approve("export")
        with self.assertRaises(PipelineError):
            self.proj.run_export()
        with self.assertRaises(PipelineError):
            self.proj.confirm_draft("想直接确认占位稿")

    def test_checkpoint_resume_skips_completed(self):
        msg = self.proj.resume()
        self.assertIn("approve outline", msg)
        attempt = self.proj.state["stages"]["outline"]["attempt"]
        msg = self.proj.resume()  # 等门，不重跑大纲
        self.assertIn("大纲批准", msg)
        self.assertEqual(
            self.proj.state["stages"]["outline"]["attempt"], attempt)
        self.proj.approve("outline")
        msg = self.proj.resume()
        self.assertIn("占位", msg)
        # 换成真实成稿后 resume 推进到事实权利门
        self.proj.run_draft(import_file=self.draft_file)
        self.assertIn("事实与权利", self.proj.resume())
        self.proj.approve("fact_rights", confirm_facts=True,
                          confirm_rights=True)
        self.assertIn("导出", self.proj.resume())
        self.proj.approve("export")
        self.assertIn("已导出", self.proj.resume())
        self.assertIn("已完成", self.proj.resume())

    def test_tamper_invalidates_downstream(self):
        self.to_real_draft()
        self.proj.approve("fact_rights", confirm_facts=True,
                          confirm_rights=True)
        self.proj.approve("export")
        self.proj.run_export()
        self.assertTrue(self.proj.state["publishable"])
        draft_path = self.dir / "artifacts" / "draft.md"
        draft_path.write_text("被篡改的内容\n", encoding="utf-8")
        problem = self.proj.validate()
        self.assertIsNotNone(problem)
        self.assertEqual(self.proj.state["stages"]["draft"]["status"],
                         "pending")
        self.assertEqual(self.proj.state["stages"]["export"]["status"],
                         "pending")
        self.assertEqual(self.proj.state["gates"]["fact_rights"]["status"],
                         "pending")
        self.assertEqual(self.proj.state["gates"]["outline"]["status"],
                         "approved")  # 上游门保留
        self.assertFalse(self.proj.state["publishable"])
        with self.assertRaises(PipelineError):
            self.proj.run_export()  # 不能拿坏产物继续

    def test_missing_artifact_invalidates(self):
        self.proj.run_outline()
        (self.dir / "artifacts" / "outline.md").unlink()
        self.assertIsNotNone(self.proj.validate())
        self.assertEqual(self.proj.state["stages"]["outline"]["status"],
                         "pending")

    def test_rerun_from_stage(self):
        self.to_real_draft()
        self.proj.approve("fact_rights", confirm_facts=True,
                          confirm_rights=True)
        self.proj.rerun("draft", import_file=self.draft_file)
        self.assertEqual(self.proj.state["gates"]["fact_rights"]["status"],
                         "pending")
        self.assertEqual(self.proj.state["gates"]["outline"]["status"],
                         "approved")
        self.proj.rerun("outline")
        self.assertEqual(self.proj.state["stages"]["draft"]["status"],
                         "pending")
        self.assertEqual(self.proj.state["gates"]["outline"]["status"],
                         "pending")

    def test_evidence_hard_rules(self):
        self.assertEqual(self.proj.evidence_status()["status"],
                         "not_required")
        claim = self.proj.add_claim("某个事实性说法")
        self.assertEqual(self.proj.evidence_status()["status"], "blocked")
        with self.assertRaises(PipelineError):
            self.proj.resolve_claim(claim["id"], "supported")  # 无来源
        src = self.proj.add_source("https://example.com/source",
                                   title="示例来源（占位）")
        self.proj.link_claim(claim["id"], src["id"])
        with self.assertRaises(PipelineError):
            self.proj.resolve_claim(claim["id"], "supported")  # 未核实
        self.proj.set_source_status(src["id"], "verified")
        self.proj.resolve_claim(claim["id"], "supported")
        self.assertEqual(self.proj.evidence_status()["status"], "verified")
        self.assertIsNotNone(self.proj.evidence_status()["reviewed_at"])
        # 来源事后被拒绝 -> 重新 blocked
        self.proj.set_source_status(src["id"], "rejected")
        self.assertEqual(self.proj.evidence_status()["status"], "blocked")
        # waived 必须有备注
        c2 = self.proj.add_claim("观点性说法")
        with self.assertRaises(PipelineError):
            self.proj.resolve_claim(c2["id"], "waived")
        self.proj.resolve_claim(c2["id"], "waived",
                                note="观点性内容，无需外部来源")
        # unsupported 仍 blocked
        c3 = self.proj.add_claim("无依据说法")
        self.proj.resolve_claim(c3["id"], "unsupported")
        self.assertEqual(self.proj.evidence_status()["status"], "blocked")

    def test_evidence_blocks_export(self):
        self.to_real_draft()
        self.proj.add_claim("未决说法")
        self.proj.approve("fact_rights", confirm_facts=True,
                          confirm_rights=True)
        with self.assertRaises(PipelineError):
            self.proj.approve("export")

    def test_import_outline_and_confirm_flow(self):
        outline_file = Path(self.tmp.name) / "my-outline.md"
        outline_file.write_text("# 我的大纲\n\n1. 开头\n", encoding="utf-8")
        self.proj.run_outline(import_file=outline_file)
        self.assertEqual(self.proj.state["stages"]["outline"]["origin"],
                         "imported")
        self.proj.approve("outline")
        self.proj.run_draft(import_file=self.draft_file)
        self.proj.confirm_draft("本人撰写并已通读")
        self.assertEqual(self.proj.state["stages"]["draft"]["origin"],
                         "user_confirmed")

    def test_cli_end_to_end(self):
        env = {"PYTHONPATH": str(ROOT / "src"), "PATH": "/usr/bin:/bin"}

        def cli(*argv):
            return subprocess.run(
                [sys.executable, "-m", "autoaigc",
                 "--project", str(self.dir), *argv],
                capture_output=True, text=True, env=env)

        # setUp 已 init，这里走完整 CLI 流程
        self.assertEqual(cli("run", "outline").returncode, 0)
        self.assertEqual(cli("run", "draft").returncode, 1)  # 门未过
        self.assertEqual(cli("approve", "outline").returncode, 0)
        self.assertEqual(
            cli("run", "draft", "--import", str(self.draft_file)).returncode,
            0)
        self.assertEqual(
            cli("evidence", "add-claim", "--text", "示例观点").returncode, 0)
        self.assertEqual(
            cli("evidence", "resolve-claim", "clm-1",
                "--status", "waived").returncode, 1)  # 无备注
        self.assertEqual(
            cli("evidence", "resolve-claim", "clm-1", "--status", "waived",
                "--note", "观点性内容").returncode, 0)
        self.assertEqual(
            cli("approve", "fact-rights", "--confirm-facts",
                "--confirm-rights").returncode, 0)
        self.assertEqual(cli("approve", "export").returncode, 0)
        r = cli("run", "export")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.dir / "artifacts" / "export.md").exists())
        self.assertEqual(cli("status").returncode, 0)


if __name__ == "__main__":
    unittest.main()
