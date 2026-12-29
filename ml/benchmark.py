"""Замер end-to-end OCR на одной независимой выборке в новом процессе Linux."""
import argparse
import json
import math
import os
import resource
import statistics
import time
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("manifest",type=Path)
    parser.add_argument("--roi",action="store_true")
    parser.add_argument("--source",choices=["real","synthetic"],required=True)
    parser.add_argument("--split",choices=["validation","test"],default="test")
    args = parser.parse_args()
    cpus = sorted(os.sched_getaffinity(0))[:2]
    os.sched_setaffinity(0,cpus)
    os.environ["OPENBLAS_NUM_THREADS"]="1"
    from app.vision.net import Networks, MODEL_ID
    from app.vision.pipeline import recognize, Rejected
    from ml.prepare import validate
    records = validate(args.manifest)
    records = [r for r in records if r["source"]==args.source and r["split"]==args.split]
    if not records:
        raise SystemExit("Выборка пуста")
    start = time.perf_counter()
    net = Networks()
    setup = (time.perf_counter()-start)*1000
    times = []
    exact = matches = digits = rejected = 0
    for row in records:
        expected = row["expected"]
        data = (args.manifest.parent/row["path"]).read_bytes()
        roi = row.get("box") if args.roi else None
        start = time.perf_counter()
        error = None
        try:
            result = recognize(net,data,len(expected),row["scale"],row.get("serial",""),roi)
            actual = result.value.replace(".","")
        except Rejected as exc:
            actual = ""
            error = exc.code
            rejected += 1
        times.append((time.perf_counter()-start)*1000)
        exact += actual==expected
        matches += sum(a==b for a,b in zip(actual,expected))
        digits += len(expected)
        print(json.dumps(dict(group=row["group"],kind=row["kind"],correct=actual==expected,
                              matched=sum(a==b for a,b in zip(actual,expected)),digits=len(expected),
                              rejection=error,ms=round(times[-1],2))))
    n = len(times)
    print(json.dumps(dict(n=n,source=args.source,split=args.split,roi=args.roi,cpus=len(cpus),
          model=MODEL_ID,exact=exact/n,digit_accuracy=matches/digits,rejected=rejected/n,
          mean_ms=statistics.mean(times),p95_ms=sorted(times)[math.ceil(.95*n)-1],
          startup_ms=setup,peak_rss_mib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024)))


if __name__=="__main__":
    main()
