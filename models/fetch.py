"""Однократная установка весов. В процессе OCR сеть не используется."""
import hashlib
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

WHEEL = "971d7d5f223a7a808662229df1ef69893809d8457d834e6373d3854bc1782cbf"
HASHES = {
    "ch_PP-OCRv4_det_infer.onnx": "d2a7720d45a54257208b1e13e36a8479894cb74155a5efe29462512d42f49da9",
    "ch_PP-OCRv4_rec_infer.onnx": "48fc40f24f6d2a207a2b1091d3437eb3cc3eb6b676dc3ef9c37384005483683b",
}


def install(root):
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run([sys.executable, "-m", "pip", "download", "--no-deps",
                        "--only-binary=:all:", "-d", tmp, "rapidocr-onnxruntime==1.4.4"],
                       check=True, timeout=180)
        wheel = next(Path(tmp).glob("*.whl"))
        if hashlib.sha256(wheel.read_bytes()).hexdigest() != WHEEL:
            raise ValueError("Не совпадает SHA-256 дистрибутива")
        with zipfile.ZipFile(wheel) as archive:
            for name, checksum in HASHES.items():
                data = archive.read("rapidocr_onnxruntime/models/" + name)
                if hashlib.sha256(data).hexdigest() != checksum:
                    raise ValueError(name)
                root.mkdir(parents=True, exist_ok=True)
                temp = root / (name + ".part")
                temp.write_bytes(data)
                temp.replace(root / name)


if __name__ == "__main__":
    install(Path(__file__).resolve().parent / "weights")
