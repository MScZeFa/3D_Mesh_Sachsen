#!/usr/bin/env python3
"""
I3S dev server (NRW-style) for extracted SLPK services.

Serves:
  /<service>/SceneServer               -> <webroot>/<service>/SceneServer.json.gz
  /<service>/SceneServer/layers/0      -> <webroot>/<service>/SceneServer/layers/0.json.gz
  /.../nodepages/<n>                   -> .../nodepages/<n>.json.gz
  /.../shared/<...>                    -> .../shared/<...>.json.gz
  /.../(geometries|attributes)/<...>   -> .../<...>.bin.gz
  /.../textures/<id>                  -> .../textures/<id>.jpg   (and also tries .png, .ktx2, .dds, .bin.dds.gz, etc)
  plus direct file serving when path exists.

Adds:
  - Content-Encoding: gzip for *.gz
  - Reasonable Content-Type
  - CORS: Access-Control-Allow-Origin: *
"""

from __future__ import annotations

import argparse
import mimetypes
import os
import posixpath
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

mimetypes.add_type("application/json", ".json")
mimetypes.add_type("application/octet-stream", ".bin")
mimetypes.add_type("image/jpeg", ".jpg")
mimetypes.add_type("image/png", ".png")
mimetypes.add_type("image/vnd-ms.dds", ".dds")
mimetypes.add_type("image/ktx2", ".ktx2")
mimetypes.add_type("application/geo+json", ".geojson")


def guess_type(p: Path) -> str:
    name = p.name.lower()
    if name.endswith(".json.gz"):
        return "application/json"
    if name.endswith(".bin.gz") or name.endswith(".bin"):
        return "application/octet-stream"
    if name.endswith(".dds") or name.endswith(".dds.gz") or name.endswith(".bin.dds.gz"):
        return "image/vnd-ms.dds"
    t, _ = mimetypes.guess_type(str(p))
    return t or "application/octet-stream"


class I3SHandler(BaseHTTPRequestHandler):
    server_version = "I3SDev/1.0"

    def _set_common_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET,HEAD,OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Origin, Range, Accept, Accept-Encoding, Content-Type")
        self.send_header("Access-Control-Expose-Headers", "Content-Length, Content-Range, Accept-Ranges, ETag")

    def do_OPTIONS(self):
        self.send_response(204)
        self._set_common_headers()
        self.end_headers()

    def do_HEAD(self):
        self._serve(send_body=False)

    def do_GET(self):
        self._serve(send_body=True)

    def _serve(self, send_body: bool):
        webroot: Path = self.server.webroot  # type: ignore[attr-defined]

        raw = urlparse(self.path).path
        p = unquote(raw)
        if not p.startswith("/"):
            p = "/" + p

        # never allow path traversal
        norm = posixpath.normpath(p)
        if norm.startswith(".."):
            self.send_error(400, "Bad path")
            return
        p = norm

        # Map NRW-style endpoints to actual files
        file_path = self._map_to_file(webroot, p.lstrip("/"))

        if not file_path.exists() or not file_path.is_file():
            self.send_error(404, "Not Found")
            return

        ctype = guess_type(file_path)
        self.send_response(200)
        self._set_common_headers()
        self.send_header("Content-Type", ctype)
        if file_path.name.endswith(".gz"):
            self.send_header("Content-Encoding", "gzip")

        st = file_path.stat()
        self.send_header("Content-Length", str(st.st_size))
        self.end_headers()

        if send_body:
            with open(file_path, "rb") as f:
                self.wfile.write(f.read())

    def _map_to_file(self, webroot: Path, rel: str) -> Path:
        viewer_root: Path = self.server.viewer_root  # type: ignore[attr-defined]

        # Direct hit first
        direct = webroot / rel
        if direct.is_file():
            return direct

        # Normalize: remove trailing slash
        rel = rel.rstrip("/")
        direct = webroot / rel
        if direct.is_file():
            return direct

        if rel == "viewer" or rel == "viewer/index.html":
            viewer_file = viewer_root / "viewer_index.html"
            if viewer_file.is_file():
                return viewer_file

        # SceneServer & layer 0 and nodepages/shared => .json.gz
        if re.search(r"/SceneServer($|/)", rel):
            # /<svc>/SceneServer  -> SceneServer.json.gz
            if rel.endswith("/SceneServer") or rel.endswith("SceneServer"):
                cand = Path(str(webroot / rel) + ".json.gz")
                if cand.is_file():
                    return cand
            # /.../SceneServer/layers/0 -> .../0.json.gz
            if rel.endswith("/SceneServer/layers/0") or rel.endswith("SceneServer/layers/0"):
                cand = Path(str(webroot / rel) + ".json.gz")
                if cand.is_file():
                    return cand
                # also allow .../SceneServer/layers/0.json.gz explicitly
                cand2 = webroot / (rel + ".json.gz")
                if cand2.is_file():
                    return cand2

            if "/nodepages/" in rel or "/shared/" in rel:
                cand = Path(str(webroot / rel) + ".json.gz")
                if cand.is_file():
                    return cand

        # geometries/attributes => .bin.gz
        if "/geometries/" in rel or "/attributes/" in rel:
            cand = Path(str(webroot / rel) + ".bin.gz")
            if cand.is_file():
                return cand

        # textures: try multiple patterns
        if "/textures/" in rel:
            base = webroot / rel
            # try exact + extensions
            exts = (".jpg", ".png", ".ktx2", ".webp", ".dds", ".dds.gz", ".bin.dds.gz")
            for ext in exts:
                cand = Path(str(base) + ext)
                if cand.is_file():
                    return cand

            # if name like 0_1, also try fallback to 0
            name = base.name
            if "_" in name:
                fallback = base.with_name(name.split("_")[0])
                for ext in exts:
                    cand = Path(str(fallback) + ext)
                    if cand.is_file():
                        return cand

            # prefix match in same folder (e.g., 0_1_0.bin.dds.gz)
            parent = base.parent
            if parent.exists():
                prefix = name
                for item in parent.iterdir():
                    if item.is_file() and item.name.startswith(prefix):
                        return item

        # final fallback: return direct (will 404)
        return webroot / rel


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--webroot", required=True, help="Folder containing services, e.g. C:\\DZ\\i3s\\webroot")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()

    webroot = Path(args.webroot).resolve()
    if not webroot.exists():
        print(f"Missing webroot: {webroot}", file=sys.stderr)
        return 2

    httpd = ThreadingHTTPServer((args.host, args.port), I3SHandler)
    httpd.webroot = webroot  # type: ignore[attr-defined]
    httpd.viewer_root = Path(__file__).resolve().parent  # type: ignore[attr-defined]

    print(f"WEBROOT: {webroot}")
    print(f"LISTEN:  http://{args.host}:{args.port}/")
    print(f"STOP:    Ctrl+C")
    httpd.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
