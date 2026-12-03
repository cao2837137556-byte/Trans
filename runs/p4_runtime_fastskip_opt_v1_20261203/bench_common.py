"""Immutable table-12 cohort and process-local paths. No writes into any prior run."""
import hashlib
import json
import os
from pathlib import Path
import sys
from time import perf_counter_ns

HERE=Path(__file__).resolve().parent
RUNS=HERE.parent
WORK=HERE/"working"
ROOT=RUNS.parents[2]/"data_external/login_pilot/reconnect_stress_20261126_000811"
ORIGINAL=ROOT/"performance_repair_20261126_030117"
for name in ("OMP_NUM_THREADS","MKL_NUM_THREADS","OPENBLAS_NUM_THREADS","NUMEXPR_NUM_THREADS"):
    os.environ[name]="4"
for name,sub in (("HF_HOME","hf"),("XDG_CACHE_HOME","cache"),("TORCH_HOME","torch"),("CUDA_CACHE_PATH","cuda_cache"),
                 ("TEMP","tmp"),("TMP","tmp")):
    path=WORK/sub;path.mkdir(exist_ok=True,parents=True);os.environ[name]=str(path)
os.environ.update(HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1",PYTHONDONTWRITEBYTECODE="1",
                  CUBLAS_WORKSPACE_CONFIG=":4096:8")
if "--gpu" in sys.argv:
    lib=HERE/"runtime/cu124"
    if not (lib/"torch/lib/torch_cuda.dll").is_file():
        raise RuntimeError("Isolated CUDA runtime not available")
    sys.path.insert(0,str(lib))
sys.path.insert(0,str(RUNS/"p4_login_legal_reconnect_v1_20261126"))
import benchmark_reconnect as original
import numpy as np
import psutil


def read(p):
    return json.loads(Path(p).read_bytes())


def write(p,v):
    p=Path(p);t=p.with_name(p.name+f".{os.getpid()}.tmp")
    t.write_bytes((json.dumps(v,indent=2,ensure_ascii=False,allow_nan=False)+"\n").encode("utf8"));os.replace(t,p)


def sha(p):
    h=hashlib.sha256()
    with Path(p).open("rb") as f:
        for b in iter(lambda:f.read(1<<20),b""):h.update(b)
    return h.hexdigest()


def npz(p):
    with np.load(p,allow_pickle=False) as f:return {k:f[k] for k in f.files}


def file_pin(p,pin):
    assert p.is_file() and p.stat().st_size==pin["bytes"] and sha(p)==pin["sha256"], p
    return p


def quant(ns,logical=1):
    v=np.asarray(ns,dtype=float)
    assert v.size and (v>0).all()
    return dict(batches=len(v),queries=len(v)*logical,logical_batch=logical,
        p50_ms=float(np.median(v)/1e6/logical),p95_ms=float(np.quantile(v,.95)/1e6/logical),
        batch_p50_ms=float(np.median(v)/1e6),batch_p95_ms=float(np.quantile(v,.95)/1e6),
        qps=float(len(v)*logical*1e9/v.sum()),total_s=float(v.sum()/1e9),batch_ns=[int(x) for x in v])


def cohort():
    pins,first,source=original.bind_inputs(ROOT)
    assert read(ORIGINAL/"PINNED_INPUTS.json")==source
    bench_status=read(ROOT/"live/BENCHMARK_STATUS.json")
    file_pin(ORIGINAL/"SHA256SUMS",bench_status["hash_manifest"])
    for line in (ORIGINAL/"SHA256SUMS").read_text("ascii").splitlines():
        h,n=line.split("  ",1);assert sha(ORIGINAL/n)==h
    old_receipt=read(ORIGINAL/"ACCEPTANCE.json")
    assert old_receipt["benchmark_source"]["sha256"]==sha(Path(original.__file__))
    assert old_receipt["status"]=="PASS" and old_receipt["hardware"]["cores"]==14
    base=ROOT/"evidence"
    accepted=read(base/"ACCEPTANCE.json")
    selected=[]
    for entry in accepted["batches"][:5]:
        rec=read(file_pin(base/entry["path"],entry["receipt"]))
        folder=(base/entry["path"]).parent
        for n in ("SCORES.npz","QUALIFIED_ROSTER.json","holdout/login.pcap","holdout/CAPTURE.json"):
            file_pin(folder/n,rec["files"][n])
        scores=original.accepted_scores(folder,pins)
        assert len(scores["uid"])>=32
        selected.append((entry["batch"],folder,scores))
    assert selected[0][1]==first
    ref_path=ROOT.parent/original.REFERENCE/"enrollment/REFERENCE.npz"
    file_pin(ref_path,pins["reference"])
    return pins,selected,ref_path


def stats_diff(values,base,source,local,uid):
    error=np.abs(values-base)
    verify={}
    bad=[]
    for scope,cut in (("source",source),("local",local)):
        x=values>cut;y=base>cut
        dif=x!=y
        verify[scope]=dict(ensemble=int(dif[:,3].sum()),any_seed_or_ensemble=int(dif.any(1).sum()),
                           per_column=[int(n) for n in dif.sum(0)])
        for row,col in zip(*np.nonzero(dif)):
            bad.append(dict(uid=str(uid[row]),head=["27","127","227","ensemble"][col],threshold_type=scope,
                            threshold=float(cut[col]),candidate=float(values[row,col]),baseline=float(base[row,col])))
    return dict(max_abs_ensemble=float(error[:,3].max()),max_abs_all_heads=float(error.max()),
                decision_differences=verify,differences=bad)


def process_info():
    from threadpoolctl import threadpool_info
    proc=psutil.Process()
    return dict(pid=os.getpid(),rss_peak_mib=proc.memory_info().peak_wset/2**20,rss_now_mib=proc.memory_info().rss/2**20,
                threadpools=threadpool_info())

