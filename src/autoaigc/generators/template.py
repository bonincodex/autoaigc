"""本地确定性模板生成器：结构占位，明确标注模拟，不调用任何模型。"""
from __future__ import annotations

from .base import PLACEHOLDER_MARKER


class TemplateGenerator:
    name = "template"

    def generate_outline(self, inp: dict) -> str:
        return (
            f"# 大纲：{inp['topic']}\n\n"
            f"> {PLACEHOLDER_MARKER} 本大纲由本地模板生成器按固定结构拼装，"
            "未经人工批准不得进入成稿阶段。\n\n"
            f"- 目标受众：{inp['audience']}\n"
            f"- 风格：{inp['style']}\n"
            f"- 发布渠道：{inp['channel']}\n\n"
            "## 结构\n\n"
            "1. 开头：点明问题与读者收益\n"
            "2. 主体：分 2-3 个小节展开，每节一个要点\n"
            "3. 结尾：总结并给出下一步行动\n"
        )

    def generate_draft(self, inp: dict, outline: str) -> str:
        return (
            f"# {inp['topic']}\n\n"
            f"> {PLACEHOLDER_MARKER} 本初稿由本地模板生成器拼装，只是结构占位，"
            "不是可发布的真实成稿。默认不可导出为可发布产物（fail-closed）；"
            "请导入你自己写的成稿，或改写本文并删除占位标记后用 confirm-draft 确认。\n\n"
            f"面向{inp['audience']}，以{inp['style']}的风格，"
            f"为{inp['channel']}准备。\n\n"
            "## 开头\n\n（待写：点明问题与读者收益）\n\n"
            "## 主体\n\n（待写：按大纲逐节展开）\n\n"
            "## 结尾\n\n（待写：总结与下一步行动）\n"
        )

    def config_status(self) -> dict:
        return {"provider": "template", "configured": True,
                "detail": "本地模板，无需配置；产出为占位/模拟内容"}
