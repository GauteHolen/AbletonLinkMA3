import os
import sys
from pathlib import Path

from PySide6 import QtCore, QtWidgets

from main import SyncWorker
from network_interfaces import available_interfaces
from patch import (
    MAX_INTERVAL, MAX_MASTERS, MAX_MULTIPLIER, MAX_NUMBER, MIN_MULTIPLIER,
    MasterConfig, Patch, load_patch, save_patch, validate,
)

HELP_FILE = Path(__file__).resolve().with_name("help.txt")


class MasterRow(QtWidgets.QGroupBox):
    changed = QtCore.Signal()
    remove_requested = QtCore.Signal(object)

    def __init__(self, config, parent=None):
        super().__init__("Speedmaster", parent)
        layout = QtWidgets.QGridLayout(self)
        self.number = QtWidgets.QSpinBox()
        self.number.setRange(1, MAX_NUMBER)
        self.number.setKeyboardTracking(False)
        self.number.setValue(config.number)
        self.resync = self._commands("FastSync", config.resync_command)
        self.adjust = self._commands("LearnSpeed", config.adjust_command)
        self.multiplier = QtWidgets.QDoubleSpinBox()
        self.multiplier.setRange(MIN_MULTIPLIER, MAX_MULTIPLIER)
        self.multiplier.setDecimals(4)
        self.multiplier.setSingleStep(0.25)
        self.multiplier.setKeyboardTracking(False)
        self.multiplier.setValue(config.multiplier)
        self.multiplier.setToolTip("Stored in the patch; multiplier timing is not implemented yet.")
        self.interval = QtWidgets.QSpinBox()
        self.interval.setRange(1, MAX_INTERVAL)
        self.interval.setKeyboardTracking(False)
        self.interval.setValue(config.resync_beats)
        remove = QtWidgets.QPushButton("Remove")
        for column, (label, widget) in enumerate((
            ("MA3 number", self.number), ("Resync command", self.resync),
            ("Adjust command", self.adjust), ("Multiplier (not active)", self.multiplier),
            ("Beats before resync", self.interval),
        )):
            layout.addWidget(QtWidgets.QLabel(label), 0, column)
            layout.addWidget(widget, 1, column)
        layout.addWidget(remove, 1, 5)
        for widget in (self.number, self.multiplier, self.interval):
            widget.valueChanged.connect(self.changed)
        for widget in (self.resync, self.adjust):
            widget.currentIndexChanged.connect(self.changed)
        remove.clicked.connect(lambda: self.remove_requested.emit(self))

    @staticmethod
    def _commands(default, selected):
        combo = QtWidgets.QComboBox()
        combo.addItem(default)
        combo.addItem("Additional command (coming soon)")
        combo.model().item(1).setEnabled(False)
        combo.setCurrentText(selected)
        return combo

    def config(self):
        return MasterConfig(
            self.number.value(), self.resync.currentText(), self.adjust.currentText(),
            self.multiplier.value(), self.interval.value(),
        )


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, settings=None, worker_factory=SyncWorker):
        super().__init__()
        self.settings = settings if settings is not None else QtCore.QSettings()
        self.worker_factory = worker_factory
        self.worker = None
        self.path = None
        self.saved_patch = Patch()
        self.rows = []
        self._loading = False
        self._invalid = False
        self._output_enabled = True
        self.help_dialog = None
        self.setWindowTitle("Ableton Link to MA3")
        self.resize(1050, 600)
        self._build_ui()
        self._load_into_ui(self.saved_patch)
        last = self.settings.value("last_patch", "", type=str)
        startup_error = None
        if last:
            try:
                self._open_path(last)
            except (OSError, ValueError) as exc:
                startup_error = f"Could not restore the last patch:\n{exc}"
        self._start_worker()
        if startup_error:
            QtCore.QTimer.singleShot(0, lambda: self._show_error(startup_error))

    def _build_ui(self):
        file_menu = self.menuBar().addMenu("&File")
        open_action = file_menu.addAction("&Open...")
        open_action.triggered.connect(self.open_dialog)
        self.recent_menu = file_menu.addMenu("Open &Recent")
        self._refresh_recent()
        save_action = file_menu.addAction("&Save")
        save_action.setShortcut("Ctrl+S")
        save_action.triggered.connect(self.save)
        save_as_action = file_menu.addAction("Save &As...")
        save_as_action.triggered.connect(self.save_as)
        file_menu.addSeparator()
        file_menu.addAction("&Quit").triggered.connect(self.close)

        central = QtWidgets.QWidget()
        self.setCentralWidget(central)
        layout = QtWidgets.QVBoxLayout(central)
        help_layout = QtWidgets.QHBoxLayout()
        help_layout.addStretch()
        self.help_button = QtWidgets.QPushButton("Help")
        self.help_button.clicked.connect(self._show_help)
        help_layout.addWidget(self.help_button)
        layout.addLayout(help_layout)
        connection = QtWidgets.QGroupBox("MA3 OSC connection")
        form = QtWidgets.QGridLayout(connection)
        self.host = QtWidgets.QLineEdit()
        self.port = QtWidgets.QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setKeyboardTracking(False)
        self.prefix = QtWidgets.QLineEdit()
        self.prefix.setPlaceholderText("Optional, e.g. /gma3")
        self.interface = QtWidgets.QComboBox()
        self.interface.setToolTip("Local source address for OSC only; Ableton Link uses its own networking.")
        refresh_interfaces = QtWidgets.QPushButton("Refresh")
        refresh_interfaces.clicked.connect(self._refresh_interfaces)
        interface_controls = QtWidgets.QWidget()
        interface_layout = QtWidgets.QHBoxLayout(interface_controls)
        interface_layout.setContentsMargins(0, 0, 0, 0)
        interface_layout.addWidget(self.interface)
        interface_layout.addWidget(refresh_interfaces)
        for column, (label, widget) in enumerate((
            ("IP address or host", self.host), ("Port", self.port), ("OSC prefix", self.prefix),
            ("Local OSC interface", interface_controls),
        )):
            form.addWidget(QtWidgets.QLabel(label), 0, column)
            form.addWidget(widget, 1, column)
        form.setColumnStretch(0, 2)
        form.setColumnStretch(2, 2)
        form.setColumnStretch(3, 2)
        layout.addWidget(connection)
        self.interface_warning = QtWidgets.QLabel()
        self.interface_warning.setStyleSheet("color: #c33;")
        self.interface_warning.setWordWrap(True)
        self.interface_warning.hide()
        layout.addWidget(self.interface_warning)
        self._populate_interfaces(("", ""))
        self.interface.currentIndexChanged.connect(self._interface_changed)
        for field in (self.host, self.prefix):
            field.textChanged.connect(self._draft_changed)
            field.editingFinished.connect(self._apply_changes)
        self.port.valueChanged.connect(self._apply_changes)

        beat_layout = QtWidgets.QHBoxLayout()
        beat_layout.addWidget(QtWidgets.QLabel("Ableton Link beat:"))
        self.beat_light = QtWidgets.QLabel("●")
        self.beat_light.setStyleSheet("color: #777; font-size: 24px;")
        beat_layout.addWidget(self.beat_light)
        self.tempo_label = QtWidgets.QLabel("BPM: --")
        beat_layout.addWidget(self.tempo_label)
        self.peers_label = QtWidgets.QLabel("Link peers: --")
        self.peers_label.setToolTip("Number of other Link participants. Names are not available.")
        beat_layout.addWidget(self.peers_label)
        self.status = QtWidgets.QLabel("Starting synchronization...")
        beat_layout.addWidget(self.status)
        self.output_button = QtWidgets.QPushButton("Stop OSC")
        self.output_button.setToolTip("Start or stop sending OSC without disconnecting from Ableton Link.")
        self.output_button.setEnabled(False)
        self.output_button.clicked.connect(self._toggle_output)
        beat_layout.addWidget(self.output_button)
        self.reset_button = QtWidgets.QPushButton("Reset speedmasters")
        self.reset_button.setToolTip("Reset all speedmaster beat counts on the next Link beat.")
        self.reset_button.setEnabled(False)
        self.reset_button.clicked.connect(self._request_reset)
        beat_layout.addWidget(self.reset_button)
        self.restart_button = QtWidgets.QPushButton("Restart sync")
        self.restart_button.clicked.connect(self._start_worker)
        self.restart_button.hide()
        beat_layout.addWidget(self.restart_button)
        beat_layout.addStretch()
        layout.addLayout(beat_layout)
        self.light_timer = QtCore.QTimer(self)
        self.light_timer.setSingleShot(True)
        self.light_timer.timeout.connect(self._light_off)

        self.validation_message = QtWidgets.QLabel()
        self.validation_message.setStyleSheet("color: #c33;")
        self.validation_message.setWordWrap(True)
        layout.addWidget(self.validation_message)
        layout.addWidget(QtWidgets.QLabel("Multiplier is saved but does not yet affect timing."))
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        container = QtWidgets.QWidget()
        self.rows_layout = QtWidgets.QVBoxLayout(container)
        self.rows_layout.addStretch()
        scroll.setWidget(container)
        layout.addWidget(scroll, 1)
        self.add_button = QtWidgets.QPushButton("Add speedmaster")
        self.add_button.clicked.connect(self._add_master)
        layout.addWidget(self.add_button)
        credit = QtWidgets.QLabel("Developed by Gaute Holen")
        credit.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight)
        layout.addWidget(credit)

    def _recent_paths(self):
        return self.settings.value("recent_patches", [], type=list)

    def _remember(self, path):
        path = os.path.abspath(path)
        recent = [path] + [item for item in self._recent_paths() if item != path]
        self.settings.setValue("recent_patches", recent[:10])
        self.settings.setValue("last_patch", path)
        self.settings.sync()
        if self.settings.status() != QtCore.QSettings.Status.NoError:
            self._show_error("Could not save recent patch settings.")
        self._refresh_recent()

    def _refresh_recent(self):
        self.recent_menu.clear()
        paths = self._recent_paths()
        if not paths:
            self.recent_menu.addAction("No recent patches").setEnabled(False)
        for path in paths:
            action = self.recent_menu.addAction(path)
            action.triggered.connect(lambda checked=False, selected=path: self.open_recent(selected))

    def _load_into_ui(self, patch):
        self._loading = True
        try:
            self.host.setText(patch.host)
            self.port.setValue(patch.port)
            self.prefix.setText(patch.prefix)
            self._populate_interfaces((patch.interface_name, patch.interface_address))
            for row in self.rows:
                self.rows_layout.removeWidget(row)
                row.deleteLater()
            self.rows = []
            for config in patch.masters:
                self._insert_row(config)
            self.add_button.setEnabled(len(self.rows) < MAX_MASTERS)
        finally:
            self._loading = False
        self._invalid = False
        self.validation_message.clear()
        self._update_title()

    def _populate_interfaces(self, selected):
        interfaces = available_interfaces()
        with QtCore.QSignalBlocker(self.interface):
            self.interface.clear()
            self.interface.addItem("Automatic (system routing)", ("", ""))
            for name, address in interfaces:
                self.interface.addItem(f"{name} — {address}", (name, address))
            if selected != ("", "") and selected not in interfaces:
                self.interface.setCurrentIndex(0)
                self.interface_warning.setText(
                    f"Local OSC interface {selected[0]} ({selected[1]}) is unavailable; "
                    "using automatic routing. Save the patch to keep this change."
                )
                self.interface_warning.show()
            else:
                index = interfaces.index(selected) + 1 if selected != ("", "") else 0
                self.interface.setCurrentIndex(index)
                self.interface_warning.clear()
                self.interface_warning.hide()

    def _refresh_interfaces(self):
        selected = tuple(self.interface.currentData())
        self._populate_interfaces(selected)
        if tuple(self.interface.currentData()) != selected:
            self._apply_changes()

    def _interface_changed(self):
        if not self._loading:
            self.interface_warning.clear()
            self.interface_warning.hide()
            self._apply_changes()

    def _insert_row(self, config):
        row = MasterRow(config)
        row.changed.connect(self._apply_changes)
        row.remove_requested.connect(self._remove_master)
        self.rows.append(row)
        self.rows_layout.insertWidget(self.rows_layout.count() - 1, row)

    def _add_master(self):
        if len(self.rows) >= MAX_MASTERS:
            return
        used = {row.number.value() for row in self.rows}
        number = next(number for number in range(1, MAX_MASTERS + 1) if number not in used)
        self._insert_row(MasterConfig(number=number))
        self.add_button.setEnabled(len(self.rows) < MAX_MASTERS)
        self._apply_changes()

    def _remove_master(self, row):
        self.rows.remove(row)
        self.rows_layout.removeWidget(row)
        row.deleteLater()
        self.add_button.setEnabled(True)
        self._apply_changes()

    def _current_patch(self):
        interface_name, interface_address = self.interface.currentData()
        return validate(Patch(self.host.text(), self.port.value(), self.prefix.text(),
                              tuple(row.config() for row in self.rows),
                              interface_name, interface_address))

    def _is_dirty(self):
        try:
            return self._current_patch() != self.saved_patch
        except ValueError:
            return True

    def _update_title(self):
        name = os.path.basename(self.path) if self.path else "Untitled"
        marker = " *" if self._is_dirty() else ""
        self.setWindowTitle(f"Ableton Link to MA3 — {name}{marker}")

    def _draft_changed(self):
        if not self._loading:
            self._update_title()

    def _apply_changes(self):
        if self._loading:
            return
        try:
            patch = self._current_patch()
        except ValueError as exc:
            self._invalid = True
            self.validation_message.setText(f"{exc} Active sync settings have not changed.")
        else:
            self._invalid = False
            self.validation_message.clear()
            if self.worker is not None:
                self.worker.update_patch(patch)
        self._update_title()

    def _confirm_discard(self):
        if not self._is_dirty():
            return True
        result = QtWidgets.QMessageBox.warning(
            self, "Unsaved changes", "Save changes to the current patch?",
            QtWidgets.QMessageBox.StandardButton.Save
            | QtWidgets.QMessageBox.StandardButton.Discard
            | QtWidgets.QMessageBox.StandardButton.Cancel,
        )
        if result == QtWidgets.QMessageBox.StandardButton.Save:
            return self.save()
        return result == QtWidgets.QMessageBox.StandardButton.Discard

    def open_dialog(self):
        if not self._confirm_discard():
            return
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Open patch", "", "Patch files (*.json);;All files (*)")
        if path:
            self._try_open(path)

    def open_recent(self, path):
        if self._confirm_discard():
            self._try_open(path)

    def _try_open(self, path):
        try:
            self._open_path(path)
        except (OSError, ValueError) as exc:
            self._show_error(f"Could not open patch:\n{exc}")

    def _open_path(self, path):
        patch = load_patch(path)
        self.path = os.path.abspath(path)
        self.saved_patch = patch
        self._load_into_ui(patch)
        if self.worker is not None:
            self.worker.update_patch(self._current_patch())
        self._remember(path)

    def save(self):
        if not self.path:
            return self.save_as()
        return self._save_path(self.path)

    def save_as(self):
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save patch", self.path or "", "Patch files (*.json)")
        return self._save_path(path) if path else False

    def _save_path(self, path):
        try:
            patch = self._current_patch()
            save_patch(path, patch)
        except (OSError, ValueError) as exc:
            self._show_error(f"Could not save patch:\n{exc}")
            return False
        self.path = os.path.abspath(path)
        self.saved_patch = patch
        if not patch.interface_name:
            self.interface_warning.clear()
            self.interface_warning.hide()
        self._apply_changes()
        self._remember(path)
        return True

    def _show_error(self, message):
        QtWidgets.QMessageBox.critical(self, "Ableton Link to MA3", message)

    def _show_help(self):
        try:
            text = HELP_FILE.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            self._show_error(f"Could not read help file:\n{exc}")
            return
        if self.help_dialog is None:
            self.help_dialog = QtWidgets.QDialog(self)
            self.help_dialog.setWindowTitle("Help")
            self.help_dialog.resize(600, 400)
            layout = QtWidgets.QVBoxLayout(self.help_dialog)
            self.help_text = QtWidgets.QTextBrowser()
            layout.addWidget(self.help_text)
            close = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
            close.rejected.connect(self.help_dialog.close)
            layout.addWidget(close)
        self.help_text.setMarkdown(text)
        self.help_dialog.show()
        self.help_dialog.raise_()
        self.help_dialog.activateWindow()

    def _start_worker(self):
        if self.worker is not None and self.worker.isRunning():
            return
        try:
            patch = self._current_patch()
        except ValueError as exc:
            self._show_error(str(exc))
            return
        self.worker = self.worker_factory(patch, self)
        self.worker.set_output_enabled(self._output_enabled)
        self.worker.beat.connect(self._flash)
        self.worker.tempo_changed.connect(self._show_tempo)
        self.worker.peers_changed.connect(self._show_peers)
        self.worker.connected.connect(self._worker_connected)
        self.worker.reset_applied.connect(self._reset_applied)
        self.worker.error.connect(self._worker_error)
        self.status.setText("Starting synchronization...")
        self.tempo_label.setText("BPM: --")
        self.peers_label.setText("Link peers: --")
        self.reset_button.setEnabled(False)
        self.reset_button.setText("Reset speedmasters")
        self.output_button.setEnabled(False)
        self.restart_button.hide()
        self.worker.start()

    def _worker_connected(self):
        self.status.setText("Link sync running")
        self.output_button.setEnabled(True)
        self.reset_button.setEnabled(self._output_enabled)

    def _toggle_output(self):
        if self.worker is not None and self.worker.isRunning():
            self._output_enabled = not self._output_enabled
            self.worker.set_output_enabled(self._output_enabled)
            self.output_button.setText("Stop OSC" if self._output_enabled else "Start OSC")
            self.reset_button.setEnabled(
                self._output_enabled and self.reset_button.text() != "Reset pending..."
            )

    def _request_reset(self):
        if self.worker is not None and self.worker.isRunning():
            self.worker.request_reset()
            self.reset_button.setText("Reset pending...")
            self.reset_button.setEnabled(False)

    def _reset_applied(self):
        self.reset_button.setText("Reset speedmasters")
        self.reset_button.setEnabled(self._output_enabled)

    def _worker_error(self, message):
        self.status.setText(message)
        self.tempo_label.setText("BPM: --")
        self.peers_label.setText("Link peers: --")
        self.reset_button.setText("Reset speedmasters")
        self.reset_button.setEnabled(False)
        self.output_button.setEnabled(False)
        self.restart_button.show()
        self._light_off()

    def _show_tempo(self, tempo):
        self.tempo_label.setText(f"BPM: {tempo:.2f}")

    def _show_peers(self, count):
        self.peers_label.setText(f"Link peers: {count}")

    def _flash(self):
        self.beat_light.setStyleSheet("color: #36c65a; font-size: 24px;")
        self.light_timer.start(150)

    def _light_off(self):
        self.beat_light.setStyleSheet("color: #777; font-size: 24px;")

    def closeEvent(self, event):
        if not self._confirm_discard():
            event.ignore()
            return
        if self.worker is not None:
            self.worker.stop()
            self.worker.wait()
        event.accept()


def main():
    app = QtWidgets.QApplication(sys.argv)
    app.setOrganizationName("AbletonLinkOSCSync")
    app.setApplicationName("AbletonLinkOSCSync")
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
