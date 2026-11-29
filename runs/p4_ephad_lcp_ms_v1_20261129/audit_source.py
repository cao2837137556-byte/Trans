"""Read roster metadata only. Never decode the full captures or score the evaluation."""
import math
import csv
import gzip
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
import numpy as np

HERE = Path(__file__).resolve().parent
RUNS = HERE.parent
ASSETS = RUNS / "diagnostics_d1_d2_v1_20261022/assets"
PREP = ASSETS / "heads/run/prepared"
REF = ASSETS / "reference_scores"
H = RUNS / "p4_ccnr_history60_v1_20261120"
MS = RUNS / "p4_ccnr_relative_handshake_v1_20261121/received"


def read(p):
    return json.loads(p.read_bytes())


def write(p, v):
    p.write_text(json.dumps(v, indent=2, ensure_ascii=False, allow_nan=False)+"\n", encoding="utf8")


def sha(p):
    with p.open("rb") as f:
        h=hashlib.sha256()
        for b in iter(lambda:f.read(1<<20),b""):
            h.update(b)
        return h.hexdigest()


def roster(path):
    with gzip.open(path,"rt",encoding="utf-8-sig") as f:
        for line in f:
            yield json.loads(line)


def audit():
    indices=np.load(PREP/"CAL.npz",allow_pickle=False)["indices"]
    by_index=set(map(int,indices))
    assert len(by_index)==len(indices)==148819
    cal,all_cal_components={},set()
    for i,r in enumerate(roster(PREP/"LEARN.jsonl.gz")):
        if i not in by_index:
            continue
        assert r["fit_role"]=="CAL" and r["partition"]=="LEARN"
        all_cal_components.add(r["component_id"])
        if r["label"]==0:
            cal[i]=r
    ordered=[cal[int(i)] for i in indices if int(i) in cal]
    ids=[r["uid"] for r in ordered]
    witness=hashlib.sha256("".join(i+"\n" for i in ids).encode("ascii")).hexdigest()
    assert len(set(ids))==len(ids)==33147 and witness==read(H/"INPUT_PINS.json")["source"]["normal_cal_order"]
    refs=list(roster(REF/"SOURCE_REFS.jsonl.gz"))
    assert all(r["partition"]=="LEARN" and r["use"]=="REFERENCE" and r["label"]==0 for r in refs)
    with np.load(REF/"SOURCE_REFS.npz",allow_pickle=False) as arr:
        assert np.array_equal(arr["uid"].astype("U64"),[r["uid"] for r in refs])
        fields={k:list(arr[k].shape) for k in arr.files}
    assert not set(ids)&{r["uid"] for r in refs}
    eligible=[r for r in refs if r["component_id"] not in all_cal_components]
    by_group=defaultdict(list)
    for r in eligible:
        by_group[r["device"],r["protocol"]].append(r)
    groups=defaultdict(list)
    for r in ordered:
        group=(r["device"],r["protocol"])
        # This is an upper bound before complete bank-window and raw-prefix admission.
        n=sum(v["timestamp"]<r["timestamp"] and v["reference_end"]<r["timestamp"] and
              (v["source_sha256"]!=r["source_sha256"] or v["frame"]<r["frame"]) for v in by_group[group])
        groups[group].append(n)
    summary=[dict(device=g[0],protocol=g[1],queries=len(v),no_reference=v.count(0),at_least_2rows=sum(n>=2 for n in v),
                  at_least_21rows=sum(n>=21 for n in v),max_rows=max(v)) for g,v in sorted(groups.items())]
    assert len({r["device"] for r in ordered})==6
    fields_w=("device","activity","capture_id","session_id")
    keys=[tuple(r[k] for k in fields_w) for r in ordered]
    branches=defaultdict(set)
    for key in keys:
        for depth in range(4):
            branches[key[:depth]].add(key[depth])
    counts=Counter(keys)
    weights=np.asarray([1/(counts[k]*math.prod(len(branches[k[:d]]) for d in range(4))) for k in keys],dtype="<f8")
    assert abs(math.fsum(weights)-1)<1e-12
    sample=[]
    for group in sorted(groups):
        selected=sorted(((r["frame"],r["uid"],i,r) for i,r in cal.items() if (r["device"],r["protocol"])==group))
        sample.extend(dict(index=i,**r) for _,_,i,r in selected[:2])
    write(HERE/"SOURCE_SLICE.json",sample)
    base=RUNS/"device_context_training_v2_20261105"
    plan,locations=read(base/"ASSET_PLAN.json"),read(base/".private/local_paths.json")
    raw={v["sha256"]:Path(locations[k]) for k,v in plan.items() if v["kind"]=="raw"}
    src={r["source_sha256"] for r in ordered+eligible}
    pins=read(H/"received/THRESHOLD.json")
    tested={}
    with (MS/"PAIRED.csv").open(encoding="utf8") as f:
        for r in csv.DictReader(f):
            if r["group"] in ("EDGE.normal.q","EDGE.HTTP.q","EDGE.UDP.q","EDGE.password.POST","CIC_DEV.normal.q","CIC_DEV.flood.q","UNSW_DEV.normal.q","UNSW_DEV.flood.q") and r["arm"]=="v12_H60" and r["seed"]=="ensemble":
                tested[r["group"]]=[int(r[k]) for k in ("total","raw","alarm")]
    assert len(tested)==8 and tested["EDGE.normal.q"]==[20000,16699,18] and tested["EDGE.HTTP.q"]==[20000,19966,19965]
    write(HERE/"SOURCE_AUDIT.json",dict(cal_order=witness,queries=len(ids),devices=6,reference_rows=len(refs),
          excluded_reference_rows=len(refs)-len(eligible),component_disjoint_reference_rows=len(eligible),
          all_cal_components=len(all_cal_components),reference_archive_fields=fields,upper_bound_by_group=summary,
          zero_refs_upper_bound_screen=sum(r["no_reference"] for r in summary),raw_files_seen=sum(v in raw and raw[v].is_file() for v in src),
          raw_files_needed=len(src),raw_files_check="path existence only",prior_TCP_history=pins,
          anchor_order="total / RAW / MS; archived fixed-threshold counts only",anchors=tested,
          ref_roster_sha256=sha(REF/"SOURCE_REFS.jsonl.gz"),ref_data_sha256=sha(REF/"SOURCE_REFS.npz"),
          source_weight="Frozen class_weights on CAL normal only: device/activity/capture/session, equal mass among nonempty sibling branches",
          weight_sha256=hashlib.sha256(weights.tobytes()).hexdigest(),weight_sum=math.fsum(weights),inputs_checked="metadata and sealed counts; full four-method score replay pending"))
    print(len(refs),len(eligible),summary)


if __name__=="__main__":
    audit()

