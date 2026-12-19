"""G01/G02: test the instrumented offline process, including a failing control."""

from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]

PROBE = """
import contextlib, io, json, os, sys
from pathlib import Path

root = Path.cwd()
def guard(event, args):
    if event in ('subprocess.Popen', 'os.system', 'socket.connect', 'socket.getaddrinfo'):
        raise RuntimeError('unexpected external action')
    if event in ('open', 'os.listdir', 'os.scandir') and isinstance(args[0], (str, bytes)):
        path = Path(os.fsdecode(args[0])).absolute()
        if path.is_relative_to(root):
            rel = path.relative_to(root)
            if rel.parts and rel.parts[0] != 'copperpact':
                raise RuntimeError('unexpected asset: ' + str(rel))
    if event == 'import' and args[0].split('.')[0] in ('tests', 'examples', 'regression', 'hardware'):
        raise RuntimeError('unexpected import')

sys.addaudithook(guard)
from copperpact.cli import main
try:
    with contextlib.redirect_stdout(io.StringIO()):
        main(['--help'])
except SystemExit as exc:
    assert exc.code == 0
assert main(['wish', 'USB 转 RS485', '--project', 'demo', '--json']) == 3
assert main(['wish', '24V 输入，5V 输出，持续供电 2A', '--project', 'next', '--json']) == 0
from copperpact.planning import plan
record = plan({"schema":"copperpact.planning.v1","request":{"schema":"copperpact.request.v2","project_id":"serial","name":"接口评审","turns":["已有 UART 转 RS485，外部供电，两线半双工，无隔离，250 kbps，硬件方向控制，外部终端电阻"]},"parameters":{"mv":3300,"logic_mv":3300,"available_ma":150,"allocations_ma":{"line":80},"resources":{"tx":"TX1","rx":"RX1","enable":"DIR1"}}})
assert record['status'] == 'review_required'
print(json.dumps(record, sort_keys=True))
assert 'copperpact.library' not in sys.modules
assert 'copperpact.codex' not in sys.modules and 'copperpact.eda' not in sys.modules
"""


class IsolationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.clean = self.tmp / "clean"
        shutil.copytree(ROOT / "copperpact", self.clean / "copperpact",
                        ignore=shutil.ignore_patterns("__pycache__"))

    def probe(self, directory):
        return subprocess.run([sys.executable, "-B", "-X", "utf8", "-S", "-E", "-c", PROBE],
                              cwd=directory, capture_output=True, encoding="utf8", timeout=20)

    def test_clean_matches_full(self):
        full = self.tmp / "full"
        for name in ("copperpact", "examples", "hardware", "regression", "tests"):
            if (ROOT / name).exists():
                shutil.copytree(ROOT / name, full / name, ignore=shutil.ignore_patterns("__pycache__"))
        first, second = self.probe(full), self.probe(self.clean)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(first.stdout, second.stdout)
        self.assertIn("10000000", first.stdout)

    def test_detect_reintroduced_dependency(self):
        with (self.clean / "copperpact" / "__init__.py").open("a", encoding="utf8") as init:
            init.write("\nopen('examples/surprise.txt')\n")
        result = self.probe(self.clean)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unexpected asset", result.stderr)

    def test_no_embedded_old_defaults(self):
        for source in (self.clean / "copperpact").glob("*.py"):
            text = source.read_text(encoding="utf8")
            self.assertNotRegex(text, r"(?i)loadlab|bench\.json|examples[/\\]|hardware[/\\]|30\s*W\b")
