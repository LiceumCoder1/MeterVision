"""Синтетические контрольные цифры. Никаких реальных фрагментов в генераторе."""
import json
from pathlib import Path
import cv2
import numpy as np


def main():
    root=Path("runtime/synthetic")
    root.mkdir(exist_ok=True,parents=True)
    records=[]
    for group,split,count in [(0,"train",200),(1,"validation",40),(2,"test",40)]:
        rng=np.random.default_rng(501+group)
        for i in range(count):
            scale=(0,1,3)[i%3]
            seq="".join(map(str,rng.integers(0,10,7)))
            image=np.full((64,280,3),235 if i%2 else 22,dtype=np.uint8)
            boxes=[]
            for j,s in enumerate(seq):
                x=40*j
                color=(28,28,185) if j>=7-scale else ((0,0,0) if i%2 else (245,245,245))
                cv2.putText(image,s,(x+4,48),cv2.FONT_HERSHEY_SIMPLEX,1.4,color,2,cv2.LINE_AA)
                boxes.append([x,0,40,64])
            image=np.clip(image.astype(np.int16)+rng.integers(-8,9,image.shape),0,255).astype(np.uint8)
            name=f"{split}-{i}.png"
            if not cv2.imwrite(str(root/name),image):
                raise OSError(name)
            records.append(dict(path=name,source="synthetic",split=split,group=f"synthetic-{group}",
                                expected=seq,scale=scale,cells=boxes,kind="water" if i%2 else "electricity"))
    (root/"synthetic.json").write_text(json.dumps(records))


if __name__=="__main__":
    main()
