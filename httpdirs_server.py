"""Loopback Python HTTP file server with conditional writes for httpdirs."""
from functools import partial
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import re
import tempfile
from threading import Lock
from urllib.parse import unquote, urlsplit

import click

from httpdirs import FOLDERS, digest_file

WRITE_LOCK = Lock()
SHARED_FOLDERS = set(FOLDERS) | {"Download"}


class Handler(SimpleHTTPRequestHandler):
    def local_path(self):
        url = urlsplit(self.path)
        parts = unquote(url.path, errors="strict").strip("/").split("/")
        if url.netloc or url.query or url.fragment or not url.path.startswith("/"):
            raise ValueError("Invalid request path")
        if parts == [""]:
            parts = []
        if any(not part or part in {".", ".."} or "\\" in part or "\x00" in part
               or part.startswith(".httpdirs-") for part in parts):
            raise ValueError("Invalid path component")
        path = Path(self.directory)
        for part in parts:
            path = path / part
            if path.is_symlink():
                raise ValueError("Symbolic links are not served")
        return path, parts

    def send_head(self):
        try:
            path, _ = self.local_path()
        except ValueError as error:
            self.send_error(HTTPStatus.BAD_REQUEST, str(error))
            return None
        # A sync directory must list its contents even when it has index.html.
        if self.path.endswith("/") and path.is_dir():
            return self.list_directory(str(path))
        return super().send_head()

    def do_POST(self):
        previous = self.headers.get("X-Httpdirs-Previous", "")
        mtime = self.headers.get("X-Httpdirs-Mtime", "")
        size = self.headers.get("Content-Length", "")
        if (
            self.headers.get("Origin") is not None
            or self.headers.get_content_type() != "application/octet-stream"
            or not re.fullmatch(r"missing|[a-f0-9]{64}", previous)
            or not re.fullmatch(r"-?[0-9]{1,19}", mtime)
            or not re.fullmatch(r"[0-9]{1,19}", size)
        ):
            self.send_error(HTTPStatus.BAD_REQUEST, "Invalid upload headers")
            return

        scratch = None
        try:
            self.connection.settimeout(15)
            path, parts = self.local_path()
            if not SHARED_FOLDERS.intersection(parts[:-1]):
                raise ValueError("Upload must be under a configured shared folder")
            with WRITE_LOCK:
                path.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(
                    dir=path.parent, prefix=".httpdirs-", delete=False
                ) as stream:
                    scratch = Path(stream.name)
                    remaining = int(size)
                    while remaining:
                        block = self.rfile.read(min(remaining, 65536))
                        if not block:
                            raise OSError("Incomplete upload")
                        stream.write(block)
                        remaining -= len(block)
                path, _ = self.local_path()
                actual = digest_file(path) if path.exists() else "missing"
                if actual != previous:
                    self.send_error(HTTPStatus.PRECONDITION_FAILED, "Server file changed")
                    return
                os.utime(scratch, ns=(int(mtime), int(mtime)))
                if previous != "missing":
                    os.chmod(scratch, path.stat().st_mode & 0o777)
                os.replace(scratch, path)
        except (ValueError, OSError, OverflowError) as error:
            self.send_error(HTTPStatus.BAD_REQUEST, "Upload failed")
            self.log_error("%s", error)
            return
        finally:
            if scratch is not None:
                scratch.unlink(missing_ok=True)
        self.send_response(HTTPStatus.CREATED if previous == "missing" else HTTPStatus.NO_CONTENT)
        self.send_header("Content-Length", "0")
        self.end_headers()


@click.command()
@click.argument("folderpath", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("--port", type=click.IntRange(1, 65535), default=8085, show_default=True)
def main(folderpath, port):
    """Serve FOLDERPATH over loopback with GET and conditional POST support."""
    root = folderpath.resolve()
    with ThreadingHTTPServer(("127.0.0.1", port), partial(Handler, directory=str(root))) as server:
        click.echo(f"Serving {root} on http://127.0.0.1:{port}/")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
