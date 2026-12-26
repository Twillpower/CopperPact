# CopperPact 版本记录

当前为开发预览。反馈时请附 `git rev-parse --short HEAD` 的结果。

## 设计助手扩展 0.18.0 · Windows 本机引擎

- 增加[首次安装、随登录启动和自动连接](docs/windows-engine.md)。保留手动配对和源码启动方式。
- Windows 配套扩展支持离线提取或下载同版本安装程序，保存前核验文件大小、摘要和签名。
- 安装版使用独立工作区，重启后更换会话凭据。重新连接只读取状态。

## 设计助手扩展 0.15.0 · 项目与分步审核

- 配对后选择项目。分开保存需求、依据、原则、问题、核验和历次对话。可更正记录，在新对话中按需沿用。
- 追问可点选或自填，发送前可编辑。原理图绘制清单展示器件、网络和逐脚连接。
- 默认在独立的专业版图页分步审核，显示已完成的操作和下一步。连续绘制单独确认，失联后暂停。可在[项目文档](docs/project-dialog.md)接续受支持的本机核验版。
- 请同时更新本机引擎与扩展。PCB 仍须单独预览和确认。

## 0.2.0.dev2 · 通用需求、方案和单页改版

- 提供项目级需求记录、约束核对、模块组合和方案比较。旧版用法见[迁移说明](docs/r0.md)。
- 增加通用原理图预览、符号几何排版和多端布线。重开时独立核对端点、物理脚、封装与 DRC。
- 手改对象、锁定范围、导线与标注参与局部改版检查。保存后核对范围外记录并检查预览文件完整性。
- 修复 Windows 工作目录使用短名时无法读取、复制和复核单页工程的问题。详见[路径回归](docs/windows-archive.md)。

## 0.1.0 · 历史版本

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
