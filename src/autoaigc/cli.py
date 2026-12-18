"""autoaigc 命令行入口（中文帮助）。只做本地 Markdown 导出，不对外发布。"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .core import STAGES, PipelineError, Project
from .generators import GENERATOR_NAMES, get_generator
from .numeric_claims import scan_file

DEFAULT_PROJECT = "outputs/default"


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="autoaigc",
        description="autoaigc 文本流水线小核心：大纲 -> 成稿 -> Markdown 导出，"
                    "带检查点校验、三道人工门与证据模型。默认模板生成器"
                    "产出为占位/模拟内容；openai/gemini 生成器为真实 AI 生成，"
                    "两者都不可绕过人工门直接发布。")
    p.add_argument("--project", default=DEFAULT_PROJECT,
                   help=f"项目运行目录（默认 {DEFAULT_PROJECT}）")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("init", help="初始化一个流水线项目")
    s.add_argument("--topic", required=True, help="主题")
    s.add_argument("--audience", default="通用读者", help="目标受众")
    s.add_argument("--style", default="清晰务实", help="风格")
    s.add_argument("--channel", default="Markdown", help="发布渠道（仅记录）")
    s.add_argument("--generator", default="template",
                   choices=GENERATOR_NAMES + ["llm"],
                   help="生成器：template=本地模板占位（默认）；"
                        "openai=OpenAI 兼容接口，gemini=Google AI Studio / "
                        "Gemini API（llm 为 openai 别名），配置见 README")

    s = sub.add_parser("run", help="运行一个阶段")
    s.add_argument("stage", choices=STAGES, help="outline/draft/export")
    s.add_argument("--import", dest="import_file",
                   help="导入自己写的大纲/成稿文件（outline/draft）")
    s.add_argument("--generator", default=None, choices=GENERATOR_NAMES + ["llm"],
                   help="本次运行使用的生成器 template/openai/gemini"
                        "（outline/draft，不填则用 init 时的选择）")
    s.add_argument("--temperature", type=float, default=None,
                   help="生成温度 0-2（openai/gemini，覆盖环境变量）")
    s.add_argument("--max-tokens", type=int, default=None,
                   help="最大生成 token 数（openai/gemini，覆盖环境变量）")
    s.add_argument("--output", help="导出文件路径（仅 export）")

    s = sub.add_parser("approve", help="批准一道人工门")
    s.add_argument("gate", choices=["outline", "fact-rights", "export"],
                   help="outline=大纲批准，fact-rights=事实与权利确认，"
                        "export=导出/发布前批准")
    s.add_argument("--note", default="", help="批准备注")
    s.add_argument("--confirm-facts", action="store_true",
                   help="确认已核对事实（fact-rights 必填）")
    s.add_argument("--confirm-rights", action="store_true",
                   help="确认素材权利（fact-rights 必填）")

    s = sub.add_parser("confirm-draft",
                       help="确认当前成稿为真实成稿（占位标记还在会拒绝）")
    s.add_argument("--note", required=True, help="确认依据")

    s = sub.add_parser("scan-claims",
                       help="数字宣称预检：列出文件中待登记证据的数字宣称"
                            "（不需项目；默认只警告不硬拦）")
    s.add_argument("files", nargs="+", help="要扫描的 Markdown/文本文件")
    s.add_argument("--json", action="store_true", help="JSON 输出")
    s.add_argument("--fail-on-claims", action="store_true",
                   help="发现数字宣称时退出码为 2（供脚本 gate 使用）")

    sub.add_parser("status", help="查看阶段、人工门与证据状态（JSON）")
    sub.add_parser("doctor",
                   help="配置自检：报告各生成器配置是否齐全（绝不回显密钥）")
    sub.add_parser("resume", help="校验产物后推进到下一个可执行步骤")

    s = sub.add_parser("rerun", help="从指定阶段重跑（后续阶段与门失效）")
    s.add_argument("--from", dest="from_stage", required=True,
                   choices=STAGES, help="起始阶段")
    s.add_argument("--import", dest="import_file", help="导入文件重跑")
    s.add_argument("--generator", default=None, choices=GENERATOR_NAMES + ["llm"],
                   help="重跑使用的生成器 template/openai/gemini（outline/draft）")
    s.add_argument("--temperature", type=float, default=None,
                   help="生成温度 0-2（openai/gemini）")
    s.add_argument("--max-tokens", type=int, default=None,
                   help="最大生成 token 数（openai/gemini）")

    ev = sub.add_parser("evidence", help="证据模型：sources 与 claims")
    evsub = ev.add_subparsers(dest="ev_cmd", required=True)
    s = evsub.add_parser("add-source", help="添加来源（初始 pending）")
    s.add_argument("--url", required=True)
    s.add_argument("--title", default="")
    s.add_argument("--publisher", default="")
    s.add_argument("--type", default="web")
    s.add_argument("--published-at", default=None)
    s.add_argument("--note", default="")
    for name, help_text in [("verify-source", "核实来源"),
                            ("reject-source", "拒绝来源")]:
        s = evsub.add_parser(name, help=help_text)
        s.add_argument("source_id")
        s.add_argument("--note", default="")
    s = evsub.add_parser("add-claim", help="添加 claim（初始 pending）")
    s.add_argument("--text", required=True)
    s.add_argument("--risk", default="medium",
                   choices=["low", "medium", "high"])
    s.add_argument("--source", action="append", default=[],
                   help="关联来源 id，可重复")
    s.add_argument("--note", default="")
    s = evsub.add_parser("link", help="给 claim 关联来源")
    s.add_argument("claim_id")
    s.add_argument("source_id")
    s = evsub.add_parser("resolve-claim",
                         help="判定 claim：supported 须有 verified source，"
                              "waived 须有备注")
    s.add_argument("claim_id")
    s.add_argument("--status", required=True,
                   choices=["supported", "unsupported", "waived", "pending"])
    s.add_argument("--note", default="")
    evsub.add_parser("status", help="证据状态：not_required/blocked/verified")
    evsub.add_parser("list", help="列出全部 sources 与 claims（JSON）")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.cmd == "init":
            proj = Project.init(args.project, args.topic, args.audience,
                                args.style, args.channel, args.generator)
            print(f"已初始化项目：{proj.root}（生成器：{args.generator}）")
            print("下一步：run outline 生成大纲，或 "
                  "run outline --import 你的大纲.md")
            return 0
        if args.cmd == "doctor":
            report = {name: get_generator(name).config_status()
                      for name in GENERATOR_NAMES}
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0
        if args.cmd == "scan-claims":
            return _scan_claims(args)
        proj = Project.load(args.project)
        if args.cmd == "run":
            if args.stage == "outline":
                path = proj.run_outline(import_file=args.import_file,
                                        generator=args.generator,
                                        temperature=args.temperature,
                                        max_tokens=args.max_tokens)
                print(f"大纲已生成：{path}")
                print("等待人工门：approve outline")
            elif args.stage == "draft":
                path = proj.run_draft(import_file=args.import_file,
                                      generator=args.generator,
                                      temperature=args.temperature,
                                      max_tokens=args.max_tokens)
                stage = proj.state["stages"]["draft"]
                print(f"成稿已生成：{path}")
                if stage["simulated"]:
                    print("注意：这是占位/模拟成稿，不可发布（fail-closed）。"
                          "请导入真实成稿：run draft --import 你的成稿.md")
                elif stage.get("ai_generated"):
                    print("注意：这是 AI 生成成稿，可能有事实错误；"
                          "须过证据校验与三道人工门才能导出。")
                print("下一步：事实与权利确认 approve fact-rights "
                      "--confirm-facts --confirm-rights")
            else:
                path = proj.run_export(out_path=args.output)
                print(f"已导出 Markdown（本地文件，未对外发布）：{path}")
        elif args.cmd == "approve":
            gate = args.gate.replace("-", "_")
            proj.approve(gate, note=args.note,
                         confirm_facts=args.confirm_facts,
                         confirm_rights=args.confirm_rights)
            print(f"人工门已批准：{args.gate}")
        elif args.cmd == "confirm-draft":
            proj.confirm_draft(args.note)
            print("已确认当前成稿为真实成稿（绑定当前哈希，改动即失效）")
        elif args.cmd == "status":
            print(json.dumps(proj.status_summary(),
                             ensure_ascii=False, indent=2))
        elif args.cmd == "resume":
            print(proj.resume())
        elif args.cmd == "rerun":
            print(proj.rerun(args.from_stage, import_file=args.import_file,
                             generator=args.generator,
                             temperature=args.temperature,
                             max_tokens=args.max_tokens))
        elif args.cmd == "evidence":
            _evidence(proj, args)
        return 0
    except PipelineError as e:
        print(f"被阻止：{e}", file=sys.stderr)
        return 1
    except FileNotFoundError as e:
        print(f"文件不存在：{e.filename}", file=sys.stderr)
        return 1


def _scan_claims(args) -> int:
    """人工门前预检：只列清单、不判真假；默认警告不硬拦。"""
    results = []
    for f in args.files:
        hits = scan_file(f)
        results.append({"file": f, "numeric_claims": len(hits),
                        "hits": [h.to_dict() for h in hits]})
    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        for r in results:
            print(f"{r['file']}：{r['numeric_claims']} 处数字宣称待核对")
            for h in r["hits"]:
                print(f"  L{h['line']} [{h['kind']}] {h['value']}"
                      f" — {h['context']}")
            if r["numeric_claims"]:
                print("  请逐条对照 evidence 登记：无证据的删除、补来源，"
                      "或标注待核实后再过人工门。")
    if args.fail_on_claims and any(r["numeric_claims"] for r in results):
        return 2
    return 0


def _evidence(proj: Project, args) -> None:
    if args.ev_cmd == "add-source":
        src = proj.add_source(args.url, args.title, args.publisher,
                              args.type, args.note, args.published_at)
        print(f"已添加来源 {src['id']}（pending，核实后才能支撑 claim）")
    elif args.ev_cmd == "verify-source":
        proj.set_source_status(args.source_id, "verified", args.note)
        print(f"来源已核实：{args.source_id}")
    elif args.ev_cmd == "reject-source":
        proj.set_source_status(args.source_id, "rejected", args.note)
        print(f"来源已拒绝：{args.source_id}")
    elif args.ev_cmd == "add-claim":
        claim = proj.add_claim(args.text, args.risk, args.source, args.note)
        print(f"已添加 claim {claim['id']}（pending，未决时导出被阻止）")
    elif args.ev_cmd == "link":
        proj.link_claim(args.claim_id, args.source_id)
        print(f"已关联：{args.claim_id} <- {args.source_id}")
    elif args.ev_cmd == "resolve-claim":
        claim = proj.resolve_claim(args.claim_id, args.status, args.note)
        print(f"claim {claim['id']} 已判定为 {claim['status']}")
    elif args.ev_cmd == "status":
        print(json.dumps(proj.evidence_status(),
                         ensure_ascii=False, indent=2))
    elif args.ev_cmd == "list":
        print(json.dumps(proj.evidence, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    raise SystemExit(main())
