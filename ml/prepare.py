"""Контроль меток, областей и разделения по физическому прибору."""
import hashlib
import json
import re
from pathlib import Path

from PIL import Image,ImageOps


def validate(manifest):
    rows = json.loads(manifest.read_text())
    groups, hashes = {}, set()
    for r in rows:
        path = (manifest.parent/r["path"]).resolve()
        if not path.is_relative_to(manifest.parent.resolve()):
            raise ValueError("Файл вне набора")
        if (r["source"] not in {"real","synthetic"} or r["split"] not in {"train","validation","test"}
            or r["kind"] not in {"water","electricity"} or not r["group"]
            or not re.fullmatch("[0-9]{1,15}",r["expected"]) or not 0<=r["scale"]<len(r["expected"])):
            raise ValueError("Некорректная метка")
        key = hashlib.sha256(path.read_bytes()).digest()
        if key in hashes or groups.setdefault(r["group"],r["split"])!=r["split"]:
            raise ValueError("Дубликат или пересечение приборов между выборками")
        hashes.add(key)
        with Image.open(path) as src:
            im = ImageOps.exif_transpose(src)
            if r.get("box"):
                x,y,w,h = r["box"]
                if min(x,y)<0 or min(w,h)<1 or x+w>im.width or y+h>im.height:
                    raise ValueError("Окно вне снимка")
    return rows


if __name__=="__main__":
    import sys
    print(len(validate(Path(sys.argv[1]))))
