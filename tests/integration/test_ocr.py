from io import BytesIO

from PIL import Image
from app.vision.worker import Worker
from app.vision.pipeline import Result


def test_retry_failure_manual_and_success(client,server,meter,clients,monkeypatch):
    photo=BytesIO()
    Image.new("RGB",(110,50),"gray").save(photo,"PNG")
    stamp="2026-04-04T06:00:00Z"
    result=client.post(meter+"/photos",files={"files":("x.png",photo.getvalue(),"image/png")},
                       data={"taken_at":stamp})
    item=result.json()["items"][0]
    path="/api/v1/photos/"+item["photo_id"]
    worker=Worker(server.state.engine,factory=lambda:object())
    def unavailable(*args,**kwargs):
        raise FileNotFoundError
    monkeypatch.setattr("app.vision.worker.recognize",unavailable)
    assert worker.process_one()
    assert client.get(path).json()["error_code"]=="weights_missing"
    box=dict(x=1,y=1,width=100,height=40)
    assert clients("other").post(path+"/retry",json=box).status_code==404
    assert client.post(path+"/retry",json={**box,"x":100}).status_code==422
    retry=client.post(path+"/retry",json=box).json()
    assert retry["photo_id"]!=item["photo_id"]

    def simulated(net,data,digits,scale,serial,roi):
        assert roi==[1,1,100,40]
        return Result("0001234","00012.34","0.950000",tuple(roi),(),1,"fixture")

    monkeypatch.setattr("app.vision.worker.recognize",simulated)
    assert worker.process_one()
    ready=client.get("/api/v1/photos/"+retry["photo_id"]).json()
    assert ready["candidate"]=="12.34" and ready["raw_text"]=="0001234"
    assert ready["ocr"]["box"]==[1,1,100,40]
    assert not worker.process_one()
    saved=client.post(meter+"/readings",json=dict(revision=1,taken_at=stamp,
                      value="12.35",photo_id=item["photo_id"])).json()
    assert saved["candidate"] is None and saved["raw_text"] is None
    assert saved["corrected"] and saved["error_code"]=="weights_missing"
    assert client.get(path+"/content").content==photo.getvalue()
    assert client.post(path+"/retry",json=box).status_code==409
