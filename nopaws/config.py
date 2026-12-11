"""Config file loading, validation and saving."""

import os
import tomllib
from dataclasses import dataclass, replace

from nopaws import pin as pin_mod

DEFAULT_PATH = "/etc/nopaws/config.toml"
DEFAULT_TIMEOUT_MINUTES = 30
MAX_TIMEOUT_MINUTES = 240  # there is deliberately no "never"
DEV_CAP_SECONDS = 30


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Config:
    timeout_minutes: int = DEFAULT_TIMEOUT_MINUTES
    unlock_pin_hash: str | None = None

    def lock_seconds(self, dev: bool) -> int:
        seconds = self.timeout_minutes * 60
        return min(seconds, DEV_CAP_SECONDS) if dev else seconds

    def with_pin(self, pin: str) -> "Config":
        return replace(self, unlock_pin_hash=pin_mod.hash_pin(pin))


def load(path: str = DEFAULT_PATH) -> Config:
    try:
        with open(path, "rb") as f:
            data = tomllib.load(f)
    except FileNotFoundError:
        return Config()
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path}: {e}") from e

    timeout = data.get("timeout_minutes", DEFAULT_TIMEOUT_MINUTES)
    if isinstance(timeout, bool) or not isinstance(timeout, int):
        raise ConfigError(f"{path}: timeout_minutes must be a whole number")
    if not 1 <= timeout <= MAX_TIMEOUT_MINUTES:
        raise ConfigError(
            f"{path}: timeout_minutes must be between 1 and {MAX_TIMEOUT_MINUTES}"
        )

    pin_hash = data.get("unlock_pin_hash")
    if pin_hash is not None and (
        not isinstance(pin_hash, str) or not pin_mod.is_valid_hash(pin_hash)
    ):
        raise ConfigError(f"{path}: unlock_pin_hash is not valid, run: sudo nopaws set-pin")
    return Config(timeout_minutes=timeout, unlock_pin_hash=pin_hash)


def save(cfg: Config, path: str = DEFAULT_PATH) -> None:
    """Write the config atomically, readable by its owner only (0600)."""
    lines = [
        "# nopaws config. Set the PIN with: sudo nopaws set-pin",
        f"timeout_minutes = {cfg.timeout_minutes}",
    ]
    if cfg.unlock_pin_hash:
        lines.append(f'unlock_pin_hash = "{cfg.unlock_pin_hash}"')
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, mode=0o755, exist_ok=True)
    tmp = f"{path}.tmp.{os.getpid()}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600)
    try:
        with os.fdopen(fd, "w") as f:
            f.write("\n".join(lines) + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise
