# boss-agent-cli 小红书配图

这套素材基于 2026-12-19 的本地仓库制作（初版按 `boss-agent-cli 4.1.0` 口径），2026-12-23 曾按 `4.2.x` 真源复核更新，使用 Kami 的 Social Cards 模板与 `paper-char` 纸张。文字素材于 2026-12-27 更新至 `4.2.21`；现有 HTML、PDF、PNG 与预览图仍是旧版本产物，重建并逐页复核前不得作为当前素材发布。

## 交付物

- `promotion-material.md`：可复用的推广定位、卖点、证据、短句与旧口径清单。
- `publish-copy.md`：小红书标题、正文、话题与发布提醒。
- `content.json`：Kami 内容 IR，已通过 `--check-content` 校验。
- `boss-agent-cli-xiaohongshu.html`：Kami 填好的 HTML 源文件，中文使用 TsangerJinKai02；当前为本地未跟踪构建产物，重建前不得发布。
- `boss-agent-cli-xiaohongshu.pdf`：8 页 PDF；当前为本地未跟踪构建产物，重建前不得发布。
- `boss-agent-cli-xiaohongshu-visual/page-01.png` 至 `page-08.png`：1242×1660 的历史逐页 PNG，包含旧版本与旧计数，不可直接上传。
- `preview.jpg`：8 张卡片的 4×2 总览图，便于快速检查整套节奏。
- `assets/kaku-schema-cover.png`、`assets/kaku-schema-shot.png`：从本机 `Kaku.app` 捕获的真实终端截图裁切。

## 构建与验证

```bash
python3 ~/.agents/skills/kami/scripts/build.py \
  --deliver boss-agent-cli-xiaohongshu.html content.json
```

历史构建结果为 `READY: 0 errors, 0 warnings, 0 data gap(s) to report`。该结果只对应当前已过时的图文产物，不能作为新版发布前验收。

`preview.jpg` 由 `boss-agent-cli-xiaohongshu-visual/page-*.png` 按 4×2 合成；重建页面图后需同步更新总览图。全部版本、数量、平台与能力陈述更新后，需重建 HTML、PDF、PNG、预览图并逐页目视检查。

## 事实口径

- 文字对应源码版本 `4.2.21`，发布素材前须核对 GitHub Releases 与 PyPI 的公开版本。
- 平台：仅注册 `zhipin`（BOSS 直聘）
- 命令：39 个顶层命令、16 个一级招聘者子命令
- MCP：92 个工具
- 信封：七键 JSON，4.2.x 使用信封 2.0
- 运行要求：Python ≥ 3.11
- 页面底色：`paper-char`；中文主字体：TsangerJinKai02（W04 / W05）
