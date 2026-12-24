"""Tiny local HTTP server used to test keyboard typing against a real browser page.

GET /        -> minimal scan page: an auto-focused input; Enter logs value and clears.
GET /scan    -> logs "<timestamp>\t<value>" and returns 204.
GET /ping    -> readiness probe.
"""
import http.server
import socketserver
import sys
import time
import urllib.parse

PAGE = """<!doctype html>
<html>
<head>
<meta charset="utf-8">
<title>SCAN TEST PAGE</title>
<style>
  body { font-family: "Segoe UI", sans-serif; padding: 24px; background: #eef2f7; }
  h2 { margin: 0 0 12px; }
  #scan { width: 520px; font-size: 26px; padding: 8px 10px; border: 2px solid #2563eb; border-radius: 6px; }
  #count { margin: 14px 0 6px; font-size: 18px; color: #334155; }
  ol { font-size: 18px; }
</style>
</head>
<body>
  <h2>Fake scan page</h2>
  <input id="scan" autocomplete="off" autofocus>
  <div id="count">count=0</div>
  <ol id="log"></ol>
  <script>
    const input = document.getElementById('scan');
    let n = 0;
    function focusInput() {
      try { input.focus(); } catch (e) {}
    }
    window.addEventListener('load', focusInput);
    window.addEventListener('focus', focusInput);
    document.addEventListener('visibilitychange', focusInput);
    setInterval(() => {
      if (document.hasFocus() && document.activeElement !== input) input.focus();
    }, 200);
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        const value = input.value;
        if (!value) return;
        n += 1;
        document.getElementById('count').textContent = 'count=' + n;
        const li = document.createElement('li');
        li.textContent = value;
        document.getElementById('log').appendChild(li);
        input.value = '';
        fetch('/scan?value=' + encodeURIComponent(value)).catch(() => {});
      }
    });
  </script>
</body>
</html>
"""

LOG_PATH = ""
LOCK = None


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send(self, code, body=b"", content_type="text/plain; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/":
            self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
        elif parsed.path == "/scan":
            query = urllib.parse.parse_qs(parsed.query)
            value = query.get("value", [""])[0]
            line = "%.3f\t%s\n" % (time.time(), value.replace("\t", " ").replace("\n", " "))
            with LOCK:
                with open(LOG_PATH, "a", encoding="utf-8") as f:
                    f.write(line)
                    f.flush()
            self._send(204)
        elif parsed.path == "/ping":
            self._send(200, b"ok")
        else:
            self._send(204 if parsed.path == "/favicon.ico" else 404)

    def log_message(self, fmt, *args):
        pass


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def main():
    global LOG_PATH, LOCK
    import threading

    port = int(sys.argv[1])
    LOG_PATH = sys.argv[2]
    LOCK = threading.Lock()
    with Server(("127.0.0.1", port), Handler) as httpd:
        httpd.serve_forever()


if __name__ == "__main__":
    main()
