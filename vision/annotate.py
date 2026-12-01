"""Fenster für Aufnahme und Beschriftung der Würfelbilder."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import tkinter as tk
from tkinter import messagebox, ttk

from PIL import Image, ImageTk

from camera import add_capture_arguments, capture
from dataset import (
    LABEL_SUFFIXES, encode_boxes, encode_segments, label_rows, polygon_area, segment_rows, session_path,
)

COLORS = ("#ff4949", "#ffdc42", "#54e674", "#4da6ff")
NAMES = ("Rot", "Gelb", "Grün", "Blau")


def contains(points, x, y):
    inside = False
    for (x1, y1), (x2, y2) in zip(points, (*points[1:], points[0])):
        if (y1 > y) != (y2 > y) and x < x1 + (x2 - x1) * (y - y1) / (y2 - y1):
            inside = not inside
    return inside


class Editor:
    def __init__(self, root, args):
        self.root = root
        self.args = args
        self.segment = args.task == "segment"
        self.label_suffix, self.draft_suffix = LABEL_SUFFIXES[args.task]
        self.directory = session_path(args.split, args.session)
        self.photos = sorted(self.directory.glob("*.jpg"))
        self.image = None
        self.photo = None
        self.boxes = []
        self.segments = []
        self.vertices = []
        self.dirty = False
        self.start = None
        self.scale = 1
        self.offset = (0, 0)
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.pending = None
        self.color = tk.IntVar(value=0)
        self.status = tk.StringVar(value="Neue Aufnahme starten.")
        mode = "Masken" if self.segment else "Boxen"
        root.title(f"Würfelbilder · {mode} · {args.split}/{args.session}")
        root.geometry("950x820")
        root.minsize(690, 420)
        root.protocol("WM_DELETE_WINDOW", self.close)

        tools = ttk.Frame(root, padding=(8, 6))
        tools.pack(fill="x")
        self.capture_button = ttk.Button(tools, text="Foto aufnehmen", command=self.take_photo)
        self.capture_button.pack(side="left", padx=3)
        ttk.Button(tools, text="← Vorheriges", command=lambda: self.navigate(-1)).pack(side="left", padx=3)
        ttk.Button(tools, text="Nächstes →", command=lambda: self.navigate(1)).pack(side="left", padx=3)
        ttk.Button(tools, text="Labels speichern", command=self.save).pack(side="left", padx=3)
        ttk.Button(tools, text="Foto aussortieren", command=self.reject_photo).pack(side="left", padx=3)

        palette = ttk.Frame(root, padding=(8, 2))
        palette.pack(fill="x")
        for index, name in enumerate(NAMES):
            ttk.Radiobutton(palette, text=f"{index + 1} {name}", variable=self.color, value=index).pack(
                side="left", padx=4
            )
            root.bind(str(index + 1), lambda _, i=index: self.color.set(i))
        instruction = (
            "Kontur anklicken · Enter: schließen · Rechtsklick: entfernen"
            if self.segment else "Ziehen: Box zeichnen · Rechtsklick: Box entfernen"
        )
        ttk.Label(palette, text=instruction).pack(side="left", padx=12)
        ttk.Label(root, textvariable=self.status, padding=8).pack(side="bottom", anchor="w")
        self.canvas = tk.Canvas(root, background="#222", highlightthickness=0, cursor="crosshair")
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda _: self.draw())
        if self.segment:
            self.canvas.bind("<ButtonPress-1>", self.add_vertex)
            self.canvas.bind("<ButtonPress-3>", self.remove_segment)
            root.bind("<Return>", self.finish_segment)
            root.bind("<BackSpace>", self.undo_vertex)
            root.bind("<Escape>", self.cancel_segment)
        else:
            self.canvas.bind("<ButtonPress-1>", self.begin_box)
            self.canvas.bind("<B1-Motion>", self.drag_box)
            self.canvas.bind("<ButtonRelease-1>", self.end_box)
            self.canvas.bind("<ButtonPress-3>", self.remove_box)
        root.bind("<Control-s>", lambda _: self.save())
        if self.photos:
            first_pending = next(
                (p for p in self.photos if not p.with_suffix(self.label_suffix).exists()), self.photos[0]
            )
            self.load(first_pending)

    def describe(self):
        label = self.photo.with_suffix(self.label_suffix)
        state = "Geprüft" if label.exists() else "Prüfung offen"
        if self.dirty:
            state = "Ungespeichert"
        count = f"{len(self.segments)} Masken" if self.segment else f"{len(self.boxes)} Boxen"
        self.status.set(
            f"{self.photos.index(self.photo) + 1}/{len(self.photos)} · {state} · "
            f"{count} · {self.photo.name}"
        )

    def load(self, photo):
        label = photo.with_suffix(self.label_suffix)
        if not label.exists():
            label = photo.with_suffix(self.draft_suffix)
        try:
            with Image.open(photo) as original:
                image = original.convert("RGB")
            read_labels = segment_rows if self.segment else label_rows
            rows = read_labels(label) if label.exists() else []
        except (OSError, ValueError) as exc:
            messagebox.showerror("Bild konnte nicht geöffnet werden", str(exc))
            return
        self.photo = photo
        self.image = image
        width, height = image.size
        if self.segment:
            self.segments = [(i, [(x * width, y * height) for x, y in points]) for i, points in rows]
        else:
            self.boxes = [
                (i, (x - w / 2) * width, (y - h / 2) * height, (x + w / 2) * width, (y + h / 2) * height)
                for i, x, y, w, h in rows
            ]
        self.dirty = False
        self.start = None
        self.vertices = []
        self.describe()
        self.draw()

    def draw(self):
        self.canvas.delete("all")
        if self.image is None:
            return
        w, h = self.image.size
        cw, ch = self.canvas.winfo_width(), self.canvas.winfo_height()
        self.scale = min(cw / w, ch / h)
        dw, dh = max(1, round(w * self.scale)), max(1, round(h * self.scale))
        self.offset = ((cw - dw) / 2, (ch - dh) / 2)
        self.bitmap = ImageTk.PhotoImage(self.image.resize((dw, dh), Image.Resampling.LANCZOS))
        self.canvas.create_image(*self.offset, anchor="nw", image=self.bitmap)
        for index, x1, y1, x2, y2 in self.boxes:
            left, top = self.to_canvas(x1, y1)
            right, bottom = self.to_canvas(x2, y2)
            self.canvas.create_rectangle(left, top, right, bottom, outline=COLORS[index], width=2)
            self.canvas.create_text(left + 2, top + 2, text=NAMES[index], fill=COLORS[index], anchor="nw")
        for index, points in self.segments:
            screen = [self.to_canvas(x, y) for x, y in points]
            self.canvas.create_polygon(screen, outline=COLORS[index], fill="", width=2)
            left, top = min(screen, key=lambda point: point[1])
            self.canvas.create_text(left + 2, top + 2, text=NAMES[index], fill=COLORS[index], anchor="nw")
        screen = [self.to_canvas(x, y) for x, y in self.vertices]
        selected = COLORS[self.color.get()]
        if len(screen) > 1:
            self.canvas.create_line(screen, fill=selected, width=2)
        for x, y in screen:
            self.canvas.create_oval(x - 3, y - 3, x + 3, y + 3, fill=selected, outline="")

    def to_canvas(self, x, y):
        ox, oy = self.offset
        return ox + x * self.scale, oy + y * self.scale

    def to_image(self, event):
        ox, oy = self.offset
        return (event.x - ox) / self.scale, (event.y - oy) / self.scale

    def begin_box(self, event):
        if self.image:
            x, y = self.to_image(event)
            if 0 <= x < self.image.width and 0 <= y < self.image.height:
                self.start = (x, y)

    def drag_box(self, event):
        if self.start:
            self.canvas.delete("drag")
            self.canvas.create_rectangle(
                *self.to_canvas(*self.start), event.x, event.y, outline=COLORS[self.color.get()],
                width=2, tags="drag"
            )

    def end_box(self, event):
        if self.start is None:
            return
        x, y = self.to_image(event)
        x = min(max(x, 0), self.image.width)
        y = min(max(y, 0), self.image.height)
        x1, x2 = sorted((x, self.start[0]))
        y1, y2 = sorted((y, self.start[1]))
        self.start = None
        if (x2 - x1) * self.scale >= 3 and (y2 - y1) * self.scale >= 3:
            self.boxes.append((self.color.get(), x1, y1, x2, y2))
            self.dirty = True
            self.describe()
        self.draw()

    def remove_box(self, event):
        x, y = self.to_image(event)
        candidates = [
            ((x2 - x1) * (y2 - y1), n)
            for n, (_, x1, y1, x2, y2) in enumerate(self.boxes)
            if x1 <= x <= x2 and y1 <= y <= y2
        ]
        if candidates:
            self.boxes.pop(min(candidates)[1])
            self.dirty = True
            self.describe()
            self.draw()

    def add_vertex(self, event):
        if self.image is None:
            return
        x, y = self.to_image(event)
        if 0 <= x < self.image.width and 0 <= y < self.image.height:
            point = (x, y)
            if point not in self.vertices:
                self.vertices.append(point)
                self.draw()

    def finish_segment(self, _event):
        if len(self.vertices) >= 3 and polygon_area(self.vertices) >= 3:
            self.segments.append((self.color.get(), self.vertices))
            self.vertices = []
            self.dirty = True
            self.describe()
            self.draw()
        return "break"

    def undo_vertex(self, _event):
        if self.vertices:
            self.vertices.pop()
            self.draw()
        return "break"

    def cancel_segment(self, _event):
        self.vertices = []
        if self.photo is not None:
            self.describe()
        self.draw()
        return "break"

    def remove_segment(self, event):
        x, y = self.to_image(event)
        candidates = [
            (polygon_area(points), n)
            for n, (_, points) in enumerate(self.segments)
            if contains(points, x, y)
        ]
        if candidates:
            self.segments.pop(min(candidates)[1])
            self.dirty = True
            self.describe()
            self.draw()

    def polygon_finished(self):
        if self.vertices:
            self.status.set("Kontur mit Enter schließen oder mit Esc verwerfen.")
            return False
        return True

    def save(self):
        if self.photo is None or not self.polygon_finished():
            return False
        shapes = self.segments if self.segment else self.boxes
        encode = encode_segments if self.segment else encode_boxes
        if not shapes and not messagebox.askyesno("Negativbild", "Sind im Bild keine Zielwürfel zu sehen?"):
            return False
        label = self.photo.with_suffix(self.label_suffix)
        temporary = label.with_suffix(f"{self.label_suffix}-tmp")
        try:
            temporary.write_text(encode(shapes, *self.image.size), encoding="utf-8")
            temporary.replace(label)
        except OSError as exc:
            messagebox.showerror("Speichern fehlgeschlagen", str(exc))
            return False
        self.dirty = False
        self.describe()
        return True

    def can_leave(self):
        if not self.polygon_finished():
            return False
        if not self.dirty:
            return True
        answer = messagebox.askyesnocancel("Ungespeicherte Labels", "Änderungen speichern?")
        return answer is False or (answer is True and self.save())

    def navigate(self, step):
        if self.photo is None or self.pending is not None:
            return
        index = self.photos.index(self.photo) + step
        if 0 <= index < len(self.photos) and self.can_leave():
            self.load(self.photos[index])

    def reject_photo(self):
        if self.photo is None or self.pending is not None or not self.can_leave():
            return
        rejected = self.directory / "aussortiert"
        photo = self.photo
        try:
            rejected.mkdir(exist_ok=True)
            photo.rename(rejected / photo.name)
        except OSError as exc:
            messagebox.showerror("Aussortieren fehlgeschlagen", str(exc))
            return
        for suffix in (".txt", ".draft", ".seg", ".seg-draft"):
            label = photo.with_suffix(suffix)
            if label.exists():
                try:
                    label.rename(rejected / label.name)
                except OSError as exc:
                    messagebox.showerror("Label konnte nicht mitverschoben werden", str(exc))
        index = self.photos.index(photo)
        self.photos.remove(photo)
        self.photo = self.image = None
        self.boxes = []
        self.segments = []
        self.vertices = []
        self.dirty = False
        self.start = None
        self.draw()
        self.status.set("Neue Aufnahme starten.")
        if self.photos:
            self.load(self.photos[min(index, len(self.photos) - 1)])

    def take_photo(self):
        if self.pending is not None or not self.can_leave():
            return
        self.capture_button.state(["disabled"])
        self.status.set(f"Nehme den Ausschnitt von {self.args.camera} auf …")
        self.pending = self.worker.submit(capture, self.directory, self.args.camera, self.args.roi)
        self.root.after(100, self.finish_photo)

    def finish_photo(self):
        if not self.pending.done():
            self.root.after(100, self.finish_photo)
            return
        try:
            photo = self.pending.result()
        except (ValueError, OSError) as exc:
            messagebox.showerror("Aufnahme fehlgeschlagen", str(exc))
            if self.photo is not None:
                self.describe()
            else:
                self.status.set("Neue Aufnahme starten.")
        else:
            self.photos.append(photo)
            if self.can_leave():
                self.load(photo)
        finally:
            self.pending = None
            self.capture_button.state(["!disabled"])

    def close(self):
        if self.pending is None and self.can_leave():
            self.worker.shutdown(wait=False)
            self.root.destroy()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    add_capture_arguments(parser)
    parser.add_argument("--task", choices=LABEL_SUFFIXES, default="detect")
    args = parser.parse_args()
    root = tk.Tk()
    try:
        Editor(root, args)
    except ValueError as exc:
        root.destroy()
        parser.exit(1, f"Fehler: {exc}\n")
    root.mainloop()


if __name__ == "__main__":
    main()
