"""Fault injection with no host, public network, cache or model access."""
from hashlib import sha256
from http.client import BadStatusLine
from io import BytesIO
from ssl import SSLCertVerificationError
from urllib.error import HTTPError, URLError
from unittest import TestCase
from unittest.mock import Mock, patch

from copperpact import datasheets, logic_manual, manual_fetch


URL = "https://vendor.invalid/source.pdf"
PDF = b"%PDF-x\n%%EOF"


class Response(BytesIO):
    status = 200

    def __init__(self, data=PDF, *, length=None, url=URL):
        super().__init__(data)
        self.headers = {} if length is None else {"Content-Length":str(length)}
        self.url = url

    def geturl(self):
        return self.url


def status(code, delay="0"):
    return HTTPError(URL, code, "do not log", {"Retry-After":delay}, BytesIO())


class Fetch(TestCase):
    def setUp(self):
        self.clock = 0
        self.enterContext(patch.object(manual_fetch, "monotonic", side_effect=lambda: self.clock))
        self.pause = self.enterContext(patch.object(manual_fetch, "sleep", side_effect=self.advance))

    def advance(self, delay):
        self.clock += delay

    def read(self, *outcomes):
        self.opener = Mock()
        self.opener.open.side_effect = outcomes
        return manual_fetch.fetch_pdf(URL, self.opener, timeout=8, budget=12, limit=100)

    def test_transient_and_short_read_never_append(self):
        for first in (URLError(TimeoutError("private")),ConnectionResetError("private"),
                      Response(b"%PDF-incomplete",length=84),status(429,"3"),status(503)):
            data, evidence = self.read(first,Response())
            self.assertEqual(data,PDF)
            self.assertEqual(len(evidence),2)
            self.assertNotIn("private",str(evidence))
            self.assertEqual(self.opener.open.call_count,2)
            self.assertTrue(all(c.args==(URL,) for c in self.opener.open.call_args_list))
        self.pause.assert_any_call(3)

    def test_total_budget_and_limit(self):
        with self.assertRaises(manual_fetch.Unavailable) as err:
            self.read(TimeoutError(),ConnectionAbortedError(),Response())
        self.assertEqual(len(err.exception.attempts),2)
        self.assertEqual(self.opener.open.call_count,2)
        for delay in ("20", "invalid"):
            with self.assertRaises(manual_fetch.Unavailable):
                self.read(status(429,delay),Response())
            self.assertEqual(self.opener.open.call_count,1)
        self.read(status(503,"9"),Response())
        self.assertEqual(self.opener.open.call_args.kwargs["timeout"],3)

    def test_invalid_origin_status_bytes_or_certificate_fail_closed(self):
        for first in (status(302),status(403),status(404),Response(url=URL+"/other"),
                      BadStatusLine("private"),URLError(PermissionError("private")),URLError("private"),
                      Response(length=101),Response(length="bad"),Response(b"%PDF-"+b"x"*130),
                      Response(b"error page"),URLError(SSLCertVerificationError("private"))):
            with self.assertRaises(ValueError) as err:
                self.read(first,Response())
            self.assertNotIn("private",str(err.exception))
            self.assertEqual(self.opener.open.call_count,1)

    def test_pinned_index_only_offline_for_transport(self):
        with patch.dict(datasheets.DOCUMENTS,{"test":("version",URL,sha256(PDF).hexdigest())}), \
                patch.object(datasheets,"build_opener") as factory:
            opener = factory.return_value.open
            self.assertIn("本地",datasheets.retrieve("test",False)["status"])
            factory.assert_not_called()
            opener.side_effect = [status(503),Response()]
            self.assertIn("重试成功",datasheets.retrieve("test",True)["status"])
            opener.side_effect = [TimeoutError(),TimeoutError()]
            self.assertIn("本地",datasheets.retrieve("test",True)["status"])
            for first in (Response(b"%PDF-wrong"),status(403),Response(url="http://wrong.invalid")):
                opener.reset_mock()
                opener.side_effect = [first,Response()]
                with self.assertRaises(ValueError):
                    datasheets.retrieve("test",True)
                opener.assert_called_once()

    def test_live_requires_current_complete_pdf_and_parses_once(self):
        with patch.object(logic_manual, "build_opener") as factory, \
                patch.object(logic_manual, "read_pdf",return_value=["page"]) as parser:
            opener = factory.return_value.open
            url = "https://www.ti.com/lit/ds/symlink/part123.pdf"
            opener.side_effect = [ConnectionResetError(),Response(url=url)]
            pages, evidence = logic_manual.ti_pages("PART123")
            self.assertEqual((pages,evidence["sha256"]),(["page"],sha256(PDF).hexdigest()))
            parser.assert_called_once_with(PDF,ordered=True)
            opener.side_effect = [TimeoutError(),TimeoutError()]
            with self.assertRaisesRegex(ValueError,"不沿用"):
                logic_manual.ti_pages("PART123")
            opener.reset_mock()
            opener.side_effect = [Response(b"%PDF-cut",url=url),Response(url=url)]
            with self.assertRaisesRegex(ValueError,"不完整"):
                logic_manual.ti_pages("PART123")
            opener.assert_called_once()
            self.assertEqual(parser.call_count,1)
