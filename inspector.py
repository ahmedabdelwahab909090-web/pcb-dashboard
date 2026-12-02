"""Inspection backends.

LiveInspector : rpicam-still + YOLO (NCNN) on the Raspberry Pi
DemoInspector : synthetic board images, random defects (for UI development)

Both return (counts: dict[str,int], inference_ms: float, jpeg_bytes: bytes)
"""
import io
import os
import random
import subprocess
import time

import config


class LiveInspector:
    def __init__(self):
        from ultralytics import YOLO  # imported lazily so demo mode needs no ML stack
        self.model = YOLO(config.MODEL_PATH, task="detect")
        self.raw_path = os.path.join(config.DATA_DIR, "live_board.jpg")
        # warm-up so the first real inspection isn't slow
        import numpy as np
        self.model(np.zeros((config.CAMERA_H, config.CAMERA_W, 3), dtype="uint8"),
                   conf=config.CONF, imgsz=config.IMGSZ, verbose=False)

    def capture(self):
        subprocess.run(
            ["rpicam-still", "-o", self.raw_path, "--width", str(config.CAMERA_W),
             "--height", str(config.CAMERA_H), "-t", "400", "--nopreview"],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15,
        )

    def run(self):
        import cv2
        self.capture()
        t0 = time.perf_counter()
        result = self.model(self.raw_path, conf=config.CONF, imgsz=config.IMGSZ, verbose=False)[0]
        ms = (time.perf_counter() - t0) * 1000.0

        counts = {}
        for cls_id in result.boxes.cls.tolist():
            name = result.names[int(cls_id)]
            counts[name] = counts.get(name, 0) + 1

        annotated = result.plot()  # BGR numpy array with boxes
        ok, buf = cv2.imencode(".jpg", annotated, [cv2.IMWRITE_JPEG_QUALITY, 88])
        if not ok:
            raise RuntimeError("could not encode annotated image")
        return counts, ms, buf.tobytes()


class DemoInspector:
    """Draws a fake green PCB with labelled boxes; ~18% of boards get 1-2 missing parts."""
    COLORS = {"Capacitor": (255, 140, 0), "C.capacitor": (30, 144, 255), "M.capacitor": (50, 205, 50),
              "IC": (220, 20, 60), "Transformer": (255, 215, 0), "Resistor": (186, 85, 211),
              "Diode": (0, 206, 209), "LED": (255, 105, 180)}
    SLOTS = {  # fixed slot positions on the fake board (x, y, w, h)
        "Capacitor": [(60, 60, 90, 110), (170, 60, 90, 110), (280, 60, 90, 110)],
        "C.capacitor": [(420, 70, 70, 90)],
        "M.capacitor": [(520, 60, 110, 90)],
        "IC": [(80, 250, 160, 70), (280, 250, 120, 60)],
        "Transformer": [(440, 230, 180, 150)],
        "Resistor": [(80, 400, 120, 36)],
        "Diode": [(240, 400, 90, 36)],
        "LED": [(380, 420, 50, 50)],
    }

    def run(self):
        from PIL import Image, ImageDraw
        time.sleep(random.uniform(0.4, 0.9))  # fake capture + inference time
        counts = {k: len(v) for k, v in self.SLOTS.items()}
        if random.random() < 0.18:
            for _ in range(random.choice([1, 1, 2])):
                k = random.choice([c for c in counts if counts[c] > 0])
                counts[k] -= 1
        img = Image.new("RGB", (700, 520), (22, 74, 52))
        d = ImageDraw.Draw(img)
        for x in range(0, 700, 28):
            d.line([(x, 0), (x, 520)], fill=(30, 90, 64))
        for y in range(0, 520, 28):
            d.line([(0, y), (700, y)], fill=(30, 90, 64))
        for cls, slots in self.SLOTS.items():
            for i, (x, y, w, h) in enumerate(slots):
                if i >= counts[cls]:
                    continue
                col = self.COLORS[cls]
                d.rectangle([x, y, x + w, y + h], fill=tuple(int(c * .45) for c in col))
                d.rectangle([x, y, x + w, y + h], outline=col, width=3)
                d.rectangle([x, y - 16, x + 8 + 7 * len(cls) + 34, y], fill=col)
                d.text((x + 4, y - 14), f"{cls} {random.uniform(.55, .96):.2f}", fill=(0, 0, 0))
        d.text((12, 500), "DEMO MODE - simulated board", fill=(200, 230, 210))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=85)
        return counts, random.uniform(210, 340), buf.getvalue()


def get_inspector():
    if config.DEMO:
        return DemoInspector()
    return LiveInspector()
