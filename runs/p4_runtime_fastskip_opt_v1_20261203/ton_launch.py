"""Slurm entry for a read-only ToN archive reduction inside the new run."""
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import time
import traceback

out=Path(sys.argv[2]).resolve()
project=out.parents[2]
assert out.name=="compute" and out.parent.name=="p4_runtime_fastskip_opt_v1_20261203"
def write(name,data):
    p=out/name;t=p.with_suffix(".tmp");t.write_text(json.dumps(data,indent=2));os.replace(t,p)
try:
    py=Path(sys.executable)
    script=out/"job.sh"
    script.write_text("#!/bin/bash\nset -euo pipefail\nexport OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1\n"
                      +"exec "+" ".join(map(shlex.quote,map(str,(py,"-B",out/"package/ton_audit.py",project,out))))+"\n")
    args=["sbatch","--parsable","--no-requeue","-p","amd","--mem=3072M","-c","1","-t","00:10:00",
          "-J","p4-ton-skip03","--chdir="+str(out),"-o",str(out/"ton-%j.out"),"-e",str(out/"ton-%j.err"),str(script)]
    job=subprocess.check_output(args,text=True,timeout=30).strip().split(";")[0]
    assert job.isdigit()
    write("CHAIN_STATE.json",dict(stage="SUBMITTED",job_id=job))
    deadline=time.monotonic()+86400
    while time.monotonic()<deadline:
        result=subprocess.run(["sacct","-n","-P","-j",job,"-o","JobIDRaw,State,ExitCode,ElapsedRaw,MaxRSS"],capture_output=True,text=True)
        row=next((s.split("|") for s in result.stdout.splitlines() if s.split("|")[0]==job),None)
        if row:
            state=row[1].split()[0].rstrip("+");write("CHAIN_STATE.json",dict(stage=state,job_id=job))
            if state in ("COMPLETED","FAILED","TIMEOUT","CANCELLED","OUT_OF_MEMORY","NODE_FAIL"):
                write("TON_JOB.json",dict(job_id=job,account=result.stdout))
                assert state=="COMPLETED" and row[2]=="0:0",row
                break
        time.sleep(4)
    else:raise TimeoutError("scheduler receipt")
    report=json.loads((out/"TON_AUDIT.json").read_bytes())
    assert report["status"]=="PASS" and report["job"]==job
    names=["TON_AUDIT.json","TON_JOB.json"];stage="COMPLETE"
except Exception as exc:
    logs=[p.read_text(errors="replace")[-4000:] for p in out.glob("ton-*.err")]
    write("TON_ERROR.json",dict(error=repr(exc),stderr=logs,traceback=traceback.format_exc()))
    names=["TON_ERROR.json"];stage="STOP"
files={}
for n in names:
    b=(out/n).read_bytes();files[n]=dict(file=n,bytes=len(b),sha256=hashlib.sha256(b).hexdigest())
write("RETURN.json",dict(files=files))
write("CHAIN_STATE.json",dict(stage=stage,job_id=locals().get("job")))

