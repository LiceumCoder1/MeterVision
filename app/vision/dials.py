"""Экспериментальный интерфейс калиброванных стрелочных шкал."""
from dataclasses import dataclass
from typing import Protocol

import cv2
import numpy as np

from .pipeline import Rejected


@dataclass(frozen=True)
class Calibration:
    x: int
    y: int
    radius: int
    zero_deg: float  # от вертикали по часовой стрелке
    clockwise: bool


class DialReader(Protocol):
    def read(self, image: np.ndarray, scales: list[Calibration]) -> str: ...


def circles(gray):
    candidates = cv2.HoughCircles(cv2.medianBlur(gray,5),cv2.HOUGH_GRADIENT,
        dp=1.2,minDist=32,param1=100,param2=30,minRadius=15,
        maxRadius=min(gray.shape)//2)
    return [] if candidates is None else np.rint(candidates[0]).astype(int).tolist()


def position(angle, scale):
    return ((angle-scale.zero_deg)*(1 if scale.clockwise else -1)%360)/36


class RadialReader:
    def read(self, image, scales):
        if not scales:
            raise Rejected("calibration","Нужны центры и направления шкал")
        gray = cv2.cvtColor(image,cv2.COLOR_BGR2GRAY)
        digits = []
        for s in scales:
            if s.radius<15 or min(s.x,s.y,gray.shape[1]-1-s.x,gray.shape[0]-1-s.y)<s.radius:
                raise Rejected("dial_bounds","Циферблат выходит за границы кадра")
            # Для тёмной стрелки на светлом фоне. Внешние метки исключены.
            angles = np.arange(360)
            a = np.deg2rad(angles[:,None])
            distance = np.linspace(.23,.77,36)*s.radius
            xs = np.rint(s.x+np.sin(a)*distance).astype(int)
            ys = np.rint(s.y-np.cos(a)*distance).astype(int)
            profile = gray[ys,xs].mean(axis=1)
            best = int(profile.argmin())
            apart = np.abs((angles-best+180)%360-180)>20
            if profile[apart].min()-profile[best]<15:
                raise Rejected("ambiguous_needle","Направление стрелки неоднозначно")
            value = position(best,s)
            if abs(value-round(value))<.055:
                raise Rejected("transition","Стрелка на границе делений")
            digits.append(str(int(value)))
        return "".join(digits)
