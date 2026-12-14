"""Google AI Studio / Gemini API 原生 generateContent 生成器。

环境变量：
- AUTOAIGC_GEMINI_API_KEY（兼容 GEMINI_API_KEY / GOOGLE_API_KEY 读取）
- AUTOAIGC_GEMINI_MODEL（必填，如 gemini-2.5-flash，以 AI Studio 为准）
- AUTOAIGC_GEMINI_BASE_URL（可选覆盖，默认
  https://generativelanguage.googleapis.com/v1beta）

密钥用 x-goog-api-key 头传递，绝不放进 URL 查询串、日志或产物。
"""
from __future__ import annotations

import urllib.parse

from .base import (BaseLLMGenerator, GenerationParams, GeneratorError,
                   env_first, is_localhost, post_json, validate_base_url)

DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
_BLOCK_FINISH = {"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT",
                 "SPII"}


class GeminiGenerator(BaseLLMGenerator):
    name = "gemini"
    provider_label = "Google Gemini"

    def __init__(self, base_url=None, model=None, api_key=None,
                 params: GenerationParams | None = None, env=None,
                 opener=None, sleeper=None):
        super().__init__(params=params, env=env, opener=opener,
                         sleeper=sleeper)
        self._base_url = base_url
        self._model = model
        self._api_key = api_key

    def _raw_config(self):
        env = self.env
        base_url = (self._base_url or env_first(
            env, "AUTOAIGC_GEMINI_BASE_URL") or DEFAULT_BASE_URL).strip()
        model = (self._model or env_first(
            env, "AUTOAIGC_GEMINI_MODEL")).strip()
        if model.startswith("models/"):
            model = model[len("models/"):]
        api_key = self._api_key if self._api_key is not None else env_first(
            env, "AUTOAIGC_GEMINI_API_KEY", "GEMINI_API_KEY",
            "GOOGLE_API_KEY")
        return base_url, model, api_key.strip()

    def _config(self):
        base_url, model, api_key = self._raw_config()
        if not model:
            raise GeneratorError(
                "Gemini 生成器未配置模型：请设置 AUTOAIGC_GEMINI_MODEL"
                "（模型名以 Google AI Studio 当前可用列表为准）")
        parsed = validate_base_url(base_url, "AUTOAIGC_GEMINI_BASE_URL")
        local = is_localhost(parsed.hostname)
        if not api_key and not local:
            raise GeneratorError(
                "Gemini 远程端点必须设置 AUTOAIGC_GEMINI_API_KEY"
                "（兼容 GEMINI_API_KEY / GOOGLE_API_KEY）；"
                "无 key 仅允许 localhost 本地 mock/代理端点。")
        params = self.params.resolve(self.env, "AUTOAIGC_GEMINI")
        endpoint = (base_url.rstrip("/") + "/models/"
                    + urllib.parse.quote(model, safe="")
                    + ":generateContent")
        return endpoint, model, api_key, params

    def _chat(self, system: str, user: str) -> tuple[str, str]:
        endpoint, model, api_key, params = self._config()
        payload = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {
                "temperature": params["temperature"],
                "maxOutputTokens": params["max_tokens"],
            },
        }
        headers = {}
        if api_key:
            headers["x-goog-api-key"] = api_key
        data = post_json(
            endpoint, payload, headers, timeout=params["timeout"],
            max_retries=params["max_retries"],
            retry_backoff=params["retry_backoff"], secret=api_key,
            opener=self._opener, sleeper=self._sleeper)
        feedback = data.get("promptFeedback") or {}
        block = feedback.get("blockReason")
        if block:
            raise GeneratorError(
                f"Gemini 请求被安全策略拦截：promptFeedback.blockReason="
                f"{block}，未生成产物；请修改输入后重试。")
        candidates = data.get("candidates") or []
        if not candidates:
            raise GeneratorError(
                "Gemini 响应无 candidates（可能被安全拦截或为空响应），"
                "未生成产物")
        candidate = candidates[0] if isinstance(candidates[0], dict) else {}
        finish = candidate.get("finishReason")
        if finish in _BLOCK_FINISH:
            raise GeneratorError(
                f"Gemini 生成被拦截：finishReason={finish}，未生成产物；"
                "请修改输入后重试。")
        if finish == "MAX_TOKENS":
            raise GeneratorError(
                "Gemini 生成达到 maxOutputTokens 被截断"
                "（finishReason=MAX_TOKENS），未生成产物；"
                "请调大 max_tokens 后重试。")
        try:
            parts = candidate["content"]["parts"]
            text = "".join(part.get("text", "") for part in parts
                           if isinstance(part, dict))
        except (KeyError, TypeError, AttributeError) as e:
            raise GeneratorError(
                "Gemini 响应格式异常：未找到 "
                "candidates[0].content.parts[].text"
                f"（{type(e).__name__}）") from None
        if not text.strip():
            raise GeneratorError("Gemini 响应为空内容，未生成产物")
        return text.strip(), model

    def config_status(self) -> dict:
        base_url, model, api_key = self._raw_config()
        try:
            parsed = validate_base_url(base_url, "base_url")
            local = is_localhost(parsed.hostname)
            url_ok, url_error = True, None
        except GeneratorError as e:
            local, url_ok, url_error = False, False, str(e)
        missing = []
        if not model:
            missing.append("AUTOAIGC_GEMINI_MODEL")
        if not api_key and not local:
            missing.append("AUTOAIGC_GEMINI_API_KEY")
        return {"provider": "gemini",
                "configured": url_ok and not missing,
                "base_url": base_url, "model": model or None,
                "api_key": "已设置（不回显）" if api_key else "未设置",
                "local_endpoint": local, "missing": missing,
                "error": url_error}
