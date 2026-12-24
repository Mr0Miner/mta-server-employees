"""Local stand-in for the update bucket.

Serves a directory over HTTP with Range support so the whole update flow
(check -> download -> resume -> verify) can be exercised before anything is
uploaded to a public HTTP endpoint (e.g. https://YourDomain.com/updates/).

Usage:
    python tools/serve_updates.py <dir> [--port 8765]
"""

from __future__ import annotations

import argparse
import os
import sys


def main() -> int:
    parser = argparse.ArgumentParser(description="Serve update files locally.")
    parser.add_argument("directory")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()

    directory = os.path.abspath(args.directory)
    if not os.path.isdir(directory):
        print(f"not a directory: {directory}")
        return 1

    try:
        from http.server import SimpleHTTPRequestHandler
    except ImportError:  # pragma: no cover
        print("stdlib http.server unavailable")
        return 1

    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *handler_args, **kwargs):
            super().__init__(*handler_args, directory=directory, **kwargs)

        def end_headers(self):
            self.send_header("Cache-Control", "no-store")
            self.send_header("Accept-Ranges", "bytes")
            super().end_headers()

        def do_GET(self) -> None:
            """Serve with Range support so download resume can be exercised.

            SimpleHTTPRequestHandler ignores Range and always returns the whole
            file, which would hide resume bugs during testing.
            """
            range_header = self.headers.get("Range")
            if not range_header or not range_header.startswith("bytes="):
                return super().do_GET()

            path = self.translate_path(self.path)
            if not os.path.isfile(path):
                return super().do_GET()

            size = os.path.getsize(path)
            try:
                start = int(range_header.split("=", 1)[1].split("-", 1)[0])
            except (IndexError, ValueError):
                return super().do_GET()

            if start >= size:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return

            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{size - 1}/{size}")
            self.send_header("Content-Length", str(size - start))
            self.end_headers()
            with open(path, "rb") as handle:
                handle.seek(start)
                remaining = size - start
                while remaining > 0:
                    chunk = handle.read(min(64 * 1024, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)

    print(f"serving {directory} on http://127.0.0.1:{args.port}")
    try:
        from http.server import ThreadingHTTPServer

        ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
