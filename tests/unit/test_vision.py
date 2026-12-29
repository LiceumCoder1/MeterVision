from io import BytesIO

import pytest
from PIL import Image

from app.vision.pipeline import Rejected, decode, interpret, recognize
from app.vision.dials import Calibration, position


def test_parse():
    assert interpret("00123",5,2,"")=="001.23"
    assert interpret("001,23",5,2,"")=="001.23"
    assert interpret("001.23",5,0,"") is None
    assert interpret("00123",5,2,"SN-00123") is None
    for s in ("123","00l23","A1234","1.2.3","12 3"):
        assert interpret(s,5,2,"") is None


def test_invalid_and_blank():
    with pytest.raises(Rejected):
        decode(b"bad")
    buf=BytesIO()
    Image.new("RGB",(200,40),"white").save(buf,"PNG")
    with pytest.raises(Rejected,match="надёжной"):
        recognize(None,buf.getvalue(),5,1,roi=(0,0,200,40))
    with pytest.raises(Rejected,match="Выделите"):
        decode(buf.getvalue(),(0,0,201,40))


def test_exif():
    buf=BytesIO()
    exif=Image.Exif()
    exif[274]=6
    Image.new("RGB",(50,130)).save(buf,"JPEG",exif=exif)
    assert decode(buf.getvalue())[0].shape==(50,130,3)


def test_dial_orientation():
    assert position(90,Calibration(32,32,28,0,True))==2.5
    assert position(90,Calibration(32,32,28,0,False))==7.5
