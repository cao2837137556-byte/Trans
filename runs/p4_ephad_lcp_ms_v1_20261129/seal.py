"""Seal the protocol, engineering evidence and unpopulated delivery table; no scheduler access."""
import csv
import hashlib
from pathlib import Path
from audit_source import HERE,RUNS,MS,H,read,write,sha
from paired_table import METHODS,GROUPS,cut

audit=read(HERE/"SOURCE_AUDIT.json")
smoke=read(HERE/"SMOKE.json")
assert smoke["status"]=="PASS" and smoke["source_order"]==audit["cal_order"]
assert cut([0.,1.,1.,2.],[.9,.045,.045,.01])==1.
groups={g:dict(n=audit["anchors"][g][0],unit="login_POST_connection" if g=="EDGE.password.POST" else "packet",
               kind="normal" if ".normal." in g else "attack") for g in GROUPS}
pins=read(MS/"HPC_ARRAY_SHA.json")["pools"]
write(HERE/"CONFIG.json",dict(title="相同冻结检测头与源误报预算下的外部修正方法对照",methods=list(METHODS),groups=groups,
    query_seeds=[27,127,227],head="FUSION790",bank="P4_UNIFIED_HIST_K8192_V1",alpha_source_weight=.01,
    weights_sha256=audit["weight_sha256"],uid_order=audit["cal_order"],cal_n=33147,comparison="strictly above anomaly cutoff",
    ephad=dict(beta=.5,lof_k_max=20,k_small="n-1",min_n=2,neutral=.5,rank="normal-reference empirical upper-tie count"),
    lcp=dict(equation="2.4",kernel="Gaussian",bandwidth=1,root_seed=27,test_rank="1-p",empty="p=xi"),
    target_array_pins={g:pins[g] for g in ("CIC_DEV","UNSW_DEV","EDGE","EDGE_PASSWORD")},
    v14=read(RUNS/"p4_ton_password_frozen_v12_20261118/FROZEN.json")["method"],
    e_author_commit="3c55a8224da66b8791805d2f493290cafbab9e42",scope="offline; no WSL samples"))
with (HERE/"TABLE9_FOLLOWUP_TEMPLATE.csv").open("w",newline="",encoding="utf-8-sig") as f:
    w=csv.writer(f);w.writerow(["测试床与流量组","单位","方法","分母","误报数/总数（%）","最终检出数/总数（%）","保留数/RAW原告警数（%）","撤回数","新增数","状态"])
    for g,info in groups.items():
        for method in METHODS:
            w.writerow([g,info["unit"],method,info["n"],"","","","","","待正式回放"])
with (HERE/"V14_ARCHIVED_CONTROLS.csv").open("w",encoding="utf8",newline="") as f:
    w=csv.writer(f);w.writerow(["group","n","raw_original_cut","ms_original_cut","source"])
    for g in GROUPS:
        w.writerow([g,*audit["anchors"][g],"previous accepted PAIRED.csv; independent full replay pending"])
write(HERE/"REGISTRATION_RECEIPT.json",dict(status="REGISTERED_SMALL_SLICE_PASS",formal_acceptance=False,
    actual_rows=smoke["rows"],actual_source_refs=104,edge_fixture_POST=smoke["edge_fixture_POST"],old_fixed_controls="archived receipts only",
    full_calibration_scores="pending",formal_thresholds="pending",hpc_submitted=False,source_only_slice=True,
    next_gate="WSL capture and performance timing finished; operator notification before HPC"))
files=sorted(p for p in HERE.iterdir() if p.is_file() and p.suffix in (".md",".py",".json",".csv"))
listing=HERE/"SHA256SUMS"
listing.write_bytes("".join(f"{sha(p)}  {p.name}\n" for p in files).encode("utf8"))
for line in listing.read_text("utf8").splitlines():
    digest,name=line.split("  ",1)
    assert sha(HERE/name)==digest
print(len(files),"sealed artifacts; 32 registered cells, zero formal result rows")

