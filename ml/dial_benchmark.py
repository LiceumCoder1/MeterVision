"""Детерминированные испытания геометрии, отдельно от CC0 фотографий."""

import argparse
import resource
import time
from pathlib import Path
from decimal import Decimal
import cv2
import numpy as np
from app.vision.scales import Layout, Face, Box, calibrated, read_faces
from app.vision.pipeline import Rejected, decode
from app.vision.net import Networks


def scene(positions, prefix="", offset=0):
    width = 160 * len(positions)
    height = 160 + 80 * bool(prefix)
    img = np.full((height, width, 3), 245, np.uint8)
    faces = []
    angles = []
    for i, pos in enumerate(positions):
        angle = (offset + pos * 36 * (-1 if i % 2 else 1)) % 360
        angles.append(angle)
        a = np.deg2rad(angle)
        x = 80 + 160 * i
        cv2.circle(img, (x, 80), 78, (20, 20, 20), 2)
        cv2.line(
            img,
            (x, 80),
            (round(x + 65 * np.sin(a)), round(80 - 65 * np.cos(a))),
            (10, 10, 170 if i % 2 else 10),
            6,
            cv2.LINE_AA,
        )
        faces.append(
            Face(
                x=x - 80,
                y=0,
                width=160,
                height=160,
                clockwise=not i % 2,
                zero_deg=offset,
                divisions=10,
                multiplier=format(
                    Decimal(1).scaleb(
                        len(positions) - 1 - i - (len(positions) if prefix else 0)
                    ),
                    "f",
                ),
            )
        )
    roller = None
    if prefix:
        roller = Box(x=0, y=168, width=40 * len(prefix), height=64)
        img[168:232, : roller.width] = 20
        for i, c in enumerate(prefix):
            cv2.putText(
                img,
                c,
                (4 + i * 40, 216),
                cv2.FONT_HERSHEY_SIMPLEX,
                1.4,
                (250, 250, 250),
                2,
                cv2.LINE_AA,
            )
    return (
        cv2.imencode(".png", img)[1].tobytes(),
        Layout(width=width, height=height, faces=faces, roller=roller),
        angles,
    )


def measure(name, cases, net=None):
    exact = matched = digits = failed = 0
    durations = []
    errors = []
    for (data, layout, angles), expected, scale in cases:
        layout.check(len(expected), scale, "mixed" if layout.roller else "dial")
        start = time.perf_counter()
        try:
            actual = calibrated(
                net, data, len(expected), scale, "", layout
            ).value.replace(".", "")
        except Rejected as e:
            actual = ""
            failed += 1
            print(name, e.code)
        durations.append((time.perf_counter() - start) * 1000)
        if angles:
            try:
                found = read_faces(decode(data)[0], layout)[1]
            except Rejected:
                pass
            else:
                errors.extend(
                    abs((a - b + 180) % 360 - 180) for a, b in zip(angles, found)
                )
        exact += actual == expected
        matched += sum(a == b for a, b in zip(actual, expected))
        digits += len(expected)
    print(
        "dial_result",
        name,
        len(cases),
        exact,
        matched,
        digits,
        failed,
        "MAE",
        round(np.mean(errors), 3) if errors else None,
        len(errors),
        "ms",
        round(np.mean(durations), 2),
        "p95",
        round(np.percentile(durations, 95), 2),
        "MiB",
        round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1),
    )


def real(root):
    evaluate(
        root,
        "real-single",
        [
            (f"grandalos-{i:04}", pos)
            for i, pos in zip([1, 13, 16, 18, 20], [7.6, 4.7, 2.6, 1.5, 4.6])
        ],
    )
    evaluate(
        root,
        "real-extra",
        [
            ("pedro-0442", 1.75),
            ("pedro-1005", 2.4),
            ("grandalos-c-0021", 2.4),
            ("grandalos-c-0036", 5.1),
            ("grandalos-c-0044", 7.9),
            ("grandalos-d-0001", 4.9),
        ],
    )


def evaluate(root, name, labels):
    cases = []
    for key, pos in labels:
        data = (root / f"meter_readings/{key}-dial1.jpg").read_bytes()
        _, _, w, h = decode(data)[1]
        face = Face(
            x=0,
            y=0,
            width=w,
            height=h,
            clockwise=True,
            zero_deg=0,
            divisions=10,
            multiplier="1",
        )
        cases.append(
            (
                (data, Layout(width=w, height=h, faces=[face]), [36 * pos]),
                str(int(pos)),
                0,
            )
        )
    measure(name, cases)


def mixed(root):
    data = (root / "meter_dials.jpg").read_bytes()
    _, _, w, h = decode(data)[1]
    k = w / 550
    faces = [
        Face(
            x=round((x - 51) * k),
            y=round((y - 51) * k),
            width=round(102 * k),
            height=round(102 * k),
            clockwise=True,
            zero_deg=0,
            divisions=10,
            multiplier=str(Decimal(1).scaleb(-1 - i)),
        )
        for i, (x, y) in enumerate([(425, 220), (372, 336), (252, 376), (132, 318)])
    ]
    layout = Layout(
        width=w,
        height=h,
        faces=faces,
        roller=Box(
            x=round(116 * k),
            y=round(80 * k),
            width=round(205 * k),
            height=round(55 * k),
        ),
    )
    standalone = Layout(
        width=w,
        height=h,
        faces=[
            face.model_copy(update={"multiplier": str(10 ** (3 - i))})
            for i, face in enumerate(faces)
        ],
    )
    measure("real-multi", [((data, standalone, []), "1540", 0)])
    net = Networks()
    measure(
        "synthetic-mixed",
        [
            (scene([i + 0.35], str(101 + i)), str(101 + i) + str(i), 1)
            for i in range(10)
        ],
        net,
    )
    measure("real-mixed", [((data, layout, []), "009791540", 4)], net)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--root", type=Path)
    p.add_argument("--mixed", action="store_true")
    args = p.parse_args()
    cv2.setNumThreads(1)
    measure(
        "synthetic-single",
        [
            (scene([i + 0.35], offset=k), str(i), 0)
            for i in range(10)
            for k in (0, 25, 90)
        ],
    )
    measure(
        "synthetic-multi",
        [
            (scene([i + (j + 0.35) / 10, j + 0.35]), f"{i}{j}", 0)
            for i in range(10)
            for j in (0, 4, 9)
        ],
    )
    if args.root:
        real(args.root)
    if args.mixed:
        mixed(args.root)
