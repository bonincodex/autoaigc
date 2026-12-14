"""autoaigc 文本流水线小核心。

借鉴设计（不照搬）：阶段检查点 + 产物 SHA-256 校验、三道人工门、
claim 与 verified source 证据模型。零第三方依赖；默认生成器是本地
确定性模板（明确标注占位/模拟），也可选择真实生成器：OpenAI 兼容接口或 Google Gemini
（配置只从环境变量读取）。无论哪种生成器，产物都必须过三道
人工门与证据校验才能导出；导出仅本地 Markdown，不对外发布。
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .generators import (AI_GENERATED_MARKER, GENERATORS, GENERATOR_NAMES,
                         GenerationParams, Generator, GeneratorError,
                         canonical_name, get_generator)
from .generators.base import PLACEHOLDER_MARKER

STAGES = ["outline", "draft", "export"]
GATES = ["outline", "fact_rights", "export"]


class PipelineError(Exception):
    """流程被门禁/校验阻止时抛出，CLI 以非零码退出。"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


# 生成器实现见 generators 包：template / openai / gemini（llm 为 openai 别名）
from .generators import GeminiGenerator, LLMGenerator, OpenAICompatGenerator, TemplateGenerator  # noqa: E402,F401

def _blank_stage() -> dict:
    return {
        "status": "pending",
        "attempt": 0,
        "started_at": None,
        "completed_at": None,
        "artifact": None,
        "sha256": None,
        "origin": None,
        "simulated": False,
        "ai_generated": False,
        "error": None,
    }


def _blank_gate() -> dict:
    return {"status": "pending", "approved_at": None, "note": None,
            "artifact_sha256": None}


