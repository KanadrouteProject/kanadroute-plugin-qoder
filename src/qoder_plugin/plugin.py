"""QoderCN ProviderPlugin implementation aligned with the local qodercn CLI."""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, time as dt_time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from kanadroute_sdk import (
    AccountActionSpec,
    AccountContext,
    ActionResult,
    AuthFlowPollResult,
    AuthFlowSession,
    AuthFlowSpec,
    BuiltinColumnSpec,
    BuiltinPagePayload,
    BuiltinPageSpec,
    BuiltinStatSpec,
    CanonicalChatRequest,
    CredentialImportFormat,
    DetailSection,
    ExportedCredentialFile,
    FieldHint,
    HttpClientProfile,
    ImportedAccountBundle,
    JournalCorruptError,
    ModelDescriptor,
    PluginManifest,
    PluginUISchema,
    PreparedRequest,
    ProviderPlugin,
    QuotaBucket,
    QuotaSnapshot,
    RefreshOutcome,
    RefreshPolicy,
    ScheduledJobSpec,
    SettingsSectionSpec,
    StreamEvent,
    StreamEventKind,
    UpstreamError,
    UpstreamErrorKind,
    UsageData,
    extract_import_json_documents,
)
from pydantic import BaseModel

from .config import QoderConfig
from .cosy import (
    CAMPAIGN_CLAIM_URL_TEMPLATE,
    CAMPAIGNS_URL,
    CHAT_URL,
    DEVICE_POLL,
    DEVICE_REFRESH,
    JOB_TOKEN_EXCHANGE,
    JOB_TOKEN_REFRESH,
    LOGIN,
    MODEL_LIST_ALGO_URL,
    MODEL_LIST_URL,
    OAUTH_CLIENT_ID,
    OAUTH_REFRESH_HEADERS,
    PAT_HEADERS,
    QUOTA_URL,
    USERINFO_URL,
    build_cosy_headers,
    qoder_encode_body,
)
from .names_errors import (
    AUTH_CODES,
    MODEL_PRICING_SNAPSHOT,
    QUOTA_CODES,
    RATE_LIMIT_CODES,
    alias_to_internal_key,
    extract_code_and_msg,
    format_qoder_error,
    is_zero_cost_model,
    public_id_for_key,
    public_name_for_key,
)

try:
    _SH_TZ: Any = ZoneInfo("Asia/Shanghai")
except Exception:
    _SH_TZ = timezone(timedelta(hours=8))

_GENERIC_PKG_TITLES = {"专属资源包", "dedicated resource package", "dedicated package", "package"}
_THINKING_ORDER = ["none", "low", "medium", "high", "xhigh", "extra_high", "max"]


def _parse_token_count(value: Any) -> int:
    if isinstance(value, bool) or value is None:
        return 0
    if isinstance(value, (int, float)):
        return int(value) if value > 0 else 0
    text = str(value).strip().upper().replace(",", "")
    if not text:
        return 0
    mult = 1
    if text.endswith("K"):
        mult, text = 1000, text[:-1]
    elif text.endswith("M"):
        mult, text = 1_000_000, text[:-1]
    try:
        return int(float(text) * mult)
    except ValueError:
        return 0


def _max_context_of(model: dict[str, Any]) -> int:
    counts: list[int] = []
    cfg = model.get("context_config") or model.get("contextConfig")
    if isinstance(cfg, dict):
        windows = cfg.get("windows") if isinstance(cfg.get("windows"), list) else list(cfg.values())
        for item in windows:
            if isinstance(item, dict):
                counts.append(_parse_token_count(item.get("token_count") or item.get("tokenCount")))
            else:
                counts.append(_parse_token_count(item))
    for key in ("available_context_windows", "availableContextWindows", "max_input_tokens", "maxInputTokens"):
        raw = model.get(key)
        if isinstance(raw, list):
            counts.extend(_parse_token_count(x.get("token_count") if isinstance(x, dict) else x) for x in raw)
        else:
            counts.append(_parse_token_count(raw))
    counts = [c for c in counts if c > 0]
    return max(counts) if counts else 200000


def _thinking_levels_of(model: dict[str, Any]) -> list[str]:
    levels: list[str] = []
    tc = model.get("thinking_config") or model.get("thinkingConfig") or {}
    efforts = None
    if isinstance(tc, dict):
        enabled = tc.get("enabled")
        if isinstance(enabled, dict):
            efforts = enabled.get("efforts")
        efforts = efforts or tc.get("efforts")
    efforts = efforts or model.get("efforts") or model.get("reasoning_efforts")
    if isinstance(efforts, dict):
        levels = [str(k).lower() for k in efforts.keys()]
    elif isinstance(efforts, list):
        for item in efforts:
            if isinstance(item, dict):
                levels.append(str(item.get("effort") or item.get("level") or item.get("id") or "").lower())
            else:
                levels.append(str(item).lower())
    if model.get("supports_disabled") or model.get("supportsDisabled"):
        if "none" not in levels:
            levels.append("none")
    ordered = [lvl for lvl in _THINKING_ORDER if lvl in levels]
    extra = [lvl for lvl in levels if lvl and lvl not in ordered]
    return ordered + extra


def _map_effort(requested: str | None, levels: list[str]) -> str | None:
    if not levels:
        return requested
    req = str(requested or "").strip().lower()
    if not req:
        return levels[-1] if levels[-1] != "none" else (levels[-2] if len(levels) > 1 else levels[-1])
    if req in levels:
        return req
    if req in ("max", "xhigh", "extra_high"):
        usable = [lvl for lvl in levels if lvl != "none"]
        return usable[-1] if usable else levels[-1]
    return levels[-1]


def _parse_expiry_ms(data: dict[str, Any], unit: str = "seconds") -> int:
    raw_exp = data.get("expires_at") or data.get("expiresAt")
    if isinstance(raw_exp, (int, float)) and raw_exp > 0:
        return int(raw_exp if raw_exp > 10_000_000_000 else raw_exp * 1000)
    raw_in = data.get("expires_in") or data.get("expiresIn")
    if isinstance(raw_in, (int, float)) and raw_in > 0:
        ms = int(raw_in) if unit == "milliseconds" else int(raw_in * 1000)
        return int(time.time() * 1000) + ms
    return int(time.time() * 1000) + 30 * 86400 * 1000


def _extract_token(data: dict[str, Any]) -> str:
    for k in ("token", "access_token", "job_token", "jobToken", "jt", "device_token", "deviceToken"):
        v = data.get(k)
        if v:
            return str(v)
    return ""


