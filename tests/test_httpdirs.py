import fcntl
from functools import partial
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Thread
import time
from urllib.error import HTTPError
from urllib.request import Request

from click.testing import CliRunner
import pytest

import httpdirs
from httpdirs_server import Handler, main as server_cli


@pytest.fixture
def trees(tmp_path):
    remote, local = tmp_path / "remote", tmp_path / "local"
    for folder in ("MyStuff", "Documents", "Download"):
        (remote / folder).mkdir(parents=True)
    local.mkdir()
    with ThreadingHTTPServer(("127.0.0.1", 0), partial(Handler, directory=str(remote))) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield remote, local, f"http://127.0.0.1:{server.server_port}/"
        finally:
            server.shutdown()
            thread.join()


@pytest.fixture
def runner(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    return CliRunner()


@pytest.mark.parametrize(("path", "expected"), [
    (".", "http://127.0.0.1:8085/"),
    ("/sdcard/Project #1", "http://127.0.0.1:8085/Project%20%231/"),
    ("~/storage/shared/Projects", "http://127.0.0.1:8085/Projects/"),
    ("http://localhost:8090/a%20b/", "http://127.0.0.1:8090/a%20b/"),
    ("http://localhost", "http://127.0.0.1:80/"),
])
def test_source_paths(path, expected):
    assert httpdirs.source_url(path) == expected


@pytest.mark.parametrize("path", ["../x", "https://localhost:8085", "http://example.com",
                                 "http://user@localhost", "http://localhost/x?y=z"])
def test_invalid_source_path(path):
    with pytest.raises(ValueError):
        httpdirs.source_url(path)


def test_directory_listing_filters_unusable_links():
    parser = httpdirs.DirectoryLinks()
    parser.feed('<div href="ignored"></div><a href="folder/">folder</a>'
                '<a href="a%23b">file</a><a href="../">parent</a>'
                '<a href="a%2Fb">nested</a><a href="http://elsewhere">external</a>'
                '<a href="x?y">query</a><a href="x#y">fragment</a><a>empty</a>')
    assert parser.entries == [("folder", True), ("a#b", False)]


def test_download_upload_and_manifest_index(trees, runner, monkeypatch):
    remote, local, url = trees
    (remote / "MyStuff/index.html").write_text("index")
    (remote / "Download/phone.txt").write_text("download")
    (local / "documents/nested").mkdir(parents=True)
    (local / "documents/nested/a # b.txt").write_text("upload")
    (local / "documents/nested/decline.txt").write_text("declined")
    monkeypatch.chdir(local)
    try:
        result = runner.invoke(httpdirs.cli, ["serve", url], input="y\nn\n")
        assert result.exit_code == 0, result.output
        assert (local / "mystuff/index.html").read_text() == "index"
        assert (local / "downloads/phone.txt").read_text() == "download"
        assert (remote / "Documents/nested/a # b.txt").read_text() == "upload"
        assert not (remote / "Documents/nested/decline.txt").exists()
        duplicate = runner.invoke(httpdirs.cli, ["serve", url])
        assert duplicate.exit_code == 1 and "already running" in duplicate.output
    finally:
        assert runner.invoke(httpdirs.cli, ["stop"]).exit_code == 0


@pytest.mark.parametrize(("mode", "answer", "expected"), [
    ("server", "", "remote"), ("local", "", "local"),
    ("ask", "l\n", "local"), ("ask", "s\n", "remote"),
    ("ask", "la\n", "local"), ("ask", "sa\n", "remote"),
])
def test_conflict_master_modes(trees, runner, monkeypatch, mode, answer, expected):
    remote, local, url = trees
    (local / "mystuff").mkdir()
    (local / "mystuff/file").write_text("local")
    (remote / "MyStuff/file").write_text("remote")
    monkeypatch.chdir(local)
    try:
        result = runner.invoke(httpdirs.cli, ["serve", url, "--master", mode], input=answer)
        assert result.exit_code == 0, result.output
        assert (local / "mystuff/file").read_text() == expected
        assert (remote / "MyStuff/file").read_text() == expected
    finally:
        assert runner.invoke(httpdirs.cli, ["stop", str(local.parent)]).exit_code == 0


def test_quit_is_uppercase_and_never_starts_worker(trees, runner, monkeypatch):
    remote, local, url = trees
    (local / "mystuff").mkdir()
    (local / "mystuff/file").write_text("local")
    (remote / "MyStuff/file").write_text("remote")
    monkeypatch.chdir(local)
    result = runner.invoke(httpdirs.cli, ["serve", url, "--master", "ask"], input="q\nQ\n")
    assert result.exit_code == 0, result.output
    assert result.output.count("Master copy for") == 2
    assert "No background worker" in result.output
    assert "Stopped 0" in runner.invoke(httpdirs.cli, ["stop"]).output
    assert (remote / "MyStuff/file").read_text() == "remote"


@pytest.mark.parametrize(("delta", "expected"), [(-10, "remote"), (10, "local")])
def test_newest_timestamp_wins(trees, tmp_path, delta, expected):
    remote, local, url = trees
    (local / "mystuff").mkdir()
    a, b = remote / "MyStuff/file", local / "mystuff/file"
    a.write_text("remote")
    b.write_text("local")
    os.utime(a, (1000, 1000))
    os.utime(b, (1000 + delta, 1000 + delta))
    httpdirs.sync_once(local, url, httpdirs.Decisions(None, False), tmp_path / "stop")
    assert a.read_text() == b.read_text() == expected
    assert int(a.stat().st_mtime) == int(b.stat().st_mtime)


def test_unavailable_and_ambiguous_timestamps_defer(capsys, tmp_path):
    decisions = httpdirs.Decisions(None, False)
    path = tmp_path / "file"
    assert decisions.choose(path, None, 101) is None
    assert decisions.choose(path, 100, 100.95) is None
    assert not decisions.upload_new(path)
    assert capsys.readouterr().out.count("Decision needed") == 1


def test_reuse_applies_to_remaining_conflicts(monkeypatch, tmp_path):
    answers = iter(["la"])
    monkeypatch.setattr(httpdirs.click, "prompt", lambda *args, **kwargs: next(answers))
    decisions = httpdirs.Decisions("ask", True)
    assert decisions.choose(tmp_path / "a", None, 1) == "local"
    assert decisions.choose(tmp_path / "b", 100, 1) == "local"


def test_background_updates_and_recursive_stop(trees, runner, monkeypatch):
    remote, local, url = trees
    sub, sibling = local / "child", local.with_name("other")
    sub.mkdir()
    sibling.mkdir()
    (remote / "MyStuff/file").write_text("first")
    try:
        for target in (local, sub, sibling):
            monkeypatch.chdir(target)
            result = runner.invoke(httpdirs.cli, ["serve", url, "--master", "server", "--interval", "1"])
            assert result.exit_code == 0, result.output
        monkeypatch.chdir(local)
        assert "Stopped 2" in runner.invoke(httpdirs.cli, ["stop"]).output
        (remote / "MyStuff/file").write_text("second")
        deadline = time.monotonic() + 8
        while (sibling / "mystuff/file").read_text() != "second":
            assert time.monotonic() < deadline
            time.sleep(0.1)
        assert (local / "mystuff/file").read_text() == "first"
        assert (sub / "mystuff/file").read_text() == "first"
        assert "Stopped 1" in runner.invoke(httpdirs.cli, ["stop", str(sibling)]).output
    finally:
        runner.invoke(httpdirs.cli, ["stop", str(local.parent)])


def test_server_rejects_invalid_uploads_and_stale_writes(trees, tmp_path):
    remote, _, url = trees
    file = tmp_path / "file"
    file.write_text("first")
    httpdirs.upload(url + "Documents/test", file, None)
    file.write_text("second")
    with pytest.raises(HTTPError, match="412"):
        httpdirs.upload(url + "Documents/test", file, None)
    with pytest.raises(HTTPError, match="400"):
        httpdirs.upload(url + "outside/file", file, None)
    with pytest.raises(HTTPError, match="400"):
        httpdirs.HTTP.open(Request(url + "Documents/test", data=b"broken"))
    (remote / "Documents/link").symlink_to(tmp_path)
    with pytest.raises(HTTPError, match="400"):
        httpdirs.upload(url + "Documents/link/test", file, None)
    with pytest.raises(HTTPError, match="400"):
        httpdirs.listing(url + "Documents/%2e%2e/")
    assert (remote / "Documents/test").read_text() == "first"
    assert not list(remote.rglob(".httpdirs-*"))


def test_missing_source_folders_and_file_directory_conflict(trees, tmp_path, capsys):
    remote, local, url = trees
    (remote / "Documents").rmdir()
    (local / "documents").mkdir()
    (local / "mystuff").mkdir()
    (local / "mystuff/collision").mkdir()
    (remote / "MyStuff/collision").write_text("keep")
    (local / "documents/file").write_text("new")
    httpdirs.sync_once(local, url, httpdirs.Decisions(None, False), tmp_path / "stop")
    output = capsys.readouterr()
    assert "Decision needed" in output.out
    assert "File and directory have the same path" in output.err
    assert (remote / "MyStuff/collision").read_text() == "keep"
    assert not (remote / "Documents").exists()


def test_cli_errors_and_invalid_metadata(runner, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    assert runner.invoke(httpdirs.cli, ["serve", "../bad"]).exit_code == 2
    assert runner.invoke(httpdirs.cli, ["serve", ".", "--interval", "0"]).exit_code == 2
    assert runner.invoke(httpdirs.cli, ["serve", ".", "--master", "other"]).exit_code == 2
    job = httpdirs.state_root() / "bad"
    job.mkdir()
    (job / "job.json").write_text("{")
    assert "Stopped 0" in runner.invoke(httpdirs.cli, ["stop"]).output

    def fail(*args):
        raise OSError("server unavailable")

    monkeypatch.setattr(httpdirs, "sync_once", fail)
    result = runner.invoke(httpdirs.cli, ["serve", "."])
    assert result.exit_code == 1 and "server unavailable" in result.output


def test_stop_times_out_if_worker_cannot_exit(runner, monkeypatch, tmp_path):
    job = httpdirs.state_root() / "job"
    job.mkdir()
    (job / "job.json").write_text(json.dumps({"target": str(tmp_path), "token": "token"}))
    monkeypatch.setattr(httpdirs.time, "monotonic", iter([0, 0, 10]).__next__)
    monkeypatch.setattr(httpdirs.time, "sleep", lambda _: None)
    with (job / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        result = runner.invoke(httpdirs.cli, ["stop", str(tmp_path)])
    assert result.exit_code == 1
    assert "Stop requested" in result.output


def test_server_cli_and_graceful_shutdown(runner, tmp_path, monkeypatch):
    class Server:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def serve_forever(self):
            raise KeyboardInterrupt

    def build(address, handler):
        assert address == ("127.0.0.1", 8181)
        assert handler.keywords["directory"] == str(tmp_path)
        return Server()

    monkeypatch.setattr("httpdirs_server.ThreadingHTTPServer", build)
    assert runner.invoke(server_cli, [str(tmp_path / "missing")]).exit_code == 2
    result = runner.invoke(server_cli, [str(tmp_path), "--port", "8181"])
    assert result.exit_code == 0 and "8181" in result.output


def test_module_entry_points():
    for module in ("httpdirs", "httpdirs_server"):
        output = subprocess.check_output([sys.executable, "-m", module, "--help"], text=True)
        assert "Usage:" in output


def test_non_file_and_symlink_are_rejected(tmp_path):
    link = tmp_path / "link"
    link.symlink_to(tmp_path)
    with pytest.raises(ValueError, match="symbolic link"):
        httpdirs.directory(link)
    for path in (link, tmp_path, tmp_path / "missing"):
        with pytest.raises(ValueError, match="non-regular"):
            httpdirs.digest_file(path)
        with pytest.raises(ValueError, match="non-regular"):
            httpdirs.upload("http://localhost:8085/", path, None)


def test_stop_marker_and_no_redirect(tmp_path):
    marker = tmp_path / "stop"
    marker.touch()
    with pytest.raises(httpdirs.StopSync):
        httpdirs.check_stop(marker)
    assert httpdirs.NoRedirect().redirect_request(None, None, 302, "", {}, "") is None


def test_file_is_not_a_directory_listing(trees):
    remote, _, url = trees
    (remote / "MyStuff/file.bin").write_bytes(b"data")
    with pytest.raises(ValueError, match="Expected a directory"):
        httpdirs.listing(url + "MyStuff/file.bin")


def test_missing_last_modified():
    from types import SimpleNamespace
    assert httpdirs.modified_time(SimpleNamespace(headers={})) is None
    assert httpdirs.modified_time(SimpleNamespace(headers={"Last-Modified": "invalid"})) is None


def test_worker_reports_failed_poll_then_stops(tmp_path, monkeypatch, capsys):
    job = tmp_path / "job"
    job.mkdir()
    fd = os.open(job / "lock", os.O_CREAT | os.O_RDWR)

    def fail_once(*args):
        (job / "stop-token").touch()
        raise OSError("lost connection")

    monkeypatch.setattr(httpdirs, "sync_once", fail_once)
    httpdirs.worker(tmp_path, "http://localhost/", job, "token", 0.01, fd, "", "")
    result = capsys.readouterr()
    assert "lost connection" in result.err and "Sync stopped" in result.out
    assert not (job / "stop-token").exists()
    with pytest.raises(OSError):
        os.fstat(fd)


def test_cli_reports_spawn_error(runner, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(httpdirs, "sync_once", lambda *args: None)

    def fail(*args, **kwargs):
        raise OSError("spawn failed")

    monkeypatch.setattr(httpdirs.subprocess, "Popen", fail)
    result = runner.invoke(httpdirs.cli, ["serve", "."])
    assert result.exit_code == 1 and "spawn failed" in result.output


def test_file_conflict_preserves_concurrent_local_edit(trees, tmp_path, monkeypatch):
    remote, local, url = trees
    a, b = remote / "MyStuff/file", local / "file"
    a.write_text("server")
    b.write_text("local")
    decisions = httpdirs.Decisions("server", False)

    def choose(*args):
        b.write_text("concurrent edit")
        return "server"

    monkeypatch.setattr(decisions, "choose", choose)
    with pytest.raises(OSError, match="Local file changed"):
        httpdirs.reconcile_file(url + "MyStuff/file", b, True, decisions, tmp_path / "stop")
    assert b.read_text() == "concurrent edit"
    assert not list(local.glob(".httpdirs-*"))


def test_download_interruption_leaves_no_partial_file(trees, tmp_path, monkeypatch):
    remote, local, url = trees
    (remote / "MyStuff/file").write_bytes(b"content")
    marker = tmp_path / "stop"
    marker.touch()
    with pytest.raises(httpdirs.StopSync):
        httpdirs.reconcile_file(url + "MyStuff/file", local / "file", True,
                                httpdirs.Decisions("server", False), marker)
    assert not list(local.iterdir())


def test_failed_replace_removes_placeholder(trees, tmp_path, monkeypatch):
    remote, local, url = trees
    (remote / "MyStuff/file").write_bytes(b"content")

    def fail(*args):
        raise OSError("replace failed")

    monkeypatch.setattr(httpdirs.os, "replace", fail)
    with pytest.raises(OSError, match="replace failed"):
        httpdirs.reconcile_file(url + "MyStuff/file", local / "file", True,
                                httpdirs.Decisions("server", False), tmp_path / "stop")
    assert not list(local.iterdir())


def test_background_defers_equal_second_conflict(trees, tmp_path, capsys):
    remote, local, url = trees
    a, b = remote / "MyStuff/file", local / "file"
    a.write_text("remote")
    b.write_text("local")
    for file in (a, b):
        os.utime(file, (1000, 1000))
    httpdirs.reconcile_file(url + "MyStuff/file", b, True,
                            httpdirs.Decisions(None, False), tmp_path / "stop")
    assert "Decision needed" in capsys.readouterr().out
    assert b.read_text() == "local"
    assert not list(local.glob(".httpdirs-*"))


def test_missing_and_unreadable_server_folders(trees, tmp_path, capsys):
    remote, local, url = trees
    (remote / "Documents").rmdir()
    (remote / "MyStuff").rmdir()
    (remote / "MyStuff").symlink_to(tmp_path)
    httpdirs.sync_once(local, url, httpdirs.Decisions("server", False), tmp_path / "stop")
    assert "mystuff: HTTP Error 400" in capsys.readouterr().err
    assert not (local / "documents").exists()
    assert not (local / "mystuff").exists()
