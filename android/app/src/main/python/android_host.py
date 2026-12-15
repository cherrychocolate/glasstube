import os
import threading
from pathlib import Path
from http.server import ThreadingHTTPServer
import certifi

os.environ.setdefault("SSL_CERT_FILE", certifi.where())
import server

_lock = threading.Lock()
_http = None

def start(public_dir):
    global _http
    with _lock:
        if _http is None:
            server.PUBLIC = Path(public_dir)
            _http = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
            threading.Thread(target=_http.serve_forever, daemon=True).start()
        return _http.server_port