def _parse_quota(data: dict[str, Any]) -> QuotaSnapshot:
    uq = data.get("userQuota") or data.get("user_quota") or {}
    aq = data.get("addOnQuota") or data.get("add_on_quota") or {}
    raw_pkgs = data.get("dedicatedResourcePackages") or data.get("dedicated_resource_packages") or []

    buckets: list[QuotaBucket] = []
    u_rem = float(uq.get("remaining", 0) or 0)
    u_tot = float(uq.get("total", 0) or 0)
    u_used = float(uq.get("used", 0) or 0)
    buckets.append(QuotaBucket(key="general", label="通用点数", total=u_tot, used=u_used, remaining=u_rem))

    a_rem = float(aq.get("remaining", 0) or 0)
    a_tot = float(aq.get("total", 0) or 0)
    a_used = float(aq.get("used", 0) or 0)
    if a_tot > 0 or a_rem > 0:
        buckets.append(QuotaBucket(key="addon", label="加油包", total=a_tot, used=a_used, remaining=a_rem))

    pkg_rem_sum = 0.0
    pkg_tot_sum = 0.0
    pkg_used_sum = 0.0
    for idx, pkg in enumerate(raw_pkgs if isinstance(raw_pkgs, list) else []):
        if not isinstance(pkg, dict):
            continue
        status = str(pkg.get("status") or "").strip().lower()
        active = pkg.get("available") is not False and status not in (
            "inactive",
            "expired",
            "disabled",
            "invalid",
            "exhausted",
        )
        title = None
        labels = pkg.get("displayLabels") or pkg.get("display_labels")
        if isinstance(labels, list):
            for lb in labels:
                if isinstance(lb, dict) and lb.get("dimension") == "title":
                    i18n = lb.get("valueI18n") or lb.get("value_i18n") or {}
                    cand = str(i18n.get("zh-CN") or i18n.get("zh_CN") or lb.get("value") or "").strip()
                    if cand and cand.lower() not in _GENERIC_PKG_TITLES:
                        title = cand
                        break
        if not title:
            for fk in ("title", "description", "name", "packageName"):
                val = str(pkg.get(fk) or "").strip()
                if val and val.lower() not in _GENERIC_PKG_TITLES:
                    title = val
                    break
        tot = float(pkg.get("total", 0) or 0)
        used = float(pkg.get("used", 0) or 0)
        rem = float(pkg.get("remaining", tot - used) or 0)
        pkg_tot_sum += tot
        pkg_used_sum += used
        if active:
            pkg_rem_sum += rem
        buckets.append(
            QuotaBucket(
                key=f"dedicated_{idx}",
                label=title or f"专属资源包 #{idx + 1}",
                total=tot,
                used=used,
                remaining=rem,
                active=active,
                recognized=title is not None,
            )
        )

    total_rem = u_rem + a_rem + pkg_rem_sum
    total_used = u_used + a_used + pkg_used_sum
    hard_limit = u_tot + a_tot + pkg_tot_sum
    exceeded = False
    if total_rem <= 0:
        exceeded = bool(data.get("isQuotaExceeded") or data.get("is_quota_exceeded")) or (
            hard_limit > 0 or total_used > 0
        )
    return QuotaSnapshot(
        total_remaining=round(total_rem, 2),
        total_used=round(total_used, 2),
        hard_limit=round(hard_limit, 2),
        exceeded=exceeded,
        plan=str(data.get("userType") or data.get("user_type") or ""),
        expires_at=str(data.get("expiresAt") or data.get("expires_at") or ""),
        buckets=buckets,
        raw=data,
    )


def _flatten_content(content: Any) -> Any:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        has_img = any(isinstance(p, dict) and (p.get("type") == "image_url" or "image_url" in p) for p in content)
        if has_img:
            return content
        return "".join(str(p.get("text", "")) if isinstance(p, dict) else str(p) for p in content)
    return content


def _get_campaign_window_start_ms() -> int:
    now = datetime.now(_SH_TZ)
    start = (
        datetime.combine(now.date(), dt_time(10, 0), tzinfo=_SH_TZ)
        if now.time() >= dt_time(10, 0)
        else datetime.combine(now.date() - timedelta(days=1), dt_time(10, 0), tzinfo=_SH_TZ)
    )
    return int(start.timestamp() * 1000)


