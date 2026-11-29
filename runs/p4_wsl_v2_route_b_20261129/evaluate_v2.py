"""Evaluate frozen CCNR-MS and the preregistered count-and-rhythm predictor."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import sys
import tarfile
import time

import numpy as np
from protocol_v2 import HERE, RUN, OLD, NS, SAFE_H, THETA_H, T5_MIN_NS, read, save, sha, rows_to_csv
from wire_evidence import bind, transport_comparison, LIMITS
sys.path.insert(0,str(HERE.parent/"p4_login_legal_reconnect_v1_20261126"))
from frozen_assets import TON, runtime
from bank import materialize, evaluate_pairs, open_bank
from audit import tshark_fields
from frozen_score import digest_order

REF_NAME="REFERENCE.npz"
SOURCE_ASSETS=OLD/"frozen_quick_check_assets"


@contextmanager
def scoring_runtime(root):
    # The legacy loader binds its module directory on first import. All batches in this
    # process must therefore share the same content-addressed, verified extraction.
    wanted=read(TON/"received/ACCEPTANCE.json")["package_sha256"]
    package=root/"runtime"/wanted
    package.mkdir(parents=True,exist_ok=True)
    with tarfile.open(TON/".private/package.tar.gz") as arc:
        for member in arc:
            assert member.isfile() and member.name==Path(member.name).name
            data=arc.extractfile(member).read()
            target=package/member.name
            if not target.is_file():
                target.write_bytes(data)
            assert sha(target)==hashlib.sha256(data).hexdigest()
    assert sha(package/"PACKAGE_MANIFEST.json")==wanted
    yield runtime(package)


def rhythm_value(h,span_ns):
    inside=span_ns is not None and h>=5 and h<=SAFE_H and span_ns>=T5_MIN_NS
    return 0 if inside else h


def trusted_reference(folder):
    old=folder.resolve()==(OLD/"enrollment").resolve()
    path=folder/REF_NAME
    check=read(OLD/"BANK_READY.json")["reference"] if old else read(folder/"REFERENCE_SEAL.json")["reference"]
    assert path.stat().st_size==check["bytes"] and sha(path)==check["sha256"]
    with np.load(path,allow_pickle=False) as f:
        a={k:f[k] for k in f.files}
    assert len(set(a["uid"]))==len(a["uid"]) and len(set(a["component"]))>=2
    return a,check


def build_reference(folder):
    if (folder/"REFERENCE_SEAL.json").exists():
        return trusted_reference(folder)[1]
    # Decode and audit every normal login and its fixture outcome before any reference selection.
    wire,fields,cap=bind(folder)
    assert all(r["condition"]=="legitimate" for r in wire)
    assert cap["capture"]["reference_end_ns"]==cap["capture"]["first_qualifying_ns"]+7200*NS
    with scoring_runtime(RUN) as (_,pins):
        receipt=open_bank(folder,cap,fields,pins)
    assert receipt["same_service_components"]>=2 and receipt["reference_rows"]>0
    return trusted_reference(folder)[1]


def score_folder(folder,ref_folder,kind):
    import torch
    torch.set_num_threads(4)
    torch.use_deterministic_algorithms(True)
    ref,refpin=trusted_reference(ref_folder)
    recorded=folder/("SCORE_"+kind+".json")
    if recorded.is_file():
        record=read(recorded)
        assert record["ref"]==refpin and record["scores_sha256"]==sha(folder/"POST_EVIDENCE.jsonl")
        return record
    wire,fields,cap=bind(folder)
    chosen={r["frame"]:r["uid"] for r in wire}
    started=time.time()
    with scoring_runtime(RUN) as (cfg,pins):
        q,proof=materialize(folder/"login.pcap",cap,fields,None,chosen,pins)
        assert np.array_equal(q["uid"],[r["uid"] for r in wire])
        assert np.array_equal(q["frame"],[r["frame"] for r in wire]) and np.array_equal(q["clock"],[r["clock"] for r in wire])
        assert q["clock"].min()>ref["clock"].max() and not set(q["uid"])&set(ref["uid"])
        assert np.array_equal(q["h"],[r["h"] for r in wire])
        assert np.array_equal(q["physical"],[r["physical"] for r in wire]),"RAW_WINDOW_FEATURES"
        assert q["z"].shape[1]+q["q"].shape[1]+q["physical"].shape[1]==790
        scores,flags,support,legal,compatible=evaluate_pairs(q,ref,cfg,pins,SOURCE_ASSETS)
        cuts=np.asarray(cfg["method"]["cuts"])
        assert cfg["method"]["p"]==4 and cfg["method"]["lambda_value"]==.25
        assert np.array_equal(flags[-1],scores[-1]>cuts)
        assert np.all(np.isfinite(scores[-1])) and np.array_equal(scores[-1,:,:3].mean(1),scores[-1,:,3])
        cap_ns=int(cap["capture"]["start_ns"])
        for i,r in enumerate(wire):
            r.update(ms=float(scores[-1,i,3]),ms_source=bool(flags[-1,i,3]),
                     source_cut=float(cuts[3]),normal_support=float(support[-1,i]),legal_components=int(legal[-1,i]),
                     compatible_components=int(compatible[-1,i]),from_start_s=(r["frame_ns"]-cap_ns)/NS)
            r["tempo"]=rhythm_value(r["h"],r["span_ns"])
            r["tempo_fixed"]=r["tempo"]>THETA_H
            assert r["tempo_fixed"]==(r["h"]>4 and not (r["span_ns"] is not None and r["h"]<=9 and r["span_ns"]>=T5_MIN_NS))
    evidence=folder/"POST_EVIDENCE.jsonl"
    with evidence.open("w",encoding="utf8",newline="\n") as f:
        for r in wire:
            f.write(json.dumps(r,separators=(",",":"),allow_nan=False)+"\n")
    record=dict(status="PASS",batch=cap["scope"],instance=cap["service_instance"],method="frozen_CCNR_MS_and_tempo",
        ref=refpin,score_clock="current POST containing frame; ineligible background stays in the physical prefix only",
        true_input_rows=len(wire),scored_posts=sum(r["scored"] for r in wire),
        connections=len({r["stream"] for r in wire if r["scored"]}),source_cut=float(cuts[3]),
        ms_source_alarms=sum(r["ms_source"] for r in wire if r["scored"]),tempo_fixed_alarms=sum(r["tempo_fixed"] for r in wire if r["scored"]),
        uid_order=digest_order(q["uid"]),encoder_proof=proof,source_pcap_sha256=sha(folder/"login.pcap"),scores_sha256=sha(evidence),
        seconds=time.time()-started,output=evidence.name)
    save(recorded,record)
    return record


def evidence(folder):
    return [json.loads(s) for s in (folder/"POST_EVIDENCE.jsonl").read_text("utf8").splitlines()]


def precheck(attempt):
    path=RUN/("PILOT_CAPTURE_"+attempt+".json")
    captures=read(path)
    assert captures["status"]=="PASS"
    dirs=[RUN/p for p in captures["paths"]]
    receipts=[score_folder(f,OLD/"enrollment","pilot") for f in dirs]
    audits=transport_comparison(*[evidence(x) for x in dirs],LIMITS,True)
    report=RUN/("PILOT_BALANCE_"+attempt+".csv")
    rows_to_csv(report,audits)
    files={f.relative_to(RUN).as_posix():sha(f) for d in dirs for f in
           (d/"SCORE_pilot.json",d/"POST_EVIDENCE.jsonl",d/"CAPTURE_DONE.json")}
    ok=all(x["pass_check"] for x in audits)
    status=dict(status="PASS" if ok else "FAIL",attempt=attempt,criteria="wire balance, alignment and frozen decision parity",
                failed=[r["measure"] for r in audits if not r["pass_check"]],balance=report.name,files=files,
                measured=[{k:r[k] for k in ("batch","connections","scored_posts","ms_source_alarms","tempo_fixed_alarms","instance")} for r in receipts])
    save(RUN/("PREFLIGHT_"+attempt+".json"),status)
    return status


if __name__=="__main__":
    import traceback
    try:
        s=precheck(sys.argv[1])
        print(s["status"],s["failed"])
    except Exception as exc:
        save(RUN/("PREFLIGHT_"+sys.argv[1]+".json"),dict(status="FAIL",error=repr(exc),traceback=traceback.format_exc()))
        raise

