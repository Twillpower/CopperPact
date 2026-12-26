# Windows 本机引擎与免输码连接

目标是使用当前账户安装一次，之后从「铜契 → 打开设计助手」进入项目。扩展使用专业版的 [文件接口](https://prodocs.lceda.cn/cn/api/reference/pro-api.sys_filesystem.html) 与 [请求接口](https://prodocs.lceda.cn/cn/api/reference/pro-api.sys_clienturl.html)。启动进程由用户和 Windows 完成。插件不会执行下载内容。

## 首次使用

1. 在 Windows x64 专业版中导入匹配的扩展，核对来源并允许外部交互。请先结束旧引擎，避免端口冲突。不要在有任务执行时关闭旧引擎。
2. 打开助手。找不到引擎时，可保存配套安装程序。离线包使用扩展内的安装文件，联网包从指定版本的 GitHub Release 下载。长度、SHA-256 和 RSA 签名都通过才允许保存。下载失败时可以直接使用同一次构建提供的本地安装程序。勿运行来源不明的文件。
3. 双击安装程序，确认安装和是否随当前用户登录启动。安装完成立即启动。助手通过本机回环接口与本账户的临时会话文件验证引擎。插件无法读取文件时可以手动配对。每次重启都更换凭据，禁止分享会话文件。
4. 引擎使用独立工作区 `%LOCALAPPDATA%\CopperPact\workspace`，不搬迁原有项目。通过本机 Codex CLI 使用已有登录，每个进程最多三次请求，默认本地规则。安装、配对和重连均不会发送模型请求或修改 EDA 工程。实际绘制、重开与导出仍需单独验收。

## 验收约束

新旧引擎占用同一端口时不得终止其他进程。凭据、路径或版本异常时不自动提交。连接失败只能重读状态，不重放写入。验证更换输入、伪造服务、失效凭据、下载截断与篡改、用户取消、权限拒绝和手工降级路径。模拟 SDK 与本机隔离测试不能代替真实安装、登录重启及专业版权限检查。

## 运行边界与恢复

- 离线版在首次连接失败后校验内附的安装程序。联网版此时会自动尝试从固定的 GitHub 仓库下载该版本文件。只需安装一个扩展。若客户端限制大文件，可先用独立安装程序启动，再导入小体积的联网版。引擎版本和扩展版本必须一致。没有发布对应文件时远程下载会失败。
- 本机账户是信任边界。助手通过桌面接口读取当前账户默认的本地应用数据目录下的会话文件。HMAC-SHA256 随机挑战验证对端持有本次凭据，普通网页和源码模式没有自动配对入口。具有同账户文件读取权限的程序或其他扩展也可能访问凭据，请只授权可信扩展。客户端外部交互权限、Web Crypto 或目录不符合预期时，可重新打开配套安装程序，选择「查看配对码」，在插件里展开「手动配对」。不要在问题报告中附带配对码。
- 安装完毕后若插件仍在等待，点「重新检测」。从旧版迁移时先结束旧任务并关闭启动窗口。要关闭登录自启，请再次打开安装程序，取消勾选并点「仅保存设置」。这不会中断正在运行的任务。完成任务后注销 Windows 即可停止该进程。卸载时先取消自启，退出进程后只移除对应版本程序，保留工作区。更换版本前做好项目备份。
- 选用外部工具时仍需在当前用户 PATH 内提供相应程序，包括专业版、Codex CLI、部分 PCB 功能使用的 Node.js 及仿真使用的 ngspice。读取相关原厂 PDF 仍需带 PyMuPDF 的 Python。工作区和旧脚本相互独立，已有项目列表不会自动迁移。

## 构建与复查

在仓库根目录用 Windows x64、PowerShell、Python 3.14（含 Tk）、Node.js 24 执行。构建和测试不会运行产生的安装程序。已有隔离构建依赖时跳过第一行。

```powershell
python -m pip install --target .local/build-tools pyinstaller==6.22.3
$env:PYTHONPATH=(Resolve-Path '.local/build-tools').Path
python -B -X utf8 extension/windows_build.py
python -B -X utf8 -S regression/windows_package.py
python -B -X utf8 -S -m unittest tests.test_desktop_engine -q
python -B -X utf8 -S -m unittest discover -s tests -q
python -B -X utf8 -m unittest regression.test_install -q
node regression/board_dialog.mjs
node regression/project_dialog.mjs
node regression/extension_panel.mjs
```

构建应打印 `dist/CopperPact-Setup-0.18.0-win-x64.exe`、`dist/offline/copperpact_v0.18.0.eext`、`dist/online/copperpact_v0.18.0.eext` 和三个 SHA-256。每次构建用临时 RSA-3072 密钥对程序签名，只把公钥、签名、长度及摘要嵌入扩展。信任起点是本次扩展。重新构建后必须成套替换。该校验不提供 Windows Authenticode 发布者认证。安装程序含当前构建所用的 Python、Tk 和 PyInstaller 许可文件。对外分发前还需核对运行时及其他依赖的许可与签名。

预期各命令退出码为 0。初次开发联调时安装信息占位尚未接入，构建报「安装信息位置不唯一」。接入唯一占位后重新构建通过。归档测试直接读取两份扩展内的脚本，在模拟 SDK 中核对实际安装文件、错误签名、截断、下载失败、路径穿越、伪造服务与自动连接。另以临时目录和随机回环端口验证换码、拒绝旧凭据、会话清理与用户确认。真实 Windows 安装、专业版导入、登录自启和远程下载仍需人工核验。

0.18.0 本地复查通过。构建、两个归档的模拟验证、1135 项单元测试（含 3 项桌面测试）、2 项安装隔离测试及三项界面回归均退出 0。静态核对可执行文件包含运行时、Tk、助手页面与五个脚本资源。未运行安装程序或调用真实模型。
