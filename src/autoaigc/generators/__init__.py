"""生成器注册表：template（本地占位）/ openai（兼容接口）/ gemini。

`llm` 是 openai 的兼容别名（早期规划命名），CLI 帮助以三者为主。
"""
from __future__ import annotations

from .base import (AI_GENERATED_MARKER, PLACEHOLDER_MARKER,
                   GenerationParams, Generator, GeneratorError)
from .gemini import GeminiGenerator
from .openai_compat import LLMGenerator, OpenAICompatGenerator
from .template import TemplateGenerator

GENERATOR_NAMES = ["template", "openai", "gemini"]
ALIASES = {"llm": "openai"}

_CLASSES = {
    "template": TemplateGenerator,
    "openai": OpenAICompatGenerator,
    "gemini": GeminiGenerator,
}


def canonical_name(name: str) -> str:
    return ALIASES.get(name, name)


def get_generator(name: str, params: GenerationParams | None = None,
                  env=None) -> Generator:
    canonical = canonical_name(name)
    if canonical not in _CLASSES:
        raise GeneratorError(
            f"未知生成器：{name}（可用：{', '.join(GENERATOR_NAMES)}，"
            "llm 为 openai 别名）")
    cls = _CLASSES[canonical]
    if cls is TemplateGenerator:
        return cls()
    return cls(params=params, env=env)


# 兼容旧代码的注册表视图（无参数实例；带参数时用 get_generator）
GENERATORS = {name: get_generator(name) for name in GENERATOR_NAMES}
GENERATORS["llm"] = GENERATORS["openai"]

__all__ = [
    "AI_GENERATED_MARKER", "PLACEHOLDER_MARKER", "GENERATORS",
    "GENERATOR_NAMES", "GenerationParams", "Generator", "GeneratorError",
    "GeminiGenerator", "LLMGenerator", "OpenAICompatGenerator",
    "TemplateGenerator", "canonical_name", "get_generator",
]
