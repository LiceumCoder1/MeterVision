"""Сравнение готовых моделей на вручную заданных окнах."""
import json
import subprocess
import cv2
from app.vision.net import Networks
from ml.real import ROOT


def main():
    network = Networks()
    rows = json.loads((ROOT/"real.json").read_text())
    hits = [0, 0]
    for row in rows:
        image = cv2.imread(str(ROOT/row["path"]))
        if row["box"]:
            x, y, w, h = row["box"]
            image = image[y:y+h, x:x+w]
        raw, score = network.read(image)
        tesseract = subprocess.run(
            ["tesseract", "stdin", "stdout", "-l", "eng", "--psm", "7",
             "-c", "tessedit_char_whitelist=0123456789"],
            input=cv2.imencode(".png", image)[1].tobytes(), capture_output=True, check=True
        ).stdout.decode().strip()
        for i, prediction in enumerate([raw, tesseract]):
            hits[i] += prediction == row["expected"]
        print(row["path"], row["expected"], repr(raw), score, repr(tesseract))
    print("Exact (PP-OCRv4 / Tesseract)", hits, "N", len(rows))


if __name__ == "__main__":
    main()
