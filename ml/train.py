"""Исследовательский CNN для размеченных отдельных ячеек. Не входит в сервер."""
import argparse
import json
from pathlib import Path
import random

import cv2
import numpy as np
import onnxruntime as ort
import torch
from torch import nn
from torch.utils.data import DataLoader, Dataset

from ml.prepare import validate


class Cells(Dataset):
    def __init__(self, path, rows, split):
        self.items = []
        self.training = split=="train"
        for row in rows:
            if row["split"]!=split:
                continue
            if len(row.get("cells",[]))!=len(row["expected"]):
                raise ValueError("Разметьте каждую ячейку, включая ведущие нули")
            for box,label in zip(row["cells"],row["expected"]):
                self.items.append((path.parent/row["path"],box,int(label)))
        if not self.items:
            raise ValueError("Пустая выборка "+split)

    def __len__(self):
        return len(self.items)

    def __getitem__(self,index):
        file,(x,y,w,h),label = self.items[index]
        im = cv2.imread(str(file))
        if min(x,y)<0 or min(w,h)<1 or x+w>im.shape[1] or y+h>im.shape[0]:
            raise ValueError("Ячейка вне снимка")
        tile = cv2.resize(im[y:y+h,x:x+w].min(axis=2),(32,48))
        if self.training:
            mat = cv2.getRotationMatrix2D((16,24),random.uniform(-6,6),random.uniform(.93,1.05))
            mat[:,2] += [random.uniform(-2,2),random.uniform(-2,2)]
            tile = cv2.warpAffine(tile,mat,(32,48),borderMode=cv2.BORDER_REPLICATE)
            if random.random()<.3:
                tile = cv2.GaussianBlur(tile,(3,3),.8)
            tile = np.clip(tile.astype(np.float32)*random.uniform(.75,1.25)+random.uniform(-15,15),0,255)
        return torch.from_numpy(tile.astype(np.float32)[None]/255),label


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("manifest",type=Path)
    parser.add_argument("--epochs",type=int,default=15)
    parser.add_argument("--out",type=Path,default=Path("runtime/model.onnx"))
    args=parser.parse_args()
    if args.epochs<1:
        parser.error("Нужна хотя бы одна эпоха")
    torch.manual_seed(42)
    torch.set_num_threads(2)
    cv2.setNumThreads(1)
    random.seed(42)
    rows=validate(args.manifest)
    rows=[row for row in rows if row["split"]!="test"]
    train=DataLoader(Cells(args.manifest,rows,"train"),batch_size=64,shuffle=True)
    valid=DataLoader(Cells(args.manifest,rows,"validation"),batch_size=64)
    device="cuda" if torch.cuda.is_available() else "cpu"
    model=nn.Sequential(nn.Conv2d(1,16,3,padding=1),nn.ReLU(),nn.MaxPool2d(2),
                        nn.Conv2d(16,32,3,padding=1),nn.ReLU(),nn.MaxPool2d(2),
                        nn.Conv2d(32,48,3,padding=1),nn.ReLU(),nn.MaxPool2d(2),
                        nn.Flatten(),nn.Linear(48*6*4,10)).to(device)
    optimizer=torch.optim.AdamW(model.parameters(),lr=.001)
    best=-1
    args.out.parent.mkdir(parents=True,exist_ok=True)
    for epoch in range(args.epochs):
        model.train()
        for x,y in train:
            optimizer.zero_grad()
            loss=nn.functional.cross_entropy(model(x.to(device)),y.to(device))
            loss.backward()
            optimizer.step()
        model.eval()
        with torch.no_grad():
            correct=sum(int((model(x.to(device)).argmax(1).cpu()==y).sum()) for x,y in valid)
            print(json.dumps({"epoch":epoch+1,"validation_digit_accuracy":correct/len(valid.dataset)}))
            if correct>best:
                best=correct
                sample=next(iter(valid))[0][:2].to(device)
                torch.onnx.export(model,sample,str(args.out),input_names=["cells"],output_names=["logits"],
                    dynamic_axes={"cells":{0:"n"},"logits":{0:"n"}},opset_version=17,dynamo=False)
                session=ort.InferenceSession(str(args.out),providers=["CPUExecutionProvider"])
                actual=session.run(None,{"cells":sample.cpu().numpy()})[0]
                np.testing.assert_allclose(actual,model(sample).cpu().numpy(),rtol=1e-3,atol=1e-4)


if __name__=="__main__":
    main()
