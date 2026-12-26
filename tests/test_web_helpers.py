from __future__ import annotations

import unittest

from dsh_desktop.app import _is_internal_uri, _sanitize_filename


class UriPolicyTests(unittest.TestCase):
    BASE = "http://127.0.0.1:35001/?token=secret"

    def test_same_origin_is_internal(self):
        self.assertTrue(_is_internal_uri("http://127.0.0.1:35001/sessions/abc", self.BASE))
        self.assertTrue(_is_internal_uri("http://127.0.0.1:35001/?token=other", self.BASE))

    def test_local_schemes_are_internal(self):
        for uri in ("about:blank", "blob:http://127.0.0.1:35001/id", "data:text/plain,hi", "dsh-resource://file/x"):
            self.assertTrue(_is_internal_uri(uri, self.BASE), uri)

    def test_other_hosts_are_external(self):
        self.assertFalse(_is_internal_uri("https://example.com/", self.BASE))
        self.assertFalse(_is_internal_uri("http://127.0.0.1:35002/", self.BASE))
        self.assertFalse(_is_internal_uri("mailto:someone@example.com", self.BASE))

    def test_missing_base_url_is_not_trusted(self):
        self.assertFalse(_is_internal_uri("https://example.com/", None))

    def test_download_name_is_reduced_to_a_basename(self):
        self.assertEqual(_sanitize_filename("../../etc/passwd"), "passwd")
        self.assertEqual(_sanitize_filename("report final.pdf"), "report final.pdf")
        self.assertEqual(_sanitize_filename(".."), "download")
        self.assertEqual(_sanitize_filename(None), "download")


if __name__ == "__main__":
    unittest.main()
