import sys
import types

from nopaws import cli
from nopaws.camera import PhotoStore


def test_describe_with_touches():
    out = cli.describe("status", {"ok": True, "locked": False, "touches": 2, "photos": ["/p/a.jpg"]})
    assert "touched 2 times during the last lock, 1 photo saved" in out
    assert "/p/a.jpg" in out


def test_describe_touches_while_frozen():
    out = cli.describe(
        "status",
        {"ok": True, "locked": True, "remaining_seconds": 5, "touches": 1, "photos": []},
    )
    assert "touched 1 time during this lock, 0 photos saved" in out


def test_describe_counts_photos_plural():
    out = cli.describe(
        "status", {"ok": True, "locked": False, "touches": 3, "photos": ["/p/a.jpg", "/p/b.jpg"]},
    )
    assert out.splitlines() == [
        "not frozen", "touched 3 times during the last lock, 2 photos saved", "/p/a.jpg", "/p/b.jpg",
    ]


def test_describe_without_touches_unchanged():
    assert cli.describe("status", {"ok": True, "locked": False, "touches": 0, "photos": []}) == "not frozen"
    assert cli.describe("status", {"ok": True, "locked": False}) == "not frozen"


def test_photos_lists_newest_first(tmp_path, capsys):
    store = PhotoStore(str(tmp_path))
    store.save(b"x", 1_700_000_000)
    store.save(b"y", 1_700_000_100)
    assert cli.main(["photos", "--photo-dir", str(tmp_path)]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2
    assert lines[0].split("  ")[1] > lines[1].split("  ")[1]
    assert lines[0].startswith("20") and lines[0].split("  ")[1].startswith(str(tmp_path))


def test_photos_empty(tmp_path, capsys):
    assert cli.main(["photos", "--photo-dir", str(tmp_path / "none")]) == 0
    assert capsys.readouterr().out.strip() == "no photos"


def test_photos_permission_error(tmp_path, capsys, monkeypatch):
    def boom(self):
        raise PermissionError
    monkeypatch.setattr(PhotoStore, "list", boom)
    assert cli.main(["photos", "--photo-dir", str(tmp_path)]) == 1
    assert "run this with sudo" in capsys.readouterr().err


def test_cat_registered():
    args = cli.build_parser().parse_args(["--socket", "/x/y/nopaws.sock", "cat"])
    assert args.command == "cat"


def test_cat_calls_catwin_main(monkeypatch):
    seen = []
    fake = types.ModuleType("nopaws.catwin")
    fake.main = lambda events: seen.append(events) or 3
    monkeypatch.setitem(sys.modules, "nopaws.catwin", fake)
    monkeypatch.setattr("nopaws.catwin", fake, raising=False)
    assert cli.main(["cat", "--events", "/x/e.sock"]) == 3
    assert seen == ["/x/e.sock"]
