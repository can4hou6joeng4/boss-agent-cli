# 推广素材目录（内部草稿）

本目录存放项目对外推广与投稿的**内部草稿和记录**，供维护者在仓库内审阅、打磨措辞与核对事实。它不是对外发布的授权，也不代表任何内容已经或应当发送出去。

## 文件说明

- `promotion-pack.md` — 可审阅的推广素材包：中文 / 英文项目简介、面向 awesome-list 与开源仓库的短 / 中 / 长三种介绍模板，以及每条模板的「发送前需人工确认」检查项。
- `awesome-submissions.md` — 历史投稿记录与模板（含历史快照说明，计数以 `boss schema` 为准）。
- `zh-launch-story.md` / `en-launch-story.md` — 中文 / 英文发布博客草稿。
- `promotion-article.md` — 中文推广长文草稿。
- `xiaohongshu/` — 小红书配图素材草稿（Kami Social Cards 8 卡 + PDF/PNG + 发布文案）。**内部草稿、未发布**：发布到小红书或任何外部平台前需用户逐次授权；版本口径以 README release badge / GitHub Releases 为准。

## 授权边界（必须遵守）

- **任何对外动作都需要用户逐次授权。** issue、PR、邮件、社区发帖、私信等，每一次都要单独获得用户明确同意；本目录内容的存在不构成发送授权。
- 素材只写可验证事实；命令 / 工具 / 测试计数以 `boss schema` 和实测为准，提交前重新核对。
- 不得包含或外发真实用户数据、邮箱、token、cookie、手机号、微信号或内部 / 私有链接。
- 不得声称自动投递、自动沟通、风控绕过或未经验证的覆盖率 / traction。
- 默认动作是「保留在仓库内审阅」，删除任何「默认可以发送」的假设。

## 维护提示

- 能力计数写在对外 Markdown 时，会由 `tests/test_agent_docs.py::test_docs_capability_counts_match_runtime_source` 与运行时真源比对；改数字前先确认 `boss schema` 的实际值。
- 本目录在 `tests/test_open_source_docs.py` 的部分扫描中被排除；但对外发送前仍应按目标渠道的规则另行检查格式与链接。
