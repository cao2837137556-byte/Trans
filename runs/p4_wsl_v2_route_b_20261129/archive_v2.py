"""Sha-verified delivery on D: and a scoped mainline backup, independent of capture timing."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile

from protocol_v2 import HERE,RUN,read,save,sha,rows_to_csv

REPO=HERE.parent.parent
COLLAB=REPO/"runs/mainline_docs/collab/20261129_paper04_wsl_v2_route_b_result_codex.md"
CODE=("protocol_v2.py","fixture_capture.py","batch_io.py","wire_evidence.py","evaluate_v2.py","pilot_chain.py",
      "report_v2.py","archive_v2.py","run_v2.py","progress_page.py","REGISTRATION.md",".gitignore",".gitattributes")


def raw_index(folders):
    listing=[]
    files=[]
    for folder in folders:
        cap=read(folder/"CAPTURE.json")
        receipt=read(folder/"CAPTURE_DONE.json")
        for name,checksum in receipt["hashes"].items():
            p=folder/name
            assert sha(p)==checksum
            files.append(p)
            listing.append(dict(batch=cap["scope"],instance=cap["service_instance"],path=p.relative_to(RUN).as_posix(),
                                size=p.stat().st_size,sha256=checksum))
        files+=list(folder.glob("SCORE_*.json"))+list(folder.glob("POST_EVIDENCE.jsonl"))+[folder/"CAPTURE_DONE.json"]
    rows_to_csv(RUN/"results/RAW_INDEX.csv",listing)
    return files


def deliver(folders,acceptance):
    result=RUN/"results"
    files=raw_index(folders)
    files+=list((RUN/"plans").glob("*.json"))+[RUN/"PROTOCOL.json",RUN/"METHOD_FREEZE.json",RUN/"PREFLIGHT_ACCEPTED.json",
        RUN/"PILOT_BALANCE.csv",RUN/"THRESHOLD_SEAL.json",RUN/"CALIBRATION_CONNECTIONS.csv", RUN/"FORMAL_HOLDOUT_SEAL.json"]
    for f in folders:
        if (f/"REFERENCE_SEAL.json").is_file():
            files.extend([f/"REFERENCE_SEAL.json",f/"REFERENCE.npz"])
    save(result/"ACCEPTANCE.json",acceptance)
    files+=list(result.glob("*"))
    files=[p for p in files if p.is_file() and p.name!="SHA256SUMS"]
    checks={p.relative_to(RUN).as_posix():sha(p) for p in files}
    path=result/"SHA256SUMS"
    path.write_bytes("".join(f"{h}  {n}\n" for n,h in sorted(checks.items())).encode("utf8"))
    for row in path.read_text("utf8").splitlines():
        h,n=row.split("  ",1)
        assert sha(RUN/n)==h
    summary=(result/"RESULTS_FOR_PAPER.md").read_text("utf8")
    rel="../../"+HERE.name+"/received/"
    note=summary+"\n\n[逐批汇总]("+rel+"SUMMARY.csv) · [验收回执]("+rel+"ACCEPTANCE.json) · [原始数据索引]("+rel+"RAW_INDEX.csv)\n"
    if COLLAB.exists():
        assert COLLAB.read_bytes()==note.encode("utf8")
    else:
        COLLAB.write_bytes(note.encode("utf8"))
    return len(checks)


def backup(final=False):
    received=HERE/"received"
    received.mkdir(exist_ok=True)
    source=[RUN/"PROTOCOL.json",RUN/"PREFLIGHT_ACCEPTED.json",RUN/"PILOT_BALANCE.csv",RUN/"METHOD_FREEZE.json"]
    if final:
        source += [RUN/"THRESHOLD_SEAL.json",RUN/"FORMAL_HOLDOUT_SEAL.json"]
        source += [RUN/"results"/name for name in ("RESULTS_FOR_PAPER.md","SUMMARY.csv","BALANCE_BY_BATCH.csv","FIRST_ALARM.csv",
                   "WIRE_DISTRIBUTIONS.csv","RAW_INDEX.csv","ACCEPTANCE.json","SHA256SUMS")]
    files=[HERE/n for n in CODE]
    for p in source:
        dest=received/p.name
        shutil.copyfile(p,dest)
        assert sha(dest)==sha(p)
        files.append(dest)
    if final:
        files.append(COLLAB)
    rel=[p.relative_to(REPO).as_posix() for p in files]
    branch="refs/heads/codex/exp-mainline"
    flags=["-c","http.proxy=http://127.0.0.1:7897","-c","https.proxy=http://127.0.0.1:7897"]
    with tempfile.TemporaryDirectory() as stage:
        env={**os.environ,"GIT_INDEX_FILE":str(Path(stage)/"index"),"GIT_TERMINAL_PROMPT":"0"}
        def git(*args,check=True):
            return subprocess.run(["git","-c","core.autocrlf=false",*args],cwd=REPO,env=env,capture_output=True,
                                  text=True,encoding="utf8",errors="replace",timeout=60,check=check)
        def head():
            return git(*flags,"ls-remote","--exit-code","origin",branch).stdout.split()[0]
        for _ in range(3):
            base=head()
            git(*flags,"fetch","--no-tags","origin",base)
            git("read-tree",base)
            git("add","-f","--",*rel)
            changed=git("diff","--cached","--name-only",base).stdout.splitlines()
            assert set(changed)<=set(rel)
            for p,n in zip(files,rel,strict=True):
                assert git("rev-parse",":"+n).stdout==git("hash-object","--no-filters","--",n).stdout
            if not changed:
                return base
            tree=git("write-tree").stdout.strip()
            label="Accept" if final else "Freeze"
            commit=git("commit-tree",tree,"-p",base,"-m",label+" Paper04 WSL v2 paired authentication fixture").stdout.strip()
            pushed=git(*flags,"push","origin",commit+":"+branch,check=False)
            if pushed.returncode==0:
                return commit
            if head()==base:
                raise RuntimeError("Scoped Git backup failed: "+pushed.stderr[-350:])
        raise RuntimeError("Concurrent mainline updates during backup")

