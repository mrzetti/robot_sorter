"""Kamerabilder zwischen Steuerung und lokaler Teststand-Oberfläche teilen."""

import socket
import threading
import time

import cv2

from Cam_dev import Cam_dev


class CameraStream:
    """Ein Kamera-Leser für Vorschau und Steuerung; langsame Leser überspringen alte Bilder."""

    def __init__(self, index, width, height, publish):
        self._changed = threading.Condition()
        self._opened = threading.Event()
        self._stopping = threading.Event()
        self._finished = False
        self._open_ok = False
        self._number = 0
        self._frame = None
        self._worker = threading.Thread(
            target=self._capture, args=(index, width, height, publish), daemon=True,
        )
        self._worker.start()

    def _capture(self, index, width, height, publish):
        camera = Cam_dev(scan=False)
        try:
            camera.open(index, width, height)
            self._open_ok = camera.status
            self._opened.set()
            if not self._open_ok:
                return
            while not self._stopping.is_set():
                frame = camera.get_img(0)
                with self._changed:
                    self._number += 1
                    self._frame = frame
                    self._changed.notify_all()
                if frame is None:
                    self._stopping.wait(0.05)
                else:
                    publish(frame)
        except cv2.error as error:
            print(f"[KAMERA {index}] {error}")
        finally:
            with self._changed:
                self._finished = True
                self._changed.notify_all()
            self._opened.set()
            camera.close()

    def wait_until_open(self):
        return self._opened.wait(15) and self._open_ok

    def read_new(self, after=None, *, timeout=0.25):
        """Return (number, frame), waiting for a frame newer than `after`."""
        with self._changed:
            if after is None:
                after = self._number
            self._changed.wait_for(
                lambda: self._number > after or self._finished or self._stopping.is_set(), timeout,
            )
            frame = self._frame if self._number > after and not self._stopping.is_set() else None
            return self._number, frame

    def close(self):
        self._stopping.set()
        with self._changed:
            self._changed.notify_all()
        self._worker.join(timeout=1)


class FramePublisher:
    """Kleine JPEG-Vorschaubilder per UDP an die Oberfläche auf demselben PC senden."""

    def __init__(self, port):
        self._address = ("127.0.0.1", port)
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._socket.setblocking(False)
        self._ready = threading.Condition()
        self._pending = {}
        self._next_frame = {}
        self._closed = False
        self._worker = threading.Thread(target=self._send_frames, daemon=True)
        self._worker.start()

    def publish(self, feed, frame, annotate):
        now = time.monotonic()
        with self._ready:
            if self._closed or now < self._next_frame.get(feed, 0):
                return
            self._next_frame[feed] = now + 0.125
            self._pending[feed] = frame, annotate
            self._ready.notify()

    def _send_frames(self):
        try:
            while True:
                with self._ready:
                    self._ready.wait_for(lambda: self._pending or self._closed)
                    if self._closed:
                        return
                    pending, self._pending = self._pending, {}
                for feed, (frame, annotate) in pending.items():
                    self._send_frame(feed, frame, annotate)
        finally:
            self._socket.close()

    def _send_frame(self, feed, frame, annotate):
        try:
            image = annotate(frame)
            height, width = image.shape[:2]
            scale = min(1.0, 384 / max(width, height))
            if scale < 1:
                image = cv2.resize(
                    image, (max(1, round(width * scale)), max(1, round(height * scale))),
                    interpolation=cv2.INTER_AREA,
                )
            ok, jpeg = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 60])
            if ok and jpeg.nbytes < 60_000:
                self._socket.sendto(feed + b" " + jpeg.tobytes(), self._address)
        except (OSError, cv2.error):
            # Preview frames may be dropped without delaying the sorter.
            pass

    def close(self):
        with self._ready:
            self._closed = True
            self._ready.notify()
        self._worker.join(timeout=1)