class Project:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.state_path = self.root / "state.json"
        self.evidence_path = self.root / "evidence.json"
        self.artifacts = self.root / "artifacts"
        self.state: dict = {}
        self.evidence: dict = {"sources": [], "claims": []}

    def save(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(
            json.dumps(self.state, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
        self.evidence_path.write_text(
            json.dumps(self.evidence, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")

    @classmethod
    def init(cls, root, topic, audience="通用读者", style="清晰务实",
             channel="Markdown", generator="template") -> "Project":
        p = cls(Path(root))
        if p.state_path.exists():
            raise PipelineError(
                f"项目已存在：{p.root}（不会覆盖已有运行数据，请换目录）")
        if canonical_name(generator) not in GENERATOR_NAMES:
            raise PipelineError(
                f"未知生成器：{generator}（可用：{', '.join(GENERATOR_NAMES)}，"
                "llm 为 openai 别名）")
        generator = canonical_name(generator)
        p.artifacts.mkdir(parents=True, exist_ok=True)
        p.state = {
            "version": 1,
            "id": uuid.uuid4().hex[:12],
            "created_at": _now(),
            "input": {"topic": topic, "audience": audience,
                      "style": style, "channel": channel},
            "generator": generator,
            "stages": {s: _blank_stage() for s in STAGES},
            "gates": {g: _blank_gate() for g in GATES},
            "publishable": False,
        }
        p.evidence = {"sources": [], "claims": []}
        p.save()
        return p

    @classmethod
    def load(cls, root) -> "Project":
        p = cls(Path(root))
        if not p.state_path.exists():
            raise PipelineError(f"找不到项目状态文件：{p.state_path}（先运行 init）")
        p.state = json.loads(p.state_path.read_text(encoding="utf-8"))
        if p.evidence_path.exists():
            p.evidence = json.loads(p.evidence_path.read_text(encoding="utf-8"))
        return p

    def _artifact_path(self, stage: str):
        rel = self.state["stages"][stage].get("artifact")
        if not rel:
            return None
        path = Path(rel)
        return path if path.is_absolute() else self.root / path

    def validate(self):
        """校验已完成/待批准阶段产物；缺失或篡改则使该阶段及后续失效。"""
        for i, stage in enumerate(STAGES):
            st = self.state["stages"][stage]
            if st["status"] not in ("completed", "awaiting_approval"):
                continue
            path = self._artifact_path(stage)
            problem = None
            if path is None or not path.exists():
                problem = f"阶段 {stage} 产物缺失：{st.get('artifact')}"
            elif sha256_file(path) != st.get("sha256"):
                problem = (f"阶段 {stage} 产物已被改动"
                           f"（SHA-256 不匹配）：{st.get('artifact')}")
            if problem:
                self._invalidate_from(i)
                self.save()
                return problem + "；该阶段及后续阶段与相关人工门已失效，必须重跑。"
        return None

    def _invalidate_from(self, stage_index: int) -> None:
        for stage in STAGES[stage_index:]:
            attempt = self.state["stages"][stage]["attempt"]
            self.state["stages"][stage] = _blank_stage()
            self.state["stages"][stage]["attempt"] = attempt
        for gate in GATES[stage_index:]:
            self.state["gates"][gate] = _blank_gate()
        self.state["publishable"] = False

    def require_valid(self) -> None:
        problem = self.validate()
        if problem:
            raise PipelineError(problem)

    def _complete_stage(self, stage, content, filename, origin, simulated,
                        out_path=None, ai_generated=False) -> Path:
        st = self.state["stages"][stage]
        st["attempt"] += 1
        st["status"] = "running"
        st["started_at"] = _now()
        st["error"] = None
        self.save()
        try:
            path = out_path or (self.artifacts / filename)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        except OSError as e:
            st["status"] = "failed"
            st["error"] = str(e)
            self.save()
            raise PipelineError(f"阶段 {stage} 写入产物失败：{e}") from e
        try:
            rel = str(path.relative_to(self.root))
        except ValueError:
            rel = str(path)
        st.update(status="completed", completed_at=_now(), artifact=rel,
                  sha256=sha256_file(path), origin=origin,
                  simulated=simulated, ai_generated=ai_generated)
        self.save()
        return path

    def _read_stage(self, stage: str) -> str:
        path = self._artifact_path(stage)
        if path is None or not path.exists():
            raise PipelineError(f"阶段 {stage} 尚无产物")
        return path.read_text(encoding="utf-8")

    def _select_generator(self, generator=None, temperature=None,
                          max_tokens=None) -> Generator:
        name = canonical_name(generator or self.state["generator"])
        if name not in GENERATOR_NAMES:
            raise PipelineError(
                f"未知生成器：{name}（可用：{', '.join(GENERATOR_NAMES)}，"
                "llm 为 openai 别名）")
        self.state["generator"] = name
        params = GenerationParams(temperature=temperature,
                                  max_tokens=max_tokens)
        try:
            return get_generator(name, params=params)
        except GeneratorError as e:
            raise PipelineError(str(e)) from None

    def _fail_stage(self, stage: str, error: Exception) -> None:
        """生成失败：失效该阶段及后续门，记录 failed，不留半成品批准。"""
        idx = STAGES.index(stage)
        attempt = self.state["stages"][stage]["attempt"]
        self._invalidate_from(idx)
        st = self.state["stages"][stage]
        st.update(status="failed", attempt=attempt + 1,
                  started_at=_now(), error=str(error))
        self.save()

    def run_outline(self, import_file=None, generator=None,
                    temperature=None, max_tokens=None) -> Path:
        self.require_valid()
        if import_file:
            content = Path(import_file).read_text(encoding="utf-8")
            origin = "imported"
            simulated = PLACEHOLDER_MARKER in content
            ai_generated = AI_GENERATED_MARKER in content
        else:
            gen = self._select_generator(generator, temperature, max_tokens)
            try:
                content = gen.generate_outline(self.state["input"])
            except GeneratorError as e:
                self._fail_stage("outline", e)
                raise PipelineError(str(e)) from None
            origin = gen.name
            simulated = gen.name == "template" \
                or PLACEHOLDER_MARKER in content
            ai_generated = gen.name in ("openai", "gemini") \
                or AI_GENERATED_MARKER in content
        self._invalidate_from(0)
        path = self._complete_stage("outline", content, "outline.md",
                                    origin, simulated,
                                    ai_generated=ai_generated)
        self.state["stages"]["outline"]["status"] = "awaiting_approval"
        self.save()
        return path

    def run_draft(self, import_file=None, generator=None,
                  temperature=None, max_tokens=None) -> Path:
        self.require_valid()
        if self.state["gates"]["outline"]["status"] != "approved":
            raise PipelineError(
                "人工门未通过：大纲尚未批准，不能进入成稿阶段"
                "（先 approve outline）")
        if import_file:
            content = Path(import_file).read_text(encoding="utf-8")
            origin = "imported"
            simulated = PLACEHOLDER_MARKER in content
            ai_generated = AI_GENERATED_MARKER in content
        else:
            gen = self._select_generator(generator, temperature, max_tokens)
            outline = self._read_stage("outline")
            try:
                content = gen.generate_draft(self.state["input"], outline)
            except GeneratorError as e:
                self._fail_stage("draft", e)
                raise PipelineError(str(e)) from None
            origin = gen.name
            simulated = gen.name == "template" \
                or PLACEHOLDER_MARKER in content
            ai_generated = gen.name in ("openai", "gemini") \
                or AI_GENERATED_MARKER in content
        self._invalidate_from(1)
        path = self._complete_stage("draft", content, "draft.md",
                                    origin, simulated,
                                    ai_generated=ai_generated)
        self.state["stages"]["draft"]["status"] = "awaiting_approval"
        self.save()
        return path

    def confirm_draft(self, note: str) -> None:
        """确认当前 draft 是改写后的真实成稿；占位标记还在则拒绝。"""
        self.require_valid()
        st = self.state["stages"]["draft"]
        if st["status"] not in ("completed", "awaiting_approval"):
            raise PipelineError("尚无成稿产物可确认")
        if not note.strip():
            raise PipelineError("confirm-draft 必须提供 --note 说明确认依据")
        if PLACEHOLDER_MARKER in self._read_stage("draft"):
            raise PipelineError(
                "成稿仍含占位/模拟标记，拒绝确认。请先改写为真实成稿并"
                "删除标记，或用 run draft --import 导入真实成稿。"
                "注意：直接编辑 artifacts/draft.md 会触发哈希失效，"
                "应改好后重新 import。")
        st["origin"] = "user_confirmed"
        st["simulated"] = False
        st["confirm_note"] = note
        st["confirmed_at"] = _now()
        self.save()

    def run_export(self, out_path=None) -> Path:
        self.require_valid()
        draft = self.state["stages"]["draft"]
        if draft["status"] not in ("completed", "awaiting_approval"):
            raise PipelineError("尚无成稿，不能导出")
        if draft["simulated"]:
            raise PipelineError(
                "模拟/占位成稿不可导出为可发布产物（fail-closed）。"
                "请导入真实成稿，或改写后用 confirm-draft 确认。")
        for gate, label in [("outline", "大纲批准"),
                            ("fact_rights", "事实与权利确认"),
                            ("export", "导出/发布前批准")]:
            if self.state["gates"][gate]["status"] != "approved":
                raise PipelineError(f"人工门未通过：{label}尚未批准，不能导出")
        ev = self.evidence_status()
        if ev["status"] == "blocked":
            raise PipelineError(f"证据校验 blocked，不能导出：{ev['reason']}")
        body = self._read_stage("draft")
        inp = self.state["input"]
        content = (
            "---\n"
            f"title: {inp['topic']}\n"
            f"audience: {inp['audience']}\n"
            f"style: {inp['style']}\n"
            f"channel: {inp['channel']}\n"
            f"evidence_status: {ev['status']}\n"
            f"draft_origin: {draft.get('origin')}\n"
            f"ai_generated: {str(bool(draft.get('ai_generated'))).lower()}\n"
            f"exported_at: {_now()}\n"
            "publishable: true\n"
            "---\n\n" + body.rstrip() + "\n"
        )
        attempt = self.state["stages"]["export"]["attempt"]
        self.state["stages"]["export"] = _blank_stage()
        self.state["stages"]["export"]["attempt"] = attempt
        path = self._complete_stage(
            "export", content, "export.md", "export", False,
            out_path=Path(out_path) if out_path else None)
        self.state["publishable"] = True
        self.save()
        return path

    def approve(self, gate: str, note: str = "", confirm_facts=False,
                confirm_rights=False) -> None:
        self.require_valid()
        if gate not in GATES:
            raise PipelineError(f"未知人工门：{gate}（可用：{', '.join(GATES)}）")
        if gate == "outline":
            st = self.state["stages"]["outline"]
            if st["status"] not in ("completed", "awaiting_approval"):
                raise PipelineError("尚无大纲产物，不能批准大纲门")
            artifact_sha = st["sha256"]
            st["status"] = "completed"
        elif gate == "fact_rights":
            st = self.state["stages"]["draft"]
            if st["status"] not in ("completed", "awaiting_approval"):
                raise PipelineError("尚无成稿产物，不能做事实与权利确认")
            if not (confirm_facts and confirm_rights):
                raise PipelineError(
                    "事实与权利确认必须显式带 --confirm-facts 与 "
                    "--confirm-rights，表示你已核对事实并确认素材权利。")
            artifact_sha = st["sha256"]
            st["status"] = "completed"
        else:
            if self.state["gates"]["fact_rights"]["status"] != "approved":
                raise PipelineError("须先完成事实与权利确认，才能批准导出门")
            draft = self.state["stages"]["draft"]
            if draft["simulated"]:
                raise PipelineError(
                    "模拟/占位成稿不能批准导出（fail-closed）。"
                    "请导入真实成稿或改写后 confirm-draft。")
            ev = self.evidence_status()
            if ev["status"] == "blocked":
                raise PipelineError(
                    f"证据校验 blocked，不能批准导出：{ev['reason']}")
            artifact_sha = draft["sha256"]
        self.state["gates"][gate] = {
            "status": "approved", "approved_at": _now(),
            "note": note or None, "artifact_sha256": artifact_sha,
        }
        self.save()

    def resume(self) -> str:
        problem = self.validate()
        if problem:
            return problem + " 请重跑失效阶段（run outline / run draft）。"
        stages, gates = self.state["stages"], self.state["gates"]
        if stages["outline"]["status"] == "pending":
            self.run_outline()
            return "已生成大纲，等待人工门：approve outline"
        if gates["outline"]["status"] != "approved":
            return "等待人工门：大纲批准（approve outline）"
        if stages["draft"]["status"] == "pending":
            self.run_draft()
            if stages["draft"].get("ai_generated"):
                return ("已生成 AI 成稿，等待证据登记与事实/权利确认"
                        "（AI 生成未经人工确认不可导出）")
            return ("已生成模板初稿（占位/模拟），等待导入真实成稿或"
                    "改写后 confirm-draft，再做事实与权利确认")
        if stages["draft"]["simulated"]:
            return ("成稿仍是模拟/占位内容，不可发布：导入真实成稿"
                    "（run draft --import 文件）或改写后重新导入并 confirm-draft")
        if gates["fact_rights"]["status"] != "approved":
            return ("等待人工门：事实与权利确认"
                    "（approve fact-rights --confirm-facts --confirm-rights）")
        if self.evidence_status()["status"] == "blocked":
            return f"证据校验 blocked：{self.evidence_status()['reason']}"
        if gates["export"]["status"] != "approved":
            return "等待人工门：导出/发布前批准（approve export）"
        if stages["export"]["status"] == "pending":
            path = self.run_export()
            return f"已导出 Markdown：{path}"
        return "流水线已完成，产物校验通过。"

    def rerun(self, from_stage: str, import_file=None,
              generator=None, temperature=None, max_tokens=None) -> str:
        if from_stage not in STAGES:
            raise PipelineError(
                f"未知阶段：{from_stage}（可用：{', '.join(STAGES)}）")
        self.require_valid()
        if from_stage == "outline":
            self.run_outline(import_file=import_file, generator=generator,
                             temperature=temperature, max_tokens=max_tokens)
            return "已从 outline 重跑，后续阶段与人工门已失效，等待 approve outline"
        if from_stage == "draft":
            self.run_draft(import_file=import_file, generator=generator,
                           temperature=temperature, max_tokens=max_tokens)
            return "已从 draft 重跑，事实/权利与导出门已失效"
        path = self.run_export()
        return f"已重新导出：{path}"

    # ------------------------------------------------------------ 证据模型
    def _next_id(self, kind: str) -> str:
        prefix = "src" if kind == "sources" else "clm"
        nums = []
        for x in self.evidence[kind]:
            m = re.search(r"(\d+)$", x["id"])
            if m:
                nums.append(int(m.group(1)))
        return f"{prefix}-{(max(nums) + 1) if nums else 1}"

    def add_source(self, url, title="", publisher="", type="web", note="",
                   published_at=None) -> dict:
        if len(self.evidence["sources"]) >= 50:
            raise PipelineError("来源数量已达上限 50")
        src = {
            "id": self._next_id("sources"), "url": url, "title": title,
            "publisher": publisher, "published_at": published_at,
            "accessed_at": _now(), "type": type, "status": "pending",
            "note": note, "reviewed_at": None,
        }
        self.evidence["sources"].append(src)
        self.save()
        return src

    def set_source_status(self, source_id: str, status: str,
                          note: str = "") -> dict:
        for src in self.evidence["sources"]:
            if src["id"] == source_id:
                src["status"] = status
                src["reviewed_at"] = _now()
                if note:
                    src["note"] = note
                self.save()
                return src
        raise PipelineError(f"找不到来源：{source_id}")

    def add_claim(self, text, risk="medium", source_ids=None, note="") -> dict:
        if len(self.evidence["claims"]) >= 100:
            raise PipelineError("claim 数量已达上限 100")
        known = {s["id"] for s in self.evidence["sources"]}
        for sid in source_ids or []:
            if sid not in known:
                raise PipelineError(f"关联的来源不存在：{sid}")
        claim = {
            "id": self._next_id("claims"), "text": text, "risk": risk,
            "source_ids": list(source_ids or []), "status": "pending",
            "note": note, "reviewed_at": None,
        }
        self.evidence["claims"].append(claim)
        self.save()
        return claim

    def link_claim(self, claim_id: str, source_id: str) -> dict:
        if source_id not in {s["id"] for s in self.evidence["sources"]}:
            raise PipelineError(f"来源不存在：{source_id}")
        for claim in self.evidence["claims"]:
            if claim["id"] == claim_id:
                if source_id not in claim["source_ids"]:
                    claim["source_ids"].append(source_id)
                self.save()
                return claim
        raise PipelineError(f"找不到 claim：{claim_id}")

    def resolve_claim(self, claim_id: str, status: str,
                      note: str = "") -> dict:
        if status not in ("supported", "unsupported", "waived", "pending"):
            raise PipelineError(
                "claim 状态只能是 supported/unsupported/waived/pending")
        for claim in self.evidence["claims"]:
            if claim["id"] != claim_id:
                continue
            if status == "supported":
                verified = {s["id"] for s in self.evidence["sources"]
                            if s["status"] == "verified"}
                if not (set(claim["source_ids"]) & verified):
                    raise PipelineError(
                        "硬规则：supported claim 必须至少关联一个 "
                        "verified source；请先添加并核实来源，再关联。")
            if status == "waived" and not (note.strip()
                                           or claim["note"].strip()):
                raise PipelineError("硬规则：waived claim 必须有审核备注（--note）")
            claim["status"] = status
            if note:
                claim["note"] = note
            claim["reviewed_at"] = _now() if status != "pending" else None
            self.save()
            return claim
        raise PipelineError(f"找不到 claim：{claim_id}")

    def evidence_status(self) -> dict:
        claims = self.evidence["claims"]
        if not claims:
            return {"status": "not_required", "reason": "无 claim",
                    "reviewed_at": None}
        verified = {s["id"] for s in self.evidence["sources"]
                    if s["status"] == "verified"}
        problems = []
        for c in claims:
            if c["status"] == "pending":
                problems.append(f"{c['id']} 未决")
            elif c["status"] == "unsupported":
                problems.append(
                    f"{c['id']} 已判定 unsupported，须改稿/删除或"
                    "豁免留痕后才能导出")
            elif c["status"] == "supported" and not (
                    set(c["source_ids"]) & verified):
                problems.append(f"{c['id']} 标记 supported 但无 verified source 支撑")
            elif c["status"] == "waived" and not c["note"].strip():
                problems.append(f"{c['id']} 已 waived 但无审核备注")
        if problems:
            return {"status": "blocked", "reason": "；".join(problems),
                    "reviewed_at": None}
        reviewed = max((c["reviewed_at"] for c in claims
                        if c["reviewed_at"]), default=None)
        return {"status": "verified", "reason": "全部 claim 已解决",
                "reviewed_at": reviewed}

    def status_summary(self) -> dict:
        problem = self.validate()
        return {
            "project": str(self.root),
            "input": self.state["input"],
            "generator": self.state["generator"],
            "stages": self.state["stages"],
            "gates": self.state["gates"],
            "evidence": self.evidence_status(),
            "publishable": self.state["publishable"],
            "validation_problem": problem,
        }
