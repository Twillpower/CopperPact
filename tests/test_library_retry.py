"""Exercise the actual CLI adapter against an in-memory process double."""

import json
from pathlib import Path
import subprocess
import traceback
import unittest
from unittest.mock import patch

from copperpact import library


def reply(value, *, status=0, ok=True):
    return subprocess.CompletedProcess([], status, json.dumps(dict(ok=ok, value=value)).encode())


def timeout(**kwargs):
    return subprocess.TimeoutExpired(["private-command"], 150, **kwargs)


class LibraryRetryTests(unittest.TestCase):
    def setUp(self):
        p = self.project = object.__new__(library.Project)
        p.sid, p.exe = "private-id", "private-cli"
        p.folder = Path.cwd().resolve() / "private-folder"
        p.path = p.folder / "test.eprj3"
        self.owner = dict(sessionId=p.sid, origin="cli", headless=True, path=str(p.path))
        self.session = reply([self.owner])
        self.run = self.enterContext(patch.object(library.subprocess, "run"))

    def commands(self):
        return [call.args[0][1:] for call in self.run.call_args_list]

    def test_transient_search_and_empty_page(self):
        for failure in (timeout(), TimeoutError(), ConnectionResetError(),
                        ConnectionAbortedError(), BrokenPipeError()):
            with self.subTest(failure=type(failure).__name__), self.assertLogs(library.__name__) as logs:
                self.run.reset_mock()
                self.run.side_effect = [self.session, failure, self.session, reply([])]
                count = self.project.catalog_retries
                self.assertEqual(library.search(self.project, "PRIVATE4", 6), [])
                self.assertEqual(self.project.catalog_retries, count+1)
                guard, first, again, second = self.run.call_args_list
                self.assertEqual((guard, first), (again, second))
                self.assertEqual(guard.args[0], [self.project.exe, "session", "list"])
                self.assertEqual(first.args[0][:-1], [self.project.exe, "invoke", "--session",
                                 self.project.sid, "--timeout", "120000", "--code", library.SEARCH, "--args"])
                self.assertEqual(json.loads(first.args[0][-1]), dict(key="PRIVATE4", page=6))
                self.assertEqual(first.kwargs["cwd"], self.project.folder)
                self.assertNotIn("private", str(logs.output).lower())
        self.run.reset_mock()
        self.run.side_effect = [self.session, reply([])]
        self.assertEqual(library.search(self.project, "ABC"), [])
        self.assertEqual(self.run.call_count, 2)

    def test_lookup_freezes_parameters(self):
        codes = ["C42", "C18"]
        rows = [dict(code=c) for c in codes]
        replies = iter([self.session, None, self.session, reply(rows)])

        def host(*args, **kwargs):
            result = next(replies)
            if result is None:
                codes.reverse()
                raise ConnectionResetError()
            return result

        self.run.side_effect = host
        with self.assertLogs(library.__name__):
            self.assertEqual(self.project.query(codes), rows)
        _, first, _, second = self.commands()
        self.assertEqual(first, second)
        self.assertEqual(first[-3], library.LOOKUP)
        self.assertEqual(json.loads(first[-1]), {"codes": ["C42", "C18"]})
        self.assertEqual(self.project.catalog_retries, 1)

    def test_lookup_keeps_report_format_and_a_single_open_close(self):
        p = self.project
        p.sid = None
        rows = [dict(code="C918")]
        self.run.side_effect = [
            reply([]), reply(dict(sessionId=self.owner["sessionId"])), self.session,
            self.session, reply(True),  # default page ready
            self.session, timeout(), self.session, reply(rows),
            self.session, reply(dict(status="closed")),
        ]
        with patch.object(library, "Project", return_value=p) as create, \
                patch.object(p, "initialize", return_value="test") as initialize, \
                patch.object(Path, "glob", return_value=["ready"]), self.assertLogs(library.__name__):
            report = library.lookup(["C918"])
        create.assert_called_once_with()
        initialize.assert_called_once_with()
        self.assertEqual([op[0] for op in self.commands()],
                         ["session", "open", "session", "session", "invoke", "session", "invoke",
                          "session", "invoke", "session", "session"])
        self.assertEqual(self.commands()[6], self.commands()[8])
        self.assertEqual(self.commands()[-1][:2], ["session", "close"])
        self.assertIsNone(p.sid)
        self.assertEqual(p.catalog_retries, 1)
        self.assertEqual(report.pop("sha256"), library.digest(report))
        self.assertEqual(set(report), {"schema", "rows", "retrieved", "bridge"})
        self.assertEqual(report["schema"], "copperpact.library.v1")
        self.assertEqual(report["rows"], rows)

    def test_exhaustion_is_sanitized(self):
        self.run.side_effect = [self.session, timeout(), self.session, ConnectionResetError("private-error")]
        with self.assertLogs(library.__name__) as logs, self.assertRaisesRegex(library.EdaError, "2") as error:
            self.project.query(["C52"])
        self.assertNotIn("private", str(logs.output) + "".join(traceback.format_exception(error.exception)))
        self.assertEqual(self.run.call_count, 4)
        self.assertEqual(self.project.catalog_retries, 1)

    def test_nontransient_and_invalid_search_results_stop(self):
        for failure in (PermissionError("connection reset"), ConnectionRefusedError(),
                        OSError("timeout"), timeout(output=b"partial"), timeout(stderr=b"denied"),
                        reply([], status=1), reply("timeout", ok=False),
                        subprocess.CompletedProcess([], 0, b'{"ok":true}'),
                        subprocess.CompletedProcess([], 0, b'broken'),
                        reply(None), reply([None]), reply([{}]*101)):
            with self.subTest(failure=failure), self.assertRaises(library.EdaError):
                self.run.reset_mock()
                self.run.side_effect = [self.session, failure]
                library.search(self.project, "Z9X")
            self.assertEqual(self.run.call_count, 2)
            self.assertEqual(self.project.catalog_retries, 0)

    def test_lookup_identity_and_order(self):
        for value in (None, [], [None, None], [{"code":"C2"}, {"code":"C1"}]):
            with self.subTest(value=value), self.assertRaises(library.EdaError):
                self.run.reset_mock()
                self.run.side_effect = [self.session, reply(value)]
                self.project.query(["C1", "C2"])
            self.assertEqual(self.run.call_count, 2)
        self.run.reset_mock()
        self.run.side_effect = [self.session, timeout(), self.session, reply([{"code":"C2"}])]
        with self.assertLogs(library.__name__), self.assertRaises(library.EdaError):
            self.project.query(["C1"])
        self.assertEqual(self.run.call_count, 4)

    def test_guard_is_never_retried(self):
        wrong = [dict(self.owner, **change) for change in
                 (dict(origin="external"), dict(headless=False), dict(sessionId="other"), dict(path="other"))]
        for failure in (timeout(), reply([]), reply([{}]), reply([dict(self.owner, path=41)]),
                        reply([wrong[0], self.owner]),
                        *(reply([r]) for r in wrong)):
            for prefix in ([], [self.session, timeout()]):
                with self.subTest(failure=failure, call=len(prefix)+1), self.assertRaises(library.EdaError):
                    self.run.reset_mock()
                    self.run.side_effect = [*prefix, failure]
                    self.project.query(["C7"])
                self.assertEqual(self.run.call_count, len(prefix)+1)
                self.assertEqual(self.project.catalog_retries, 0)

    def test_local_scope_changes_while_guarding(self):
        p = self.project
        for field, value in (("sid", "new"), ("path", p.folder/"changed"), ("visible", True),
                             ("exe", "other"), ("folder", p.folder/"other"), ("handoff", True)):
            def guard():
                if self.run.called:
                    setattr(p, field, value)

            self.run.reset_mock()
            self.run.side_effect = timeout()
            with self.subTest(field=field), patch.object(p, field, getattr(p, field)), \
                    patch.object(p, "guard", side_effect=guard), self.assertRaises(library.EdaError):
                library.search(p, "SKU")
            self.assertEqual(self.run.call_count, 1)
            self.assertEqual(p.catalog_retries, 0)

    def test_no_replay_for_raw_or_unrecognized_operations(self):
        self.run.side_effect = timeout()
        for operation in (("open",), ("session", "close"), ("invoke", "--code", "write()"),
                          ("invoke", "--code", library.SEARCH)):
            self.run.reset_mock()
            with self.assertRaises(library.EdaError):
                self.project.call(*operation)
            self.assertEqual(self.run.call_count, 1)
        self.run.reset_mock()
        with self.assertRaises(library.EdaError):
            self.project._catalog(library.SEARCH + "write()", {})
        self.run.assert_not_called()
