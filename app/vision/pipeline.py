"""Локальное распознавание роликовых окон. Координаты после EXIF."""
from dataclasses import dataclass
from io import BytesIO
from time import perf_counter
import re

import cv2
import numpy as np
from PIL import Image, ImageOps

from .net import MODEL_ID


class Rejected(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Result:
    raw: str
    value: str
    confidence: str
    box: tuple[int, int, int, int]
    warnings: tuple[str, ...]
    elapsed_ms: int
    model: str = MODEL_ID


def decode(data, roi=None):
    if not data or len(data) > 10_000_000:
        raise Rejected("size", "Нужен снимок до 10 МБ")
    try:
        with Image.open(BytesIO(data), formats=["JPEG", "PNG"]) as source:
            if source.width * source.height > 16_000_000 or getattr(source, "is_animated", False):
                raise Rejected("size", "Допускается один кадр до 16 Мп")
            image = ImageOps.exif_transpose(source)
            x, y, w, h = roi if roi is not None else (0, 0, *image.size)
            if min(x, y) < 0 or w < 24 or h < 10 or x+w > image.width or y+h > image.height:
                raise Rejected("roi", "Выделите окно показаний целиком внутри снимка")
            image = image.crop((x, y, x+w, y+h))
            image.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
            return cv2.cvtColor(np.asarray(image.convert("RGB")), cv2.COLOR_RGB2BGR), (x, y, w, h)
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise Rejected("invalid_image", "Не удалось открыть JPEG или PNG") from exc


def order_quad(pts):
    pts = np.asarray(pts, dtype=np.float32).reshape(4, 2)
    left, right = np.split(pts[np.argsort(pts[:, 0])], 2)
    return np.vstack((left[np.argsort(left[:, 1])], right[np.argsort(right[:, 1])[::-1]]))[[0,3,2,1]]


def rectify(bgr, quad):
    tl,tr,br,bl = src = order_quad(quad)
    w = round(max(np.linalg.norm(tl-tr), np.linalg.norm(bl-br)))
    h = round(max(np.linalg.norm(tl-bl), np.linalg.norm(tr-br)))
    if h < 8 or not 1.15 < w/h < 21:
        return None
    target = np.float32([[0,0],[w-1,0],[w-1,h-1],[0,h-1]])
    return cv2.warpPerspective(bgr, cv2.getPerspectiveTransform(src,target),
                               (w,h), borderMode=cv2.BORDER_REPLICATE)


def windows(net, bgr, manual):
    h,w = bgr.shape[:2]
    if manual or 2.2 < w/h < 18:
        yield bgr, (0,0,w,h), 1.0
    if manual:
        return
    # Корпус по крупному замкнутому контуру служит мягким приоритетом.
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    # Группировка светлых штрихов на тёмном фоне узкой механической шкалы.
    bright = cv2.morphologyEx(gray,cv2.MORPH_TOPHAT,np.ones((9,9),np.uint8))
    runs = cv2.morphologyEx((bright>38).astype("uint8"),cv2.MORPH_CLOSE,np.ones((3,11),np.uint8))
    blocks,_ = cv2.findContours(runs,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
    small = []
    for c in blocks:
        x,y,bw,bh = cv2.boundingRect(c)
        if 5<=bh<=60 and 2.8<bw/bh<12 and bw>=28:
            region = gray[y:y+bh,x:x+bw]
            # Ранжируем по повторяющимся светлым штрихам и контрасту фона.
            hits = np.max(bright[y:y+bh,x:x+bw],axis=0)>38
            strokes = np.count_nonzero(hits[1:] & ~hits[:-1])+int(hits[0])
            if 3<=strokes<=18 and np.median(region)<135:
                small.append((np.std(region)*min(strokes,8),bw,x,y,bh))
    for _,bw,x,y,bh in sorted(small,reverse=True)[:6]:
        x0,y0 = max(0,x-bh//3),max(0,y-bh//3)
        x1,y1 = min(w,x+bw+bh//3),min(h,y+bh+bh//3)
        yield bgr[y0:y1,x0:x1], (x0,y0,x1-x0,y1-y0),.96
    # Горизонтальные кромки окна с контрастными перегородками.
    dark = cv2.morphologyEx(gray,cv2.MORPH_BLACKHAT,np.ones((9,9),np.uint8))
    lines = cv2.morphologyEx((dark>28).astype("uint8"),cv2.MORPH_OPEN,
                              np.ones((1,max(15,w//18)),np.uint8))
    edges_found,_ = cv2.findContours(lines,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
    bars = sorted((cv2.boundingRect(c) for c in edges_found),key=lambda b:-b[2])[:16]
    pairs = []
    for x,y,bw,bh in bars:
        for xx,yy,ww,_ in bars:
            if abs(x-xx)<.2*bw and abs(bw-ww)<.25*bw and .12*bw<yy-y<.4*bw:
                pairs.append((bw,x,y,yy))
    for bw,x,y,yy in sorted(pairs,reverse=True)[:3]:
        yield bgr[y:yy,x:x+bw], (x,y,bw,yy-y),.93
    edges = cv2.Canny(cv2.GaussianBlur(gray,(5,5),0),45,120)
    contours,_ = cv2.findContours(edges,cv2.RETR_LIST,cv2.CHAIN_APPROX_SIMPLE)
    body = next((cv2.boundingRect(c) for c in sorted(contours,key=cv2.contourArea,reverse=True)
                 if .12*w*h < cv2.contourArea(c) < .96*w*h), (0,0,w,h))
    heat = net.heatmap(bgr)
    blobs,_ = cv2.findContours((heat>.27).astype("uint8"),cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
    regions = []
    for c in sorted(blobs,key=cv2.contourArea,reverse=True)[:40]:
        if cv2.contourArea(c) < 15:
            continue
        poly = cv2.approxPolyDP(c,.035*cv2.arcLength(c,True),True)
        pts = poly.reshape(4,2) if len(poly)==4 and cv2.isContourConvex(poly) else cv2.boxPoints(cv2.minAreaRect(c))
        pts = pts * [w/heat.shape[1], h/heat.shape[0]]
        center = pts.mean(axis=0)
        pts = center + (pts-center)*[1.16,1.65]
        a,b,cw,ch = body
        inside = a<=center[0]<=a+cw and b<=center[1]<=b+ch
        regions.append((.96 if inside else .9,pts))
    # Рамка узкого табло может сохраниться, когда детектор не видит отдельных цифр.
    for c in sorted(contours,key=cv2.contourArea,reverse=True)[:80]:
        rect = cv2.minAreaRect(c)
        a,b = sorted(rect[1])
        if a>=9 and 2.5<b/a<14 and cv2.contourArea(c)>.65*a*b:
            poly = cv2.approxPolyDP(c,.025*cv2.arcLength(c,True),True)
            regions.append((.89,poly.reshape(4,2) if len(poly)==4 else cv2.boxPoints(rect)))
    seen = []
    for prior,pts in regions:
        pts = np.clip(pts,[0,0],[w-1,h-1]).astype("float32")
        x,y,bw,bh = box = cv2.boundingRect(pts)
        if any(abs(x-i)+abs(y-j)+abs(bw-u)+abs(bh-v)<.18*bh for i,j,u,v in seen):
            continue
        patch = rectify(bgr,pts)
        if patch is not None:
            seen.append(box)
            yield patch,box,prior
        if len(seen)>=12:
            break


def interpret(raw, digits, scale, serial):
    text = raw.strip().replace(" ","").replace(",",".")
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?",text):
        return None
    seq = text.replace(".","")
    if len(seq)!=digits or seq==re.sub(r"[^0-9]","",serial):
        return None
    if "." in text and len(text.split(".")[1])!=scale:
        return None
    return seq[:-scale]+"."+seq[-scale:] if scale else seq


def contrasts(patch):
    yield patch
    gray = cv2.cvtColor(patch,cv2.COLOR_BGR2GRAY)
    clean = cv2.bilateralFilter(gray,5,28,4)
    enhanced = cv2.createCLAHE(clipLimit=2.0,tileGridSize=(4,2)).apply(clean)
    yield cv2.cvtColor(enhanced,cv2.COLOR_GRAY2BGR)
    if np.median(gray)<125:
        yield cv2.cvtColor(255-enhanced,cv2.COLOR_GRAY2BGR)


def candidates(net,bgr,manual,scale):
    for patch,box,prior in windows(net,bgr,manual):
        yield patch,box,prior,False
        if scale or manual or prior!=.96:
            continue
        # Если нужны только целые, перепроверяем область до красной рамки.
        # Не укорачиваем выход модели, повторно распознаём отдельный фрагмент.
        b,g,r=cv2.split(patch.astype(np.int16))
        red=(r>55)&(r>g+18)&(r>b+18)
        h,w=red.shape
        columns=np.flatnonzero(red.sum(axis=0)>=max(2,h//10))
        if len(columns)<2 or not .55*w<columns[0]<.95*w:
            continue
        end=int(columns[0])
        x,y,_,_=box
        yield patch[:,:end],(x,y,end,h),prior,True


def recognize(net, data, digits, scale, serial="", roi=None):
    start = perf_counter()
    if not 0<=scale<digits<=15:
        raise Rejected("format","Проверьте разрядность прибора")
    bgr, (ox,oy,ow,oh) = decode(data,roi)
    h,w = bgr.shape[:2]
    results = {}
    for patch,box,prior,integral in candidates(net,bgr,roi is not None,scale):
        gray = cv2.cvtColor(patch,cv2.COLOR_BGR2GRAY)
        contrast = np.percentile(gray,98)-np.percentile(gray,2)
        sharpness = cv2.Laplacian(gray,cv2.CV_32F).var()
        if contrast<20 or sharpness<6:
            continue
        warnings = ["Только целые разряды до красной рамки"] if integral else []
        if sharpness<55:
            warnings.append("Возможен смаз")
        if np.mean(gray>248)>.1:
            warnings.append("Возможны блики")
        blue,green,red = cv2.split(patch.astype(np.int16))
        mask = (red>100)&(red>green+38)&(red>blue+38)
        cut = round(mask.shape[1]*(digits-scale)/digits)
        has_red = scale and mask[:,cut:].size and mask[:,cut:].mean()>.04
        if mask.mean()>.04 and not has_red:
            warnings.append("Проверьте границу красных разрядов")
        ratio = patch.shape[1]/patch.shape[0]/digits
        if .36<ratio<1.28 and (roi is not None or prior==1 or has_red):
            wheels,certainty,moving = net.wheels.read(patch,digits)
            parsed = interpret(wheels,digits,scale,serial)
            # У модели ячеек нет класса «фон». Применяем лишь в окне показаний.
            if parsed and certainty>=.72 and (not moving or certainty>=.90):
                notes = warnings+["Разрядность задана прибором"]
                if moving:
                    notes.append("Переход барабана, сверьте младший разряд")
                results[parsed] = (certainty*prior,wheels,box,notes)
        for view in contrasts(patch):
            raw,score = net.read(view)
            value = interpret(raw,digits,scale,serial)
            if not value:
                continue
            notes = list(warnings)
            if scale and not re.search("[.,]",raw):
                notes.append("Дробная часть по шкале и красным цифрам" if has_red else "Разделитель по разрядности прибора")
            confidence = score*prior*(.94**len(warnings))
            if confidence < .48 or (prior<1 and not has_red and scale and "." not in raw and "," not in raw and not serial):
                continue
            if confidence < .80:
                notes.append("Проверьте цифры на границе вращения барабанов")
            if value not in results or confidence>results[value][0]:
                results[value] = (confidence,raw,box,notes)
    if not results:
        raise Rejected("unreadable","Нет надёжной строки нужной длины. Выделите цифры или введите показание вручную")
    ranked = sorted(results,key=lambda key:results[key][0],reverse=True)
    value = ranked[0]
    score,raw,(x,y,bw,bh),notes = results[value]
    if len(ranked)>1 and score-results[ranked[1]][0]<.10:
        raise Rejected("ambiguous","Несколько похожих показаний или переход цифры. Выделите окно")
    box = (ox+round(x*ow/w),oy+round(y*oh/h),round(bw*ow/w),round(bh*oh/h))
    return Result(raw,value,f"{score:.6f}",box,tuple(notes),round((perf_counter()-start)*1000))
