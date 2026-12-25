# Kanadroute 示例插件：Qoder CN

Qoder 中国版（qoder.com.cn）网关插件。支持 COSY AES/RSA 签名与请求体混淆、严格单次刷新防令牌族吊销、PAT 令牌兑换、多桶积分查询及每日 10:00 自动签到。

独立仓库：[KanadrouteProject/kanadroute-plugin-qoder](https://github.com/KanadrouteProject/kanadroute-plugin-qoder)

本仓库同时作为 [Kanadroute 主仓库](https://github.com/KanadrouteProject/Kanadroute) 的 Git submodule，挂载路径为 `plugins/qoder`。

## 能力概览

- 区域：`cn`
- 认证：OAuth 与 PAT
- 账号导入/导出、额度探测、每日签到
- 插件图标：根目录 `icon.png`（来自 Qoder 官网图标）
- 侧边栏工作区：`Qoder 账号`

## 安装到 Kanadroute

在已安装 Kanadroute 的环境中执行：

```powershell
uv run kanadroute plugin validate .
uv run kanadroute plugin pack . -o dist/qoder-1.0.0.zip
```

以 `Root` 登录控制台 →「插件中心」→「上传插件包 (.zip)」。热加载成功后，左侧 **插件工作区** 会显示本插件菜单，并默认使用 `icon.png`。

主仓库已通过 Git submodule 挂载本仓库到 `plugins/qoder`。克隆主仓库后执行 `git submodule update --init --recursive`，即可作为内置插件加载。

## 使用说明

1. 打开「插件工作区 → Qoder 账号」或「上游账号池」。
2. 通过 OAuth 或 PAT 添加账号。
3. 可在账号行执行「查询多桶额度」「每日签到」「刷新令牌」。
4. 插件默认启用严格单次刷新，避免上游吊销整族令牌。

主项目与开发文档见 [KanadrouteProject/Kanadroute](https://github.com/KanadrouteProject/Kanadroute)。
