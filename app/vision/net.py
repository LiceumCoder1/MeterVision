"""Два графа PP-OCRv4. Только локальные файлы и CPU."""
import hashlib
from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort

from models.fetch import HASHES
from .wheels import Wheels

MODEL_ID = "PP-OCRv4-ch/rapidocr-1.4.4+wheels-v2"
WEIGHTS = Path(__file__).resolve().parents[2] / "models/weights"


class Networks:
    def __init__(self, path=WEIGHTS):
        cv2.setNumThreads(1)
        options = ort.SessionOptions()
        options.intra_op_num_threads = options.inter_op_num_threads = 1
        options.enable_cpu_mem_arena = False
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        sessions = []
        for name, checksum in HASHES.items():
            data = (Path(path) / name).read_bytes()
            if hashlib.sha256(data).hexdigest() != checksum:
                raise ValueError(f"Повреждены веса {name}")
            sessions.append(ort.InferenceSession(data, options, providers=["CPUExecutionProvider"]))
        self.det, self.rec = sessions
        self.wheels = Wheels()
        self.chars = [""] + self.rec.get_modelmeta().custom_metadata_map["character"].split("\n") + [" "]

    @staticmethod
    def run(session, data):
        batch = np.ascontiguousarray(data.transpose(2, 0, 1)[None], dtype=np.float32)
        return session.run(None, {session.get_inputs()[0].name: batch})[0]

    def read(self, bgr):
        h, w = bgr.shape[:2]
        width = min(640, max(24, round(48 * w / h)))
        x = cv2.resize(bgr, (width, 48)).astype(np.float32) / 127.5 - 1
        x = np.pad(x, ((0, 0), (0, max(0, 320-width)), (0, 0)))
        scores = self.run(self.rec, x)[0]
        chars, probabilities = [], []
        previous = None
        for row in scores:
            idx = int(row.argmax())
            if idx and idx != previous:
                chars.append(self.chars[idx])
                probabilities.append(float(row[idx]))
            previous = idx
        return "".join(chars), min(probabilities, default=0.0)

    def heatmap(self, bgr):
        h, w = bgr.shape[:2]
        factor = 800 / max(w, h)
        shape = tuple(max(32, round(n * factor / 32)*32) for n in (w, h))
        x = cv2.resize(bgr, shape).astype(np.float32) / 255
        return self.run(self.det, (x - [0.485, 0.456, 0.406]) / [0.229, 0.224, 0.225])[0, 0]
