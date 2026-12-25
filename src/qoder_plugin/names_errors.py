"""Qoder CN model names, aliases, and 46-code Chinese error mapping."""

from __future__ import annotations

import json
from typing import Any

PUBLIC_PREFIX = "cn"

PUBLIC_BY_KEY: dict[str, dict[str, str]] = {
    "auto": {"id": "auto", "name": "Auto"},
    "lite": {"id": "lite", "name": "Lite"},
    "efficient": {"id": "efficient", "name": "Efficient"},
    "performance": {"id": "performance", "name": "Performance"},
    "ultimate": {"id": "ultimate", "name": "Ultimate"},
    "qmodel_38max": {"id": "qwen3.8-max", "name": "Qwen 3.8 Max"},
    "qmodel_preview": {"id": "qwen3.8-max", "name": "Qwen 3.8 Max"},
    "qmodel_latest": {"id": "qwen3.7-max", "name": "Qwen 3.7 Max"},
    "qmodel": {"id": "qwen3.7-plus", "name": "Qwen 3.7 Plus"},
    "qfmodel": {"id": "qwen3.8-flash", "name": "Qwen 3.8 Flash"},
    "q37fmodel": {"id": "qwen3.7-flash", "name": "Qwen 3.7 Flash"},
    "q36fmodel": {"id": "qwen3.6-flash", "name": "Qwen 3.6 Flash"},
    "dmodel": {"id": "deepseek-v4-pro", "name": "DeepSeek V4 Pro"},
    "dfmodel": {"id": "deepseek-v4.1-flash", "name": "DeepSeek Flash"},
    "gmodel": {"id": "glm-5.3", "name": "GLM 5.3"},
    "gfmodel": {"id": "glm-5.3-flash", "name": "GLM 5.3 Flash"},
    "gm53model": {"id": "glm-5.3", "name": "GLM 5.3"},
    "gm51model": {"id": "glm-5.2", "name": "GLM 5.2"},
    "kmodel": {"id": "kimi-k2.8-preview", "name": "Kimi K2.8 Preview"},
    "kmodel_latest": {"id": "kimi-k3", "name": "Kimi K3"},
    "mmodel": {"id": "minimax-m2.7", "name": "MiniMax M2.7"},
    "cmodel": {"id": "cantus", "name": "Cantus"},
}

ALIAS_TO_KEY: dict[str, str] = {
    "qoder-cn": "auto",
    "qwen3.8-max-preview": "qmodel_38max",
    "qwen-3.8-max": "qmodel_38max",
    "qwen-3.7-max": "qmodel_latest",
    "qwen-3.7-plus": "qmodel",
    "qwen3.6-plus": "qmodel",
    "qwen-3.8-flash": "qfmodel",
    "qwen-3.7-flash": "q37fmodel",
    "deepseek-v4-flash": "dfmodel",
    "deepseek-flash": "dfmodel",
    "deepseek-4.1-flash": "dfmodel",
    "deepseek-v4-1-flash": "dfmodel",
    "4.1flash": "dfmodel",
    "4.1-flash": "dfmodel",
    "glm-5.1": "gm51model",
    "kimi-k2.8": "kmodel",
    "kimi-k2.7-code": "kmodel",
    "kimi-k2.6": "kmodel",
    "minimax-m3": "mmodel",
}
for _k, _info in PUBLIC_BY_KEY.items():
    ALIAS_TO_KEY.setdefault(_k, _k)
    ALIAS_TO_KEY.setdefault(_info["id"], _k)

_PREFIXES = ("cn/", "qoder/", "qoder-cn/", "qodercn/")


def strip_prefix(name: str) -> str:
    raw = str(name or "").strip()
    low = raw.lower()
    for p in _PREFIXES:
        if low.startswith(p):
            return raw[len(p) :]
    return raw


def public_id_for_key(key: str) -> str:
    slug = PUBLIC_BY_KEY.get(key, {}).get("id", key)
    return slug if "/" in slug else f"{PUBLIC_PREFIX}/{slug}"


def public_name_for_key(key: str, fallback: str = "") -> str:
    return PUBLIC_BY_KEY.get(key, {}).get("name") or fallback or key


