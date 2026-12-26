"""Isolated protocol, file replacement and setup checks. No GUI or registry access."""

from contextlib import closing
import hmac
from http.client import HTTPConnection
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from copperpact.agent_server import Conversation, server
from extension.windows_engine import atomic_copy, login_command, session, setup


class DesktopTests(unittest.TestCase):
    def test_discovery_requires_local_file_and_restarts_rotate(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            previous = "invalid"
            for version in ("0.18.0", "1.2.3"):
                with server(Conversation(), port=0, project_root=root / "projects") as http:
                    thread = Thread(target=http.serve_forever, kwargs={"poll_interval": .02})
                    thread.start()
                    try:
                        address = f"127.0.0.1:{http.server_port}"
                        sdk = {"X-CopperPact-Client": "eda", "Origin": "http://" + address}

                        def get(nonce, headers):
                            with closing(HTTPConnection(address, timeout=4)) as connection:
                                connection.request("GET", "/desktop/" + nonce, headers=headers)
                                response = connection.getresponse()
                                return response.status, response.read()

                        self.assertEqual(get("a"*64, sdk)[0], 404)
                        with session(http, root, version):
                            for headers in ({}, dict(sdk, Origin="null"), dict(sdk, Host="invalid"),
                                            {**sdk, "Sec-Fetch-Site": "same-origin"}):
                                self.assertEqual(get("a"*64, headers)[0], 403)
                            self.assertEqual(get("bad", sdk)[0], 404)
                            for nonce in ("a"*64, "7"*64):
                                status, raw = get(nonce, sdk)
                                self.assertEqual(status, 200)
                                self.assertNotIn(http.key.encode(), raw)
                                info = json.loads(raw)
                                self.assertEqual(info["version"], version)
                                token = json.loads(Path(info["file"]).read_text("ascii"))
                                self.assertEqual(token["key"], http.key)
                                self.assertNotEqual(token["key"], previous)
                                msg = f"CopperPact/{version}/{nonce}".encode()
                                expected = hmac.new(http.key.encode(), msg, "sha256").hexdigest()
                                self.assertEqual(info["proof"], expected)
                            with closing(HTTPConnection(address, timeout=4)) as conn:
                                conn.request("POST", "/state", b"{}", {"Authorization":"Bearer "+previous})
                                self.assertEqual(conn.getresponse().status, 401)
                            previous = http.key
                        self.assertFalse((root / "session.json").exists())
                    finally:
                        http.shutdown()
                        thread.join()

    def test_install_copy_is_local_and_atomic(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "app file.exe"
            self.assertEqual(login_command(target), f'"{target}" --serve')
            source = root / "source"
            source.write_bytes(b"initial")
            atomic_copy(source, target)
            atomic_copy(target, target)
            source.write_bytes(b"changed")
            with patch("extension.windows_engine.shutil.copyfile"):
                with self.assertRaises(OSError):
                    atomic_copy(source, target)
            self.assertEqual(target.read_bytes(), b"initial")
            self.assertEqual(set(root.iterdir()), {source, target})
            atomic_copy(source, target)
            self.assertEqual(target.read_bytes(), b"changed")

    def test_setup_waits_for_confirmation_and_can_disable_login(self):
        buttons = {}
        ttk = MagicMock()
        ttk.Button.side_effect = lambda *args, text, command: buttons.setdefault(text, MagicMock(side_effect=command))
        tk = SimpleNamespace(Tk=MagicMock(), ttk=ttk, messagebox=MagicMock(), BooleanVar=MagicMock())
        with TemporaryDirectory() as directory, patch.dict("sys.modules", tkinter=tk), \
                patch("extension.windows_engine.login_setting", return_value="") as login, \
                patch("extension.windows_engine.subprocess.Popen") as launch:
            home = Path(directory) / "private"
            source = Path(directory) / "setup"
            source.write_bytes(b"inert")
            target = home / "CopperPact-1.2.3.exe"
            setup(home, "1.2.3", source)
            buttons["取消"]()
            self.assertFalse(home.exists())
            launch.assert_not_called()
            login.assert_called_once_with(target)
            tk.BooleanVar.return_value.get.return_value = True
            setup(home, "1.2.3", source)
            buttons["安装并启动"]()
            self.assertEqual(target.read_bytes(), b"inert")
            login.assert_called_with(target, True)
            launch.assert_called_once()
            self.assertEqual(launch.call_args.args[0], [str(target), "--serve"])
            self.assertEqual(launch.call_args.kwargs["env"]["PYINSTALLER_RESET_ENVIRONMENT"], "1")
            tk.BooleanVar.return_value.get.return_value = False
            login.return_value = login_command(target)
            setup(home, "1.2.3", source)
            buttons["仅保存设置"]()
            login.assert_called_with(target, False)
            launch.assert_called_once()
