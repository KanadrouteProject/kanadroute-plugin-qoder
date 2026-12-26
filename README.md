# Kanadroute 示例插件：QoderCN

QoderCN（qoder.cn）网关插件。对齐本机 `qodercn` CLI 的设备登录与模型目录，支持 COSY 签名、严格单次刷新、PAT 兑换、积分计费说明及每日签到一次。

## 能力概览

- 区域：`cn`
- 认证：CLI 设备登录与 PAT
- 模型目录读取 CLI 同源字段：`max_input_tokens`、`context_config`、`thinking_config`/`efforts`、`price_factor`
- 支持改上下文的模型默认拉到最大窗口；请求 `max` 思考强度时映射到该模型支持的最高档
- 插件图标：根目录 `icon.png`
- 侧边栏工作区：`QoderCN 账号`

## 使用说明

1. 打开「插件工作区 → QoderCN 账号」或「上游账号池」。
2. 通过 CLI OAuth 或 PAT 添加账号。
3. 可在账号行执行「查询多桶额度」「每日签到」「刷新令牌」。
4. 每日签到每个窗口只尝试一次，失败或结果不明时不会自动重试领取。

## 开源协议

本插件采用 **MIT License** 开源，详见 [LICENSE](LICENSE)。
