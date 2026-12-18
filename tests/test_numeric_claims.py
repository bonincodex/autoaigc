"""数字宣称预检测试（BCH E2E 试跑合入，2026-12-18）。

样本口径：编造大纲样本复刻 qwen3:1.7b 大纲的数字句式（38%/92%/87%/
75%/40%/1小时）；真实文章口径见 examples/first-real-post.md 实测（1 处）。
"""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from autoaigc.cli import main
from autoaigc.numeric_claims import scan_file, scan_text

FABRICATED = """\
- **证据**：未经过人工验证的模型输出错误率高达38%。
- **证据**：人工干预的模型在逻辑一致性（92%）和内容准确性（87%）上更优。
- **证据**：人工门使开发者在1小时内生成的高质量内容占比达75%，较未干预模型提升40%。
"""


class TestScanText(unittest.TestCase):
    def test_fabricated_outline_all_caught(self):
        hits = scan_text(FABRICATED)
        self.assertEqual([h.value for h in hits],
                         ["38%", "92%", "87%", "1小时", "75%", "40%"])
        self.assertTrue(all(h.kind == "percent" for h in hits
                            if h.value.endswith("%")))

    def test_kinds(self):
        text = "速度提升了 3 倍，比例 4:1，共处理 120 篇，耗时 2.5 小时。"
        kinds = {h.value: h.kind for h in scan_text(text)}
        self.assertEqual(kinds["提升了 3 倍"], "multiplier")
        self.assertEqual(kinds["4:1"], "ratio")
        self.assertEqual(kinds["120 篇"], "quantity")
        self.assertEqual(kinds["2.5 小时"], "quantity")

    def test_skips_dates_versions_headings_lists(self):
        text = ("# 第 3 章 2026-12-18 发布\n"
                "1. 第一项\n"
                "版本 v0.1.0，时间 2026年12月18日 08:12，见 3. 上文。\n")
        self.assertEqual(scan_text(text), [])

    def test_skips_front_matter_and_code_fence(self):
        text = ("---\ntitle: 增长 50% 的秘密\ndate: 2026-12-18\n---\n"
                "正文没有数字宣称。\n"
                "```python\nrate = 0.38  # 38%\n```\n")
        self.assertEqual(scan_text(text), [])

    def test_line_numbers_and_context(self):
        hits = scan_text("第一行\n错误率 38% 很高\n")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0].line, 2)
        self.assertIn("38%", hits[0].context)
        self.assertEqual(hits[0].to_dict()["value"], "38%")

    def test_no_overlap_double_count(self):
        # 百分比不应同时被 quantity/ratio 重复计数
        self.assertEqual(len(scan_text("占比达75%。")), 1)

    def test_scan_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "draft.md"
            p.write_text(FABRICATED, encoding="utf-8")
            self.assertEqual(len(scan_file(p)), 6)


class TestScanClaimsCli(unittest.TestCase):
    def _run(self, argv):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(argv)
        return code, buf.getvalue()

    def test_cli_json_no_project_needed(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "outline.md"
            p.write_text(FABRICATED, encoding="utf-8")
            code, out = self._run(["--project", str(Path(d) / "nope"),
                                   "scan-claims", "--json", str(p)])
            self.assertEqual(code, 0)
            data = json.loads(out)
            self.assertEqual(data[0]["numeric_claims"], 6)
            self.assertEqual(data[0]["hits"][0]["value"], "38%")

    def test_cli_warn_only_by_default_strict_fails(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "outline.md"
            p.write_text(FABRICATED, encoding="utf-8")
            code, out = self._run(["scan-claims", str(p)])
            self.assertEqual(code, 0)  # 先警告、不硬拦
            self.assertIn("38%", out)
            code, _ = self._run(["scan-claims", "--fail-on-claims", str(p)])
            self.assertEqual(code, 2)

    def test_cli_clean_file_strict_passes(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "clean.md"
            p.write_text("2026-12-18 发布 v0.1.0，无数字宣称。\n",
                         encoding="utf-8")
            code, _ = self._run(["scan-claims", "--fail-on-claims", str(p)])
            self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()


class TestCheckerFindings(unittest.TestCase):
    """maker-checker 复核发现的边界（2026-12-18）。"""

    def test_heading_and_list_claims_not_missed(self):
        hits = scan_text("# 错误率高达38%的真相\n1. 准确率 92%\n")
        self.assertEqual([h.value for h in hits], ["38%", "92%"])

    def test_thousands_and_large_quantities(self):
        hits = scan_text("预算 10000 元，覆盖 1,000 个用户。")
        self.assertEqual([h.value for h in hits], ["10000 元", "1,000 个"])

    def test_unclosed_fence_does_not_swallow_claims(self):
        hits = scan_text("```\n错误率 38%\n")
        self.assertEqual([h.value for h in hits], ["38%"])
