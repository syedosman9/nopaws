"""Find input devices and decide which ones a lock should grab.

Classification uses udev's own labels (the same ones the desktop uses) plus
the key bitmask from sysfs, so it needs no root and opens no device.
"""

import enum
import struct
from collections.abc import Mapping
from dataclasses import dataclass

from evdev import ecodes

OWN_DEVICE_PREFIX = "nopaws"  # our future virtual device, never grab it

POWER_KEYS = frozenset(
    {ecodes.KEY_POWER, ecodes.KEY_POWER2, ecodes.KEY_SLEEP,
     ecodes.KEY_SUSPEND, ecodes.KEY_WAKEUP}
)
POINTER_TAGS = (
    "ID_INPUT_MOUSE", "ID_INPUT_TOUCHPAD", "ID_INPUT_TOUCHSCREEN",
    "ID_INPUT_POINTINGSTICK", "ID_INPUT_TABLET",
)


class Kind(enum.Enum):
    KEYBOARD = "keyboard"
    POINTER = "pointer"
    EXTRA_KEYS = "extra keys"  # media keys, laptop hotkeys
    POWER = "power button"
    SWITCH = "switch"
    OTHER = "other"


GRABBED_KINDS = frozenset({Kind.KEYBOARD, Kind.POINTER, Kind.EXTRA_KEYS})


@dataclass(frozen=True)
class Device:
    node: str
    name: str
    kind: Kind

    @property
    def grab(self) -> bool:
        return self.kind in GRABBED_KINDS


def classify(name: str, props: Mapping[str, str], keys: frozenset[int]) -> Kind:
    def has(tag: str) -> bool:
        return props.get(tag) == "1"

    if name.startswith(OWN_DEVICE_PREFIX):
        return Kind.OTHER
    if has("ID_INPUT_SWITCH"):
        return Kind.SWITCH
    if has("ID_INPUT_KEYBOARD"):
        return Kind.KEYBOARD
    if any(has(t) for t in POINTER_TAGS):
        return Kind.POINTER
    if has("ID_INPUT_KEY"):
        if keys and keys <= POWER_KEYS:
            return Kind.POWER
        return Kind.EXTRA_KEYS
    return Kind.OTHER


def parse_key_bitmask(text: str, word_bits: int = struct.calcsize("L") * 8) -> frozenset[int]:
    """Parse sysfs capabilities/key: hex words, most significant first."""
    codes = set()
    for index, word in enumerate(reversed(text.split())):
        value = int(word, 16)
        for bit in range(word_bits):
            if value >> bit & 1:
                codes.add(index * word_bits + bit)
    return frozenset(codes)


def from_udev(udev_device) -> Device | None:
    """Build a Device from a pyudev event device, or None if it isn't one."""
    node = udev_device.device_node
    if not node or not udev_device.sys_name.startswith("event"):
        return None
    parent = udev_device.parent
    name = (parent.properties.get("NAME", "") if parent else "").strip('"')
    try:
        keys = parse_key_bitmask(parent.attributes.asstring("capabilities/key"))
    except (AttributeError, KeyError, ValueError):
        keys = frozenset()
    return Device(node, name, classify(name, udev_device.properties, keys))


def discover(context=None) -> list[Device]:
    import pyudev

    context = context or pyudev.Context()
    found = (from_udev(d) for d in context.list_devices(subsystem="input"))
    return sorted((d for d in found if d), key=_node_order)


def _node_order(device: Device):
    tail = device.node.rsplit("event", 1)[-1]
    return (0, int(tail)) if tail.isdigit() else (1, device.node)


def format_table(devices: list[Device]) -> str:
    rows = [("DEVICE", "KIND", "LOCK", "NAME")]
    rows += [(d.node, d.kind.value, "grab" if d.grab else "-", d.name) for d in devices]
    widths = [max(len(r[i]) for r in rows) for i in range(3)]
    return "\n".join(
        "  ".join(cell.ljust(w) for cell, w in zip(r[:3], widths)) + "  " + r[3]
        for r in rows
    )
