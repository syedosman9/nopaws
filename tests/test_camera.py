import os
import re
import stat
import time

import pytest

from nopaws.camera import PhotoStore, capture


def fake(tmp_path, body):
    p = tmp_path / "ffmpeg"
    p.write_text("#!/bin/sh\n" + body + "\n")
    p.chmod(0o755)
    return str(p)


def test_capture_returns_stdout(tmp_path):
    f = fake(tmp_path, "printf JPEGDATA")
    assert capture("/dev/video0", ffmpeg=f) == b"JPEGDATA"


def test_capture_none_on_failure(tmp_path):
    f = fake(tmp_path, "exit 1")
    assert capture("/dev/video0", ffmpeg=f) is None


def test_capture_none_on_empty_output(tmp_path):
    f = fake(tmp_path, "exit 0")
    assert capture("/dev/video0", ffmpeg=f) is None


def test_capture_none_on_timeout(tmp_path):
    f = fake(tmp_path, "exec sleep 10")
    start = time.monotonic()
    assert capture("/dev/video0", timeout=0.5, ffmpeg=f) is None
    assert time.monotonic() - start < 2


def test_capture_none_when_ffmpeg_missing():
    assert capture("/dev/video0", ffmpeg="/nonexistent") is None


def test_save_modes_and_name(tmp_path):
    d = tmp_path / "photos"
    store = PhotoStore(str(d))
    path = store.save(b"x", time.time())
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(d).st_mode) == 0o700
    assert re.fullmatch(r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d\.jpg", os.path.basename(path))


def test_save_same_second_gets_suffix(tmp_path):
    store = PhotoStore(str(tmp_path / "p"))
    a = store.save(b"x", 1000.0)
    b = store.save(b"y", 1000.0)
    assert a.endswith(".jpg") and not a.endswith("-2.jpg")
    assert b.endswith("-2.jpg")


def test_keep_newest(tmp_path):
    store = PhotoStore(str(tmp_path / "p"), keep=3)
    paths = [store.save(b"x", 1000.0 + i * 10) for i in range(5)]
    assert store.list() == list(reversed(paths[2:]))


def test_list_missing_dir_is_empty(tmp_path):
    assert PhotoStore(str(tmp_path / "none")).list() == []


def test_capture_timeout_with_child_holding_pipe(tmp_path):
    f = fake(tmp_path, "sleep 10")
    start = time.monotonic()
    assert capture("/dev/video0", timeout=0.5, ffmpeg=f) is None
    assert time.monotonic() - start < 2


def test_capture_failure_logs(tmp_path, caplog):
    f = fake(tmp_path, "exit 1")
    with caplog.at_level("WARNING"):
        assert capture("/dev/video0", ffmpeg=f) is None
    assert "camera failed:" in caplog.text


def test_save_failed_write_leaves_no_file(tmp_path, monkeypatch):
    d = tmp_path / "p"
    store = PhotoStore(str(d))

    def boom(fd, data):
        raise OSError("disk full")

    monkeypatch.setattr(os, "write", boom)
    with pytest.raises(OSError):
        store.save(b"x", 1000.0)
    assert os.listdir(d) == []