class QoderPlugin(ProviderPlugin):
    """QoderCN gateway plugin preserving full COSY protocol and single-attempt refresh safety."""

    def __init__(self, manifest: PluginManifest) -> None:
        super().__init__(manifest)
        self._catalog: dict[str, dict[str, Any]] = {}
        self._oauth_sessions: dict[str, dict[str, str]] = {}

    def get_config_model(self) -> type[BaseModel]:
        return QoderConfig

    def get_http_profile(self) -> HttpClientProfile:
        # Deliberate upstream compatibility requirement: no HTTP/2 and identity encoding
        return HttpClientProfile(
            http2=False,
            connect_timeout=10.0,
            read_timeout=300.0,
            write_timeout=60.0,
            pool_timeout=60.0,
            default_headers={"Accept-Encoding": "identity"},
        )

    def get_refresh_policy(self) -> RefreshPolicy:
        # STRICT SINGLE ATTEMPT: repeating OAuth refresh token revokes the entire token family!
        return RefreshPolicy(single_attempt=True, skew_seconds=300, auto_keepalive=True, keepalive_interval_seconds=1800)

    def get_pool_strategy(self) -> str:
        cfg = self.ctx.get_config() if self.ctx else QoderConfig()
        return str(getattr(cfg, "dispatch_mode", "round_robin"))

    def get_free_model_patterns(self) -> list[str]:
        cfg = self.ctx.get_config() if self.ctx else QoderConfig()
        return list(getattr(cfg, "free_models", []))

    def is_free_model(self, model_id: str) -> bool:
        return is_zero_cost_model(model_id)

    def get_pricing_defaults(self) -> dict[str, dict[str, float]]:
        return dict(MODEL_PRICING_SNAPSHOT)

    def get_ui_schema(self) -> PluginUISchema:
        return PluginUISchema(
            auth_flows=[
                AuthFlowSpec(
                    id="device_oauth",
                    label="CLI OAuth 设备登录",
                    description="按 qodercn CLI 生成 QoderCN 浏览器授权链接并自动轮询",
                    kind="device_poll",
                    regions=["cn"],
                ),
                AuthFlowSpec(
                    id="pat",
                    label="官方 PAT 令牌导入",
                    description="使用 pt- 个人访问令牌自动兑换 Job Token",
                    kind="form",
                    regions=["cn"],
                    fields=[
                        FieldHint(name="pat", label="Personal Access Token", input_type="password", required=True, placeholder="pt-..."),
                        FieldHint(name="alias", label="备注别名", input_type="text"),
                    ],
                ),
            ],
            import_formats=[
                CredentialImportFormat(
                    id="qoder_json",
                    label="导入 QoderCN 凭据 JSON",
                    description="支持上传单个或多个导出的 QoderCN 账号 JSON，或直接粘贴包含 accounts 数组 / 单个账号对象的 JSON。支持 OAuth 与 PAT 凭据及单号覆盖重登。",
                    input_mode="file_or_paste",
                    content_format="json",
                    accept=".json",
                    multiple=True,
                    supports_reauth=True,
                    regions=["cn"],
                    placeholder='{"version": 1, "accounts": [{"user_id": "...", "access_token": "...", "refresh_token": "..."}]}',
                    example='{\n  "version": 1,\n  "accounts": [\n    {\n      "user_id": "uid-example",\n      "name": "我的 QoderCN",\n      "kind": "oauth",\n      "access_token": "your-access-token",\n      "refresh_token": "your-refresh-token",\n      "machine_id": "optional-machine-id",\n      "expires_at": 0\n    }\n  ]\n}',
                )
            ],
            supports_export=True,
            account_actions=[
                AccountActionSpec(id="checkin", label="每日签到", supports_single=True, supports_batch=True, icon="calendar-check"),
                AccountActionSpec(id="quota", label="查询多桶额度", supports_single=True, supports_batch=True, icon="coins"),
                AccountActionSpec(id="refresh", label="刷新令牌", supports_single=True, supports_batch=False, icon="refresh-cw"),
            ],
            settings_sections=[
                SettingsSectionSpec(
                    id="dispatch",
                    title="调度与签到",
                    fields=[
                        FieldHint(name="auto_mark_quota", label="额度耗尽自动标记跳过", input_type="boolean"),
                        FieldHint(name="auto_mark_auth", label="鉴权失败自动标记需重登", input_type="boolean"),
                        FieldHint(
                            name="dispatch_mode",
                            label="默认调度策略",
                            input_type="select",
                            options=[
                                {"label": "轮询 (round_robin)", "value": "round_robin"},
                                {"label": "故障转移 (failover)", "value": "failover"},
                            ],
                        ),
                        FieldHint(name="auto_checkin", label="启用每日 10:00 窗口自动签到", input_type="boolean"),
                        FieldHint(name="checkin_time", label="签到时间 (UTC+8)", input_type="time"),
                        FieldHint(name="free_models", label="零成本模型白名单", input_type="tags"),
                    ],
                )
            ],
            builtin_pages=[
                BuiltinPageSpec(
                    id="accounts",
                    label="QoderCN 账号",
                    title="QoderCN 账号与多桶额度工作台",
                    description="管理 QoderCN OAuth / PAT 账号、多桶额度探测、每日签到一次与严格单次刷新防吊销保护",
                    icon="zap",
                    kind="accounts",
                    show_in_sidebar=True,
                    sidebar_order=20,
                    show_health_card=True,
                    show_region_filter=False,
                    show_jobs_card=True,
                    columns=[
                        BuiltinColumnSpec(key="kind", label="凭证类型", format="badge"),
                        BuiltinColumnSpec(key="email", label="邮箱", format="text"),
                        BuiltinColumnSpec(key="credits_remaining", label="剩余额度", format="number", align="right"),
                        BuiltinColumnSpec(key="last_checkin", label="每日签到", format="badge"),
                        BuiltinColumnSpec(key="extras.refresh_guard", label="刷新保护", format="badge"),
                    ],
                    inline_actions=["quota", "checkin", "refresh"],
                    toolbar_actions=["checkin", "quota"],
                    banner="QoderCN 启用严格单次刷新锁（single_attempt=True）与 HTTP/1.1 通信，避免令牌族被并发刷新吊销。每日签到每个窗口只尝试一次。",
                )
            ],
        )

    async def get_builtin_page_data(
        self,
        page_id: str,  # noqa: ARG002
        accounts: list[AccountContext],
    ) -> BuiltinPagePayload:
        cfg = self.ctx.get_config() if self.ctx else QoderConfig()
        oauth_cnt = sum(1 for a in accounts if a.kind != "pat")
        pat_cnt = len(accounts) - oauth_cnt
        total_credits = sum(float(a.state.get("credits_remaining") or 0) for a in accounts)
        free_list = list(getattr(cfg, "free_models", []) or [])
        row_extras = {a.id: {"refresh_guard": "单次刷新锁"} for a in accounts}
        return BuiltinPagePayload(
            stats=[
                BuiltinStatSpec(id="kinds", label="OAuth / PAT 分布", value=f"{oauth_cnt} / {pat_cnt}", description="CLI 登录与个人访问令牌"),
                BuiltinStatSpec(id="credits", label="累计剩余额度", value=f"{total_credits:,.0f}", description="来自多桶额度探测"),
                BuiltinStatSpec(id="dispatch", label="默认调度策略", value=str(getattr(cfg, "dispatch_mode", "round_robin")), description="可在插件配置中热更新"),
                BuiltinStatSpec(id="free", label="零成本模型数", value=str(len(free_list)), description="零成本模型白名单"),
            ],
            row_extras=row_extras,
        )

    def resolve_model_alias(self, requested_id: str) -> tuple[str, str | None] | None:
        low = requested_id.lower()
        if low.startswith(("cn/", "qoder/", "qoder-cn/", "qodercn/")):
            return alias_to_internal_key(requested_id), "cn"
        if low in ("qoder-cn", "dfmodel", "qfmodel", "dmodel", "qmodel_38max", "gmodel", "kmodel_latest"):
            return alias_to_internal_key(requested_id), "cn"
        return None

    async def fetch_models(
        self,
        account: AccountContext | None,
        *,
        region: str = "cn",
        force: bool = False,  # noqa: ARG002
    ) -> list[ModelDescriptor]:
        if account is None or self.ctx is None:
            return []
        urls = (
            [f"{MODEL_LIST_ALGO_URL}?Encode=1", MODEL_LIST_ALGO_URL, MODEL_LIST_URL]
            if account.kind == "pat"
            else [MODEL_LIST_URL, f"{MODEL_LIST_ALGO_URL}?Encode=1", MODEL_LIST_ALGO_URL]
        )
        creds = {
            "user_id": account.external_uid or str(account.secrets.get("user_id", "")),
            "access_token": str(account.secrets.get("access_token", "")),
            "name": account.alias,
            "email": account.email or "",
            "machine_id": str(account.secrets.get("machine_id", "")),
        }
        for url in urls:
            headers = build_cosy_headers(b"", url, creds)
            try:
                resp = await self.ctx.http_client.get(url, headers=headers)
                if resp.status_code == 200:
                    parsed = resp.json()
                    models = self._parse_catalog_payload(parsed, region)
                    if models:
                        return models
            except Exception:
                continue
        return []

    def _parse_catalog_payload(self, data: Any, region: str) -> list[ModelDescriptor]:
        items: list[dict[str, Any]] = []
        root = data.get("body") or data.get("data") or data if isinstance(data, dict) else data
        if isinstance(root, str):
            try:
                root = json.loads(root)
            except Exception:
                return []
        if isinstance(root, dict):
            for scene in ("chat", "default"):
                if isinstance(root.get(scene), list):
                    items.extend(x for x in root[scene] if isinstance(x, dict))
            for k, v in root.items():
                if k not in ("chat", "default") and isinstance(v, list):
                    items.extend(x for x in v if isinstance(x, dict))
        elif isinstance(root, list):
            items.extend(x for x in root if isinstance(x, dict))

        seen: set[str] = set()
        out: list[ModelDescriptor] = []
        for m in items:
            key = str(m.get("key") or m.get("model") or m.get("id") or "")
            if not key or key in seen:
                continue
            seen.add(key)
            self._catalog[key] = m
            pf = float(m.get("price_factor", 1.0) or 1.0)
            efforts = _thinking_levels_of(m)
            max_ctx = _max_context_of(m)
            desc = str(m.get("description") or m.get("desc") or m.get("summary") or "")
            if not desc:
                bits = []
                if pf:
                    bits.append(f"积分倍率 ×{pf:g}")
                if max_ctx:
                    bits.append(f"最大上下文 {max_ctx}")
                if efforts:
                    bits.append("思考强度 " + "/".join(efforts))
                desc = "，".join(bits)
            out.append(
                ModelDescriptor(
                    id=public_id_for_key(key),
                    display_name=public_name_for_key(key, str(m.get("display_name") or key)),
                    region=region,
                    context_window=max_ctx or None,
                    max_output_tokens=int(m["max_output_tokens"]) if m.get("max_output_tokens") else None,
                    supports_tools=True,
                    supports_reasoning=bool(m.get("is_reasoning") or efforts),
                    supports_vision=bool(m.get("is_vl")),
                    reasoning_efforts=efforts,
                    default_reasoning_effort=str(m.get("default_effort") or (efforts[-1] if efforts else "") or "") or None,
                    price_factor=pf,
                    credit_multiplier=pf,
                    is_free_model=is_zero_cost_model(key, pf),
                    description=desc,
                    aliases=[key],
                    raw=m,
                )
            )
        return out

    async def prepare_request(
        self,
        account: AccountContext,
        req: CanonicalChatRequest,
    ) -> PreparedRequest:
        model_key = alias_to_internal_key(req.model)
        model_data = dict(self._catalog.get(model_key) or {"key": model_key})
        system_msgs: list[str] = []
        messages: list[dict[str, Any]] = []
        last_user = ""
        for msg in req.messages:
            role = str(msg.get("role", "user"))
            content = _flatten_content(msg.get("content"))
            if role == "system":
                if content:
                    system_msgs.append(str(content))
                continue
            item: dict[str, Any] = {"role": role, "content": content}
            if msg.get("name"):
                item["name"] = msg["name"]
            if msg.get("tool_calls"):
                item["tool_calls"] = msg["tool_calls"]
            if msg.get("tool_call_id"):
                item["tool_call_id"] = msg["tool_call_id"]
            if role == "user" and isinstance(content, str):
                last_user = content
            messages.append(item)

        tools = req.tools or []
        effort = req.reasoning_effort or (req.reasoning.get("effort") if isinstance(req.reasoning, dict) else None)
        effort = _map_effort(str(effort) if effort else None, _thinking_levels_of(model_data))
        max_out = int(model_data.get("max_output_tokens") or 16384)
        req_max = req.max_tokens or req.max_completion_tokens
        chosen_max = min(int(req_max), max_out) if req_max else max_out
        max_ctx = _max_context_of(model_data)

        params: dict[str, Any] = {"max_tokens": chosen_max, "context_length": max_ctx}
        if req.temperature is not None:
            params["temperature"] = req.temperature
        if req.top_p is not None:
            params["top_p"] = req.top_p
        if effort:
            params["reasoning_effort"] = effort
            model_data["reasoning_effort"] = effort

        user_id = account.external_uid or str(account.secrets.get("user_id", ""))
        hash_hex = hashlib.sha256(
            f"{model_key}:{json.dumps(messages, sort_keys=True)}:{json.dumps(tools, sort_keys=True)}:{chosen_max}".encode()
        ).hexdigest()[:16]
        session_id = f"{hashlib.sha256(f'{user_id}:{model_key}'.encode()).hexdigest()[:16]}-{uuid.uuid4()}"
        has_tools = bool(tools) or any(m.get("role") == "tool" or m.get("tool_calls") for m in messages)

        payload: dict[str, Any] = {
            "request_id": str(uuid.uuid4()),
            "request_set_id": hash_hex,
            "chat_record_id": hash_hex,
            "session_id": session_id,
            "stream": True,
            "chat_task": "FREE_INPUT",
            "is_reply": not has_tools,
            "is_retry": False,
            "source": 1,
            "version": "3",
            "session_type": "qodercli",
            "agent_id": "agent_common",
            "task_id": "common",
            "code_language": "",
            "chat_prompt": "",
            "image_urls": None,
            "aliyun_user_type": "",
            "system": "\n\n".join(system_msgs),
            "messages": messages,
            "tools": tools,
            "parameters": params,
            "chat_context": {
                "chatPrompt": "",
                "imageUrls": None,
                "features": [],
                "text": last_user,
                "extra": {
                    "context": [],
                    "modelConfig": {"key": model_key, "is_reasoning": bool(model_data.get("is_reasoning"))},
                    "originalContent": last_user,
                    "ideModelConfigOverride": {"max_input_tokens": max_ctx, **({"reasoning_effort": effort} if effort else {})},
                },
            },
            "model_config": model_data,
            "business": {
                "product": "cli",
                "version": "1.0.0",
                "type": "agent",
                "stage": "start",
                "id": str(uuid.uuid4()),
                "name": last_user[:30] if last_user else "chat",
                "begin_at": int(time.time() * 1000),
            },
        }
        if req.tool_choice is not None:
            payload["tool_choice"] = req.tool_choice

        raw_json = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        encoded = qoder_encode_body(raw_json).encode("latin1")
        creds = {
            "user_id": user_id,
            "access_token": str(account.secrets.get("access_token", "")),
            "name": account.alias,
            "email": account.email or "",
            "machine_id": str(account.secrets.get("machine_id", "")),
        }
        headers = build_cosy_headers(encoded, CHAT_URL, creds)
        headers.update(
            {
                "Content-Type": "application/json",
                "Accept": "text/event-stream",
                "Accept-Encoding": "identity",
                "X-Model-Key": model_key,
                "X-Model-Source": "system",
            }
        )
        return PreparedRequest(url=CHAT_URL, method="POST", headers=headers, body=encoded, model_id=model_key)

    def classify_error(
        self,
        *,
        http_status: int,
        body: bytes | str | dict[str, Any],
        headers: dict[str, str] | None = None,  # noqa: ARG002
        model_id: str | None = None,
    ) -> UpstreamError:
        code, msg = extract_code_and_msg(body)
        err_type, formatted, norm = format_qoder_error(code if code is not None else http_status, msg)
        if norm in AUTH_CODES or http_status in (401, 403):
            return UpstreamError(
                UpstreamErrorKind.AUTH, formatted, http_status=401, upstream_code=str(norm), model_id=model_id, error_type=err_type
            )
        if norm in QUOTA_CODES or http_status == 402:
            return UpstreamError(
                UpstreamErrorKind.HARD_CREDIT, formatted, http_status=429, upstream_code=str(norm), model_id=model_id, error_type=err_type
            )
        if norm in RATE_LIMIT_CODES or http_status == 429:
            return UpstreamError(
                UpstreamErrorKind.SOFT_RATE, formatted, http_status=429, upstream_code=str(norm), retry_after=30.0, model_id=model_id, error_type=err_type
            )
        if http_status >= 500:
            return UpstreamError(
                UpstreamErrorKind.SERVER, formatted, http_status=http_status, upstream_code=str(norm), model_id=model_id, error_type=err_type
            )
        return UpstreamError(
            UpstreamErrorKind.CLIENT, formatted, http_status=http_status if 400 <= http_status < 600 else 400, upstream_code=str(norm), model_id=model_id, error_type=err_type
        )

    async def stream_chat(
        self,
        account: AccountContext,  # noqa: ARG002
        prepared: PreparedRequest,
    ) -> AsyncIterator[StreamEvent]:
        assert self.ctx is not None
        pending_finish: str | None = None
        last_usage: UsageData | None = None
        async with self.ctx.http_client.stream(
            prepared.method, prepared.url, headers=prepared.headers, content=prepared.body
        ) as resp:
            if resp.status_code != 200:
                raw = await resp.aread()
                raise self.classify_error(http_status=resp.status_code, body=raw, model_id=prepared.model_id)

            async for line in resp.aiter_lines():
                line = line.strip()
                if not line or not line.startswith("data:"):
                    continue
                raw_data = line[5:].strip()
                if not raw_data:
                    continue
                if raw_data == "[DONE]":
                    break
                try:
                    envelope = json.loads(raw_data)
                except Exception:
                    continue
                sc = envelope.get("statusCodeValue", 200)
                inner = envelope.get("body")
                if sc != 200:
                    raise self.classify_error(http_status=int(sc) if isinstance(sc, int) else 502, body=inner or envelope, model_id=prepared.model_id)
                if inner is None or inner == "[DONE]":
                    if inner == "[DONE]":
                        break
                    continue
                try:
                    chunk = json.loads(inner) if isinstance(inner, str) else inner
                except Exception:
                    continue
                if isinstance(chunk, dict) and "code" in chunk and "message" in chunk and "choices" not in chunk:
                    raise self.classify_error(http_status=200, body=chunk, model_id=prepared.model_id)

                usage_raw = chunk.get("usage")
                if isinstance(usage_raw, dict):
                    ptd = usage_raw.get("prompt_tokens_details") or {}
                    last_usage = UsageData(
                        prompt_tokens=int(usage_raw.get("prompt_tokens", 0) or 0),
                        completion_tokens=int(usage_raw.get("completion_tokens", 0) or 0),
                        total_tokens=int(usage_raw.get("total_tokens", 0) or 0),
                        cached_tokens=int(ptd.get("cached_tokens", 0) or 0),
                        credits=float(usage_raw["credits"]) if usage_raw.get("credits") is not None else None,
                    )
                    if not (chunk.get("choices") or []):
                        yield StreamEvent(
                            kind=StreamEventKind.FINISH if pending_finish else StreamEventKind.USAGE,
                            finish_reason=pending_finish,
                            usage=last_usage,
                        )
                        pending_finish = None
                        continue

                choices = chunk.get("choices") or []
                if choices:
                    ch = choices[0]
                    delta = ch.get("delta") or {}
                    fr = ch.get("finish_reason") or delta.get("finish_reason")
                    content = delta.get("content")
                    reasoning = delta.get("reasoning_content")
                    tcs = delta.get("tool_calls")
                    if fr and not (content or reasoning or tcs):
                        pending_finish = fr
                        continue
                    yield StreamEvent(
                        kind=StreamEventKind.DELTA,
                        content=content,
                        reasoning_content=reasoning,
                        tool_calls=tcs,
                        finish_reason=fr,
                        usage=last_usage,
                    )
        yield StreamEvent(kind=StreamEventKind.FINISH, finish_reason=pending_finish or "stop", usage=last_usage)
        yield StreamEvent(kind=StreamEventKind.DONE)

    def account_needs_refresh(self, account: AccountContext, skew_seconds: int) -> bool:
        if account.kind == "pat":
            exp = int(account.secrets.get("expires_at", 0) or 0)
            return exp - int(time.time() * 1000) <= skew_seconds * 1000
        if account.kind == "oauth" and account.secrets.get("refresh_token"):
            exp = int(account.secrets.get("expires_at", 0) or 0)
            return exp - int(time.time() * 1000) <= skew_seconds * 1000
        return False

    async def refresh_account(self, account: AccountContext, *, force: bool = False) -> RefreshOutcome:
        assert self.ctx is not None
        secrets = dict(account.secrets)
        if account.kind == "oauth":
            rt = str(secrets.get("refresh_token") or "")
            if not rt:
                return RefreshOutcome(updated=False, mark_reauth=True, error="No refresh token")
            body = {"refresh_token": rt, "machine_type": "5"}
            if secrets.get("machine_id"):
                body["machine_id"] = str(secrets["machine_id"])
            # STRICT SINGLE ATTEMPT — DO NOT RETRY!
            try:
                resp = await self.ctx.http_client.post(DEVICE_REFRESH, headers=OAUTH_REFRESH_HEADERS, json=body)
                if resp.status_code != 200:
                    return RefreshOutcome(updated=False, mark_reauth=True, error=f"OAuth refresh HTTP {resp.status_code}")
                data = resp.json()
                td = data.get("data") if isinstance(data.get("data"), dict) else data
                new_at = _extract_token(td)
                if not new_at:
                    return RefreshOutcome(updated=False, mark_reauth=True, error="OAuth refresh returned no token")
                secrets["access_token"] = new_at
                new_rt = str(td.get("refresh_token") or td.get("refreshToken") or "")
                if new_rt:
                    secrets["refresh_token"] = new_rt
                secrets["expires_at"] = _parse_expiry_ms(td, unit="seconds")
                return RefreshOutcome(updated=True, secrets=secrets)
            except Exception as exc:
                return RefreshOutcome(updated=False, mark_reauth=True, error=str(exc))

        # PAT two-stage refresh: jobToken/refresh -> fallback jobToken/exchange (milliseconds!)
        pat = str(secrets.get("pat") or "")
        rt = str(secrets.get("refresh_token") or "")
        at = str(secrets.get("access_token") or "")
        if rt:
            try:
                h = {**PAT_HEADERS, "Authorization": f"Bearer {at}"}
                resp = await self.ctx.http_client.post(JOB_TOKEN_REFRESH, headers=h, json={"refresh_token": rt})
                if resp.status_code == 200:
                    td = resp.json()
                    td = td.get("data") if isinstance(td.get("data"), dict) else td
                    new_at = _extract_token(td)
                    if new_at:
                        secrets["access_token"] = new_at
                        secrets["refresh_token"] = str(td.get("refresh_token") or td.get("refreshToken") or rt)
                        secrets["expires_at"] = _parse_expiry_ms(td, unit="milliseconds")
                        return RefreshOutcome(updated=True, secrets=secrets)
            except Exception:
                pass
        if not pat:
            return RefreshOutcome(updated=False, mark_reauth=True, error="Missing PAT for re-exchange")
        try:
            resp = await self.ctx.http_client.post(JOB_TOKEN_EXCHANGE, headers=PAT_HEADERS, json={"personal_token": pat})
            if resp.status_code != 200:
                return RefreshOutcome(updated=False, mark_reauth=True, error=f"PAT exchange HTTP {resp.status_code}")
            td = resp.json()
            td = td.get("data") if isinstance(td.get("data"), dict) else td
            new_at = _extract_token(td)
            if not new_at:
                return RefreshOutcome(updated=False, mark_reauth=True, error="PAT exchange returned no token")
            secrets["access_token"] = new_at
            secrets["refresh_token"] = str(td.get("refresh_token") or td.get("refreshToken") or "")
            secrets["expires_at"] = _parse_expiry_ms(td, unit="milliseconds")
            return RefreshOutcome(updated=True, secrets=secrets)
        except Exception as exc:
            return RefreshOutcome(updated=False, mark_reauth=True, error=str(exc))

    async def start_auth_flow(
        self,
        flow_id: str,
        params: dict[str, Any],
        *,
        region: str = "cn",
        target_account: AccountContext | None = None,
    ) -> AuthFlowSession:
        assert self.ctx is not None
        sid = str(uuid.uuid4())
        now = time.time()
        if flow_id == "pat":
            pat = str(params.get("pat") or "").strip()
            if not pat:
                raise ValueError("PAT is required")
            resp = await self.ctx.http_client.post(JOB_TOKEN_EXCHANGE, headers=PAT_HEADERS, json={"personal_token": pat})
            if resp.status_code != 200:
                raise ValueError(f"PAT exchange failed: HTTP {resp.status_code}")
            raw = resp.json()
            td = raw.get("data") if isinstance(raw.get("data"), dict) else raw
            at = _extract_token(td)
            if not at:
                raise ValueError("PAT exchange returned no access token")
            info_resp = await self.ctx.http_client.get(USERINFO_URL, headers={"Authorization": f"Bearer {at}"})
            info = info_resp.json() if info_resp.status_code == 200 else {}
            if isinstance(info.get("data"), dict):
                info = info["data"]
            uid = str(td.get("user_id") or td.get("userId") or info.get("user_id") or info.get("userId") or info.get("id") or "")
            if not uid:
                raise ValueError("Failed to resolve QoderCN user_id")
            bundle = ImportedAccountBundle(
                external_uid=uid,
                region="cn",
                alias=str(params.get("alias") or info.get("name") or info.get("nickname") or uid[:8]),
                kind="pat",
                email=str(info.get("email") or "") or None,
                secrets={
                    "access_token": at,
                    "refresh_token": str(td.get("refresh_token") or td.get("refreshToken") or ""),
                    "pat": pat,
                    "user_id": uid,
                    "machine_id": str(uuid.uuid4()),
                    "expires_at": _parse_expiry_ms(td, unit="milliseconds"),
                },
            )
            return AuthFlowSession(
                session_id=sid,
                plugin_id=self.manifest.id,
                flow_id=flow_id,
                region=region,
                target_account_id=target_account.id if target_account else None,
                status="pending",
                message="PAT 已兑换，正在保存账号...",
                created_at=now,
                expires_at=now + 60,
                metadata={"bundle": bundle.model_dump(mode="json")},
            )

        verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode("ascii")
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
        nonce = str(uuid.uuid4())
        machine_id = str(uuid.uuid4())
        auth_url = (
            f"{LOGIN}?challenge={challenge}&challenge_method=S256"
            f"&machine_id={machine_id}&nonce={nonce}&client_id={OAUTH_CLIENT_ID}&sourceType=QwenCode"
        )
        self._oauth_sessions[sid] = {"verifier": verifier, "nonce": nonce, "machine_id": machine_id}
        return AuthFlowSession(
            session_id=sid,
            plugin_id=self.manifest.id,
            flow_id=flow_id,
            region=region,
            target_account_id=target_account.id if target_account else None,
            status="pending",
            auth_url=auth_url,
            message="请在浏览器打开授权链接并选择 QoderCN 账号",
            created_at=now,
            expires_at=now + 600,
        )

    async def poll_auth_flow(self, session: AuthFlowSession) -> AuthFlowPollResult:
        assert self.ctx is not None
        if session.flow_id == "pat":
            bundle_raw = session.metadata.get("bundle")
            if isinstance(bundle_raw, dict):
                return AuthFlowPollResult(
                    status="completed",
                    message="PAT 账号添加成功",
                    account_bundle=ImportedAccountBundle.model_validate(bundle_raw),
                )
            return AuthFlowPollResult(status="error", message="Missing PAT exchange bundle")

        data = self._oauth_sessions.get(session.session_id)
        if not data:
            return AuthFlowPollResult(status="expired", message="OAuth session expired")
        resp = await self.ctx.http_client.get(
            DEVICE_POLL,
            params={"nonce": data["nonce"], "verifier": data["verifier"], "challenge_method": "S256"},
            headers={"User-Agent": "Go-http-client/2.0"},
        )
        if resp.status_code in (202, 404):
            return AuthFlowPollResult(status="pending", message="等待用户在浏览器完成授权...")
        if resp.status_code != 200:
            return AuthFlowPollResult(status="error", message=f"Poll HTTP {resp.status_code}")
        body = resp.json()
        td = body.get("data") if isinstance(body.get("data"), dict) else body
        at = _extract_token(td)
        if not at:
            return AuthFlowPollResult(status="pending", message="等待授权令牌返回...")
        info_resp = await self.ctx.http_client.get(USERINFO_URL, headers={"Authorization": f"Bearer {at}"})
        info = info_resp.json() if info_resp.status_code == 200 else {}
        if isinstance(info.get("data"), dict):
            info = info["data"]
        uid = str(td.get("user_id") or info.get("user_id") or info.get("userId") or info.get("id") or "")
        self._oauth_sessions.pop(session.session_id, None)
        return AuthFlowPollResult(
            status="completed",
            message="QoderCN OAuth 授权成功",
            account_bundle=ImportedAccountBundle(
                external_uid=uid,
                region="cn",
                alias=str(info.get("name") or info.get("nickname") or uid[:8]),
                kind="oauth",
                email=str(info.get("email") or "") or None,
                secrets={
                    "access_token": at,
                    "refresh_token": str(td.get("refresh_token") or td.get("refreshToken") or ""),
                    "user_id": uid,
                    "machine_id": data["machine_id"],
                    "expires_at": _parse_expiry_ms(td, unit="seconds"),
                },
            ),
        )

    async def cancel_auth_flow(self, session: AuthFlowSession) -> None:
        self._oauth_sessions.pop(session.session_id, None)

    async def import_account(self, format_id: str, payload: dict[str, Any]) -> list[ImportedAccountBundle]:
        if format_id != "qoder_json":
            raise NotImplementedError(f"不支持的 QoderCN 导入格式：{format_id}")
        raw_docs = extract_import_json_documents(payload)
        items: list[dict[str, Any]] = []
        for doc in raw_docs:
            if isinstance(doc, list):
                items.extend(x for x in doc if isinstance(x, dict))
            elif isinstance(doc, dict) and isinstance(doc.get("accounts"), list):
                items.extend(x for x in doc["accounts"] if isinstance(x, dict))
            elif isinstance(doc, dict):
                items.append(doc)
        if not items:
            raise ValueError("未在导入内容中找到有效的 QoderCN 账号对象")

        bundles: list[ImportedAccountBundle] = []
        for acc in items:
            at = str(acc.get("access_token") or acc.get("accessToken") or "").strip()
            rt = str(acc.get("refresh_token") or acc.get("refreshToken") or "").strip()
            pat = str(acc.get("pat") or acc.get("personal_token") or "").strip()
            if not (at or rt or pat):
                raise ValueError("QoderCN 凭据缺少 access_token、refresh_token 或 pat")
            uid = str(acc.get("user_id") or acc.get("userId") or "").strip()
            raw_kind = str(acc.get("kind") or "").strip().lower()
            kind = raw_kind if raw_kind else ("pat" if pat else "oauth")
            machine_id = str(acc.get("machine_id") or acc.get("machineId") or str(uuid.uuid4()))
            raw_exp = acc.get("expires_at") if acc.get("expires_at") is not None else acc.get("expiresAt")
            try:
                expires_at = int(raw_exp or 0)
            except (TypeError, ValueError):
                expires_at = 0
            bundles.append(
                ImportedAccountBundle(
                    external_uid=uid or None,
                    region="cn",
                    alias=str(acc.get("name") or acc.get("alias") or acc.get("email") or uid[:8] or "QoderCN"),
                    kind=kind,
                    email=str(acc.get("email") or "") or None,
                    enabled=bool(acc.get("enabled", True)),
                    secrets={
                        "access_token": at,
                        "refresh_token": rt,
                        "pat": pat,
                        "user_id": uid,
                        "machine_id": machine_id,
                        "expires_at": expires_at,
                    },
                    state={"checkin": acc.get("checkin")} if acc.get("checkin") else {},
                )
            )
        return bundles

    async def export_account(self, account: AccountContext) -> ExportedCredentialFile:
        doc = {
            "version": 1,
            "accounts": [
                {
                    "id": account.id,
                    "kind": account.kind,
                    "client": "cli",
                    "user_id": account.external_uid or account.secrets.get("user_id", ""),
                    "name": account.alias,
                    "email": account.email or "",
                    "access_token": account.secrets.get("access_token", ""),
                    "refresh_token": account.secrets.get("refresh_token", ""),
                    "pat": account.secrets.get("pat", ""),
                    "machine_id": account.secrets.get("machine_id", ""),
                    "expires_at": account.secrets.get("expires_at", 0),
                    "enabled": account.enabled,
                }
            ],
        }
        return ExportedCredentialFile(
            filename=f"qoder-account-{account.id[:8]}.json",
            content=json.dumps(doc, ensure_ascii=False, indent=2).encode("utf-8"),
        )

    async def fetch_quota(self, account: AccountContext) -> QuotaSnapshot | None:
        assert self.ctx is not None
        at = str(account.secrets.get("access_token") or "")
        resp = await self.ctx.http_client.get(
            QUOTA_URL, headers={"Authorization": f"Bearer {at}", "Accept": "application/json"}
        )
        if resp.status_code != 200:
            return None
        raw = resp.json()
        data = raw.get("data") if isinstance(raw.get("data"), dict) else raw
        return _parse_quota(data)

    async def execute_action(
        self,
        action_id: str,
        account: AccountContext | None,
        params: dict[str, Any],  # noqa: ARG002
    ) -> ActionResult:
        if account is None or self.ctx is None:
            return ActionResult(ok=False, message="Account required")
        if action_id == "quota":
            snap = await self.fetch_quota(account)
            if snap is None:
                return ActionResult(ok=False, message="查询额度失败")
            return ActionResult(
                ok=True,
                message=f"剩余 {snap.total_remaining} 点 ({len(snap.buckets)} 个资源桶)",
                quota=snap,
                state_patch={"quota_buckets": [b.model_dump() for b in snap.buckets], "credits_remaining": snap.total_remaining},
            )
        if action_id == "refresh":
            out = await self.refresh_account(account, force=True)
            if out.updated and out.secrets:
                await self.ctx.save_account_secrets(account.id, out.secrets, increment_generation=True)
                return ActionResult(ok=True, message="令牌刷新成功")
            return ActionResult(ok=False, message=out.error or "刷新失败")
        if action_id == "checkin":
            return await self._checkin_account(account)
        return ActionResult(ok=False, message=f"Unknown action: {action_id}")

    async def _checkin_account(self, account: AccountContext) -> ActionResult:
        """One chance per 10:00 window: WAL is written before the claim and never retried."""
        assert self.ctx is not None
        now_ms = int(datetime.now(_SH_TZ).timestamp() * 1000)
        win_ms = _get_campaign_window_start_ms()
        biz_date = datetime.fromtimestamp(win_ms / 1000, tz=_SH_TZ).strftime("%Y-%m-%d")
        try:
            existing = await self.ctx.wal_journal.get(account.id, biz_date)
        except JournalCorruptError as exc:
            return ActionResult(ok=False, status="corrupt", message=f"WAL 日志损坏，拒绝重复签到: {exc}")
        if existing:
            st = str(existing.get("state") or "")
            if st in ("claim_attempting", "claim_sent", "ambiguous", "failed", "success", "already"):
                return ActionResult(
                    ok=st in ("success", "already"),
                    status=st,
                    message=f"本窗口签到已执行过（{st}），不再重试",
                    data=existing,
                    state_patch={"last_checkin": st, "last_checkin_at": now_ms},
                )

        headers = {
            "Authorization": f"Bearer {account.secrets.get('access_token', '')}",
            "Cosy-ClientType": "10",
            "Cosy-Version": "0.3.3",
            "Cosy-MachineOS": "windows",
            "User-Agent": "Qoder",
            "Accept": "application/json",
        }
        resp = await self.ctx.http_client.get(CAMPAIGNS_URL, headers=headers)
        if resp.status_code != 200:
            return ActionResult(ok=False, message=f"获取签到活动失败: HTTP {resp.status_code}", state_patch={"last_checkin": "failed", "last_checkin_at": now_ms})
        payload = resp.json()
        data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
        camps = list(data.get("campaigns") or []) + list(data.get("claimable") or [])
        targets = [
            c for c in camps
            if isinstance(c, dict)
            and c.get("actionType") == "CLAIM_BENEFIT"
            and c.get("claimStatus") == "CLAIMABLE"
            and isinstance(c.get("benefit"), dict)
            and c["benefit"].get("kind") == "CREDITS"
        ]
        if not targets:
            await self.ctx.wal_journal.put(account.id, biz_date, "already", {"campaigns": 0})
            return ActionResult(ok=True, status="already", message="今日已签到或暂无可领取活动", state_patch={"last_checkin": "already", "last_checkin_at": now_ms})

        attempt_id = uuid.uuid4().hex
        await self.ctx.wal_journal.put(account.id, biz_date, "claim_attempting", {"started_at": time.time()}, attempt_id=attempt_id)
        total_credits = 0
        try:
            for camp in targets:
                cid = camp.get("campaignId") or camp.get("id")
                cr = await self.ctx.http_client.post(CAMPAIGN_CLAIM_URL_TEMPLATE.format(campaign_id=cid), headers=headers, json={})
                if cr.status_code != 200:
                    await self.ctx.wal_journal.put(account.id, biz_date, "failed", {"http": cr.status_code}, attempt_id=attempt_id)
                    return ActionResult(ok=False, message=f"领取失败: HTTP {cr.status_code}", state_patch={"last_checkin": "failed", "last_checkin_at": now_ms})
                total_credits += int(camp.get("benefit", {}).get("amount", 0) or 0)
        except Exception as exc:
            await self.ctx.wal_journal.put(account.id, biz_date, "ambiguous", {"error": str(exc)}, attempt_id=attempt_id)
            return ActionResult(ok=False, status="ambiguous", message=f"签到结果不确定（已锁定防重发）: {exc}", state_patch={"last_checkin": "ambiguous", "last_checkin_at": now_ms})

        await self.ctx.wal_journal.put(account.id, biz_date, "success", {"credits": total_credits}, attempt_id=attempt_id)
        snap = await self.fetch_quota(account)
        patch: dict[str, Any] = {"last_checkin": "success", "last_checkin_at": now_ms, "last_checkin_credits": total_credits}
        if snap:
            patch["quota_buckets"] = [b.model_dump() for b in snap.buckets]
            patch["credits_remaining"] = snap.total_remaining
        return ActionResult(ok=True, message=f"签到成功，+{total_credits} Credits", quota=snap, state_patch=patch)

    async def get_account_detail_sections(self, account: AccountContext) -> list[DetailSection]:
        sections: list[DetailSection] = []
        buckets = account.state.get("quota_buckets")
        if isinstance(buckets, list) and buckets:
            sections.append(DetailSection(id="buckets", title="多桶资源额度", kind="progress_bars", data=buckets))
        sections.append(
            DetailSection(
                id="meta",
                title="QoderCN 账号属性",
                kind="kv_grid",
                data={
                    "账号类型": "官方 PAT" if account.kind == "pat" else "CLI OAuth",
                    "User ID": account.external_uid or "-",
                    "最近签到": account.state.get("last_checkin") or "未签到",
                    "刷新策略": "严格单次尝试 (防令牌族吊销)",
                },
            )
        )
        return sections

    def get_scheduled_jobs(self) -> list[ScheduledJobSpec]:
        cfg = self.ctx.get_config() if self.ctx else QoderConfig()
        ct = str(getattr(cfg, "checkin_time", "10:05"))
        try:
            hh, mm = [int(x) for x in ct.split(":", 1)]
        except Exception:
            hh, mm = 10, 5
        return [
            ScheduledJobSpec(
                id="daily_checkin",
                label="QoderCN 每日 10:00 窗口签到",
                trigger="cron",
                cron=f"{mm} {hh} * * *",
                timezone="Asia/Shanghai",
                enabled=bool(getattr(cfg, "auto_checkin", True)),
                handler_name="run_scheduled_job",
            )
        ]

    async def run_scheduled_job(self, job_id: str) -> dict[str, Any]:
        if job_id != "daily_checkin" or self.ctx is None:
            return {"skipped": True}
        win_ms = _get_campaign_window_start_ms()
        accounts = await self.ctx.get_accounts(enabled_only=True)
        done = 0
        for acc in accounts:
            if acc.reauth_required:
                continue
            last_at = int(acc.state.get("last_checkin_at") or 0)
            if last_at >= win_ms:
                continue
            res = await self._checkin_account(acc)
            if res.state_patch:
                await self.ctx.update_account_state(acc.id, res.state_patch)
            done += 1
        return {"processed": done}
