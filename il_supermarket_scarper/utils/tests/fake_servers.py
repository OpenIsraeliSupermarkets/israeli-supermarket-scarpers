"""Local HTTP and FTP servers that misbehave on purpose (#257).

They back the resilience contract test (test_resilience_contract.py): every
download path is run against every behavior below, offline, on 127.0.0.1.

The behavior is chosen by the requested name, e.g. ``/trickle.gz`` over HTTP
or ``RETR trickle.gz`` over FTP:

- ``ok``        a small file, served normally
- ``huge``      a large file (HUGE_SIZE bytes), served normally
- ``stall``     half the file, then nothing until the server stops
- ``trickle``   one byte every TRICKLE_INTERVAL seconds, so no single read
                ever times out (the 2026-12-08 Stop Market case)
- ``reset``     half the file, then the connection is reset
- ``transient`` an error a retry may fix (HTTP 503, FTP 451)
- ``missing``   the file is gone (HTTP 404, FTP 550)
- ``forbidden`` access refused (HTTP 403)

Every server counts the requests per name, so a test can check how many
times a file was asked for. ``stop()`` releases every stalled connection.
"""

import collections
import http.server
import socket
import socketserver
import struct
import threading

OK_BODY = b"<Root>" + b"x" * 1000 + b"</Root>"
STALL_SIZE = 100_000
TRICKLE_SIZE = 100_000
TRICKLE_INTERVAL = 0.5
HUGE_SIZE = 64 * 1024 * 1024
HUGE_CHUNK = b"\0" * (1024 * 1024)

BEHAVIORS = (
    "ok",
    "huge",
    "stall",
    "trickle",
    "reset",
    "transient",
    "missing",
    "forbidden",
)


def behavior_of(name):
    """'/dir/trickle.gz' -> 'trickle'."""
    return name.rsplit("/", 1)[-1].split(".", 1)[0]


def declared_size(behavior):
    """The size the server announces for a behavior's file."""
    return {
        "ok": len(OK_BODY),
        "huge": HUGE_SIZE,
        "stall": STALL_SIZE,
        "trickle": TRICKLE_SIZE,
        "reset": STALL_SIZE,
    }.get(behavior, 0)


def _reset(sock):
    """Close with RST instead of FIN, like a dropped connection."""
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        sock.close()
    except OSError:
        pass


class _Body:
    """Writes one behavior's body to a socket-like ``write``."""

    def __init__(self, stopped):
        self.stopped = stopped

    def send(self, behavior, write, sock):
        """Send the body. Returns False when the connection was reset."""
        if behavior == "ok":
            write(OK_BODY)
        elif behavior == "huge":
            for _ in range(HUGE_SIZE // len(HUGE_CHUNK)):
                write(HUGE_CHUNK)
        elif behavior == "stall":
            write(b"x" * (STALL_SIZE // 2))
            self.stopped.wait()
        elif behavior == "trickle":
            for _ in range(TRICKLE_SIZE):
                if self.stopped.wait(TRICKLE_INTERVAL):
                    break
                write(b"x")
        elif behavior == "reset":
            write(b"x" * (STALL_SIZE // 2))
            _reset(sock)
            return False
        return True


# --------------------------------------------------------------------- HTTP


class FakeHttpServer:
    """HTTP server on 127.0.0.1 that serves BEHAVIORS by path."""

    def __init__(self):
        self.requests = collections.Counter()
        self.stopped = threading.Event()
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            """One request: answer according to the path's behavior."""

            protocol_version = "HTTP/1.0"

            def log_message(self, *args):  # pylint: disable=arguments-differ
                return

            def do_GET(self):  # pylint: disable=invalid-name
                """Serve the behavior named by the path."""
                behavior = behavior_of(self.path)
                owner.requests[behavior] += 1
                error = {"transient": 503, "missing": 404, "forbidden": 403}
                if behavior in error:
                    self.send_error(error[behavior])
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(declared_size(behavior)))
                self.end_headers()
                try:
                    _Body(owner.stopped).send(
                        behavior, self.wfile.write, self.connection
                    )
                except OSError:
                    pass

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def base_url(self):
        """http://127.0.0.1:<port>"""
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    def url(self, behavior):
        """The URL that triggers a behavior."""
        return f"{self.base_url}/{behavior}.gz"

    def start(self):
        """Start serving in a background thread."""
        self._thread.start()
        return self

    def stop(self):
        """Release stalled connections and stop serving."""
        self.stopped.set()
        self._server.shutdown()
        self._server.server_close()


# ---------------------------------------------------------------------- FTP


class FakeFtpServer:
    """Plain-FTP server on 127.0.0.1 that serves BEHAVIORS by file name.

    Only the commands ftplib sends for a download are implemented: USER, PASS,
    CWD, TYPE, SIZE, PASV, RETR, QUIT. Production uses FTP_TLS; the test
    swaps in a plain ftplib.FTP pointed at this server.
    """

    def __init__(self):  # pylint: disable=too-many-statements
        self.requests = collections.Counter()
        self.stopped = threading.Event()
        owner = self

        class Handler(socketserver.StreamRequestHandler):
            """One control connection."""

            def reply(self, line):
                """Send one control reply."""
                self.wfile.write(line.encode() + b"\r\n")

            def handle(self):
                data_listener = None
                self.reply("220 fake ftp")
                for raw in self.rfile:
                    command, _, arg = raw.decode().strip().partition(" ")
                    command = command.upper()
                    if command == "USER":
                        self.reply("331 password please")
                    elif command == "PASS":
                        self.reply("230 logged in")
                    elif command in ("CWD", "TYPE"):
                        self.reply("200 ok")
                    elif command == "SIZE":
                        size = declared_size(behavior_of(arg))
                        self.reply(f"213 {size}" if size else "550 no size")
                    elif command == "PASV":
                        data_listener = socket.create_server(("127.0.0.1", 0))
                        port = data_listener.getsockname()[1]
                        self.reply(
                            f"227 Entering Passive Mode (127,0,0,1,"
                            f"{port // 256},{port % 256})"
                        )
                    elif command == "RETR":
                        self.retr(behavior_of(arg), data_listener)
                        data_listener = None
                    elif command == "QUIT":
                        self.reply("221 bye")
                        return
                    else:
                        self.reply("502 not implemented")

            def retr(self, behavior, data_listener):
                """Answer RETR according to the file's behavior."""
                owner.requests[behavior] += 1
                if behavior == "missing":
                    self.reply("550 File not found")
                    return
                if behavior == "transient":
                    self.reply("451 Requested action aborted")
                    return
                self.reply("150 opening data connection")
                data_listener.settimeout(10)
                data, _ = data_listener.accept()
                data_listener.close()
                try:
                    completed = _Body(owner.stopped).send(behavior, data.sendall, data)
                except OSError:
                    completed = False
                if completed:
                    data.close()
                    self.reply("226 transfer complete")
                else:
                    _reset(self.connection)

        socketserver.ThreadingTCPServer.allow_reuse_address = True
        self._server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def port(self):
        """The control port."""
        return self._server.server_address[1]

    def start(self):
        """Start serving in a background thread."""
        self._thread.start()
        return self

    def stop(self):
        """Release stalled connections and stop serving."""
        self.stopped.set()
        self._server.shutdown()
        self._server.server_close()
