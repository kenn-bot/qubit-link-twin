# QLTwin v0.3.0 开发交接（2026-12-27）

本记录用于接续 v0.3.0 开发；如后续的 CI、发布或验证有变化，以 GitHub 实际状态为准。

## 已完成发布 · 2026-12-27

[主分支检查](https://github.com/kenn-bot/qubit-link-twin/actions/runs/52079781157)与[版本标签检查](https://github.com/kenn-bot/qubit-link-twin/actions/runs/52087905971)均已通过。[v0.3.0 正式版](https://github.com/kenn-bot/qubit-link-twin/releases/tag/v0.3.0)来自 `d90d434`，Windows ZIP 和离线 HTML 的 GitHub 文件摘要与下文一致。[双语演示](https://kenn-bot.github.io/qubit-link-twin/)已上线并设为仓库主页。以下保留交接时的记录。实物验证仍待现场完成。

## 本轮接续
- 保留之前 Codex 已完成但未提交的台架联动、S 参数文件分析、双语网页和 Windows 打包改动；未连接真实仪器。
- 保留 GitHub 已有的 Node 24 CI 升级（checkout v5、setup-python v6、upload-artifact v6），并把新增网页测试的 setup-node 升到 v5。
- 新增 `scripts/check_lab_artifact.py`：在临时目录重新生成纯合成示例，逐字节比较已提交的示例 JS 和 S2P，验证单文件 HTML 的 SHA-256。新增 CI 步骤和离线 HTML 产物上传。

## 本机重新验证
- 316 项 Python 测试和 6 项 Node 网页测试全部通过。
- 已重新生成合成示例并确认与原始文件完全一致。
- v0.3.0 Windows ZIP 校验值：
  `1ef1c3ee1372ac941f0e2d8a33a7a044d7a317d2bc46e59a4dd3254d85cddff2`
- ZIP 内 41 个 Python 包源文件与工作区逐字节一致，内置离线网页一致；完整解压后运行 `QLTwin.exe --smoke-test` 退出码 0。
- 离线 HTML 校验值：`588baf66516064fdc0ec80a98c00dd1c9410694e4ca87a89c550df319324ba93`。

## 交接时的待办与边界
- GitHub Actions 的 4 组 Python 复现与网页任务须在新提交上全部验收后合入 main。
- GitHub Pages 上线、v0.3.0 Release 和对应 ZIP/HTML 与校验文件上传尚需实际发布并检查链接；不要把旧 v0.2.0 下载当作 v0.3.0。
- 真实台架尚未进行现场验收，不能把模拟、回放或本机 TCP 替身测试当成实机验证。仅在明确批准的台架上按操作说明完成验收。
- 接力时先检查 `git status` 与远程 HEAD。保留当前未提交源文件；不要强制推送、覆盖工作区、或重复新增同一批改动。

## 接力分支 CI 验收
- [55 文件的 v0.3.0 接力提交](https://github.com/kenn-bot/qubit-link-twin/commit/495108e64734d8d9d2748e09c32e084c02b7efe6) 已在 [5 组 CI](https://github.com/kenn-bot/qubit-link-twin/actions/runs/52079348163) 上全部通过：4 组 Python 各 316 项，网页 6 项，离线 HTML 复现及校验一致。
- 修复英文 README 中缺失的台架说明链接，增加英文安全与验证范围说明；中英文首页明确区分 v0.3.0 源码、待发布安装包与已验证的 CI 离线 HTML。
