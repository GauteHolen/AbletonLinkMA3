import asyncio
import json
import os
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from PySide6 import QtCore, QtWidgets
import main as engine
from app import MainWindow
from patch import MasterConfig, Patch, VERSION, command_address, load_patch, save_patch, validate
from speedmaster import SpeedMaster


class PatchTests(unittest.TestCase):
    def test_round_trip_and_prefix(self):
        patch = Patch("192.0.2.1", 9000, "/gma3", (MasterConfig(number=2, multiplier=0.5),))
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "patch.json")
            save_patch(path, patch)
            self.assertEqual(load_patch(path), patch)
            with open(path, encoding="utf-8") as file:
                self.assertEqual(json.load(file)["version"], VERSION)
        self.assertEqual(command_address(""), "/cmd")
        self.assertEqual(command_address("/gma3"), "/gma3/cmd")
        for command in ("LearnSpeed", "Learn", "ReSync", "FastSync"):
            validate(Patch(masters=(MasterConfig(adjust_command=command),)))

    def test_invalid_patches(self):
        invalid = [
            Patch(host=""), Patch(port=0), Patch(prefix="gma3"),
            Patch(prefix="/gma3/"), Patch(prefix="/bad path"),
            Patch(masters=tuple(MasterConfig(number=n) for n in range(1, 18))),
            Patch(masters=(MasterConfig(number=1), MasterConfig(number=1))),
            Patch(masters=(MasterConfig(multiplier=float("nan")),)),
            Patch(masters=(MasterConfig(multiplier=1.23456),)),
            Patch(masters=(MasterConfig(resync_beats=0),)),
            Patch(masters=(MasterConfig(resync_command="placeholder"),)),
            Patch(masters=(MasterConfig(adjust_command="placeholder"),)),
        ]
        for patch in invalid:
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                validate(patch)
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "bad.json")
            with open(path, "w", encoding="utf-8") as file:
                file.write('{"version": 999}')
            with self.assertRaises(ValueError):
                load_patch(path)

    def test_interface_patch_roundtrip_and_legacy_migration(self):
            patch = Patch(interface_name="en0", interface_address="192.0.2.1")
            with tempfile.TemporaryDirectory() as directory:
                path = os.path.join(directory, "patch.json")
                save_patch(path, patch)
                self.assertEqual(load_patch(path), patch)
                with open(path, encoding="utf-8") as file:
                    old = json.load(file)
                old["version"] = 1
                del old["interface_name"]
                del old["interface_address"]
                with open(path, "w", encoding="utf-8") as file:
                    json.dump(old, file)
                self.assertEqual(load_patch(path), Patch())
            with self.assertRaises(ValueError):
                validate(Patch(interface_name="en0"))
            with self.assertRaises(ValueError):
                validate(Patch(interface_name="en0", interface_address="invalid"))

    def test_resync_cadence(self):
            for interval, expected in ((1, ["FastSync"] * 4),
                                       (3, ["FastSync", "LearnSpeed", "LearnSpeed", "FastSync"])):
                sm = SpeedMaster(resync_beat=interval)
                self.assertEqual([sm.beat().split()[0] for _ in range(4)], expected)


class OscSenderTests(unittest.TestCase):
    def test_selected_loopback_address_is_used(self):
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as receiver:
                receiver.bind(("127.0.0.1", 0))
                receiver.settimeout(3)
                sender = engine.OscSender("127.0.0.1", receiver.getsockname()[1], "127.0.0.1")
                try:
                    sender.send_message("/cmd", "test")
                    data, source = receiver.recvfrom(1024)
                    self.assertEqual(source[0], "127.0.0.1")
                    self.assertIn(b"test", data)
                finally:
                    sender.close()

    def test_incompatible_address_family_fails(self):
            with self.assertRaises(OSError):
                engine.OscSender("127.0.0.1", 8000, "::1")

    @unittest.skipUnless(socket.has_ipv6, "IPv6 unavailable")
    def test_selected_ipv6_loopback_address_is_used(self):
            with socket.socket(socket.AF_INET6, socket.SOCK_DGRAM) as receiver:
                receiver.bind(("::1", 0))
                receiver.settimeout(3)
                sender = engine.OscSender("::1", receiver.getsockname()[1], "::1")
                try:
                    sender.send_message("/cmd", "test")
                    data, source = receiver.recvfrom(1024)
                    self.assertEqual(source[0], "::1")
                    self.assertIn(b"test", data)
                finally:
                    sender.close()

