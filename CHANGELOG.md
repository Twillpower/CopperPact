# CopperPact 版本记录

当前为开发预览。CLI 的 `0.1.0` 表示程序版本，同一版本下可以有多次更新。下表按北京时间和可检出的 Git 提交记录变化。反馈时请附 `git rev-parse --short HEAD` 的结果。

| 可复现版本 | 适合谁 | 验证情况 |
|---|---|---|
| [1cfb18a](https://github.com/Twillpower/CopperPact/tree/1cfb18a2dc4b6de60687efd385f14b9aadaccb58) | 想运行离线示例或保存记录的用户 | [四组 CI 全部通过](https://github.com/Twillpower/CopperPact/actions/runs/50338932713) |
| [fdd64f7](https://github.com/Twillpower/CopperPact/tree/fdd64f7c72627e824af02ac76a96bab9402f07fe) | 想对照首次公开的六区原理图与原始行为的用户 | [两组 Windows 任务失败](https://github.com/Twillpower/CopperPact/actions/runs/50338015121) |

## 2026-12-19 · Windows 存档修复 · 1cfb18a

- 修复使用 Windows 短路径作为工作目录时，`wish --save` 可能误报目录权限错误的问题。仍会拒绝重定向到别处的输出目录。
- 新增父目录别名与意外重定向两项测试。Windows 和 Ubuntu 的 Python 3.11、3.14 四组环境各通过 81 项测试及离线回放。
- 遇到过存档退出 4 的用户可在独立副本复试。[复现与测试](docs/windows-archive.md) · [查看差异](https://github.com/Twillpower/CopperPact/compare/fdd64f7...1cfb18a)

## 2026-12-19 · 首个公开预览 · fdd64f7

- 使用 Codex 澄清需求，或离线重放固定提案。T15 对超出 30 W 功率上限的工作点给出差额并拒绝变更。
- 提供 LoadLab 30 电路草案、[六区原理图](docs/layout.md)与[可编辑连接表](hardware/loadlab30/connections.json)。嘉立创 EDA 重开样例后核对 21 件、55 脚、16 网。用对调 U1.5 与 U1.6 的[反例](docs/p4.md)验证独立检查。
- 已知问题为部分 Windows 路径下存档失败，后续修复见上。

## 验证范围

以上快照只覆盖列出的例子。离线回放不能证明实际器件、电路稳定性和保护动作已验证。设计仍待审查，禁止据此投板或上电。详见[目标验收表](docs/acceptance.md)。
