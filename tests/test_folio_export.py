"""Only explicit size refusals may trigger another read of the same sheet."""
from unittest import TestCase
from unittest.mock import patch

from copperpact import folio_host as host
from copperpact.library import EdaError


class PreviewTransport(TestCase):
    def read(self, invoke, responses, export=True):
        invoke.side_effect = responses
        return host._read_page(None, dict(i=2, page="u", name="Safety", schematic="sheet"),
                               {"id":"C77"}, export)

    @patch.object(host, "_invoke")
    def test_large_export_uses_same_read_only_identity(self, invoke):
        result = dict(preview="png")
        got = self.read(invoke, [dict(oversize=True, encoded=9000, budget=8000), result])
        self.assertIs(got, result)
        self.assertEqual([c.kwargs["previewWidth"] for c in invoke.call_args_list], [2400, 2000])
        for call in invoke.call_args_list:
            self.assertEqual(call.args, (None, "read"))
            self.assertTrue(call.kwargs["exportPages"])
            self.assertEqual(call.kwargs["codes"], {"id":"C77"})
            self.assertEqual(call.kwargs["page"], "u")

    @patch.object(host, "_invoke")
    def test_minimum_resolution_and_attempt_budget(self, invoke):
        for size, widths in [(100, [2400,1200]), (11, [2400,2000,1666])]:
            invoke.reset_mock()
            with self.assertRaisesRegex(EdaError, "容量"):
                self.read(invoke, [dict(oversize=True, encoded=size, budget=10)] * 4)
            self.assertEqual([c.kwargs["previewWidth"] for c in invoke.call_args_list], widths)

    @patch.object(host, "_invoke")
    def test_never_retry_an_unknown_error_or_unrequested_export(self, invoke):
        for result, export in [(EdaError("session"),True),
                               (dict(oversize=True,encoded=7,budget=2),False),
                               (dict(oversize=True,encoded=1,budget=2),True),
                               (dict(oversize=True,encoded=10,budget=True),True),
                               (dict(oversize=True,encoded=10,budget=2,preview="unexpected"),True)]:
            invoke.reset_mock()
            with self.assertRaises(EdaError):
                self.read(invoke, [result], export)
            self.assertEqual(invoke.call_count, 1)