class WorkerTests(unittest.TestCase):
    def test_interface_change_recreates_sender(self):
        worker = engine.SyncWorker(Patch())
        destinations = []
        beat_number = 0

        class FakeLink:
            enabled = False
            tempo = 120.0
            num_peers = 0

            def __init__(self, tempo):
                pass

            async def sync(self, beat):
                nonlocal beat_number
                await asyncio.sleep(0)
                beat_number += 1
                if beat_number == 2:
                    worker.update_patch(Patch(interface_name="en0", interface_address="192.0.2.1"))
                if beat_number == 3:
                    worker.stop()
                    await asyncio.sleep(0)

        class FakeClient:
            def __init__(self, host, port, interface_address):
                destinations.append(interface_address)

            def send_message(self, address, message):
                pass

            def close(self):
                pass

        with mock.patch.object(engine, "Link", FakeLink), mock.patch.object(engine, "OscSender", FakeClient):
            asyncio.run(worker._run())
        self.assertEqual(destinations, ["", "192.0.2.1"])

    def test_output_stop_keeps_beats_and_resume_resets_all_masters(self):
        worker = engine.SyncWorker(Patch(masters=(
            MasterConfig(number=1, resync_beats=8),
            MasterConfig(number=2, resync_beats=4),
        )))
        messages = []
        beats = []
        beat_number = 0

        class FakeLink:
            enabled = False
            tempo = 120.0
            num_peers = 0

            def __init__(self, tempo):
                pass

            async def sync(self, beat):
                nonlocal beat_number
                await asyncio.sleep(0)
                beat_number += 1
                if beat_number == 2:
                    worker.set_output_enabled(False)
                if beat_number == 4:
                    worker.set_output_enabled(True)
                if beat_number == 5:
                    worker.stop()
                    await asyncio.sleep(0)

        class FakeClient:
            def __init__(self, host, port, interface_address):
                pass

            def send_message(self, address, message):
                messages.append((beat_number, message))

            def close(self):
                pass

        worker.beat.connect(lambda: beats.append(beat_number))
        with mock.patch.object(engine, "Link", FakeLink), mock.patch.object(engine, "OscSender", FakeClient):
            asyncio.run(worker._run())
        self.assertEqual(beats, [1, 2, 3, 4])
        self.assertEqual([msg for beat, msg in messages if beat in (2, 3)], [])
        self.assertEqual([msg for beat, msg in messages if beat == 4], [
            "LearnSpeed Master 3.1", "FastSync Master 3.1",
            "LearnSpeed Master 3.2", "FastSync Master 3.2",
        ])

    def test_initially_stopped_output_does_not_create_sender(self):
        worker = engine.SyncWorker(Patch())
        worker.set_output_enabled(False)
        beats = []

        class FakeLink:
            enabled = False
            tempo = 120.0
            num_peers = 0

            def __init__(self, tempo):
                pass

            async def sync(self, beat):
                await asyncio.sleep(0)
                if beats:
                    worker.stop()
                    await asyncio.sleep(0)

        worker.beat.connect(lambda: beats.append(True))
        with mock.patch.object(engine, "Link", FakeLink), mock.patch.object(engine, "OscSender") as sender:
            asyncio.run(worker._run())
        self.assertEqual(beats, [True])
        sender.assert_not_called()

    def test_reset_waits_for_next_beat_and_aligns_all_current_masters(self):
        worker = engine.SyncWorker(Patch(masters=(MasterConfig(number=1, resync_beats=8),)))
        messages = []
        acknowledgements = []
        beat_number = 0

        class FakeLink:
            enabled = False
            tempo = 120.0
            num_peers = 0

            def __init__(self, tempo):
                pass

            async def sync(self, beat):
                nonlocal beat_number
                await asyncio.sleep(0)
                beat_number += 1
                if beat_number == 3:
                    worker.update_patch(Patch(masters=(
                        MasterConfig(number=1, resync_beats=8),
                        MasterConfig(number=2, resync_beats=8),
                    )))
                if beat_number == 5:
                    worker.stop()
                    await asyncio.sleep(0)

        class FakeClient:
            def __init__(self, host, port, interface_address):
                pass

            def send_message(self, address, message):
                messages.append((beat_number, message))
                if beat_number == 3 and message == "FastSync Master 3.2":
                    worker.request_reset()

            def close(self):
                pass

        worker.reset_applied.connect(lambda: acknowledgements.append(beat_number))
        with mock.patch.object(engine, "Link", FakeLink), mock.patch.object(engine, "OscSender", FakeClient):
            asyncio.run(worker._run())

        self.assertEqual(acknowledgements, [4])
        self.assertEqual([msg for beat, msg in messages if beat == 3], [
            "LearnSpeed Master 3.1", "LearnSpeed Master 3.2", "FastSync Master 3.2",
        ])
        self.assertEqual([msg for beat, msg in messages if beat == 4], [
            "LearnSpeed Master 3.1", "FastSync Master 3.1",
            "LearnSpeed Master 3.2", "FastSync Master 3.2",
        ])

    def test_worker_applies_live_configuration_and_stops(self):
        patch = Patch(masters=(MasterConfig(number=2, resync_beats=3),))
        worker = engine.SyncWorker(patch)
        messages = []
        links = []

        class FakeLink:
            def __init__(self, tempo):
                self.enabled = False
                self.tempo = tempo
                self.num_peers = 0
                links.append(self)

            async def sync(self, beat):
                await asyncio.sleep(0)
                self.tempo += 2.5
                self.num_peers += 1

        class FakeClient:
            def __init__(self, host, port, interface_address):
                self.destination = (host, port)

            def send_message(self, address, message):
                messages.append((self.destination, address, message))
                if len(messages) == 1:
                    worker.update_patch(Patch("192.0.2.2", 9000, "/ma", patch.masters))
                if len(messages) == 3:
                    worker.stop()

            def close(self):
                pass

        beats = []
        tempos = []
        peers = []
        worker.beat.connect(lambda: beats.append(True))
        worker.tempo_changed.connect(tempos.append)
        worker.peers_changed.connect(peers.append)
        with mock.patch.object(engine, "Link", FakeLink), mock.patch.object(engine, "OscSender", FakeClient):
            asyncio.run(worker._run())
        self.assertEqual(messages, [
            (("127.0.0.1", 8000), "/cmd", "FastSync Master 3.2"),
            (("192.0.2.2", 9000), "/ma/cmd", "LearnSpeed Master 3.2"),
            (("192.0.2.2", 9000), "/ma/cmd", "LearnSpeed Master 3.2"),
        ])
        self.assertEqual(len(beats), 3)
        self.assertEqual(tempos, [120.0, 122.5, 125.0, 127.5])
        self.assertEqual(peers, [0, 1, 2, 3])
        self.assertFalse(links[0].enabled)

    def test_worker_stops_when_requested_before_start(self):
        worker = engine.SyncWorker(Patch())
        worker.stop()
        with mock.patch.object(engine, "Link") as link:
            asyncio.run(worker._run())
        link.assert_not_called()
        worker.stop()

    def test_worker_can_stop_after_link_initialization_failure(self):
        worker = engine.SyncWorker(Patch())
        errors = []
        worker.error.connect(errors.append)
        with mock.patch.object(engine, "Link", side_effect=RuntimeError("Link failed")):
            worker.run()
        self.assertEqual(errors, ["Synchronization stopped: Link failed"])
        worker.stop()

    def test_worker_reports_socket_failure(self):
        worker = engine.SyncWorker(Patch())
        errors = []
        worker.error.connect(errors.append)

        class FakeLink:
            enabled = False
            tempo = 120.0
            num_peers = 0

            def __init__(self, tempo):
                pass

            async def sync(self, beat):
                return None

        with mock.patch.object(engine, "Link", FakeLink), mock.patch.object(
            engine, "OscSender", side_effect=OSError("bad destination")
        ):
            worker.run()
        self.assertEqual(errors, ["Synchronization stopped: bad destination"])


