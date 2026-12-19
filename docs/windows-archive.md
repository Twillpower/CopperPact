# Windows 临时目录中的存档回归

## 单页工程路径回归

在 [dbda5cb 的自动测试](https://github.com/Twillpower/CopperPact/actions/runs/50440761893)中，Ubuntu 两组通过，两组 Windows 各有 8 项错误和 2 项失败。临时工作目录使用 8.3 短名时，读取工程比较了未展开的目录和完整目录。创建副本也会误报 `runs` 被重定向。可在支持短名的临时工作目录下创建单页工程替身，分别传相对路径、短名绝对路径和完整绝对路径重现。

只展开工作目录本身。在其下新建独立目录、读取或复制同一工程时必须得到一致的源摘要。拒绝重定向的 `runs`、替换过的工程目录和越出本地范围的路径。在仓库根目录运行以下离线回归，预期退出 0。

```powershell
python -B -X utf8 -S -m unittest tests.test_workspace tests.test_recovery tests.test_batch_moves tests.test_revision tests.test_library -q
```

本地在普通目录和使用真实 8.3 短名的临时目录分别通过 34 项专项验证。相对路径、短名绝对路径和完整路径读取同一工程，独立副本摘要与原件一致。对重定向目录的回归不依赖建立系统链接的权限。

## 历史存档问题

> 复跑下文请使用 [b41940b 源码](https://github.com/Twillpower/CopperPact/tree/b41940b)或文中指定的提交。当前用法见[首次体验](try.md)。

[首推工作流](https://github.com/Twillpower/CopperPact/actions/runs/50338015121) 对应 fdd64f7，Ubuntu 两组通过。Windows 的 Python 3.11 和 3.14 均在 test_real_cli_roundtrip 和 test_reply_and_archive 返回 4，分别应返回 0 和 3。二者均会在临时目录执行 wish --save。公开仓库重新克隆后，常规本机路径下 79 项通过。

## 复现首版失败

用 PowerShell 7 从首版仓库根目录执行。需要 Windows 文件系统提供 8.3 短路径。可从单独的 git clone 检出 fdd64f7。以下命令只改测试子进程的临时目录，自动回收新建目录，无需修改系统设置或登录模型。

```powershell
@'
import contextlib, ctypes, os, tempfile
from pathlib import Path
from copperpact.records import save
with tempfile.TemporaryDirectory(prefix="CopperPact archive ") as work:
    buf = ctypes.create_unicode_buffer(32768)
    count = ctypes.windll.kernel32.GetShortPathNameW(work, buf, len(buf))
    if not 0 < count < len(buf):
        raise OSError("short path unavailable")
    with contextlib.chdir(buf.value):
        print("alias", Path.cwd() != Path.cwd().resolve(strict=True))
        print(save({"schema": "copperpact.requirements.v1"}))
'@ | python -B -X utf8 -S -
$LASTEXITCODE
```

实测 alias True 后抛出 unexpected output root，退出 1。若系统未提供不同的短路径，alias 为 False，这一实验无法触发差异。继续用相同条件复跑两个原测试。

```powershell
@'
import ctypes, os, subprocess, sys, tempfile
with tempfile.TemporaryDirectory(prefix="CopperPact archive ") as work:
    buf = ctypes.create_unicode_buffer(32768)
    count = ctypes.windll.kernel32.GetShortPathNameW(work, buf, len(buf))
    if not 0 < count < len(buf):
        raise OSError("short path unavailable")
    env = dict(os.environ, TMP=buf.value, TEMP=buf.value, TMPDIR=buf.value)
    cases = ["tests.test_design.DesignTests.test_real_cli_roundtrip",
             "tests.test_wish.WishTests.test_reply_and_archive"]
    result = subprocess.run([sys.executable, "-B", "-X", "utf8", "-S",
                             "-m", "unittest", "-v", *cases], env=env)
    sys.exit(result.returncode)
'@ | python -B -X utf8 -S -
$LASTEXITCODE
```

在 Python 3.14.6 复现相同两项失败，退出 1。首版将解析后的 runs 路径与未经解析的工作目录拼接结果比较，父目录有路径别名时会误报。CI 失败日志未输出其临时目录全名，短路径是本机可验证的触发条件。

## 修复要求

比较时独立解析工作目录和实际输出目录，再核对 runs 位于前者的直接子目录。保留符号链接和重定向检查，继续返回原有相对路径。每次存档必须新建目录，不覆盖历史文件。追加两个跨平台回归，分别覆盖等价父路径和 runs 解析到别处。首版两条实验应改为退出 0，两项原测试保持原判据。

```powershell
python -B -X utf8 -S -m unittest tests.test_records -v
python -B -X utf8 -S -m unittest discover -s tests
python -B -X utf8 -S -m tools.preview
```

开发记录分两步，本地提交前执行差异检查，读者仅需复跑上面的实验。

```powershell
git add -- docs/windows-archive.md
git diff --cached --check
git commit -m 'docs: reproduce Windows archive failures with a short temporary path' -- docs/windows-archive.md
```

## 本机结果

修复前新增的父目录别名测试失败，重定向测试通过。修复后在 Windows、Python 3.14.6 下，短路径实验返回相对文件名，原两个用例和新增两个用例均通过。全套 81 项通过，离线演示退出 0。保留原始失败记录，托管环境结果按新提交的 Actions 记录核对。

开发提交记录，暂存后执行 P0 的差异检查，复跑不需要重复提交。

```powershell
git add -- copperpact/records.py tests/test_records.py docs/windows-archive.md
git commit -m 'fix: normalize the archive parent while rejecting redirected output' -- copperpact/records.py tests/test_records.py docs/windows-archive.md
```
