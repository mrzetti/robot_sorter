import codecs
import os
import re
import sqlite3
import sys
import time

from PyQt5.QtCore import QProcess, QProcessEnvironment, Qt, QTimer
from PyQt5.QtGui import QPixmap, QTextCursor
from PyQt5.QtNetwork import QAbstractSocket, QHostAddress, QUdpSocket
from PyQt5.QtWidgets import (
    QApplication, QComboBox, QFormLayout, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPlainTextEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from sorter_db import DB_BACKEND, DEFAULT_SQLITE_PATH, FIELD_COMMANDS, ROOT, enqueue_field, sqlite_path


PG_COLLATION_MESSAGE = re.compile(
    r'WARNING:\s+database ".*" has a collation version mismatch\s*$'
    r'|DETAIL:\s+The database was created using collation version '
    r'|HINT:\s+Rebuild all objects in this database that use the default collation and run '
    r'ALTER DATABASE .* REFRESH COLLATION VERSION\b'
)


class CameraPanel(QWidget):
    def __init__(self):
        super().__init__()
        layout = QGridLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.views = {}
        feeds = ((b"band", "Förderband"), (b"container", "Zielbehälter"), (b"grid", "Spielfeld"))
        for column, (feed, title) in enumerate(feeds):
            layout.addWidget(QLabel(title), 0, column, Qt.AlignCenter)
            view = QLabel(alignment=Qt.AlignCenter)
            view.setFixedSize(240, 180)
            view.setStyleSheet("background: #202020; color: #ddd;")
            layout.addWidget(view, 1, column, Qt.AlignCenter)
            self.views[feed] = view
        self.views[b"container"].setToolTip(
            "Gelb: nur Vorschau. Grün: erfüllt den Konfidenz- und Größenfilter der Steuerung."
        )
        self.socket = QUdpSocket(self)
        self.timer = QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.update_views)
        self.last_frame = {}
        self.hide()

    def start(self):
        if not self.socket.bind(QHostAddress.LocalHost, 0):
            return None
        self.socket.setSocketOption(QAbstractSocket.ReceiveBufferSizeSocketOption, 256 * 1024)
        now = time.monotonic()
        for feed, view in self.views.items():
            view.setText("Warte auf Bild …")
            self.last_frame[feed] = now
        self.timer.start()
        self.show()
        return self.socket.localPort()

    def update_views(self):
        latest = {}
        for _ in range(24):
            if not self.socket.hasPendingDatagrams():
                break
            data, _, _ = self.socket.readDatagram(65535)
            feed, _, jpeg = data.partition(b" ")
            if feed in self.views:
                latest[feed] = jpeg

        now = time.monotonic()
        for feed, view in self.views.items():
            pixmap = QPixmap()
            if feed in latest and pixmap.loadFromData(latest[feed], "JPEG"):
                view.setPixmap(pixmap.scaled(view.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))
                self.last_frame[feed] = now
            elif feed in self.last_frame and now - self.last_frame[feed] > 4:
                view.setText("Kein aktuelles Bild")
                del self.last_frame[feed]

    def stop(self):
        self.timer.stop()
        self.socket.close()
        self.hide()


class BenchWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Robot Sorter · Teststand")
        self.resize(760, 420)

        self.camera = QSpinBox()
        self.camera.setValue(1)
        self.db_backend = QComboBox()
        self.db_backend.addItem("PostgreSQL", "postgres")
        self.db_backend.addItem("SQLite (lokal)", "sqlite")
        self.db_backend.setCurrentIndex(max(0, self.db_backend.findData(DB_BACKEND)))
        self.host = QLineEdit(os.getenv("PGHOST", "localhost"))
        self.port = QLineEdit(os.getenv("PGPORT", "5431"))
        self.db_path = QLineEdit(os.getenv("ROBOSIM_SQLITE_PATH", ""))
        self.db_path.setPlaceholderText(str(DEFAULT_SQLITE_PATH))
        self.weights = QLineEdit(os.getenv("ROBOSIM_YOLO_WEIGHTS", ""))
        self.weights.setPlaceholderText(r"Standard: D:\train4\weights\best.pt")
        settings = QFormLayout()
        settings.addRow("Würfelkamera (Index)", self.camera)
        settings.addRow("Datenbankmodus", self.db_backend)
        settings.addRow("PostgreSQL-Host", self.host)
        settings.addRow("PostgreSQL-Port", self.port)
        settings.addRow("SQLite-Datei", self.db_path)
        settings.addRow("Zielbehälter-Modell", self.weights)

        self.field = QComboBox()
        self.field.addItems(FIELD_COMMANDS)
        self.queue_button = QPushButton("Auftrag einreihen")
        order = QHBoxLayout()
        order.addWidget(self.field)
        order.addWidget(self.queue_button)
        settings.addRow("Lokaler SQLite-Auftrag", order)

        self.preview_button = QPushButton("Würfelvorschau")
        self.db_button = QPushButton("Datenbank prüfen")
        self.sorter_button = QPushButton("Steuerung starten")
        self.stop_button = QPushButton("Stopp")
        self.stop_button.setEnabled(False)
        buttons = QHBoxLayout()
        for button in (self.preview_button, self.db_button, self.sorter_button, self.stop_button):
            buttons.addWidget(button)

        self.status = QLabel("Bereit")
        self.log = QPlainTextEdit(readOnly=True)
        self.log.setMaximumBlockCount(1200)
        self.camera_panel = CameraPanel()
        layout = QVBoxLayout(self)
        layout.addLayout(settings)
        layout.addLayout(buttons)
        layout.addWidget(self.status)
        layout.addWidget(self.camera_panel)
        layout.addWidget(self.log)

        self.process = QProcess(self)
        self.process.setWorkingDirectory(str(ROOT))
        self.process.setProcessChannelMode(QProcess.MergedChannels)
        self.process.readyReadStandardOutput.connect(self.read_output)
        self.process.finished.connect(self.finished)
        self.process.errorOccurred.connect(self.process_error)
        self.preview_button.clicked.connect(self.start_preview)
        self.db_button.clicked.connect(
            lambda: self.start_process("Datenbankprüfung", ["skripte/sorter_db.py"])
        )
        self.sorter_button.clicked.connect(self.start_sorter)
        self.stop_button.clicked.connect(self.stop)
        self.queue_button.clicked.connect(self.queue_field)
        self.db_backend.currentIndexChanged.connect(
            lambda: self.set_running(self.process.state() != QProcess.NotRunning)
        )
        self.sorter_running = False
        self.stop_requested = False
        self.close_after_stop = False
        self.set_running(False)

    def start_preview(self):
        self.start_process(
            "Würfelvorschau", ["vision/preview.py", "--camera", str(self.camera.value())],
        )

    def start_sorter(self):
        choice = QMessageBox.question(
            self, "Steuerung starten?",
            "Die Arme bewegen sich beim Start. Offene Feld-Aufträge werden automatisch verarbeitet.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if choice == QMessageBox.Yes:
            self.start_process("Steuerung", ["skripte/main.py", "--stop-on-stdin-close"], sorter=True)

    def queue_field(self):
        field = self.field.currentText()
        try:
            order_id = enqueue_field(field, sqlite_path(self.db_path.text().strip().strip('"')))
        except (OSError, sqlite3.Error, ValueError) as error:
            self.append_log(f"[DB] Auftrag konnte nicht eingereiht werden: {error}\n")
            return
        self.append_log(f"[DB] {field} eingereiht (Auftrag #{order_id}).\n")

    def start_process(self, name, args, *, sorter=False):
        self.sorter_running = sorter
        self.stop_requested = False
        self.decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self.output_tail = ""
        self.append_log(f"\n--- {name} ---\n")
        self.status.setText(f"{name} · siehe Protokoll")
        self.set_running(True)
        if sorter:
            port = self.camera_panel.start()
            if port is not None:
                args = [*args, "--live-feed-port", str(port)]
            else:
                self.append_log(f"[KAMERA] Livebilder konnten nicht gestartet werden: "
                                f"{self.camera_panel.socket.errorString()}\n")
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONIOENCODING", "utf-8")
        env.insert("ROBOSIM_DB_BACKEND", self.db_backend.currentData())
        env.insert("ROBOSIM_SQLITE_PATH", self.db_path.text().strip().strip('"'))
        env.insert("PGHOST", self.host.text().strip() or "localhost")
        env.insert("PGPORT", self.port.text().strip() or "5431")
        weights = self.weights.text().strip().strip('"')
        if weights:
            env.insert("ROBOSIM_YOLO_WEIGHTS", weights)
        else:
            env.remove("ROBOSIM_YOLO_WEIGHTS")
        self.process.setProcessEnvironment(env)
        self.process.start(sys.executable, ["-u", *args])

    def set_running(self, running):
        for widget in (self.camera, self.db_backend, self.weights, self.preview_button,
                       self.db_button, self.sorter_button):
            widget.setEnabled(not running)
        sqlite = self.db_backend.currentData() == "sqlite"
        self.host.setEnabled(not running and not sqlite)
        self.port.setEnabled(not running and not sqlite)
        self.db_path.setEnabled(not running and sqlite)
        can_queue = sqlite and (not running or (self.sorter_running and not self.stop_requested))
        self.field.setEnabled(can_queue)
        self.queue_button.setEnabled(can_queue)
        self.stop_button.setEnabled(running and not self.stop_requested)

    def read_output(self, *, final=False):
        text = self.decoder.decode(bytes(self.process.readAllStandardOutput()), final=final)
        lines = (self.output_tail + text).splitlines(keepends=True)
        self.output_tail = ""
        if not final and lines and not lines[-1].endswith("\n"):
            self.output_tail = lines.pop()
        self.append_log("".join(line for line in lines if not PG_COLLATION_MESSAGE.match(line)))

    def append_log(self, text):
        if not text:
            return
        scroll = self.log.verticalScrollBar()
        follow = scroll.value() == scroll.maximum() and not self.log.textCursor().hasSelection()
        if not follow:
            top = self.log.firstVisibleBlock()
            anchor = QTextCursor(top)
            line_offset = scroll.value() - top.firstLineNumber()
        cursor = QTextCursor(self.log.document())
        cursor.movePosition(QTextCursor.End)
        cursor.insertText(text)
        if follow:
            scroll.setValue(scroll.maximum())
        else:
            # The cursor tracks the text even when the log trims older lines.
            top = anchor.block()
            scroll.setValue(top.firstLineNumber() + min(line_offset, top.lineCount() - 1))

    def stop(self):
        if self.stop_requested:
            return
        self.stop_requested = True
        self.set_running(True)
        if self.sorter_running:
            self.status.setText("Stopp angefordert · warte auf Ende des laufenden Auftrags")
            self.process.closeWriteChannel()
        else:
            self.process.kill()

    def finished(self, exit_code, exit_status):
        self.read_output(final=True)
        self.camera_panel.stop()
        if self.stop_requested and not self.sorter_running:
            self.status.setText("Gestoppt")
        elif exit_status == QProcess.NormalExit and exit_code == 0:
            self.status.setText("Gestoppt" if self.stop_requested else "Beendet")
        else:
            self.status.setText(f"Fehler (Exitcode {exit_code}) · siehe Protokoll")
        self.set_running(False)
        if self.close_after_stop:
            self.close()

    def process_error(self, error):
        if error == QProcess.FailedToStart:
            self.camera_panel.stop()
            self.status.setText("Prozess konnte nicht gestartet werden")
            self.append_log(f"{self.process.errorString()}\n")
            self.set_running(False)
            if self.close_after_stop:
                self.close()

    def closeEvent(self, event):
        if self.process.state() != QProcess.NotRunning:
            self.close_after_stop = True
            self.stop()
            event.ignore()
        else:
            event.accept()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = BenchWindow()
    window.show()
    sys.exit(app.exec_())
