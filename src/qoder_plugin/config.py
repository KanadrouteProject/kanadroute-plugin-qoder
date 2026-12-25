"""Qoder CN config model."""

from __future__ import annotations

from pydantic import BaseModel, Field


class QoderConfig(BaseModel):
    auto_mark_quota: bool = Field(
        default=False,
        description="默认关闭，防止通用点数归零时误跳过仍拥有专属资源包的账号",
    )
    auto_mark_auth: bool = Field(default=True, description="鉴权失败时自动标记需重登")
    dispatch_mode: str = Field(default="round_robin", description="round_robin | failover")
    auto_checkin: bool = Field(default=True, description="启用每日 10:00 窗口自动签到")
    checkin_time: str = Field(default="10:05", description="每日签到时间 HH:MM (Asia/Shanghai)")
    free_models: list[str] = Field(
        default_factory=lambda: ["*dfmodel*", "*qfmodel*", "*lite*", "*deepseek-v4.1-flash*", "*qwen3.8-flash*"],
        description="零成本免费模型通配符（允许已耗尽通用额度的账号继续提供服务）",
    )
