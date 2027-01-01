"""Шкалы в координатах эталонной фотографии после EXIF."""

from decimal import Decimal
from time import perf_counter
import cv2
import numpy as np
from pydantic import BaseModel, ConfigDict, Field
from .pipeline import decode, Rejected, Result, recognize


class Box(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    x: int = Field(ge=0)
    y: int = Field(ge=0)
    width: int = Field(ge=30)
    height: int = Field(ge=12)

    def project(self, w, h):
        return (
            round(self.x * w),
            round(self.y * h),
            round((self.x + self.width) * w) - round(self.x * w),
            round((self.y + self.height) * h) - round(self.y * h),
        )


class Face(Box):
    clockwise: bool
    zero_deg: float = Field(ge=0, lt=360)
    divisions: int = Field(ge=2, le=10)
    multiplier: str = Field(pattern=r"^[0-9]{1,15}(\.[0-9]{1,14})?$")


class Layout(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    width: int = Field(gt=0, le=16000000)
    height: int = Field(gt=0, le=16000000)
    faces: list[Face] = Field(min_length=1, max_length=15)
    roller: Box | None = None
    reference_id: int | None = None

    def check(self, digits, scale, mechanism):
        if (
            mechanism not in ("dial", "mixed")
            or bool(self.roller) != (mechanism == "mixed")
            or len(self.faces) != (scale if self.roller else digits)
        ):
            raise ValueError(
                "Для стрелочного прибора выделите все разряды, для комбинированного — окно целых и все дробные шкалы"
            )
        boxes = []
        for i, b in enumerate(
            [*reversed(self.faces)] + ([self.roller] if self.roller else [])
        ):
            if (
                b.x + b.width > self.width
                or b.y + b.height > self.height
                or any(
                    b.x < a.x + a.width
                    and a.x < b.x + b.width
                    and b.y < a.y + a.height
                    and a.y < b.y + b.height
                    for a in boxes
                )
            ):
                raise ValueError("Области выходят за кадр или пересекаются")
            if isinstance(b, Face) and (
                min(b.width, b.height) < 30
                or not 0.55 <= b.width / b.height <= 1.8
                or Decimal(b.multiplier) != Decimal(1).scaleb(i - scale)
            ):
                raise ValueError(
                    "Выделите циферблат целиком и проверьте порядок десятичных множителей"
                )
            boxes.append(b)


def needle(patch):
    if min(patch.shape[:2]) < 30:
        raise Rejected("small", "Снимите циферблат крупнее")
    # Нормализация эллипса при слабом перспективном сокращении.
    image = cv2.resize(patch, (160, 160), interpolation=cv2.INTER_LINEAR)
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype(np.float32)
    blue, green, red = cv2.split(image.astype(np.float32))
    signal = gray - np.maximum(red - np.maximum(blue, green) - 10, 0)
    angle = np.deg2rad(np.arange(360, dtype=np.float32)[:, None])
    distance = np.linspace(27, 62, 36, dtype=np.float32)
    polar = cv2.remap(
        signal,
        79.5 + np.sin(angle) * distance,
        79.5 - np.cos(angle) * distance,
        cv2.INTER_LINEAR,
    )
    contrast = np.median(polar, axis=0) - polar
    strength = np.clip(contrast, -20, 120).mean(axis=1)
    peak = int(strength.argmax())
    offset = (np.arange(360) - peak + 180) % 360 - 180
    margin = float(strength[peak] - strength[abs(offset) > 32].max())
    if margin < 7 or strength[peak] < 13 or np.mean(contrast[peak] > 10) < 0.58:
        raise Rejected(
            "ambiguous_needle",
            "Блик, слабый контраст или не видна стрелка. Проверьте рамку и освещение",
        )
    weights = np.where(
        abs(offset) < 26, np.maximum(0, strength - strength[peak] * 0.5), 0
    )
    center = (peak + np.average(offset, weights=weights)) % 360
    return float(center), min(0.94, 0.48 + margin / 120)


def read_faces(image, layout):
    h, w = image.shape[:2]
    positions = []
    angles = []
    confidence = 1
    for face in layout.faces:
        x, y, a, b = face.project(w / layout.width, h / layout.height)
        angle, quality = needle(image[y : y + b, x : x + a])
        angles.append(angle)
        positions.append(
            ((angle - face.zero_deg) * (1 if face.clockwise else -1) % 360)
            * face.divisions
            / 360
        )
        confidence = min(confidence, quality)
    digits = []
    for i, p in enumerate(positions):
        if i + 1 < len(positions):
            phase = positions[i + 1] / layout.faces[i + 1].divisions
            base = round(p - phase)
            if abs(p - phase - base) > 0.24:
                raise Rejected(
                    "inconsistent", "Положения соседних стрелок не согласуются"
                )
            digit = base % layout.faces[i].divisions
        else:
            if abs(p - round(p)) < 0.10:
                raise Rejected("transition", "Младшая стрелка на границе делений")
            digit = int(p)
        digits.append(str(digit))
    return "".join(digits), angles, confidence


def calibrated(net, data, digits, scale, serial, layout, reference=None):
    start = perf_counter()
    image, box = decode(data)
    _, _, w, h = box
    warped = align(image, reference) if reference is not None else None
    if warped is not None:
        image = warped
        h, w = image.shape[:2]
    elif abs(w * layout.height / (h * layout.width) - 1) > 0.05:
        raise Rejected("framing", "Изменился формат кадра. Обновите калибровку")
    tail, angles, score = read_faces(image, layout)
    value = sum(int(d) * Decimal(f.multiplier) for d, f in zip(tail, layout.faces))
    raw = tail
    model = "radial-v1"
    notes = [
        "Проверьте совмещение шкал. Углы от вертикали: "
        + ", ".join(f"{a:.1f}°" for a in angles)
    ]
    notes.append(
        "Кадр совмещён с эталоном"
        if warped is not None
        else "Использованы фиксированные рамки. Проверьте положение прибора"
    )
    if layout.roller:
        if warped is not None:
            data = cv2.imencode(".png", warped)[1].tobytes()
        prefix = recognize(
            net,
            data,
            digits - scale,
            0,
            serial,
            layout.roller.project(w / layout.width, h / layout.height),
        )
        raw = prefix.raw + "|" + tail
        value += Decimal(prefix.value)
        score = min(score, float(prefix.confidence))
        model += "+" + prefix.model
        notes.extend(prefix.warnings)
    return Result(
        raw,
        format(value, f".{scale}f").zfill(digits + int(scale > 0)),
        f"{score:.6f}",
        box,
        tuple(notes),
        round((perf_counter() - start) * 1000),
        model,
    )


def align(current, reference):
    """Совмещение по неподвижным деталям корпуса. Не опираемся на угол стрелки."""
    h, w = reference.shape[:2]
    if min(h, w) < 200:
        return None
    detector = cv2.ORB_create(nfeatures=1200)
    a, da = detector.detectAndCompute(cv2.cvtColor(current, cv2.COLOR_BGR2GRAY), None)
    b, db = detector.detectAndCompute(cv2.cvtColor(reference, cv2.COLOR_BGR2GRAY), None)
    if da is None or db is None or min(len(da), len(db)) < 25:
        return None
    pairs = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(da, db, k=2)
    good = [m for m, n in pairs if m.distance < 0.72 * n.distance]
    if len(good) < 20:
        return None
    src = np.float32([a[m.queryIdx].pt for m in good])
    dst = np.float32([b[m.trainIdx].pt for m in good])
    matrix, mask = cv2.findHomography(src, dst, cv2.RANSAC, 3)
    if matrix is None or mask.sum() < max(16, 0.6 * len(good)):
        return None
    hull = cv2.convexHull(dst[mask.ravel() == 1])
    if cv2.contourArea(hull) < 0.12 * w * h:
        return None
    height, width = current.shape[:2]
    corners = np.float32([[0, 0], [width, 0], [width, height], [0, height]])
    result = cv2.perspectiveTransform(corners[None], matrix)[0]
    if (
        not cv2.isContourConvex(result)
        or cv2.contourArea(result, oriented=True) <= 0
        or np.max(abs(result / [w, h] - corners / [width, height])) > 0.4
    ):
        raise Rejected(
            "framing", "Слишком сильное смещение прибора относительно эталона"
        )
    return cv2.warpPerspective(current, matrix, (w, h), borderValue=(255, 255, 255))
