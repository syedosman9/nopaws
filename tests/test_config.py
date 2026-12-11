import pytest

from nopaws import config


def write(tmp_path, text):
    p = tmp_path / "config.toml"
    p.write_text(text)
    return str(p)


def test_missing_file_gives_defaults(tmp_path):
    cfg = config.load(str(tmp_path / "nope.toml"))
    assert cfg.timeout_minutes == 30
    assert cfg.lock_seconds(dev=False) == 1800


def test_dev_mode_caps_at_30_seconds(tmp_path):
    cfg = config.load(write(tmp_path, "timeout_minutes = 120\n"))
    assert cfg.lock_seconds(dev=True) == 30
    assert cfg.lock_seconds(dev=False) == 7200


@pytest.mark.parametrize("value", ["0", "-1", "241", "true", "1.5", '"never"', '"10"'])
def test_rejects_bad_timeouts(tmp_path, value):
    with pytest.raises(config.ConfigError):
        config.load(write(tmp_path, f"timeout_minutes = {value}\n"))


def test_rejects_broken_toml(tmp_path):
    with pytest.raises(config.ConfigError):
        config.load(write(tmp_path, "timeout_minutes = \n"))
