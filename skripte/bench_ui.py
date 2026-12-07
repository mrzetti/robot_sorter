import codecs
import os
from pathlib import Path
import sys

from PyQt5.QtCore import QProcess, QProcessEnvironment
from PyQt5.QtGui import QTextCursor
from PyQt5.QtWidgets import (
    QApplication, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPlainTextEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)


ROOT = Path(__file__).resolve().parents[1]


class BenchWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Robot Sorter · Teststand")
        self.resize(760, 420)

        self.camera = QSpinBox()
        self.camera.setValue(1)
        self.host = QLineEdit(os.getenv("PGHOST", "localhost"))
        self.port = QLineEdit(os.getenv("PGPORT", "5431"))
        self.weights = QLineEdit(os.getenv("ROBOSIM_YOLO_WEIGHTS", ""))
        self.weights.setPlaceholderText(r"Standard: D:\train4\weights\best.pt")
        settings = QFormLayout()
        settings.addRow("Würfelkamera (Index)", self.camera)
        settings.addRow("PostgreSQL-Host", self.host)
        settings.addRow("PostgreSQL-Port", self.port)
        settings.addRow("Zielbehälter-Modell", self.weights)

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
        layout = QVBoxLayout(self)
        layout.addLayout(settings)
        layout.addLayout(buttons)
        layout.addWidget(self.status)
        layout.addWidget(self.log)

        self.process = QProcess(self)
        self.process.setWorkingDirectory(str(ROOT))
        self.process.setProcessChannelMode(QProcess.MergedChannels)
        self.process.readyReadStandardOutput.connect(self.read_output)
        self.process.finished.connect(self.finished)
        self.process.errorOccurred.connect(self.process_error)
        self.preview_button.clicked.connect(self.start_preview)
        self.db_button.clicked.connect(
            lambda: self.start_process("Datenbankprüfung", ["skripte/db_config.py"])
        )
        self.sorter_button.clicked.connect(self.start_sorter)
        self.stop_button.clicked.connect(self.stop)
        self.sorter_running = False
        self.stop_requested = False
        self.close_after_stop = False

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

    def start_process(self, name, args, *, sorter=False):
        self.sorter_running = sorter
        self.stop_requested = False
        self.decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self.log.appendPlainText(f"\n--- {name} ---\n")
        self.status.setText(f"{name} · siehe Protokoll")
        self.set_running(True)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONIOENCODING", "utf-8")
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
        for widget in (self.camera, self.host, self.port, self.weights, self.preview_button,
                       self.db_button, self.sorter_button):
            widget.setEnabled(not running)
        self.stop_button.setEnabled(running)

    def read_output(self, *, final=False):
        text = self.decoder.decode(bytes(self.process.readAllStandardOutput()), final=final)
        if text:
            self.log.moveCursor(QTextCursor.End)
            self.log.insertPlainText(text)
            self.log.ensureCursorVisible()

    def stop(self):
        if self.stop_requested:
            return
        self.stop_requested = True
        self.stop_button.setEnabled(False)
        if self.sorter_running:
            self.status.setText("Stopp angefordert · warte auf Ende des laufenden Auftrags")
            self.process.closeWriteChannel()
        else:
            self.process.kill()

    def finished(self, exit_code, exit_status):
        self.read_output(final=True)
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
            self.status.setText("Prozess konnte nicht gestartet werden")
            self.log.appendPlainText(self.process.errorString())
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
