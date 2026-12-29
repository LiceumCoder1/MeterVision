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
                            expected=expected, scale=scale, box=box, url=url))
    (ROOT/"real.json").write_text(json.dumps(records, indent=2))


if __name__ == "__main__":
    download()
