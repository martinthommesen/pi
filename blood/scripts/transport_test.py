"""Offline checks for the worker, HTTP proxy, TLS peer validation and streamed gzip."""
import gzip
import json
import os
from pathlib import Path
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
from unittest.mock import patch

from conversations import BIN, KEY, answer, project

WORKER = BIN / ("pi-fetch.exe" if os.name == "nt" else "pi-fetch")


def compressed(handler):
    body = gzip.compress(answer("compressed response").encode())
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream")
    handler.send_header("Content-Encoding", "gzip")
    handler.send_header("Transfer-Encoding", "chunked")
    handler.end_headers()
    for at in range(0, len(body), 17):
        part = body[at:at + 17]
        handler.wfile.write(f"{len(part):x}\r\n".encode() + part + b"\r\n")
    handler.wfile.write(b"0\r\n\r\n")
    handler.wfile.flush()


def proxy():
    with project() as p:
        proxy_url = f"http://proxy-user:proxy-pass@127.0.0.1:{p.server.server_port}"
        with patch.dict(os.environ, {"HTTP_PROXY": proxy_url, "http_proxy": proxy_url,
                                     "NO_PROXY": "", "no_proxy": ""}):
            p.send(compressed, compressed)
            assert p.cli("--no-session", "-p", "direct") == "compressed response\n"
            path, headers, _ = p.server.requests[-1]
            assert path.startswith("/v1/") and "Proxy-Authorization" not in headers
            p.models["providers"]["fixture"]["baseUrl"] = "http://model.invalid:8010/v1"
            p.configure()
            assert p.cli("--no-session", "-p", "through proxy") == "compressed response\n"
            path, headers, _ = p.server.requests[-1]
            assert path == "http://model.invalid:8010/v1/chat/completions", path
            assert headers["Host"] == "model.invalid:8010"
            assert headers["Proxy-Authorization"] == "Basic cHJveHktdXNlcjpwcm94eS1wYXNz"
            assert headers["Accept-Encoding"] == "gzip"


def untrusted_peer():
    # Disposable loopback-only certificate. The client must reject it before
    # sending any application bytes, even for a name that matches its subject.
    openssl = shutil.which("openssl")
    if not openssl and os.name == "nt":
        openssl = Path(os.environ["ProgramFiles"]) / "Git/usr/bin/openssl.exe"
    if not openssl:
        raise RuntimeError("OpenSSL is required for the local TLS fixture")
    with tempfile.TemporaryDirectory() as tmp, socket.socket() as listener:
        cert, key = (Path(tmp) / name for name in ["cert.pem", "key.pem"])
        config = Path(tmp) / "req.cnf"
        config.write_text("[req]\nprompt=no\ndistinguished_name=dn\nx509_extensions=ext\n[dn]\n"
                          "CN=localhost\n[ext]\nsubjectAltName=DNS:localhost\n", encoding="ascii")
        subprocess.run([openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-config", config, "-out", cert, "-keyout", key],
                       check=True, timeout=30, capture_output=True)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert, key)
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        listener.settimeout(15)
        hello = threading.Event()
        received = []

        def serve():
            with listener.accept()[0] as conn:
                conn.settimeout(10)
                if conn.recv(1, socket.MSG_PEEK) == b"\x16":
                    hello.set()
                try:
                    with ctx.wrap_socket(conn, server_side=True) as stream:
                        received.append(stream.recv(1024))
                except (ConnectionError, ssl.SSLError):
                    pass

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        config = {"host": "127.0.0.1", "port": listener.getsockname()[1], "tls": "localhost", "timeoutMs": 10000}
        data = (json.dumps(config) + f"\nGET / HTTP/1.1\r\nHost: localhost\r\nAuthorization: {KEY}\r\n\r\n").encode()
        res = subprocess.run([WORKER], input=data, timeout=20, capture_output=True)
        thread.join(timeout=15)
        assert hello.is_set() and not thread.is_alive() and not received
        assert res.returncode in (35, 60), (res.returncode, res.stderr[:500])
        assert not res.stdout and KEY.encode() not in res.stderr


def main():
    proxy()
    untrusted_peer()
    print("Verified streaming gzip, loopback bypass, HTTP proxy routing and rejection of an untrusted TLS peer")


if __name__ == "__main__":
    main()
