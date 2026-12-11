"""Device grabbing. Milestone 1 only has a stub that grabs nothing."""

import logging

log = logging.getLogger(__name__)


class StubLocker:
    """Pretends to grab input devices. Safe to run anywhere."""

    def __init__(self) -> None:
        self.grabbed = False

    def grab(self) -> None:
        log.info("stub: would grab input devices now")
        self.grabbed = True

    def release(self) -> None:
        log.info("stub: would release input devices now")
        self.grabbed = False
