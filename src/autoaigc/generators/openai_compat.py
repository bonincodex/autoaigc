"""OpenAI 兼容 Chat Completions 生成器。

环境变量（AUTOAIGC_OPENAI_* 优先，AUTOAIGC_LLM_* 为兼容别名）：
- AUTOAIGC_OPENAI_BASE_URL（默认 https://api.openai.com/v1）
- AUTOAIGC_OPENAI_MODEL（必填）
- AUTOAIGC_OPENAI_API_KEY（远程必填；localhost 本地端点可无 key）
"""
from __future__ import annotations

from .base import (BaseLLMGenerator, GenerationParams, GeneratorError,
                   env_first, is_localhost, post_json, validate_base_url)

DEFAULT_BASE_URL = "https://api.openai.com/v1"


class OpenAICompatGenerator(BaseLLMGenerator):
    name = "openai"
    provider_label = "OpenAI 兼容"

    def __init__(self, base_url=None, model=None, api_key=None,
                 params: GenerationParams | None = None, env=None,
                 opener=None, sleeper=None, timeout=None):
        if timeout is not None:
            params = params or GenerationParams()
            params.timeout = timeout
        super().__init__(params=params, env=env, opener=opener,
                         sleeper=sleeper)
        self._base_url = base_url
        self._model = model
        self._api_key = api_key

    def _config(self):
        env = self.env
        base_url = (self._base_url or env_first(
            env, "AUTOAIGC_OPENAI_BASE_URL", "AUTOAIGC_LLM_BASE_URL")
            or DEFAULT_BASE_URL).strip()
        model = (self._model or env_first(
            env, "AUTOAIGC_OPENAI_MODEL", "AUTOAIGC_LLM_MODEL")).strip()
        api_key = self._api_key if self._api_key is not None else env_first(
            env, "AUTOAIGC_OPENAI_API_KEY", "AUTOAIGC_LLM_API_KEY")
        api_key = api_key.strip()
        if not model:
            raise GeneratorError(
                "OpenAI 兼容生成器未配置模型：请设置 "
                "AUTOAIGC_OPENAI_MODEL（或别名 AUTOAIGC_LLM_MODEL）")
        parsed = validate_base_url(
            base_url, "AUTOAIGC_OPENAI_BASE_URL")
        local = is_localhost(parsed.hostname)
        if not api_key and not local:
            raise GeneratorError(
                "远程 OpenAI 兼容端点必须设置 AUTOAIGC_OPENAI_API_KEY"
                "（或别名 AUTOAIGC_LLM_API_KEY）；无 key 仅允许 "
                "localhost/127.0.0.1 本地端点（如本地 Ollama）。")
        params = self.params.resolve(env, "AUTOAIGC_OPENAI")
        endpoint = base_url.rstrip("/")
        if not endpoint.endswith("/chat/completions"):
            endpoint += "/chat/completions"
        return endpoint, model, api_key, params

    def _chat(self, system: str, user: str) -> tuple[str, str]:
        endpoint, model, api_key, params = self._config()
        payload = {
            "model": model,
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
            "temperature": params["temperature"],
            "max_tokens": params["max_tokens"],
            "stream": False,
        }
        headers = {}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        data = post_json(
            endpoint, payload, headers, timeout=params["timeout"],
            max_retries=params["max_retries"],
            retry_backoff=params["retry_backoff"], secret=api_key,
            opener=self._opener, sleeper=self._sleeper)
        try:
            choice = data["choices"][0]
            content = choice["message"]["content"]
            finish = choice.get("finish_reason")
            if isinstance(content, list):
                content = "".join(
                    part.get("text", "") for part in content
                    if isinstance(part, dict))
        except (KeyError, IndexError, TypeError, AttributeError) as e:
            raise GeneratorError(
                "OpenAI 兼容响应格式异常：未找到 "
                "choices[0].message.content，请确认端点兼容 "
                f"Chat Completions（{type(e).__name__}）") from None
        if finish in ("length", "content_filter"):
            raise GeneratorError(
                f"OpenAI 兼容生成未完整完成：finish_reason={finish}"
                "（length=达到 max_tokens 被截断，content_filter=被过滤）；"
                "未生成产物，请调大 max_tokens 或修改输入后重试。")
        if not isinstance(content, str) or not content.strip():
            raise GeneratorError("OpenAI 兼容响应为空内容，未生成产物")
        return content.strip(), model

    def config_status(self) -> dict:
        env = self.env
        base_url = (self._base_url or env_first(
            env, "AUTOAIGC_OPENAI_BASE_URL", "AUTOAIGC_LLM_BASE_URL")
            or DEFAULT_BASE_URL).strip()
        model = (self._model or env_first(
            env, "AUTOAIGC_OPENAI_MODEL", "AUTOAIGC_LLM_MODEL")).strip()
        has_key = bool(self._api_key or env_first(
            env, "AUTOAIGC_OPENAI_API_KEY", "AUTOAIGC_LLM_API_KEY"))
        try:
            parsed = validate_base_url(base_url, "base_url")
            local = is_localhost(parsed.hostname)
            url_ok, url_error = True, None
        except GeneratorError as e:
            local, url_ok, url_error = False, False, str(e)
        missing = []
        if not model:
            missing.append("AUTOAIGC_OPENAI_MODEL")
        if not has_key and not local:
            missing.append("AUTOAIGC_OPENAI_API_KEY")
        return {"provider": "openai",
                "configured": url_ok and not missing,
                "base_url": base_url, "model": model or None,
                "api_key": "已设置（不回显）" if has_key else "未设置",
                "local_endpoint": local, "missing": missing,
                "error": url_error}


# 兼容旧命名
LLMGenerator = OpenAICompatGenerator