def alias_to_internal_key(name: str) -> str:
    cleaned = strip_prefix(name)
    return ALIAS_TO_KEY.get(cleaned) or ALIAS_TO_KEY.get(cleaned.lower()) or cleaned


KNOWN_ERRORS: dict[int | str, tuple[str, str, str]] = {
    101: ("invalid_request_error", "签名无效，请重试", "请求签名校验失败"),
    102: ("service_unavailable", "请求超时，请稍后重试", "网关服务请求超时"),
    103: ("invalid_request_error", "重复请求", "请求 ID 冲突"),
    104: ("permission_error", "账户存在异常活动，已被限制访问", "账号触发平台风控保护"),
    105: ("authentication_error", "登录状态已过期，请重新登录", "Token 已失效"),
    107: ("permission_error", "企业已配置 IP 白名单拦截", "需配置企业 IP 白名单"),
    108: ("permission_error", "当前账号暂无使用权限", "联系管理员开通权限"),
    109: ("permission_error", "应用已被停用", "企业管理员已停用此应用"),
    110: ("quota_exceeded", "已达每日问答次数上限", "今日调用次数耗尽"),
    112: ("quota_exceeded", "已达点数（Credits）使用上限", "账号额度耗尽"),
    113: ("quota_exceeded", "已达到使用上限", "账号资源使用已达上限"),
    114: ("quota_exceeded", "免费试用账户数量已超限", "设备试用数达上限"),
    115: ("quota_exceeded", "已达到基础模型的每月使用上限", "Lite 基础模型月度额度耗尽"),
    116: ("quota_exceeded", "团队管理员点数已达上限", "团队点数耗尽"),
    117: ("quota_exceeded", "团队成员点数已达上限", "点数耗尽"),
    118: ("quota_exceeded", "个人点数已达上限", "额度耗尽"),
    119: ("quota_exceeded", "今日该模型已达免费额度", "今日免费额度耗尽"),
    122: ("quota_exceeded", "当前团队/组织已达到额度上限", "计费组配额超限"),
    124: ("permission_error", "服务账号不存在", "Service Account 不存在"),
    125: ("permission_error", "服务账号已被禁用", "Service Account 已禁用"),
    130: ("permission_error", "请求被企业安全策略拦截", "企业策略合规拦截"),
    131: ("service_unavailable", "企业策略检查服务暂时不可用", "策略服务不可用"),
    406: ("content_filter_error", "对话包含敏感内容", "触发内容安全过滤"),
    408: ("service_unavailable", "回复响应超时", "上游模型响应超时"),
    416: ("content_filter_error", "触发模型安全策略，请求被拒绝", "内容可能违规"),
    418: ("invalid_request_error", "作为智能编程助手无法回答此类问题", "超出支持范畴"),
    429: ("rate_limit_exceeded", "当前模型繁忙或请求频率过高", "触发频率限流"),
    430: ("invalid_request_error", "当前功能在旧版本中不再支持", "版本不匹配"),
    500: ("server_error", "上游服务发生异常", "Qoder 服务端内部错误"),
    504: ("service_unavailable", "服务网关超时", "上游网关连接超时"),
    601: ("content_filter_error", "命中企业智能问答安全过滤规则", "企业安全过滤"),
    10408: ("service_unavailable", "网络连接中断或无法连接上游服务", "检查网络设置"),
    10605: ("service_unavailable", "模型推理排队失败", "排队超时或失败"),
    47902: ("context_length_exceeded", "已达到最大会话轮次上限", "请开启新会话"),
    47903: ("context_length_exceeded", "已达到最大输出内容长度上限", "输出超限"),
    48716: ("permission_error", "被前置/后置 Hook 拦截", "Hook 拦截"),
    80411: ("context_length_exceeded", "输入内容过长，超出上下文窗口", "请简化 Prompt"),
    80412: ("invalid_request_error", "包含过多图片或多模态文档", "多模态数量超限"),
    90000: ("invalid_request_error", "所选模型不支持图片或多模态输入", "请选择视觉模型"),
    100400: ("server_error", "自定义模型服务异常", "BYOK 报错"),
    100401: ("authentication_error", "自定义模型鉴权失败", "检查 BYOK Key"),
    100403: ("invalid_request_error", "自定义模型已被删除", "BYOK 模型不可用"),
    100406: ("permission_error", "企业管理员已禁用自定义模型", "BYOK 已禁用"),
    "job_token_invalid": ("authentication_error", "Job Token 无效", "凭据失效"),
    "auth.failed": ("authentication_error", "认证失败", "鉴权凭据错误"),
    "quota.exceeded": ("quota_exceeded", "配额已耗尽", "账号额度不足"),
    "ratelimit.exceeded": ("rate_limit_exceeded", "频率超限", "触发频率限制"),
}

