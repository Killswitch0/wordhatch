"""Exercise the normal WSGI server in an isolated subprocess."""

from contextlib import contextmanager
import http.client
from pathlib import Path
import re
import subprocess
import sys
from time import perf_counter
from urllib.parse import urlencode
import pytest

from vocab import storage

SERVER = """
from pathlib import Path
import sys
from waitress import create_server
sys.path.insert(0, sys.argv[1])
from vocab.web import create_app
from vocab.storage import exclusive_writer
directory = Path(sys.argv[2])
with exclusive_writer(directory):
    server = create_server(create_app(directory / "registry.sqlite3"), host="127.0.0.1", port=0)
    print(server.effective_port, flush=True)
    server.run()
"""


@contextmanager
def server_process(directory):
    source = Path(__file__).resolve().parents[1] / "src"
    start = perf_counter()
    process = subprocess.Popen([sys.executable, "-B", "-c", SERVER, str(source), str(directory)],
                               stdout=subprocess.PIPE, text=True)
    try:
        port = int(process.stdout.readline())
        print(f"Waitress ready: {perf_counter() - start:.3f}s")
        yield port
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        process.stdout.close()


def request(port, method, path, fields=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    headers = {"Host": "127.0.0.1:8787"}
    body = None
    if fields is not None:
        body = urlencode(fields)
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        headers["Origin"] = "http://127.0.0.1:8787"
    try:
        conn.request(method, path, body, headers)
        response = conn.getresponse()
        return response.status, response.read().decode()
    finally:
        conn.close()


@pytest.mark.loopback
def test_http_capture_and_process_restart(tmp_path):
    with server_process(tmp_path) as port:
        status, page = request(port, "GET", "/")
        assert status == 200
        fields = {name: re.search(fr'name="{name}" value="([^"]+)"', page).group(1)
                  for name in ("csrf", "identifier")}
        status, _ = request(port, "POST", "/captures",
                            {**fields, "text": "synthetic process restart"})
        assert status == 303
        assert request(port, "GET", "/health")[0] == 200
        with pytest.raises(RuntimeError, match="Another vocabulary process"):
            with storage.exclusive_writer(tmp_path):
                pytest.fail("The server's data directory was unlocked")

    with server_process(tmp_path) as port:
        status, page = request(port, "GET", "/history")
        assert status == 200
        assert "synthetic process restart" in page
