"""One-shot route B chain with an independently sealed pilot, bank, calibration and held-out data."""
from concurrent.futures import ThreadPoolExecutor
from itertools import groupby
import msvcrt
import os
from pathlib import Path
import shutil
import sys
import time
import traceback

from archive_v2 import CODE,backup,deliver
from batch_io import capture
from evaluate_v2 import OLD,build_reference,score_folder
from protocol_v2 import HERE,RUN,read,register,save,sha
from report_v2 import lock_calibration,summarize


def status(phase,detail,**fields):
    save(RUN/"STATE.json",dict(phase=phase,detail=detail,updated=time.time(),**fields))


def keep(path,value):
    if path.exists():
        assert read(path)==value,("SEALED_FILE_CHANGED",path)
    else:
        save(path,value)
    return sha(path)


def backup_receipt(final):
    try:
        commit=backup(final)
        record=dict(status="PASS",commit=commit)
    except Exception as exc:
        record=dict(status="RETRY_NEEDED",error=str(exc),local_evidence="retained")
    save(RUN/("BACKUP_FINAL.json" if final else "BACKUP_FREEZE.json"),record)


def frozen_method(pilot):
    inputs=HERE.parent
    sources=[inputs/"p4_login_pilot_v1_20261121"/f for f in ("collect.py","audit.py","feature_witness.py")]
    sources.extend(inputs/"p4_login_formal_v1_20261121"/f for f in ("bank.py","frozen_score.py"))
    sources.extend(inputs/"p4_ccnr_history60_v1_20261120"/f for f in ("history_common.py","history_stream.py"))
    sources.extend(inputs/"mainline_docs/collab"/f for f in ("20261128_paper04_wsl_protocol_validity_route_decision_codex.md",
                                                             "20261128_paper04_wsl_reconnect_mode_feasibility_codex.md"))
    sources.extend(OLD/"frozen_quick_check_assets"/f"head_{s}.npz" for s in (27,127,227))
    return dict(protocol=sha(RUN/"PROTOCOL.json"),pilot=sha(pilot),code={n:sha(HERE/n) for n in CODE},
                reused={str(p):sha(p) for p in sources},source_thresholds=read(inputs/"p4_ton_password_frozen_v12_20261118/FROZEN.json")["method"])


def start():
    experiment=register()
    pilot=RUN/"PREFLIGHT_attempt_02.json"
    verdict=read(pilot)
    assert verdict["status"]=="PASS" and not verdict["failed"] and len(verdict["measured"])==2
    assert all(sha(RUN/path)==checksum for path,checksum in verdict["files"].items())
    for v in verdict["measured"]:
        assert v["connections"]==30 and v["scored_posts"]>=30
    shutil.copyfile(RUN/verdict["balance"],RUN/"PILOT_BALANCE.csv")
    keep(RUN/"PREFLIGHT_ACCEPTED.json",dict(**verdict,
               first_attempt="完整保留第一次小切片。第二个评分批次因临时目录被清理而中断；第二次采用固定 SHA 的运行目录，沿用同一配平条件。",
               first_receipt=sha(RUN/"PREFLIGHT_attempt_01.json"),balance_sha256=sha(RUN/"PILOT_BALANCE.csv")))
    method=frozen_method(pilot)
    methodsha=keep(RUN/"METHOD_FREEZE.json",method)
    if (RUN/"results/ACCEPTANCE.json").exists() and (RUN/"results/SHA256SUMS").exists() and (RUN/"DELIVERED.json").exists():
        status("ACCEPTED","采集、配对评分及逐文件校验已完成。")
        return
    last="REGISTER"
    try:
        catalog=list(experiment["batches"].values())
        def batchset(phase,batches,detail):
            nonlocal last
            last=phase
            assert frozen_method(pilot)==method
            paths=[f"batches/{x['key']}/attempt_01" for x in batches]
            status(phase,detail,active=paths)
            with ThreadPoolExecutor(max_workers=len(batches)) as pool:
                jobs=[pool.submit(capture,x["key"],"attempt_01") for x in batches]
                return [j.result() for j in jobs]
        with ThreadPoolExecutor(max_workers=1) as publisher:
            publisher.submit(backup_receipt,False)
            ref_batch,=[x for x in catalog if x["split"]=="reference"]
            ref,=batchset("REFERENCE",[ref_batch],"正在独立服务实例上采集 7,200 秒正常参考。")
        status("REFERENCE","正在按冻结规则选择并编码 v2 正常参考。")
        refpin=build_reference(ref)
        cal=[x for x in catalog if x["split"]=="cal"]
        cal_folders=[]
        for i in (0,2):
            cal_folders+=batchset("CAL",cal[i:i+2],f"独立正常校准，第 {i+1}、{i+2} 批。")
        for j,f in enumerate(cal_folders,1):
            status("CAL",f"核验 v2 参考库并评分正常校准批次 {j}/4。")
            rec=score_folder(f,ref,"cal")
            assert rec["ref"]==refpin and rec["connections"]==250
        cuts=lock_calibration(cal_folders,refpin,methodsha)
        seal=sha(RUN/"THRESHOLD_SEAL.json")
        test=[x for x in catalog if x["split"]=="test"]
        test_folders=[]
        for (profile,rep),items in groupby(test,key=lambda x:(x["profile"],x["rep"])):
            keypair=list(items)
            assert len(keypair)==2 and keypair[0]["seed"]==keypair[1]["seed"]
            assert sha(RUN/"THRESHOLD_SEAL.json")==seal
            test_folders+=batchset("CAPTURE",keypair,f"正式配对采集 {profile}，第 {rep}/3 批。")
        regular=[ref,*cal_folders,*test_folders]
        pre_dirs=[RUN/p for p in read(RUN/"PILOT_CAPTURE_attempt_02.json")["paths"]]
        instances=[read(f/"CAPTURE_DONE.json")["instance"] for f in regular+pre_dirs]
        assert len(set(instances))==len(instances)
        assert read(ref/"CAPTURE.json")["capture"]["reference_end_ns"]<min(read(f/"CAPTURE.json")["capture"]["first_qualifying_ns"] for f in cal_folders)
        assert max(read(f/"CAPTURE.json")["capture"]["end_ns"] for f in cal_folders)<min(read(f/"CAPTURE.json")["capture"]["first_qualifying_ns"] for f in test_folders)
        keep(RUN/"FORMAL_HOLDOUT_SEAL.json",dict(calibration=seal,method=methodsha,expected_connections=5600,
            captures={f.parent.name:sha(f/"CAPTURE_DONE.json") for f in test_folders}))
        last="SCORE"
        for j,f in enumerate(test_folders,1):
            status("SCORE",f"正式留出配对评分 {j}/24，使用预先封存的两组工作点。")
            assert sha(RUN/"THRESHOLD_SEAL.json")==seal
            score_folder(f,ref,"test")
        status("SCORE","正在整理逐批分歧、首次告警、原始数据索引和 SHA-256 清单。")
        assert frozen_method(pilot)==method
        ac=summarize(test_folders,cuts)
        count=deliver(pre_dirs+regular,ac)
        save(RUN/"DELIVERED.json",dict(verified_files=count,sha256_index=sha(RUN/"results/SHA256SUMS")))
        status("ACCEPTED","结果已验收，可查看一页结论、分组配对表与原始数据索引。")
        backup_receipt(True)
    except Exception as exc:
        status("STOP",str(exc) or repr(exc),at_phase=last,error=traceback.format_exc())
        raise


if __name__=="__main__":
    register()
    with (RUN/"controller.lock").open("a+b") as lock:
        lock.seek(0)
        msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        start()

