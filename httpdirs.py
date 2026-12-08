"""Pull directory listings from a Python http.server."""
import fcntl
import hashlib
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.parse import quote, unquote, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4

import click

HOST = "http://127.0.0.1:8085"
FOLDERS = {"MyStuff": "mystuff", "Documents": "documents", "Downloads": "downloads"}
TIMEOUT = 5


class StopSync(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


HTTP = build_opener(ProxyHandler({}), NoRedirect())


class DirectoryLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.entries = []

    def handle_starttag(self, tag, attrs):
        if tag != "a":
            return
        href = dict(attrs).get("href") or ""
        decoded = unquote(href)
        name = decoded.rstrip("/")
        if (
            not name or name in {".", ".."} or "/" in name or "\\" in name
            or "\x00" in name or urlsplit(href).scheme
            or urlsplit(href).query or urlsplit(href).fragment
        ):
            return
        self.entries.append((name, decoded.endswith("/")))


def source_url(value):
    value = value.strip()
    host = HOST
    if "://" in value:
        parsed = urlsplit(value)
        if (
            parsed.scheme != "http" or parsed.hostname not in {"localhost", "127.0.0.1"}
            or parsed.username or parsed.password
            or parsed.query or parsed.fragment
        ):
            raise ValueError("Use a path or a localhost HTTP URL.")
        host = f"http://127.0.0.1:{parsed.port or 80}"
        value = unquote(parsed.path)
    else:
        for prefix in ("/storage/emulated/0", "/storage/self/primary", "/sdcard",
                       "~/storage/shared", "$HOME/storage/shared"):
            if value == prefix or value.startswith(prefix + "/"):
                value = value[len(prefix):]
                break
    parts = [part for part in value.split("/") if part not in {"", "."}]
    if ".." in parts:
        raise ValueError("Parent-directory components are unsupported.")
    return host + "/" + "".join(quote(part, safe="") + "/" for part in parts)


def state_root():
    base = os.environ.get("XDG_STATE_HOME")
    root = Path(base).expanduser() if base else Path.home() / ".local" / "state"
    root = root / "httpdirs"
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    return root


def is_running(job):
    with (job / "lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        return False


def check_stop(marker):
    if marker.exists():
        raise StopSync


def listing(url):
    with HTTP.open(url, timeout=TIMEOUT) as response:
        if response.headers.get_content_type() != "text/html":
            raise ValueError(f"Expected a directory listing at {url}")
        parser = DirectoryLinks()
        parser.feed(response.read().decode(response.headers.get_content_charset() or "utf-8"))
        return parser.entries


def directory(path):
    if path.is_symlink():
        raise ValueError(f"Skipping symbolic link {path}")
    path.mkdir(exist_ok=True)


def digest_file(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Skipping non-regular file {path}")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(65536), b""):
            digest.update(block)
    return digest.hexdigest()


def modified_time(response):
    try:
        return int(parsedate_to_datetime(response.headers["Last-Modified"]).timestamp())
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def upload(url, path, expected):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Skipping non-regular file {path}")
    with path.open("rb") as stream:
        stat = os.fstat(stream.fileno())
        request = Request(url, data=stream, method="POST", headers={
            "Content-Length": str(stat.st_size),
            "Content-Type": "application/octet-stream",
            "X-Httpdirs-Previous": expected or "missing",
            "X-Httpdirs-Mtime": str(stat.st_mtime_ns),
        })
        with HTTP.open(request, timeout=TIMEOUT):
            pass


class Decisions:
    def __init__(self, master, interactive):
        self.master = master
        self.interactive = interactive
        self.all = None
        self.reported = set()

    def defer(self, path):
        if path not in self.reported:
            click.echo(f"Decision needed: {path}. Stop the job and run serve again.")
            self.reported.add(path)

    def upload_new(self, path):
        if self.interactive:
            return click.confirm(f"Upload local-only file {str(path)!r}?")
        self.defer(path)
        return False

    def choose(self, path, server_time, local_time):
        if self.master in {"local", "server"}:
            return self.master
        if self.all:
            return self.all
        if self.master != "ask" and server_time is not None:
            # Python http.server rounds Last-Modified down to a whole second.
            if local_time < server_time:
                return "server"
            if local_time >= server_time + 1:
                return "local"
        if not self.interactive:
            self.defer(path)
            return None
        choice = click.prompt(
            f"Master copy for {str(path)!r}",
            type=click.Choice(["l", "s", "la", "sa", "Q"], case_sensitive=True),
        )
        if choice == "Q":
            raise StopSync
        selected = "local" if choice.startswith("l") else "server"
        if choice.endswith("a"):
            self.all = selected
        return selected


def reconcile_file(url, path, exists_remote, decisions, marker):
    if not exists_remote:
        if decisions.upload_new(path):
            check_stop(marker)
            upload(url, path, None)
        return

    scratch = None
    try:
        digest = hashlib.sha256()
        with HTTP.open(url, timeout=TIMEOUT) as response, tempfile.NamedTemporaryFile(
            dir=path.parent, prefix=".httpdirs-", delete=False
        ) as output:
            scratch = Path(output.name)
            server_time = modified_time(response)
            while True:
                check_stop(marker)
                block = response.read(65536)
                if not block:
                    break
                digest.update(block)
                output.write(block)
            if response.length not in (None, 0):
                raise OSError(f"Incomplete download: {url}")

        remote_digest = digest.hexdigest()
        local_digest = None
        if path.is_symlink() or path.exists():
            local_digest = digest_file(path)
            if local_digest == remote_digest:
                return
            master = decisions.choose(path, server_time, path.stat().st_mtime)
        else:
            master = "server"
        check_stop(marker)

        if master is None:
            return
        if local_digest is None:
            if path.exists() or path.is_symlink():
                raise OSError(f"Local file appeared during sync: {path}")
        elif digest_file(path) != local_digest:
            raise OSError(f"Local file changed during sync: {path}")

        if master == "local":
            upload(url, path, remote_digest)
        else:
            if server_time is not None:
                os.utime(scratch, (server_time, server_time))
            if local_digest is not None:
                os.chmod(scratch, path.stat().st_mode & 0o777)
            else:
                # Reserve the destination without replacing an existing file.
                with path.open("xb"):
                    pass
                try:
                    os.replace(scratch, path)
                except OSError:
                    path.unlink()
                    raise
                return
            os.replace(scratch, path)
    finally:
        if scratch is not None:
            scratch.unlink(missing_ok=True)


def sync_folder(url, path, decisions, marker, entries):
    check_stop(marker)
    directory(path)
    remote = dict(entries)
    local = {child.name: child for child in path.iterdir()
             if not child.name.startswith(".httpdirs-") and not child.is_symlink()}
    for name in sorted(remote.keys() | local.keys()):
        check_stop(marker)
        child = path / name
        child_url = url + quote(name, safe="")
        try:
            local_dir = name in local and child.is_dir()
            remote_dir = remote.get(name, False)
            if name in remote and name in local and local_dir != remote_dir:
                raise ValueError("File and directory have the same path")
            if local_dir or remote_dir:
                address = child_url + "/"
                contents = listing(address) if remote_dir else []
                sync_folder(address, child, decisions, marker, contents)
            else:
                reconcile_file(child_url, child, name in remote, decisions, marker)
        except (OSError, ValueError) as error:
            click.echo(f"{child}: {error}", err=True)


def sync_once(target, url, decisions, marker):
    root = dict(listing(url))
    for remote, local in FOLDERS.items():
        check_stop(marker)
        if remote == "Downloads" and remote not in root and root.get("Download"):
            remote = "Download"
        address = url + remote + "/"
        try:
            try:
                entries = listing(address)
            except HTTPError as error:
                if error.code != 404:
                    raise
                if not (target / local).exists():
                    continue
                entries = []
            sync_folder(address, target / local, decisions, marker, entries)
        except (OSError, ValueError) as error:
            click.echo(f"{local}: {error}", err=True)


def worker(target, url, job, token, interval, lock_fd, master, reuse):
    marker = job / ("stop-" + token)
    decisions = Decisions(master, interactive=False)
    decisions.all = reuse or None
    try:
        while True:
            deadline = time.monotonic() + interval
            while time.monotonic() < deadline:
                check_stop(marker)
                time.sleep(min(0.25, max(0, deadline - time.monotonic())))
            try:
                sync_once(target, url, decisions, marker)
            except (OSError, ValueError) as error:
                click.echo(str(error), err=True)
    except StopSync:
        click.echo("Sync stopped.")
    finally:
        marker.unlink(missing_ok=True)
        os.close(lock_fd)


@click.group()
def cli():
    """Synchronize shared folders with your current directory."""


@cli.command()
@click.argument("folderpath")
@click.option("--master", type=click.Choice(["server", "local", "ask"]),
              help="Choose how to resolve files that differ on both sides.")
@click.option("--interval", type=click.IntRange(min=1), default=15, show_default=True)
def serve(folderpath, master, interval):
    """Reconcile FOLDERPATH from the server, then sync in the background."""
    try:
        url = source_url(folderpath)
    except ValueError as error:
        raise click.BadParameter(str(error), param_hint="folderpath") from error
    target = Path.cwd().resolve()
    job = state_root() / hashlib.sha256(os.fsencode(target)).hexdigest()
    job.mkdir(exist_ok=True, mode=0o700)
    with (job / "lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise click.ClickException(f"Sync already running for {target}") from error
        previous = job / "job.json"
        token = uuid4().hex
        pending = job / "job.json.tmp"
        pending.write_text(json.dumps({"target": str(target), "source": url, "token": token}))
        pending.replace(previous)
        marker = job / ("stop-" + token)
        decisions = Decisions(master, interactive=True)
        try:
            sync_once(target, url, decisions, marker)
            check_stop(marker)
        except StopSync:
            marker.unlink(missing_ok=True)
            click.echo("Sync stopped. No background worker was started.")
            return
        except (OSError, ValueError) as error:
            raise click.ClickException(f"Could not reconcile {url}: {error}") from error
        finally:
            marker.unlink(missing_ok=True)
        log_path = job / "sync.log"
        try:
            with log_path.open("ab") as log:
                subprocess.Popen(
                    [sys.executable, str(Path(__file__).resolve()), "_worker", str(target),
                     url, str(job), token, str(interval), str(lock.fileno()), master or "",
                     decisions.all or ""],
                    stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True,
                    pass_fds=(lock.fileno(),),
                )
        except OSError as error:
            raise click.ClickException(f"Could not start sync: {error}") from error
    click.echo(f"Syncing {url} to {target} in the background. Log: {log_path}")


@cli.command()
@click.argument("folderpath", required=False, type=click.Path(path_type=Path))
def stop(folderpath):
    """Stop syncs rooted at FOLDERPATH (default: current directory) or below it."""
    target = (folderpath or Path.cwd()).resolve()
    jobs = []
    for metadata in state_root().glob("*/job.json"):
        try:
            record = json.loads(metadata.read_text())
            destination = Path(record["target"])
        except (OSError, ValueError, KeyError):
            continue
        if target != destination and target not in destination.parents:
            continue
        if is_running(metadata.parent):
            marker = metadata.parent / ("stop-" + record["token"])
            marker.touch()
            jobs.append((metadata.parent, marker))
    deadline = time.monotonic() + TIMEOUT + 2
    while time.monotonic() < deadline:
        if not any(marker.exists() and is_running(job) for job, marker in jobs):
            click.echo(f"Stopped {len(jobs)} sync job(s).")
            return
        time.sleep(0.1)
    raise click.ClickException("Stop requested. A worker is still finishing its current operation.")


if __name__ == "__main__":
    if len(sys.argv) == 10 and sys.argv[1] == "_worker":
        target, url, job, token, interval, lock_fd, master, reuse = sys.argv[2:]
        worker(Path(target), url, Path(job), token, int(interval), int(lock_fd), master, reuse)
    else:
        cli()
