import cv2
from app.vision.net import Networks
from app.vision.wheels import Wheels
from ml.prepare import validate
from ml.real import ROOT


def main():
    net = Networks()
    wheels = Wheels()
    rows = validate(ROOT/"wheels.json")
    for row in rows:
        x,y,w,h = row["box"]
        patch = cv2.imread(str(ROOT/row["path"]))[y:y+h,x:x+w]
        raw,prob = net.read(patch)
        digits,score,moving = wheels.read(patch,len(row["expected"]))
        print(row["path"],row["expected"],repr(raw),round(prob,3),digits,round(score,3),moving)


if __name__=="__main__":
    main()
