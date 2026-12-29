"""Специализированный распознаватель VisionState wheels-v2 (Apache-2.0)."""
from hashlib import sha256
from pathlib import Path
from urllib.request import urlopen

URL = "https://huggingface.co/oleost/visionstate-wheel-reader/resolve/563f365a5b377c10c7248517ef2576ac5cee3cbf/wheels-v2.onnx"
SHA = "5644705e1f0e684b30bf3c7a6cb23e7eb1ddda616cd16b5321423f45bf7fd8b6"
FILE = Path(__file__).parent / "weights/wheels-v2.onnx"

if __name__=="__main__":
    with urlopen(URL,timeout=60) as response:
        data = response.read(6102873)
    if sha256(data).hexdigest()!=SHA:
        raise ValueError("Весовая модель не прошла проверку")
    FILE.parent.mkdir(exist_ok=True)
    part = FILE.with_suffix(".part")
    part.write_bytes(data)
    part.replace(FILE)
