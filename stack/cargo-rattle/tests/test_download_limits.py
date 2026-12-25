# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""A server that sends a byte now and then can't hold a command for ever: the answer has a time limit as a whole, and a
download that is too slow is given up. A slow line that keeps its pace is not. The server here is a real one, on this
computer.

Run: python3 -m unittest discover -s tests -v
"""

import io
import socketserver
import threading
import time
import unittest
from unittest import mock

from test_cargo_rattle import cargo_rattle


class Server(socketserver.ThreadingTCPServer):
    daemon_threads, allow_reuse_address = True, True


def server(test, send):
    """The address of a server that answers each request with `send(connection)`."""
    class Answer(socketserver.BaseRequestHandler):
        def handle(self):
            self.request.recv(65536)
            try:
                send(self.request)
            except OSError:  # the client has gone, as it should
                pass
    running = Server(("127.0.0.1", 0), Answer)
    threading.Thread(target=running.serve_forever, daemon=True).start()
    test.addCleanup(running.server_close)
    test.addCleanup(running.shutdown)
    return "http://127.0.0.1:%d/x" % running.server_address[1]


def drip(connection, data, times, wait):
    for _ in range(times):
        connection.sendall(data)
        time.sleep(wait)


class Limits(unittest.TestCase):
    def refused(self, address):
        began = time.monotonic()
        with self.assertRaises(cargo_rattle.Refusal) as refusal:
            cargo_rattle._toolchain_stream(address, io.BytesIO(), 1 << 20)
        self.assertEqual(refusal.exception.code, "dl-slow", refusal.exception.detail)
        self.assertLess(time.monotonic() - began, 5)

    def test_a_head_that_comes_byte_by_byte_is_given_up(self):
        def send(connection):
            connection.sendall(b"HTTP/1.1 200 OK\r\nX: ")
            drip(connection, b"a", 80, 0.1)
            connection.sendall(b"\r\nContent-Length: 0\r\n\r\n")
        with mock.patch.object(cargo_rattle, "_ANSWER_SECONDS", 1):
            self.refused(server(self, send))

    def test_a_body_that_comes_byte_by_byte_is_given_up(self):
        def send(connection):
            connection.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 80\r\n\r\n")
            drip(connection, b"a", 80, 0.1)
        with mock.patch.object(cargo_rattle, "_SLOW_SECONDS", 1):
            self.refused(server(self, send))

    def test_a_download_that_keeps_its_pace_is_taken_whole(self):
        def send(connection):
            connection.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2000\r\n\r\n")
            drip(connection, b"a" * 100, 20, 0.05)
        out = io.BytesIO()
        with mock.patch.object(cargo_rattle, "_SLOW_SECONDS", 0.2), mock.patch.object(cargo_rattle, "_SLOW_BYTES", 100):
            cargo_rattle._toolchain_stream(server(self, send), out, 1 << 20)
        self.assertEqual(len(out.getvalue()), 2000)

    def test_a_package_is_fetched_with_the_same_limits(self):
        class Drip(io.BytesIO):
            def read1(self, size=-1):
                time.sleep(0.02)
                return super().read1(1)
        opener = mock.Mock(open=lambda request, timeout: Drip(b"a" * 300))
        with mock.patch.object(cargo_rattle.urllib.request, "build_opener", return_value=opener):
            with mock.patch.object(cargo_rattle, "_SLOW_SECONDS", 0.5), self.assertRaises(cargo_rattle.Refusal) as refusal:
                cargo_rattle.fetch("https://example.org/x.zip", 1000)
            self.assertEqual(refusal.exception.code, "dl-slow")
            with self.assertRaises(cargo_rattle.Refusal) as refusal:
                cargo_rattle.fetch("https://example.org/x.zip", 20)
            self.assertEqual(refusal.exception.code, "dl-too-big")
            opener.open = lambda request, timeout: io.BytesIO(b"whole")
            self.assertEqual(cargo_rattle.fetch("https://example.org/x.zip", 5), b"whole")


if __name__ == "__main__":
    unittest.main()
