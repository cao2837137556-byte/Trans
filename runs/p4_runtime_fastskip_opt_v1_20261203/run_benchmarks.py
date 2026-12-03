"""Serial isolated timing processes; resume completed steps and keep failure logs."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback
import psutil

ROOT=Path(__file__).resolve().parent
WORK=ROOT/"working"
WORK.mkdir(exist_ok=True)


def read(p):
    return json.loads(p.read_bytes())


def state(phase,**fields):
    p=ROOT/"benchmark_status.json";t=p.with_suffix(".tmp")
    t.write_bytes(json.dumps(dict(phase=phase,updated_utc=datetime.now(timezone.utc).isoformat(),**fields),
                             indent=2,ensure_ascii=False).encode("utf8"));os.replace(t,p)


def one(name,argv):
    dest=ROOT/(name+".json")
    if dest.is_file():
        return
    state("RUNNING",stage=name)
    log=WORK/(name+".log")
    with log.open("ab") as f:
        proc=subprocess.run([sys.executable,"-B","-X","utf8",*argv],cwd=ROOT,stdout=f,stderr=subprocess.STDOUT,
                            timeout=1200,check=False)
    if proc.returncode or not dest.is_file():
        raise RuntimeError(f"{name} failed ({proc.returncode}): "+log.read_text("utf8",errors="replace")[-2200:])


@contextmanager
def quiet_cpu(own_download_pid):
    download=None
    if own_download_pid:
        try:
            p=psutil.Process(own_download_pid)
            if Path(p.cwd()).resolve()==ROOT and "gpu_runtime.py" in p.cmdline():
                p.suspend();download=p
        except psutil.NoSuchProcess:
            pass
    try:
        yield
    finally:
        if download and download.is_running():
            download.resume()


def main(args):
    assert read(ROOT/"C_CPU_B2_b16_preflight.json")["status"]=="PASS"
    assert all(read(ROOT/(b+"_preflight.json"))["status"]=="PASS" for b in ("B1","B2"))
    if not args.gpu_only:
        with quiet_cpu(args.download_pid):
            one("C_CPU_B0_b1",["bench_c.py","--mode","B0","--batch","1"])
            for b in ("B0","B1","B2"):one(b,["bench_b.py",b])
            for size in (1,16):one(f"C_CPU_B2_b{size}",["bench_c.py","--mode","B2","--batch",str(size)])
        state("CPU_COMPLETE")
    while True:
        gpu=read(ROOT/"gpu_setup.json")
        if gpu["stage"] in ("ready","failed"):break
        state("PREPARING_CUDA",setup=gpu["stage"])
        time.sleep(10)
    if gpu["stage"]=="failed":
        state("GPU_SETUP_ERROR",reason=gpu["error"]);return
    for size in (1,16):
        base=f"C_GPU_B2_b{size}"
        arg=["bench_c.py","--mode","B2","--batch",str(size),"--gpu"]
        one(base+"_preflight",arg+["--preflight"])
        one(base,arg)
    state("B_C_ACCEPTED")


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--download-pid",type=int,default=0)
    p.add_argument("--gpu-only",action="store_true")
    try:main(p.parse_args())
    except Exception as exc:
        state("STOP",error=repr(exc),traceback=traceback.format_exc());raise

