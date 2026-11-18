import asyncio
import ipaddress
import socket
import threading

from aalink import Link
from PySide6.QtCore import QThread, Signal
from pythonosc.osc_message_builder import OscMessageBuilder

from patch import command_address, validate
from speedmaster import SpeedMaster


class OscSender:
    def __init__(self, host, port, interface_address=""):
        family = socket.AF_UNSPEC
        local_address = None
        if interface_address:
            local = socket.getaddrinfo(interface_address, 0, type=socket.SOCK_DGRAM,
                                       flags=socket.AI_NUMERICHOST)
            family = local[0][0]
            local_address = local[0][4]
        addresses = socket.getaddrinfo(host, port, family=family, type=socket.SOCK_DGRAM)
        if not addresses:
            raise OSError(f"No UDP address found for {host}.")
        for family, kind, protocol, _, address in addresses:
            if family == socket.AF_INET6 and ipaddress.IPv6Address(address[0]).ipv4_mapped:
                last_error = OSError("IPv4 destination is incompatible with the selected IPv6 source address.")
                continue
            try:
                sock = socket.socket(family, kind, protocol)
            except OSError as exc:
                last_error = exc
                continue
            try:
                if local_address is not None:
                    sock.bind(local_address)
                sock.setblocking(False)
            except OSError as exc:
                sock.close()
                last_error = exc
                continue
            self._socket = sock
            self._address = address
            break
        else:
            raise OSError(f"Could not create or bind UDP socket for {host}: {last_error}") from last_error

    def send_message(self, address, message):
        builder = OscMessageBuilder(address=address)
        builder.add_arg(message)
        self._socket.sendto(builder.build().dgram, self._address)

    def close(self):
        self._socket.close()


class SyncWorker(QThread):
    beat = Signal()
    tempo_changed = Signal(float)
    peers_changed = Signal(int)
    error = Signal(str)
    connected = Signal()
    reset_applied = Signal()

    def __init__(self, patch, parent=None):
        super().__init__(parent)
        self._lock = threading.RLock()
        self._patch = validate(patch)
        self._loop = None
        self._task = None
        self._stopping = False
        self._reset_requested = False
        self._output_enabled = True

    def update_patch(self, patch):
        with self._lock:
            self._patch = validate(patch)

    def request_reset(self):
        with self._lock:
            self._reset_requested = True

    def set_output_enabled(self, enabled):
        with self._lock:
            if enabled and not self._output_enabled:
                self._reset_requested = True
            self._output_enabled = enabled

    def stop(self):
        with self._lock:
            self._stopping = True
            if self._loop is not None and self._task is not None:
                self._loop.call_soon_threadsafe(self._task.cancel)

    def run(self):
        try:
            asyncio.run(self._run())
        except Exception as exc:
            self.error.emit(f"Synchronization stopped: {exc}")

    async def _run(self):
        with self._lock:
            if self._stopping:
                return
            self._loop = asyncio.get_running_loop()
            self._task = asyncio.current_task()
        link = None
        masters = {}
        configs = {}
        client = None
        destination = None
        try:
            link = Link(120)
            link.enabled = True
            self.tempo_changed.emit(link.tempo)
            self.peers_changed.emit(link.num_peers)
            self.connected.emit()
            while True:
                await link.sync(1)
                self.tempo_changed.emit(link.tempo)
                self.peers_changed.emit(link.num_peers)
                with self._lock:
                    patch = self._patch
                    output_enabled = self._output_enabled
                new_configs = {config.number: config for config in patch.masters}
                masters = {
                    number: masters[number] if configs.get(number) == config else SpeedMaster(
                        config.multiplier, 120, config.resync_beats,
                        config.resync_command, config.adjust_command, number
                    )
                    for number, config in new_configs.items()
                }
                configs = new_configs
                self.beat.emit()
                if not output_enabled:
                    continue
                if destination != (patch.host, patch.port, patch.interface_name, patch.interface_address):
                    try:
                        new_client = OscSender(patch.host, patch.port, patch.interface_address)
                    except OSError:
                        with self._lock:
                            if not self._output_enabled:
                                continue
                        raise
                    if client is not None:
                        client.close()
                    client = new_client
                    destination = (patch.host, patch.port, patch.interface_name, patch.interface_address)
                with self._lock:
                    if not self._output_enabled:
                        continue
                    if self._reset_requested:
                        for master in masters.values():
                            master.reset_beat_count()
                        self._reset_requested = False
                        self.reset_applied.emit()
                    for master in masters.values():
                        client.send_message(command_address(patch.prefix), master.beat())
                        resync_command = master.resync()
                        if resync_command:
                            client.send_message(command_address(patch.prefix), resync_command)
        except asyncio.CancelledError:
            pass
        finally:
            try:
                if client is not None:
                    client.close()
                if link is not None:
                    link.enabled = False
            finally:
                with self._lock:
                    self._loop = None
                    self._task = None
