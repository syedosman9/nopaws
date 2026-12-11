"""Config file loading and validation."""

import tomllib
from dataclasses import dataclass

DEFAULT_PATH = "/etc/nopaws/config.toml"
DEFAULT_TIMEOUT_MINUTES = 30
MAX_TIMEOUT_MINUTES = 240  # there is deliberately no "never"
DEV_CAP_SECONDS = 30


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Config:
    timeout_minutes: int = DEFAULT_TIMEOUT_MINUTES

    def lock_seconds(self, dev: bool) -> int:
        seconds = self.timeout_minutes * 60
        return min(seconds, DEV_CAP_SECONDS) if dev else seconds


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
    return Config(timeout_minutes=timeout)
