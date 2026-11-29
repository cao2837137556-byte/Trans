"""Run one registered capture in its private WSL namespaces, retain every attempt."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time
import traceback

from protocol_v2 import HERE, RUN, read, save, sha


def mount(path):
    s=Path(path).resolve().as_posix()
    assert s[:3].lower()=="d:/"
    return "/mnt/d/"+s[3:]


def capture(key,attempt):
    folder=RUN/("pilot" if key.startswith("preflight_") else "batches")/key/attempt
    folder.mkdir(exist_ok=True,parents=True)
    capture_file=folder/"CAPTURE_DONE.json"
    if capture_file.is_file():
        old=read(capture_file)
        assert old["hashes"] and all(sha(folder/n)==h for n,h in old["hashes"].items())
        return folder
    if (folder/"PLAN.json").exists():
        raise RuntimeError("An incomplete attempt was retained for "+str(folder))
    source=RUN/"plans"/(key+".json")
    assert sha(source)==read(RUN/"PROTOCOL.json")["batches"][key]["sha256"]
    shutil.copyfile(source,folder/"PLAN.json")
    cmd=["wsl.exe","-d","Ubuntu-24.04","-u","root","--cd","/","--exec","python3","-B",
         mount(HERE/"fixture_capture.py"),"batch",mount(folder)]
    begin=time.time()
    with (folder/"collector.log").open("wb") as log:
        job=subprocess.Popen(cmd,stdout=log,stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NO_WINDOW)
        save(folder/"DISPATCH.json",dict(pid=job.pid,started=begin,plan_sha256=sha(source)))
        result=job.wait()
    if result:
        raise RuntimeError(f"WSL batch {key} failed ({result}); see {folder}/collector.log")
    proof=read(folder/"CAPTURE.json")
    assert proof["capture"]["capture_kernel_drops"]==0
    names=("PLAN.json","CAPTURE.json","login.pcap","server.jsonl","client0.jsonl","client1.jsonl","client2.jsonl")
    save(capture_file,dict(status="PASS",key=key,seconds=time.time()-begin,
                           hashes={n:sha(folder/n) for n in names},instance=proof["service_instance"]))
    return folder


def pilot_captures(attempt):
    from concurrent.futures import ThreadPoolExecutor
    from protocol_v2 import register
    study=register()
    keys=[k for k,v in study["batches"].items() if v["split"]=="preflight"]
    with ThreadPoolExecutor(max_workers=2) as work:
        jobs=[work.submit(capture,k,attempt) for k in keys]
        return [job.result() for job in jobs]


if __name__=="__main__":
    try:
        paths=pilot_captures(sys.argv[1])
        save(RUN/("PILOT_CAPTURE_"+sys.argv[1]+".json"),dict(status="PASS",paths=[p.relative_to(RUN).as_posix() for p in paths]))
    except Exception as exc:
        save(RUN/("PILOT_CAPTURE_"+sys.argv[1]+".json"),dict(status="FAIL",error=repr(exc),traceback=traceback.format_exc()))
        raise