class FakeWorker(QtCore.QObject):
    beat = QtCore.Signal()
    tempo_changed = QtCore.Signal(float)
    peers_changed = QtCore.Signal(int)
    error = QtCore.Signal(str)
    connected = QtCore.Signal()
    reset_applied = QtCore.Signal()

    def __init__(self, patch, parent):
        super().__init__(parent)
        self.patch = patch
        self.running = False
        self.reset_requests = 0
        self.output_enabled = True

    def start(self):
        self.running = True
        self.connected.emit()

    def isRunning(self):
        return self.running

    def update_patch(self, patch):
        self.patch = patch

    def request_reset(self):
        self.reset_requests += 1

    def set_output_enabled(self, enabled):
        self.output_enabled = enabled

    def stop(self):
        self.running = False

    def wait(self):
        return True


class GuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.settings = QtCore.QSettings(
            os.path.join(self.temp.name, "settings.ini"), QtCore.QSettings.Format.IniFormat
        )
        self.window = MainWindow(self.settings, FakeWorker)

    def tearDown(self):
        self.window.saved_patch = self.window._current_patch() if not self.window._invalid else Patch()
        with mock.patch.object(self.window, "_confirm_discard", return_value=True):
            self.window.close()
        self.temp.cleanup()

    def test_help_button_shows_current_file_without_stopping_sync(self):
        help_file = Path(self.temp.name) / "help.txt"
        help_file.write_text("# Setup\nFirst note", encoding="utf-8")
        with mock.patch("app.HELP_FILE", help_file):
            self.window.help_button.click()
            self.assertTrue(self.window.help_dialog.isVisible())
            self.assertIn("Setup", self.window.help_text.toPlainText())
            self.assertIn("First note", self.window.help_text.toPlainText())
            self.assertTrue(self.window.worker.running)
            help_file.write_text("# Updated\nSecond note", encoding="utf-8")
            self.window.help_button.click()
            self.assertIn("Second note", self.window.help_text.toPlainText())
            self.assertNotIn("First note", self.window.help_text.toPlainText())
        self.window.help_dialog.close()

    def test_missing_help_file_reports_error(self):
        help_file = Path(self.temp.name) / "missing.txt"
        with mock.patch("app.HELP_FILE", help_file), mock.patch.object(self.window, "_show_error") as error:
            self.window.help_button.click()
        error.assert_called_once()
        self.assertIn("Could not read help file", error.call_args.args[0])
        self.assertIsNone(self.window.help_dialog)

    def test_credit_is_at_bottom_of_main_window(self):
        layout = self.window.centralWidget().layout()
        credit = layout.itemAt(layout.count() - 1).widget()
        self.assertEqual(credit.text(), "Developed by Gaute Holen")

    def test_rows_live_changes_and_indicator(self):
        window = self.window
        window.host.setText("192.0.2.1")
        window.host.editingFinished.emit()
        self.assertEqual(window.worker.patch.host, "192.0.2.1")
        window.prefix.setText("invalid")
        window.prefix.editingFinished.emit()
        self.assertTrue(window._invalid)
        self.assertEqual(window.worker.patch.prefix, "")
        window.prefix.setText("/ma")
        window.prefix.editingFinished.emit()
        self.assertEqual(window.worker.patch.prefix, "/ma")
        for _ in range(20):
            window._add_master()
        self.assertEqual(len(window.rows), 16)
        self.assertFalse(window.add_button.isEnabled())
        self.assertEqual(len(window.worker.patch.masters), 16)
        window._remove_master(window.rows[-1])
        self.assertTrue(window.add_button.isEnabled())
        self.assertEqual(len(window.worker.patch.masters), 15)
        window.worker.beat.emit()
        self.assertIn("#36c65a", window.beat_light.styleSheet())
        window._light_off()
        self.assertIn("#777", window.beat_light.styleSheet())
        self.assertEqual(
            [window.rows[0].resync.itemText(i) for i in range(window.rows[0].resync.count())],
            ["FastSync"],
        )
        self.assertEqual(
            [window.rows[0].adjust.itemText(i) for i in range(window.rows[0].adjust.count())],
            ["LearnSpeed", "Learn", "ReSync", "FastSync"],
        )

    def test_select_and_refresh_interfaces(self):
        window = self.window
        with mock.patch("app.available_interfaces", return_value=[
            ("en0", "192.0.2.2"), ("lo0", "127.0.0.1")
        ]):
            window._refresh_interfaces()
            self.assertEqual(window.interface.count(), 3)
            window.interface.setCurrentIndex(1)
            self.assertEqual(window.worker.patch.interface_name, "en0")
            self.assertEqual(window.worker.patch.interface_address, "192.0.2.2")
        with mock.patch("app.available_interfaces", return_value=[("lo0", "127.0.0.1")]):
            window._refresh_interfaces()
        self.assertEqual(window.worker.patch.interface_address, "")
        self.assertIn("unavailable", window.interface_warning.text())

    def test_open_unavailable_interface_uses_automatic_and_warns(self):
        path = os.path.join(self.temp.name, "interface.json")
        original = Patch(interface_name="en0", interface_address="192.0.2.2")
        save_patch(path, original)
        with mock.patch("app.available_interfaces", return_value=[("lo0", "127.0.0.1")]):
            self.window._open_path(path)
        self.assertEqual(self.window.worker.patch.interface_address, "")
        self.assertIn("unavailable", self.window.interface_warning.text())
        self.assertTrue(self.window._is_dirty())
        self.assertEqual(load_patch(path), original)

    def test_open_available_interface_applies_it(self):
        path = os.path.join(self.temp.name, "interface.json")
        original = Patch(interface_name="en0", interface_address="192.0.2.2")
        save_patch(path, original)
        with mock.patch("app.available_interfaces", return_value=[("en0", "192.0.2.2")]):
            self.window._open_path(path)
        self.assertEqual(self.window.worker.patch, original)
        self.assertFalse(self.window._is_dirty())
        self.assertEqual(self.window.interface_warning.text(), "")

    def test_reset_button_requests_next_beat_and_handles_failure(self):
        self.assertTrue(self.window.reset_button.isEnabled())
        self.window.reset_button.click()
        self.assertEqual(self.window.worker.reset_requests, 1)
        self.assertFalse(self.window.reset_button.isEnabled())
        self.assertEqual(self.window.reset_button.text(), "Reset pending...")
        self.window.worker.reset_applied.emit()
        self.assertTrue(self.window.reset_button.isEnabled())
        self.window.reset_button.click()
        self.window.worker.error.emit("Connection failed")
        self.assertFalse(self.window.reset_button.isEnabled())
        self.assertEqual(self.window.reset_button.text(), "Reset speedmasters")

    def test_output_toggle_preserves_link_and_pending_reset(self):
        window = self.window
        self.assertEqual(window.output_button.text(), "Stop OSC")
        window.reset_button.click()
        window.output_button.click()
        self.assertFalse(window.worker.output_enabled)
        self.assertTrue(window.worker.running)
        self.assertEqual(window.output_button.text(), "Start OSC")
        self.assertFalse(window.reset_button.isEnabled())
        window.worker.beat.emit()
        self.assertIn("#36c65a", window.beat_light.styleSheet())
        window.output_button.click()
        self.assertTrue(window.worker.output_enabled)
        self.assertFalse(window.reset_button.isEnabled())
        window.worker.reset_applied.emit()
        self.assertTrue(window.reset_button.isEnabled())
        window.output_button.click()
        window.worker.error.emit("Connection failed")
        self.assertFalse(window.output_button.isEnabled())
        window.worker.stop()
        window._start_worker()
        self.assertFalse(window.worker.output_enabled)
        self.assertEqual(window.output_button.text(), "Start OSC")
        self.assertFalse(window.reset_button.isEnabled())

    def test_tempo_display_and_error_reset(self):
        self.assertEqual(self.window.tempo_label.text(), "BPM: --")
        self.window.worker.tempo_changed.emit(127.456)
        self.assertEqual(self.window.tempo_label.text(), "BPM: 127.46")
        self.window.worker.tempo_changed.emit(98.0)
        self.assertEqual(self.window.tempo_label.text(), "BPM: 98.00")
        self.window.worker.error.emit("Connection failed")
        self.assertEqual(self.window.tempo_label.text(), "BPM: --")
        self.assertEqual(self.window.status.text(), "Connection failed")

    def test_peer_count_and_error_reset(self):
        self.assertEqual(self.window.peers_label.text(), "Link peers: --")
        self.window.worker.peers_changed.emit(0)
        self.assertEqual(self.window.peers_label.text(), "Link peers: 0")
        self.window.worker.peers_changed.emit(3)
        self.assertEqual(self.window.peers_label.text(), "Link peers: 3")
        self.window.worker.peers_changed.emit(1)
        self.assertEqual(self.window.peers_label.text(), "Link peers: 1")
        self.window.worker.error.emit("Connection failed")
        self.assertEqual(self.window.peers_label.text(), "Link peers: --")

    def test_destination_controls_are_horizontal(self):
        self.window.show()
        self.app.processEvents()
        host = self.window.host.geometry()
        port = self.window.port.geometry()
        prefix = self.window.prefix.geometry()
        self.assertLessEqual(abs(host.center().y() - port.center().y()), 2)
        self.assertLessEqual(abs(port.center().y() - prefix.center().y()), 2)
        self.assertLess(host.right(), port.left())
        self.assertLess(port.right(), prefix.left())

    def test_save_restore_recent_and_unsaved_prompt(self):
        path = os.path.join(self.temp.name, "patch.json")
        self.window.rows[0].interval.setValue(4)
        self.assertTrue(self.window._is_dirty())
        self.assertTrue(self.window._save_path(path))
        self.assertFalse(self.window._is_dirty())
        self.assertEqual(self.window._recent_paths(), [path])
        self.window.rows[0].interval.setValue(5)
        with mock.patch.object(QtWidgets.QMessageBox, "warning",
                               return_value=QtWidgets.QMessageBox.StandardButton.Cancel):
            self.assertFalse(self.window._confirm_discard())
        restored = MainWindow(self.settings, FakeWorker)
        self.assertEqual(restored.rows[0].interval.value(), 4)
        self.assertEqual(restored.path, path)
        self.assertEqual(restored.worker.patch.masters[0].resync_beats, 4)
        restored.close()

    def test_open_invalid_preserves_patch(self):
        before = self.window.worker.patch
        with mock.patch.object(self.window, "_show_error") as error:
            self.window._try_open(os.path.join(self.temp.name, "missing.json"))
        error.assert_called_once()
        self.assertEqual(self.window.worker.patch, before)

    def test_duplicates_do_not_replace_active_configuration(self):
        self.window._add_master()
        active = self.window.worker.patch
        self.window.rows[1].number.setValue(self.window.rows[0].number.value())
        self.assertTrue(self.window._invalid)
        self.assertEqual(self.window.worker.patch, active)

    def test_failed_restore_falls_back_without_replacing_file(self):
        path = os.path.join(self.temp.name, "bad.json")
        with open(path, "w", encoding="utf-8") as file:
            file.write("not json")
        self.settings.setValue("last_patch", path)
        with mock.patch.object(QtWidgets.QMessageBox, "critical") as error:
            restored = MainWindow(self.settings, FakeWorker)
            self.app.processEvents()
            error.assert_called_once()
        self.assertEqual(restored.worker.patch, Patch())
        self.assertIsNone(restored.path)
        with open(path, encoding="utf-8") as file:
            self.assertEqual(file.read(), "not json")
        restored.close()

    def test_real_link_worker_sends_and_stops(self):
        receiver = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        receiver.bind(("127.0.0.1", 0))
        receiver.settimeout(3)
        patch = Patch(port=receiver.getsockname()[1])
        worker = engine.SyncWorker(patch)
        loop = QtCore.QEventLoop()
        errors = []
        tempos = []
        peers = []
        worker.error.connect(errors.append)
        worker.tempo_changed.connect(tempos.append)
        worker.peers_changed.connect(peers.append)
        worker.beat.connect(loop.quit)
        QtCore.QTimer.singleShot(5000, loop.quit)
        try:
            worker.start()
            loop.exec()
            data, _ = receiver.recvfrom(1024)
            self.assertIn(b"/cmd", data)
            self.assertIn(b"FastSync Master 3.14", data)
            self.assertFalse(errors)
            self.assertTrue(tempos)
            self.assertGreater(tempos[-1], 0)
            self.assertTrue(peers)
            self.assertGreaterEqual(peers[-1], 0)
        finally:
            worker.stop()
            stopped = worker.wait(3000)
            receiver.close()
        self.assertTrue(stopped, "Link worker failed to stop")


if __name__ == "__main__":
    unittest.main()