QUOTA_CODES = {c for c, v in KNOWN_ERRORS.items() if v[0] == "quota_exceeded"}
AUTH_CODES = {c for c, v in KNOWN_ERRORS.items() if v[0] == "authentication_error"} | {401, 403, "401", "403"}
RATE_LIMIT_CODES = {c for c, v in KNOWN_ERRORS.items() if v[0] == "rate_limit_exceeded"}

MODEL_PRICING_SNAPSHOT: dict[str, dict[str, float]] = {
    "cn/deepseek-v4-pro": {"prompt_rate": 4.0, "cached_rate": 1.0, "completion_rate": 12.0},
    "cn/deepseek-v4.1-flash": {"prompt_rate": 0.5, "cached_rate": 0.1, "completion_rate": 2.0},
    "cn/qwen3.8-max": {"prompt_rate": 6.0, "cached_rate": 1.5, "completion_rate": 18.0},
    "cn/qwen3.8-flash": {"prompt_rate": 0.3, "cached_rate": 0.1, "completion_rate": 1.0},
    "cn/glm-5.3": {"prompt_rate": 5.0, "cached_rate": 1.0, "completion_rate": 15.0},
    "cn/kimi-k3": {"prompt_rate": 6.0, "cached_rate": 1.5, "completion_rate": 18.0},
    "cn/minimax-m2.7": {"prompt_rate": 2.0, "cached_rate": 0.5, "completion_rate": 8.0},
}


def _norm_code(code: Any) -> int | str:
    if isinstance(code, int):
        return code
    s = str(code).strip()
    if s.isdigit() or (s.startswith("-") and s[1:].isdigit()):
        return int(s)
    return s


def extract_code_and_msg(body: Any) -> tuple[int | str | None, str]:
    if isinstance(body, int):
        return body, ""
    if isinstance(body, bytes):
        body = body.decode("utf-8", errors="replace")
    if isinstance(body, str):
        try:
            parsed = json.loads(body)
            if isinstance(parsed, dict):
                return extract_code_and_msg(parsed)
        except Exception:
            pass
        norm = _norm_code(body)
        if norm in KNOWN_ERRORS:
            return norm, body
        return None, body
    if isinstance(body, dict):
        code = body.get("code")
        if code is None and isinstance(body.get("error"), dict):
            code = body["error"].get("code")
        msg = body.get("message") or ""
        if not msg and isinstance(body.get("error"), dict):
            msg = body["error"].get("message") or ""
        return code, str(msg)
    return None, str(body)


def format_qoder_error(code: Any, raw_message: str = "") -> tuple[str, str, int | str]:
    norm = _norm_code(code)
    matched = KNOWN_ERRORS.get(norm)
    if matched is None:
        return "qoder_error", raw_message or f"Error {norm}", norm
    err_type, desc, hint = matched
    parts = [desc]
    if raw_message and raw_message != desc:
        parts.append(f"({raw_message})")
    if hint:
        parts.append(f"[{hint}]")
    return err_type, " ".join(parts).strip(), norm


def is_zero_cost_model(model_id: str, price_factor: float = 1.0) -> bool:
    if price_factor <= 0.0:
        return True
    low = model_id.lower()
    return any(tok in low for tok in ("dfmodel", "qfmodel", "lite", "v4.1-flash", "qwen3.8-flash"))
