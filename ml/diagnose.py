"""Исследование кандидатов только на публичной отладочной выборке."""
import json
from app.vision.net import Networks
from app.vision.pipeline import windows,decode,contrasts
from ml.real import ROOT

net=Networks()
for row in json.loads((ROOT/"real.json").read_text())[2:]:
    bgr,_=decode((ROOT/row["path"]).read_bytes())
    for img,box,prior in windows(net,bgr,False):
        lines=[(s,round(p,2)) for s,p in map(net.read,contrasts(img))]
        print("candidate",row["group"],box,lines)
