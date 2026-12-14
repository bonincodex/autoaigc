"""生成器共用基础设施：配置校验、HTTP 重试、脱敏、提示词加载。

零第三方依赖（标准库 urllib）。密钥只从环境变量读取，只进入请求头，
绝不写入日志、错误信息、产物或仓库。
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Protocol

AI_GENERATED_MARKER = "[[AI-GENERATED]]"
PLACEHOLDER_MARKER = "[[PLACEHOLDER-SIMULATED]]"


class GeneratorError(Exception):
    """生成器配置/请求/响应错误。core 将其转为 PipelineError 并记录 failed。"""


class Generator(Protocol):
    name: str

    def generate_outline(self, inp: dict) -> str:
        ...

    def generate_draft(self, inp: dict, outline: str) -> str:
        ...


def is_localhost(hostname: str | None) -> bool:
    return bool(hostname) and (
        hostname in ("localhost", "127.0.0.1", "::1")
        or hostname.endswith(".localhost"))


def env_first(env, *names: str) -> str:
    for name in names:
        value = (env.get(name) or "").strip()
        if value:
            return value
    return ""


def parse_float(raw: str, label: str, default: float) -> float:
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        raise GeneratorError(f"{label} 不是数字：{raw}") from None


def parse_int(raw: str, label: str, default: int) -> int:
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        raise GeneratorError(f"{label} 不是整数：{raw}") from None


class GenerationParams:
    """生成参数：CLI 显式值 > provider 环境变量 > 通用环境变量 > 默认。"""

    def __init__(self, temperature=None, max_tokens=None, timeout=None,
                 max_retries=None, retry_backoff=None):
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout = timeout
        self.max_retries = max_retries
        self.retry_backoff = retry_backoff

    def resolve(self, env, prefix: str) -> dict:
        def pick(cli_value, suffix, common_suffix=None):
            if cli_value is not None:
                return cli_value, "CLI"
            raw = env_first(env, f"{prefix}_{suffix}",
                            *( [f"AUTOAIGC_LLM_{common_suffix}"]
                               if common_suffix else []),
                            f"AUTOAIGC_GENERATOR_{suffix}")
            return raw, "env"

        raw_temp, _ = pick(self.temperature, "TEMPERATURE", "TEMPERATURE")
        temperature = raw_temp if isinstance(raw_temp, (int, float)) \
            else parse_float(raw_temp, "temperature", 0.7)
        if not 0.0 <= temperature <= 2.0:
            raise GeneratorError(
                f"temperature 必须在 0-2 之间，当前 {temperature}")

        raw_max, _ = pick(self.max_tokens, "MAX_TOKENS", "MAX_TOKENS")
        max_tokens = raw_max if isinstance(raw_max, int) \
            else parse_int(raw_max, "max_tokens", 4096)
        if max_tokens <= 0:
            raise GeneratorError(f"max_tokens 必须为正整数，当前 {max_tokens}")

        raw_timeout, _ = pick(self.timeout, "TIMEOUT_SECONDS",
                              "TIMEOUT_SECONDS")
        timeout = raw_timeout if isinstance(raw_timeout, (int, float)) \
            else parse_float(raw_timeout, "timeout", 120.0)
        if timeout <= 0:
            raise GeneratorError("请求超时必须大于 0 秒")

        raw_retries, _ = pick(self.max_retries, "MAX_RETRIES", "MAX_RETRIES")
        max_retries = raw_retries if isinstance(raw_retries, int) \
            else parse_int(raw_retries, "max_retries", 2)
        if not 0 <= max_retries <= 5:
            raise GeneratorError(
                f"max_retries 必须在 0-5 之间，当前 {max_retries}")

        raw_backoff, _ = pick(self.retry_backoff, "RETRY_BACKOFF_SECONDS",
                              "RETRY_BACKOFF_SECONDS")
        backoff = raw_backoff if isinstance(raw_backoff, (int, float)) \
            else parse_float(raw_backoff, "retry_backoff", 0.5)
        if backoff < 0:
            raise GeneratorError("retry_backoff 不能为负数")

        return {"temperature": float(temperature),
                "max_tokens": int(max_tokens), "timeout": float(timeout),
                "max_retries": int(max_retries),
                "retry_backoff": float(backoff)}


def validate_base_url(base_url: str, label: str) -> urllib.parse.ParseResult:
    parsed = urllib.parse.urlparse(base_url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise GeneratorError(f"{label} 不是有效的 http(s) URL：{base_url}")
    if not is_localhost(parsed.hostname) and parsed.scheme != "https":
        raise GeneratorError(
            "远程端点必须使用 https，避免密钥明文传输；"
            "http 仅允许 localhost/127.0.0.1 本地端点。")
    return parsed


def redact(text: str, secret: str) -> str:
    return text.replace(secret, "[已脱敏]") if secret and text else text


def post_json(endpoint: str, payload: dict, headers: dict, *,
              timeout: float, max_retries: int, retry_backoff: float,
              secret: str = "", opener=None, sleeper=None) -> dict:
    """POST JSON 并解析响应；仅 429/5xx/网络瞬时错误有限重试。

    尊重 Retry-After（秒，上限 30）；4xx 鉴权/参数错误不重试。
    错误信息脱敏，绝不包含密钥或鉴权头。
    """
    opener = opener or urllib.request.urlopen
    sleeper = sleeper or time.sleep
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    attempt = 0
    while True:
        request = urllib.request.Request(
            endpoint, data=body, method="POST",
            headers={"Content-Type": "application/json", **headers})
        try:
            with opener(request, timeout=timeout) as resp:
                raw = resp.read()
            break
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = e.read(2000).decode("utf-8", "replace")
            except Exception:
                pass
            detail = redact(detail.strip(), secret)[:500]
            retryable = e.code == 429 or 500 <= e.code < 600
            if retryable and attempt < max_retries:
                wait = retry_backoff * (2 ** attempt)
                retry_after = (e.headers.get("Retry-After")
                               if e.headers else None)
                if retry_after:
                    try:
                        wait = min(float(retry_after), 30.0)
                    except ValueError:
                        pass
                attempt += 1
                sleeper(wait)
                continue
            raise GeneratorError(
                f"生成请求失败：HTTP {e.code} {e.reason}"
                + (f"；响应摘录：{detail}" if detail else "")) from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            if attempt < max_retries:
                attempt += 1
                sleeper(retry_backoff * (2 ** (attempt - 1)))
                continue
            reason = redact(str(getattr(e, "reason", e)), secret)
            raise GeneratorError(
                f"生成请求失败：无法连接端点或超时（{reason}）。"
                "请检查 base URL、本地服务是否启动与超时设置。") from None
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        raise GeneratorError(
            f"生成响应不是有效 JSON（{type(e).__name__}）") from None
    if not isinstance(data, dict):
        raise GeneratorError("生成响应格式异常：顶层不是 JSON 对象")
    return data


_DEFAULT_OUTLINE_PROMPT = (
    "主题：{{topic}}\n目标受众：{{audience}}\n风格：{{style}}\n"
    "发布渠道：{{channel}}\n\n"
    "请给出标题候选与三段式大纲（开头/主体/结尾），每节标注要点与所需证据。"
    "事实性说法标注为待核实 claim，不得编造来源、数据或链接。")
_DEFAULT_DRAFT_PROMPT = (
    "主题：{{topic}}\n目标受众：{{audience}}\n风格：{{style}}\n大纲：\n"
    "{{outline}}\n\n按大纲写成稿；事实性说法逐条标注待核实 claim，"
    "不得编造来源、数据或链接。不确定的事实宁可删去或明确写成观点。")


def load_prompt(name: str) -> str:
    """优先读仓库 prompts/<name>.md，找不到则用内置同义模板。"""
    fallback = _DEFAULT_OUTLINE_PROMPT if name == "outline" \
        else _DEFAULT_DRAFT_PROMPT
    candidates = [Path.cwd() / "prompts" / f"{name}.md",
                  Path(__file__).resolve().parents[3] / "prompts" / f"{name}.md"]
    for path in candidates:
        try:
            if path.is_file():
                lines = path.read_text(encoding="utf-8").splitlines()
                body = [ln for ln in lines if not ln.startswith("# ")]
                text = "\n".join(body).strip()
                if text:
                    return text
        except OSError:
            continue
    return fallback


def render(template: str, values: dict) -> str:
    out = template
    for key, value in values.items():
        out = out.replace("{{" + key + "}}", str(value))
    return out


class BaseLLMGenerator:
    """双 provider 共用：提示词渲染、AI 标记包装。子类实现 _chat。"""

    name = "llm"
    provider_label = "LLM"

    def __init__(self, params: GenerationParams | None = None, env=None,
                 opener=None, sleeper=None):
        self.params = params or GenerationParams()
        self._env = env
        self._opener = opener
        self._sleeper = sleeper

    @property
    def env(self):
        return os.environ if self._env is None else self._env

    def _chat(self, system: str, user: str) -> tuple[str, str]:
        raise NotImplementedError

    def _wrap(self, kind: str, text: str, model: str) -> str:
        return (
            f"> {AI_GENERATED_MARKER} 本文{kind}由 {self.provider_label} "
            f"真实生成器生成（模型：{model}）。AI 生成内容可能有事实错误，"
            "未经人工门与证据校验不得导出/发布。\n\n" + text + "\n")

    def generate_outline(self, inp: dict) -> str:
        prompt = render(load_prompt("outline"), inp)
        text, model = self._chat(
            "你是一名中文内容策划。只输出大纲本身，不要解释过程。", prompt)
        return self._wrap("大纲", text, model)

    def generate_draft(self, inp: dict, outline: str) -> str:
        prompt = render(load_prompt("draft"), {**inp, "outline": outline})
        text, model = self._chat(
            "你是一名中文作者。只输出成稿本身；事实性说法标注待核实，"
            "不得编造来源或链接。", prompt)
        return self._wrap("成稿", text, model)

    def config_status(self) -> dict:
        """配置自检：只报告是否齐全，绝不回显密钥。子类覆盖。"""
        raise NotImplementedError
