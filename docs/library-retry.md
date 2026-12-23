# 本机系统库查询的恢复边界

按[查库验收要求](catalog-retry.md)，只有关键词分页检索和编号查详情两段固定只读脚本可以补试，每次请求限一次。用户授权、模型请求、工程生命周期、普通脚本和会话核验均不在补试范围内。

## 独立判据

1. 以模拟 CLI 记录的实参和次数为准。正常顺序是一次会话核验、一次查询。无结果的合法检索页也到此为止。
2. 只有查询进程超时且未收到任何输出，或系统明确报告超时、连接重置、中断、管道断开，才可再核验一次会话。两次调用必须使用相同的可执行文件、工作目录、工程路径、会话、显示模式、脚本和已序列化参数。会话仍须属于本次 CLI，且未交接。任何核验失败即停。
3. 权限问题、连接被拒、未知异常、超时已带输出、非零退出、错误信封、损坏的 JSON、查询返回形状或详情编号与顺序不符均不得补试。补试失败即保留失败。单次调用沿用原 CLI 等待上限，第二次超时不再延长。
4. 项目实例的 `catalog_retries` 只累计重新核验后实际发起的额外查询次数。诊断不得包含路径、会话值、命令行、参数、错误原文或响应正文。查库报告的字段和摘要算法保持原样。

## 离线复核

在仓库根目录用 Python 3.11 或更高版本运行。测试以替身记录命令，无需安装 EDA、联网或调用模型。

```powershell
python -B -X utf8 -S -m unittest tests.test_library_retry -v
python -B -X utf8 -S -m unittest tests.test_library tests.test_gates tests.test_regulator tests.test_symbol_input -q
```

预期均为 `OK`，退出码 0。实测查询恢复 9 项、相关回归 38 项通过，退出码均为 0。旧实现遇到首次读取超时立即报错，新增用例在修改前失败。修改后，模拟的完整查库记录中仅出现一次打开和一次关闭，且第二次查询的脚本和参数逐字相同。

以下 PowerShell 命令单独加载必要模块，不将工作目录或示例加入导入路径。实测同样通过 9 项，退出码 0。

```powershell
@'
from pathlib import Path
import sys, types, unittest
def load(name, file):
    mod = types.ModuleType(name)
    sys.modules[name] = mod
    exec(compile(Path(file).read_text(encoding="utf8"), file, "exec"), mod.__dict__)
    return mod
pkg = load("copperpact", "copperpact/__init__.py")
pkg.__path__ = []
pkg.contract = load("copperpact.contract", "copperpact/contract.py")
pkg.library = load("copperpact.library", "copperpact/library.py")
tests = load("test_library_retry", "tests/test_library_retry.py")
run = unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromModule(tests))
raise SystemExit(not run.wasSuccessful())
'@ | python -I -S -B -X utf8 -
```

模拟不能证明真实客户端会返回哪种底层异常。若实际 CLI 仅返回失败状态，应检查会话、权限和连接后按原授权流程重新开始，不得复用旧许可。
