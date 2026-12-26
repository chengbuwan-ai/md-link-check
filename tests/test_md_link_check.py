#!/usr/bin/env python3
"""Offline tests for md_link_check (remote checks use a loopback server)."""
import http.server
import os
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import md_link_check as mlc


def write(root, name, text):
    path = os.path.join(root, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return path


class ExtractTest(unittest.TestCase):
    def targets(self, text):
        return [l.target for l in mlc.extract_links("a.md", text)]

    def test_inline_image_and_title(self):
        text = '[a](docs/a.md "Title") ![img](pic.png) [b](<sp ace.md>)'
        self.assertEqual(self.targets(text),
                         ["docs/a.md", "pic.png", "sp ace.md"])

    def test_url_with_parens(self):
        self.assertEqual(self.targets("[w](https://en.wikipedia.org/wiki/A_(b))"),
                         ["https://en.wikipedia.org/wiki/A_(b)"])

    def test_reference_links(self):
        text = "[a][id] and [id][] and [id]\n\n[id]: https://example.com\n"
        self.assertEqual(self.targets(text), ["https://example.com"] * 3)

    def test_undefined_reference_ignored(self):
        self.assertEqual(self.targets("[a][missing] and [bracket] text"), [])

    def test_autolink(self):
        self.assertEqual(self.targets("see <https://example.com/x>"),
                         ["https://example.com/x"])

    def test_code_is_ignored(self):
        text = ("`[a](no.md)`\n\n```\n[b](no2.md)\n```\n\n[c](yes.md)\n")
        self.assertEqual(self.targets(text), ["yes.md"])

    def test_line_numbers(self):
        links = mlc.extract_links("a.md", "one\n\ntwo [x](y.md)\n")
        self.assertEqual(links[0].line, 3)


class SlugTest(unittest.TestCase):
    def test_github_slug(self):
        self.assertEqual(mlc.github_slug("Hello, World!"), "hello-world")
        self.assertEqual(mlc.github_slug("安装 Install"), "安装-install")
        self.assertEqual(mlc.github_slug("`code` and **bold**"), "code-and-bold")


class LocalCheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        write(self.root, "docs/guide.md", "# Guide\n\n## Install Steps\n")
        write(self.root, "README.md",
              "# Hi\n\n"
              "[ok](docs/guide.md) [ok-anchor](docs/guide.md#install-steps)\n"
              "[bad-file](docs/missing.md) [bad-anchor](docs/guide.md#nope)\n"
              "[self](#hi) [self-bad](#missing-heading)\n"
              "[mail](mailto:a@b.com) [bad-mail](mailto:nope)\n")
        self.report = mlc.run([self.root], offline=True)
        self.by_target = {l.target: l.status for l in self.report.links}

    def tearDown(self):
        self.tmp.cleanup()

    def test_statuses(self):
        self.assertEqual(self.by_target["docs/guide.md"], "OK")
        self.assertEqual(self.by_target["docs/guide.md#install-steps"], "OK")
        self.assertEqual(self.by_target["docs/missing.md"], "BROKEN")
        self.assertEqual(self.by_target["docs/guide.md#nope"], "BROKEN")
        self.assertEqual(self.by_target["#hi"], "OK")
        self.assertEqual(self.by_target["#missing-heading"], "BROKEN")
        self.assertEqual(self.by_target["mailto:a@b.com"], "OK")
        self.assertEqual(self.by_target["mailto:nope"], "BROKEN")

    def test_no_anchors_flag(self):
        report = mlc.run([self.root], offline=True, check_anchors=False)
        by = {l.target: l.status for l in report.links}
        self.assertEqual(by["docs/guide.md#nope"], "OK")

    def test_ignore_glob(self):
        report = mlc.run([self.root], offline=True, ignore=["docs/missing*"])
        by = {l.target: l.status for l in report.links}
        self.assertEqual(by["docs/missing.md"], "SKIPPED")

    def test_exit_codes(self):
        readme = os.path.join(self.root, "README.md")
        self.assertEqual(mlc.main([readme, "--offline", "--quiet"]), 1)
        good = write(self.root, "good.md", "[g](docs/guide.md)\n")
        self.assertEqual(mlc.main([good, "--offline", "--quiet"]), 0)
        self.assertEqual(mlc.main([os.path.join(self.root, "nope")]), 2)


class RemoteCheckTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _reply(self):
                code = {"/ok": 200, "/gone": 404, "/blocked": 403}.get(
                    self.path, 404)
                if self.path == "/head-refused" and self.command == "HEAD":
                    code = 405
                elif self.path == "/head-refused":
                    code = 200
                self.send_response(code)
                self.end_headers()
                if self.command == "GET":
                    self.wfile.write(b"hi")

            do_GET = _reply
            do_HEAD = _reply

        cls.server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def test_remote_statuses(self):
        with tempfile.TemporaryDirectory() as root:
            write(root, "a.md",
                  f"[ok]({self.base}/ok) [gone]({self.base}/gone) "
                  f"[blocked]({self.base}/blocked) "
                  f"[head]({self.base}/head-refused) "
                  f"[dup]({self.base}/ok)\n")
            report = mlc.run([root], timeout=5)
            by = {l.target: l.status for l in report.links}
            self.assertEqual(by[f"{self.base}/ok"], "OK")
            self.assertEqual(by[f"{self.base}/gone"], "BROKEN")
            self.assertEqual(by[f"{self.base}/blocked"], "WARN")
            self.assertEqual(by[f"{self.base}/head-refused"], "OK")
            self.assertEqual(len(report.links), 5)   # duplicate kept, one request


if __name__ == "__main__":
    unittest.main()
