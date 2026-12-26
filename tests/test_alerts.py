from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import subprocess
import threading
import unittest


class Alerts(unittest.TestCase):
    """The real notify() from stages.sh against a local server."""

    def send(self, **env):
        got = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                got.append((self.headers["Title"], self.rfile.read(int(self.headers["Content-Length"])).decode()))
                self.send_response(200)
                self.end_headers()

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        source = Path("scripts/stages.sh").read_text()
        function = source[source.index("notify() {"):source.index("# EXIT is the sole cleanup path.")]
        url = f"http://127.0.0.1:{server.server_port}/topic"
        subprocess.run(["bash", "-euc", f'warn_power() {{ echo "$1"; }}\n{function}\nnotify "Title here" "Body here"'],
                       env={"PATH": "/usr/bin:/bin", "NTFY_WEBHOOK_URL": url, **env}, check=True, timeout=20)
        return got

    def test_real_run_alerts_and_test_runs_stay_quiet(self):
        self.assertEqual(self.send(), [("Title here", "Body here")])
        self.assertEqual(self.send(SKIP_UPLOAD="1"), [])
        self.assertEqual(self.send(PREPARE_ONLY="1"), [])
        self.assertEqual(self.send(NTFY_WEBHOOK_URL=""), [])


if __name__ == "__main__":
    unittest.main()
