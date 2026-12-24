#!/usr/bin/env python3
"""目録型の例規集で、一時的な失敗をやり直す。"""

from __future__ import annotations

import contextlib
import io
import sys
import unittest
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent / "scrapers"))

import static_catalog  # noqa: E402

URL = "https://public1.legalcrud.com/nagasu_town/reiki/act/110000031.html"


def response(status: int, body: str = "本文") -> requests.Response:
    result = requests.Response()
    result.status_code = status
    result._content = body.encode("utf-8")
    result.encoding = "utf-8"
    result.url = URL
    return result


class Session:
    def __init__(self, *answers) -> None:
        self.answers = list(answers)
        self.calls = 0

    def get(self, url, **_kwargs):
        self.calls += 1
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer


class FetchRetryTest(unittest.TestCase):
    def setUp(self) -> None:
        self.waits: list[float] = []

    def fetch(self, session) -> str | None:
        with contextlib.redirect_stdout(io.StringIO()):
            return static_catalog.fetch_text(session, URL, sleep=self.waits.append)

    def test_a_dropped_connection_is_tried_again(self) -> None:
        session = Session(requests.ConnectionError("Connection aborted."), response(200))
        self.assertEqual(self.fetch(session), "本文")
        self.assertEqual((session.calls, self.waits), (2, [3.0]))

    def test_timeouts_and_server_errors_are_tried_again(self) -> None:
        session = Session(requests.ReadTimeout("Read timed out."), response(503), response(200))
        self.assertEqual(self.fetch(session), "本文")
        self.assertEqual(session.calls, 3)

    def test_a_missing_page_is_not_tried_again(self) -> None:
        session = Session(response(404))
        self.assertIsNone(self.fetch(session))
        self.assertEqual((session.calls, self.waits), (1, []))

    def test_a_bad_certificate_is_not_tried_again(self) -> None:
        session = Session(requests.exceptions.SSLError("certificate verify failed"))
        self.assertIsNone(self.fetch(session))
        self.assertEqual(session.calls, 1)

    def test_a_dead_source_is_not_hammered(self) -> None:
        session = Session(requests.ConnectionError("refused"))
        for _ in range(static_catalog.FETCH_GIVE_UP_RETRY_AFTER):
            self.assertIsNone(self.fetch(session))
        calls = session.calls
        self.assertIsNone(self.fetch(session))
        self.assertEqual(session.calls, calls + 1)

        # 取れたら、またやり直すようになる。
        session.answers = [response(200)]
        self.assertEqual(self.fetch(session), "本文")
        session.answers = [requests.ConnectionError("Connection aborted."), response(200)]
        self.assertEqual(self.fetch(session), "本文")


if __name__ == "__main__":
    unittest.main()
