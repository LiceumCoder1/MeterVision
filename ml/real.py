"""Публичные фотографии. Только оценка, без копирования в поставку."""
import json
from pathlib import Path
from urllib.request import urlopen

WATER = "oleost/VisionState/d8a2de3b6df2217437a0797a53f680987746839a/visionstate/backend/tests/assets/"
BETAR = "isqad/water_meters_dataset/3a0adcae6bb27f7187c1d4b9db0536cd51a59e98/images/"
POWER = "lrswss/esp8266-wifi-power-meter/6483d1d7e0b5b817f74e0699ae8a1b363596a0ae/assets/ferraris_meter.png"
ROOT = Path("runtime/evaluation")


def download():
    ROOT.mkdir(exist_ok=True, parents=True)
    records = []
    for path, group, kind, expected, scale, box in [
        (WATER+"counter_red.jpg", "pedro", "water", "0632289", 3, None),
        (WATER+"counter_turning.jpg", "pedro", "water", "0632590", 3, None),
        (BETAR+"00114759.jpg", "betar", "water", "00114759", 3, [258,810,470,140]),
        (BETAR+"00114762.jpg", "betar", "water", "00114762", 3, [245,804,510,150]),
        (POWER, "ferraris", "electricity", "029659", 0, [300,85,50,17]),
    ]:
        dest = ROOT / path.split("/")[-1]
        url = "https://raw.githubusercontent.com/" + path
        with urlopen(url, timeout=30) as response:
            dest.write_bytes(response.read())
        records.append(dict(path=dest.name, source="real", split="test", group=group, kind=kind,
                            expected=expected, scale=scale, box=box, url=url,
                            serial="28516025" if group=="betar" else ""))
    # Отдельная выборка. Без снимков пользователей, названных в обучении wheels-v2.
    independent = [r for r in records if r["group"]!="pedro"]
    from decimal import Decimal
    base = WATER+"meter_readings/"
    with urlopen("https://raw.githubusercontent.com/"+base+"readings.json",timeout=30) as f:
        labels=json.load(f)
    for r in labels:
        name=r["image"]
        if not name.startswith(("zapadee-","tolbag-","grandalos-")):
            continue
        url="https://raw.githubusercontent.com/"+base+name
        with urlopen(url,timeout=30) as f:
            (ROOT/name).write_bytes(f.read())
        x,y,x2,y2=r["box"]
        digits=str(int(Decimal(r["value"])*10**r["decimals"])).zfill(r["digits"])
        independent.append(dict(path=name,source="real",split="test",group=name.split("-")[0],
            kind="water",expected=digits,scale=r["decimals"],box=[x,y,x2-x,y2-y],url=url))
    (ROOT/"wheels.json").write_text(json.dumps(independent,indent=2))
    (ROOT/"real.json").write_text(json.dumps(records, indent=2))


if __name__ == "__main__":
    download()
