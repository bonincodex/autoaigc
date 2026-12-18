"""数字宣称预检：大纲/成稿进人工门前，列出所有带数字的宣称。

背景：弱模型（qwen3:1.7b）曾无视「不得编造数据」编出整组百分比
（38%/92%/87% 等）。人工门能拦，但逐行找数字容易漏。本模块把
「找数字」自动化：扫描结果逐条对照 evidence.json 登记，没有证据的
要么删、要么补来源、要么明确标注待核实。

边界（说清楚）：
- 只找「带数字的宣称」，找不到无数字的事实编造；
- 不判断真假，只生成待核对清单，判断归人工门与证据模型；
- 中文数字（一百、十倍）暂未覆盖；
- 跳过标题/列表编号、日期时间、版本号、YAML front matter、代码块。

零依赖（标准库），与 autoaigc 其余部分一致。原型：
workspace/proactivity/numeric_claim_scan.py（2026-12-17），
经 BCH E2E 试跑合入（2026-12-18）。
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from pathlib import Path

_PATTERNS = [
    ("percent", re.compile(r"\d+(?:\.\d+)?\s*%")),
    ("multiplier", re.compile(
        r"(?:提升|增长|降低|减少|提高|下降|翻|increase[ds]?|reduce[ds]?)"
        r"\s*(?:了\s*)?\d+(?:\.\d+)?\s*(?:倍|x|×)", re.I)),
    ("quantity", re.compile(
        r"(?<![\d,.])\d[\d,]*(?:\.\d+)?\s*"
        r"(?:小时|分钟|秒|天|周|个月|次|篇|个|条|人|元|美元|"
        r"GB|MB|tokens?|stars?|forks?|issues?)", re.I)),
    ("ratio", re.compile(r"\b\d+\s*[:/]\s*\d+\b")),
]
# 标题/列表只剥掉标记前缀再扫描：整行跳过会漏掉「# 错误率38%」这类标题宣称
_MARKER = re.compile(
    r"^\s*(?:#{1,6}\s+|\d+[.)、]\s+|[-*]\s+\d+[.)、]\s+)")
_SKIP_LINE = re.compile(r"^\s*>\s*\[\[")
_DATE = re.compile(
    r"(?:20\d{2}\s*年\s*\d{1,2}\s*月\s*\d{1,2}\s*日"
    r"|20\d{2}[-/]\d{1,2}[-/]\d{1,2}"
    r"(?:[T ]\d{2}:\d{2}(?::\d{2})?(?:[+-]\d{2}:?\d{2})?)?"
    r"|\b\d{2}:\d{2}(?::\d{2})?\b)")
# 版本号须带 v 前缀或三段式，否则会误吞「2.5 小时」这类小数数量
_VERSION = re.compile(r"\bv\d+\.\d+(?:\.\d+)?\b|\b\d+\.\d+\.\d+\b")
_FENCE = re.compile(r"^\s*(```|~~~)")


@dataclass(frozen=True)
class NumericClaim:
    """一处待核对的数字宣称。line 为 1 起的行号。"""
    line: int
    kind: str  # percent / multiplier / quantity / ratio
    value: str
    context: str

    def to_dict(self) -> dict:
        return asdict(self)


def _blank_front_matter(text: str) -> str:
    """把 YAML front matter 替换为空行，保持行号不变。"""
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            return "\n" * text[:end].count("\n") + text[end:]
    return text


def scan_text(text: str) -> list[NumericClaim]:
    """扫描文本，返回按出现顺序排列的数字宣称清单。"""
    hits: list[NumericClaim] = []
    lines = _blank_front_matter(text).splitlines()
    # 未闭合的围栏不算代码块，避免吞掉后文宣称（fail-open 防漏检）
    fence_lines = [i for i, ln in enumerate(lines) if _FENCE.match(ln)]
    if len(fence_lines) % 2:
        fence_lines.pop()
    fence_set = set(fence_lines)
    in_fence = False
    for lineno, line in enumerate(lines, 1):
        if (lineno - 1) in fence_set:
            in_fence = not in_fence
            continue
        if in_fence or _SKIP_LINE.match(line):
            continue
        cleaned = _VERSION.sub("", _DATE.sub("", _MARKER.sub("", line)))
        spans: list[tuple[int, int, str, str]] = []
        for kind, pat in _PATTERNS:
            for m in pat.finditer(cleaned):
                spans.append((m.start(), m.end(), kind, m.group(0).strip()))
        # 按位置排序并去掉重叠命中（如同一数字被两种模式同时匹配），
        # 保留先出现者、同位置保留更长者。
        spans.sort(key=lambda s: (s[0], -(s[1] - s[0])))
        last_end = -1
        for start, end, kind, value in spans:
            if start < last_end:
                continue
            last_end = end
            hits.append(NumericClaim(line=lineno, kind=kind, value=value,
                                     context=line.strip()[:120]))
    return hits


def scan_file(path) -> list[NumericClaim]:
    """扫描一个 UTF-8 文本文件。"""
    return scan_text(Path(path).read_text(encoding="utf-8"))
