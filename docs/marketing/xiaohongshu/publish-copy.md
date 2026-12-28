# 小红书发布文案

## 标题

把求职 CLI 接进 AI Agent

## 正文

找工作，不想只是不停刷职位。

双休、五险一金、城市、岗位方向，把期待写成条件。

boss-agent-cli 是面向真人与 AI Agent 的开源招聘 CLI（版本以 GitHub Releases 为准），目前支持 BOSS 直聘。

✅ 福利真实匹配：先看标签，缺失时补查职位描述，AND 条件全部命中才保留

✅ 双角色工作流：求职者与招聘者共用同一套能力

✅ Agent 可直接接入：39 个顶层命令、16 个一级招聘者子命令、92 个 MCP 工具，机器模式输出七键 JSON 信封（文档直出格式除外）

✅ 长流程有边界：timeout / retry / 预算 / checkpoint / stop；命中风控立即停止并保存断点

✅ 本地优先：状态在 ~/.boss-agent/，登录态机器绑定加密，不引入运行时遥测

开源 MIT，要求 Python ≥ 3.11：

```bash
uv tool install boss-agent-cli
```

先跑只读能力自检，无需登录，也不会请求招聘平台：

```bash
boss schema --format native
```

MCP 接入：

```bash
uvx --from "boss-agent-cli[mcp]" boss-mcp
```

GitHub：https://github.com/can4hou6joeng4/boss-agent-cli

文档：https://github.com/can4hou6joeng4/boss-agent-cli/blob/master/docs/getting-started.md

登录在 BOSS 直聘官方页面完成；工具只执行你明确授权的 workflow。

重复交给工具，选择留给你。

## 话题

#开源项目 #AI工具 #求职 #程序员 #Agent #CLI

## 发布提醒

- 标题和封面标题保持逐字一致：`把求职 CLI 接进 AI Agent`。
- 现有 `boss-agent-cli-xiaohongshu-visual/page-01.png` 至 `page-08.png` 仍是旧版本产物；必须先用当前文案重建 HTML、PDF、PNG 与预览图并逐页目视复核后，才可按相同顺序发布。
- 不把历史宣传片里的 77 个 MCP 工具、Python 3.10+、34 个命令或多平台支持写进正文。
- 本项目当前唯一注册平台是 BOSS 直聘（`zhipin`）；不要暗示已支持其他平台。
- 只读自检不需要登录；涉及平台操作时，登录与扫码由用户在官方页面完成。
