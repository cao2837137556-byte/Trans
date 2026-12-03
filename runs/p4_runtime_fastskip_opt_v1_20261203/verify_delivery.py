"""Independently check every measured B/C UID, score, threshold decision and latency statistic."""
import hashlib
import json
from pathlib import Path
import numpy as np

ROOT=Path(__file__).resolve().parent
RUNS=ROOT.parent
SOURCE=RUNS.parents[2]/"data_external/login_pilot/reconnect_stress_20261126_000811"
REPORT=ROOT/"verification.json"


def read(path):
    return json.loads(path.read_bytes())


def validate():
    m=read(ROOT/"metrics.json")
    work=ROOT/"working"
    official=read(SOURCE/"evidence/ACCEPTANCE.json")
    raw=[]
    ids=[]
    for b in official["batches"][:4]:
        path=(SOURCE/"evidence"/b["path"]).parent
        check=read(path/"BATCH_ACCEPTANCE.json")["files"]["SCORES.npz"]["sha256"]
        assert hashlib.sha256((path/"SCORES.npz").read_bytes()).hexdigest()==check
        with np.load(path/"SCORES.npz") as f:
            ids.extend(f["uid"][:32].tolist());raw.extend(f["scores"][-1,:32]);lc=f["local_cuts"][-1]
    assert len(set(ids))==len(ids)==128
    expected=np.array(raw);uids=np.array(ids)
    sc=np.array(read(RUNS/"p4_ton_password_frozen_v12_20261118/FROZEN.json")["method"]["cuts"])
    def compare(values,ref,stored):
        diff=np.abs(values-ref)
        assert float(diff[:,3].max())==stored["max_abs_ensemble"]
        assert float(diff.max())==stored["max_abs_all_heads"]
        for k,t in (("local",lc),("source",sc)):
            mask=(values>t)!=(ref>t)
            got=stored["decision_differences"][k]
            assert mask[:,3].sum()==got["ensemble"] and mask.any(1).sum()==got["any_seed_or_ensemble"]
            assert stored["decision_differences"][k]["per_column"]==list(map(int,mask.sum(0)))
    def timing(d):
        ns=np.array(d["batch_ns"],dtype=np.int64);logical=d["logical_batch"]
        assert len(ns)*logical==d["queries"] and np.all(ns>0)
        assert np.isclose(d["qps"],1e9*d["queries"]/ns.sum(),rtol=1e-14)
        assert np.isclose(d["p50_ms"],np.percentile(ns,50)/1e6/logical,rtol=1e-14)
        assert np.isclose(d["p95_ms"],np.percentile(ns,95)/1e6/logical,rtol=1e-14)
    for name,v in m["B"]["results"].items():
        with np.load(work/(name+"_scores.npz")) as f,np.load(work/"B0_reference.npz") as base:
            assert np.array_equal(uids,f["uid"]) and np.array_equal(uids,base["uid"])
            compare(f["values"],base["values"],v["vs_serial64"]);compare(f["values"],expected,v["vs_archive"])
        assert {p["num_threads"] for p in v["threadpools"] if p["internal_api"]=="openblas"}=={4}
        timing(v["timing"]);timing(v["original18"]["timing"])
    for name,v in m["C"]["results"].items():
        with np.load(work/(name+".npz")) as f,np.load(work/"C_CPU_B0_b1.npz") as base:
            assert np.array_equal(uids,f["uid"]) and np.array_equal(uids,base["uid"])
            compare(f["ms"],base["ms"],v["vs_serial64"]);compare(f["ms"],expected,v["vs_archive"])
            if name.endswith("b16"):
                with np.load(work/(name.replace("b16","b1")+".npz")) as single:
                    compare(f["ms"],single["ms"],v["vs_logical1_same_device"])
        assert v["physical_batch"]==16 and all(shape[0]==v["timing"]["logical_batch"] for shape in v["shapes"])
        assert (v["torch_intraop"],v["torch_interop"])==(4,14)
        timing(v["timing"])
    for r in m["A"]["groups"].values():
        assert r["high"]+r["band"]==r["raw_alarms"] and r["low"]+r["raw_alarms"]==r["n"]
        assert r["fast_alarms"]==r["full_alarms"] and r["disagreements"]==0
        projection=m["B"]["results"]["B2"]["timing"]["p50_ms"]*r["band"]/r["n"]
        assert np.isclose(r["b2_p50_x_trigger_ms"],projection,atol=0.,rtol=2e-15)
    for line in (ROOT/"SHA256SUMS").read_text("utf8").splitlines():
        checksum,name=line.split("  ",1)
        assert hashlib.sha256((ROOT/name).read_bytes()).hexdigest()==checksum,name
    return dict(status="PASS",scope=m["status"],a_groups=len(m["A"]["groups"]),b_paths=len(m["B"]["results"]),
            c_paths=len(m["C"]["results"]),unique_timing_uids=len(ids),difference_records=m["decision_differences"]["records"],
            metrics_sha256=hashlib.sha256((ROOT/"metrics.json").read_bytes()).hexdigest(),
            paper_sha256=hashlib.sha256((ROOT/"RESULTS_FOR_PAPER.md").read_bytes()).hexdigest())


if __name__=="__main__":
    result=validate()
    REPORT.write_text(json.dumps(result,indent=2)+"\n",encoding="utf8")
    print(json.dumps(result))

