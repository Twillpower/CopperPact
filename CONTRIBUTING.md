# 参与 CopperPact

欢迎带着一个具体问题来。可以改一句难懂的提示，提供一个边界条件，或用自己的环境验证已有修复。只试用也有帮助。

## 选择反馈入口

先在 [Issues](https://github.com/Twillpower/CopperPact/issues) 搜索相同命令、退出码或位号。已有人报告时，在原讨论里补充版本和差异。

| 情况 | 建议说明 |
|---|---|
| [分享试用体验](https://github.com/Twillpower/CopperPact/issues/new?template=01-trial.yml) | 运行到哪一步、是否符合预期、哪一句提示最有帮助或容易误解 |
| [报告可复现问题](https://github.com/Twillpower/CopperPact/issues/new?template=02-bug.yml) | 同一输入下预期与实际的差异。涉及时序、错网或原工程变化时优先说明影响范围 |
| [提出功能建议](https://github.com/Twillpower/CopperPact/issues/new?template=03-feature.yml) | 当前做法、希望输入的愿望、应保持不变的内容，以及一个必须拒绝的情形 |

公开反馈请用合成输入替换真实项目。删掉密钥、姓名、绝对路径、客户标识及原始会话。请勿粘贴完整工程、运行目录或无再分发权的资料。遇到可能损坏工程的行为，停止写入，保留现场，用新建的最小样本复现。涉及敏感信息时只公开脱敏后的现象。

## 提交一个改进

1. 阅读[协作约定](AGENTS.md)、[设计边界](docs/design.md)和[目标验收表](docs/acceptance.md)。先写下输入、期望结果、不能改变的对象和失败行为。范围较大的变更建议先开 Issue 讨论。
2. 在 GitHub Fork 仓库。若已在自己的 Fork 本地副本中，先确认工作区干净，再为本次改动创建分支。以下示例使用 PowerShell 7 和 Python 3.11+。

```powershell
git status --short --branch
git switch -c codex/power-boundary
python -B -X utf8 -S -m unittest discover -s tests
python -B -X utf8 -S -m unittest regression.test_drawings
node regression/move_adapter.mjs
```

3. 先补一个能在旧版本上触发问题的测试，再做最小修改。例如检验功率上限，要独立手算限值、刚好达到限值和略超限的结果。不要用生成器输出作为它自己的期望值。文档修改请按文字实际执行示例。
4. 重跑上面两条 Python 命令并检查 `git diff --check`。按文件名暂存，审阅 `git diff --cached` 和 `git diff --cached --check`。将分支推送到自己的 Fork，向 CopperPact 的 main 提交 PR。
5. PR 写清关联 Issue、测试环境、复现命令、修复前后差异和未覆盖的风险。可附脱敏截图。修复合入后欢迎在原讨论补上复验版本与结果。

### 验证的范围

- 常规离线命令不调用外部模型。涉及真实模型时列出厂商、模型、宿主、输入范围与实测次数，不用上传对话。请标明离线回放、模拟和真实运行。
- 涉及 EDA 时交代软件版本、最小公开输入、器件和网络变化、重开回读及 DRC。始终使用独立副本，保护人工修改和锁定对象。当前案例禁止据此投板或上电。
- 第三方代码与素材应注明原作者、源地址、许可和改动，确认可再分发。见[分项授权](LICENSING.md)及[社区开发计划](docs/community.md)。
