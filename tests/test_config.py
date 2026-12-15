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


def test_save_and_load_pin(tmp_path):
    import os
    import stat

    path = str(tmp_path / "etc" / "config.toml")
    config.save(config.Config(timeout_minutes=45).with_pin("4719"), path)
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    text = open(path).read()
    assert "4719" not in text
    cfg = config.load(path)
    assert cfg.timeout_minutes == 45
    from nopaws import pin

    assert pin.verify("4719", cfg.unlock_pin_hash)


def test_rejects_bad_pin_hash(tmp_path):
    with pytest.raises(config.ConfigError):
        config.load(write(tmp_path, 'unlock_pin_hash = "plain1234"\n'))


def test_set_pin_cli(tmp_path, monkeypatch, capsys):
    from nopaws import cli, pin

    answers = iter(["4719", "4719"])
    monkeypatch.setattr("getpass.getpass", lambda prompt="": next(answers))
    path = str(tmp_path / "config.toml")
    assert cli.main(["set-pin", "--config", path]) == 0
    assert pin.verify("4719", config.load(path).unlock_pin_hash)


def test_set_pin_cli_mismatch(tmp_path, monkeypatch):
    from nopaws import cli

    answers = iter(["4719", "4718"])
    monkeypatch.setattr("getpass.getpass", lambda prompt="": next(answers))
    path = str(tmp_path / "config.toml")
    assert cli.main(["set-pin", "--config", path]) == 1
    assert config.load(path).unlock_pin_hash is None


def test_camera_default():
    assert config.Config().camera_device == "/dev/video0"


def test_camera_off(tmp_path):
    cfg = config.load(write(tmp_path, 'camera = "off"\n'))
    assert cfg.camera_device is None


@pytest.mark.parametrize("value", ['"video0"', "5", "true"])
def test_camera_invalid(tmp_path, value):
    with pytest.raises(config.ConfigError, match="camera"):
        config.load(write(tmp_path, f"camera = {value}\n"))


def test_save_keeps_camera(tmp_path):
    path = str(tmp_path / "config.toml")
    config.save(config.Config(camera="off").with_pin("1234"), path)
    cfg = config.load(path)
    assert cfg.camera == "off" and cfg.camera_device is None
    assert cfg.unlock_pin_hash
