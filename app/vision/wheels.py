"""Распознавание позиции каждого барабана, включая переходы."""
from hashlib import sha256

import numpy as np
from PIL import Image, ImageOps
import onnxruntime as ort

from models.wheels import FILE, SHA


class Wheels:
    def __init__(self):
        data = FILE.read_bytes()
        if sha256(data).hexdigest()!=SHA:
            raise ValueError("Неверная контрольная сумма wheels-v2")
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = opts.inter_op_num_threads = 1
        self.session = ort.InferenceSession(data,opts,providers=["CPUExecutionProvider"])

    def read(self, bgr, digits):
        gray = bgr.min(axis=2)
        step = gray.shape[1]/digits
        pad = round(step)
        image = Image.fromarray(np.pad(gray, ((0,0),(pad,pad)),mode="edge"))

        def cells(extra):
            batch = []
            for i in range(digits):
                begin,end = round((i-extra)*step)+pad, round((i+1+extra)*step)+pad
                tile = image.crop((begin,0,end,image.height))
                tile = tile.resize((64 if extra else 32,48),Image.Resampling.BILINEAR)
                batch.append(np.asarray(ImageOps.autocontrast(tile,cutoff=1)))
            return np.stack(batch)[:,None].astype(np.float32)/255

        logits = self.session.run(["logits"],{"cells":cells(0),"context":cells(.5)})[0]
        probs = np.exp(logits-logits.max(axis=1,keepdims=True))
        probs /= probs.sum(axis=1,keepdims=True)
        values = np.arange(100)
        result = ""
        weakest = 1.0
        turning = False
        for row in probs[::-1]:
            # При переносе двигающийся разряд согласуется с правым соседом.
            offset = 5
            if result and result[0]=="9":
                offset = 1
            if result and result[0]=="0":
                offset = 9
            weights = np.bincount(((values+offset)//10)%10,weights=row,minlength=10)
            best = int(weights.argmax())
            turning |= int(row.argmax())%10 in (3,4,5,6,7)
            weakest = min(weakest,float(weights[best]))
            result = str(best)+result
        return result,weakest,turning
