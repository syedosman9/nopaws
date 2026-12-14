"""Webcam capture and the on-disk store of intruder photos."""

import logging
import os
import signal
import subprocess
import time

log = logging.getLogger(__name__)

DEFAULT_PHOTO_DIR = "/var/lib/nopaws/photos"


def _kill_group(proc: subprocess.Popen) -> None:
    """SIGKILL the whole process group, then reap without blocking on pipes."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        proc.kill()
    for pipe in (proc.stdout, proc.stderr):
        if pipe:
            pipe.close()
    try:
        proc.wait(timeout=1)
    except subprocess.TimeoutExpired:
        pass


def capture(device: str, timeout: float = 5.0, ffmpeg: str = "ffmpeg") -> bytes | None:
    """Grab one JPEG from the camera. Returns None on any failure; never raises."""
    cmd = [
        ffmpeg, "-loglevel", "error", "-f", "v4l2", "-i", device,
        "-vf", r"select=gte(n\,10)", "-frames:v", "1",
        "-f", "image2pipe", "-vcodec", "mjpeg", "-",
    ]
    try:
        proc = subprocess.Popen(
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, start_new_session=True,
        )
    except Exception as exc:
        log.warning("camera failed: %s", exc)
        return None
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_group(proc)
        log.warning("camera failed: timed out after %ss", timeout)
        return None
    except Exception as exc:
        _kill_group(proc)
        log.warning("camera failed: %s", exc)
        return None
    if proc.returncode != 0:
        err = err.decode(errors="replace").strip()[:200]
        log.warning("camera failed: exit %d %s", proc.returncode, err)
        return None
    if not out:
        log.warning("camera failed: empty output")
        return None
    return out


def _order(path: str) -> tuple[str, int]:
    """Sort key from the file name: timestamp, then clash suffix."""
    stem = os.path.basename(path)[:-len(".jpg")]
    base, sep, num = stem[:19], stem[19:], 1
    if sep.startswith("-") and sep[1:].isdigit():
        num = int(sep[1:])
    return base, num


class PhotoStore:
    """Directory of timestamped JPEGs, pruned to the newest `keep`."""

    def __init__(self, directory: str, keep: int = 100) -> None:
        self.directory = directory
        self.keep = keep

    def save(self, data: bytes, taken_at: float) -> str:
        os.makedirs(self.directory, mode=0o700, exist_ok=True)
        stamp = time.strftime("%Y-%m-%d_%H-%M-%S", time.localtime(taken_at))
        n = 1
        while True:
            name = f"{stamp}.jpg" if n == 1 else f"{stamp}-{n}.jpg"
            path = os.path.join(self.directory, name)
            try:
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                break
            except FileExistsError:
                n += 1
        try:
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view):]
        except BaseException:
            os.close(fd)
            os.unlink(path)
            raise
        os.close(fd)
        self._prune()
        return path

    def list(self) -> list[str]:
        """Photo paths, newest first. Empty if the directory is missing."""
        try:
            names = os.listdir(self.directory)
        except FileNotFoundError:
            return []
        paths = [os.path.join(self.directory, n) for n in names if n.endswith(".jpg")]
        paths.sort(key=_order, reverse=True)
        return paths

    def _prune(self) -> None:
        for path in self.list()[self.keep:]:
            try:
                os.unlink(path)
            except OSError as exc:
                log.warning("could not delete old photo %s: %s", path, exc)
