import json
import ipaddress
import math
import os
import tempfile
from dataclasses import asdict, dataclass, field


VERSION = 2
MAX_MASTERS = 16
MAX_NUMBER = 1000000
MAX_INTERVAL = 1000000
MIN_MULTIPLIER = 0.01
MAX_MULTIPLIER = 1000.0
RESYNC_COMMANDS = ("FastSync",)
ADJUST_COMMANDS = ("LearnSpeed","Learn", "ReSync", "FastSync",)


@dataclass(frozen=True)
class MasterConfig:
    number: int = 14
    resync_command: str = "FastSync"
    adjust_command: str = "LearnSpeed"
    multiplier: float = 1.0
    resync_beats: int = 8


@dataclass(frozen=True)
class Patch:
    host: str = "127.0.0.1"
    port: int = 8000
    prefix: str = ""
    masters: tuple = field(default_factory=lambda: (MasterConfig(),))
    interface_name: str = ""
    interface_address: str = ""


def command_address(prefix):
    if not isinstance(prefix, str):
        raise ValueError("OSC prefix must be text.")
    if not prefix:
        return "/cmd"
    if not prefix.startswith("/") or prefix.endswith("/") or "//" in prefix:
        raise ValueError("OSC prefix must start with / and have no trailing or empty segments.")
    if any(c.isspace() or c in "#*,?[]{}" or ord(c) < 32 for c in prefix):
        raise ValueError("OSC prefix contains invalid address characters.")
    return prefix + "/cmd"


def validate(patch):
    if not isinstance(patch.host, str) or not patch.host.strip() or patch.host != patch.host.strip():
        raise ValueError("Enter a host or IP address without surrounding whitespace.")
    if any(c.isspace() for c in patch.host):
        raise ValueError("Host or IP address cannot contain whitespace.")
    if type(patch.port) is not int or not 1 <= patch.port <= 65535:
        raise ValueError("Port must be between 1 and 65535.")
    command_address(patch.prefix)
    if not isinstance(patch.interface_name, str) or not isinstance(patch.interface_address, str):
        raise ValueError("Interface name and address must be text.")
    if bool(patch.interface_name) != bool(patch.interface_address):
        raise ValueError("Both interface name and address are required.")
    if patch.interface_address:
        try:
            ipaddress.ip_address(patch.interface_address)
        except ValueError as exc:
            raise ValueError("Interface address must be a valid IP address.") from exc
    if len(patch.masters) > MAX_MASTERS:
        raise ValueError("A patch can contain at most 16 speedmasters.")
    numbers = set()
    for master in patch.masters:
        if type(master.number) is not int or not 1 <= master.number <= MAX_NUMBER:
            raise ValueError("Speedmaster number must be a positive integer.")
        if master.number in numbers:
            raise ValueError("Speedmaster numbers must be unique.")
        numbers.add(master.number)
        if master.resync_command not in RESYNC_COMMANDS or master.adjust_command not in ADJUST_COMMANDS:
            raise ValueError("Patch contains an unsupported speedmaster command.")
        if (type(master.multiplier) not in (int, float) or not math.isfinite(master.multiplier)
                or not MIN_MULTIPLIER <= master.multiplier <= MAX_MULTIPLIER
                or round(master.multiplier, 4) != master.multiplier):
            raise ValueError("Multiplier must be between 0.01 and 1000, with at most 4 decimal places.")
        if type(master.resync_beats) is not int or not 1 <= master.resync_beats <= MAX_INTERVAL:
            raise ValueError("Beats before resync must be a positive integer.")
    return patch


def load_patch(path):
    with open(path, encoding="utf-8") as file:
        data = json.load(file)
    if not isinstance(data, dict):
        raise ValueError("Invalid patch fields.")
    version = data.get("version")
    if type(version) is not int or version not in (1, VERSION):
        raise ValueError("Unsupported patch version.")
    fields = {"version", "host", "port", "prefix", "masters"}
    if version == VERSION:
        fields |= {"interface_name", "interface_address"}
    if set(data) != fields:
        raise ValueError("Invalid patch fields.")
    if not isinstance(data["masters"], list):
        raise ValueError("Speedmasters must be a list.")
    expected = {"number", "resync_command", "adjust_command", "multiplier", "resync_beats"}
    if any(not isinstance(item, dict) or set(item) != expected for item in data["masters"]):
        raise ValueError("Invalid speedmaster fields.")
    masters = tuple(MasterConfig(**item) for item in data["masters"])
    return validate(Patch(data["host"], data["port"], data["prefix"], masters,
                          data.get("interface_name", ""), data.get("interface_address", "")))


def save_patch(path, patch):
    validate(patch)
    data = {"version": VERSION, **asdict(patch)}
    directory = os.path.dirname(os.path.abspath(path))
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory, delete=False) as file:
            temporary_path = file.name
            json.dump(data, file, indent=2, allow_nan=False)
            file.write("\n")
        os.replace(temporary_path, path)
        temporary_path = None
    finally:
        if temporary_path is not None:
            os.unlink(temporary_path)
