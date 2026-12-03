"""Back up scripts and small receipts from this run using a private Git index."""
import json
import os
from pathlib import Path
import subprocess
import tempfile

ROOT=Path(__file__).resolve().parent
REPO=ROOT.parents[1]
BRANCH="refs/heads/codex/exp-mainline"


def main():
    receipt=json.loads((ROOT/"verification.json").read_bytes())
    assert receipt["status"]=="PASS"
    names=[line.split("  ",1)[1] for line in (ROOT/"SHA256SUMS").read_text("utf8").splitlines()]
    paths=[ROOT/n for n in names if "/" not in n and n not in ("backup_status.json","ton_status.json")]
    paths.extend(ROOT/n for n in (".gitignore",".gitattributes","SHA256SUMS","verification.json"))
    assert all(p.parent==ROOT and p.stat().st_size<1024**2 for p in paths)
    rel=[p.relative_to(REPO).as_posix() for p in paths]
    with tempfile.TemporaryDirectory(dir=ROOT/"working",prefix="backup-index-") as d:
        env={**os.environ,"GIT_INDEX_FILE":str(Path(d)/"index"),"GIT_TERMINAL_PROMPT":"0"}
        def git(*args,check=True):
            return subprocess.run(["git","-c","core.autocrlf=false","-c","http.proxy=http://127.0.0.1:7897",*args],
                    cwd=REPO,env=env,check=check,capture_output=True,text=True,encoding="utf8",timeout=45)
        for _ in range(3):
            head=git("ls-remote","--exit-code","origin",BRANCH).stdout.split()[0]
            git("fetch","--no-tags","origin",head);git("read-tree",head)
            git("add","-f","--",*rel)
            changed=set(git("diff","--cached","--name-only",head).stdout.splitlines())
            assert changed<=set(rel)
            for name in rel:
                assert git("rev-parse",":"+name).stdout==git("hash-object","--no-filters","--",name).stdout
            if not changed:
                commit=head;break
            tree=git("write-tree").stdout.strip()
            commit=git("commit-tree",tree,"-p",head,"-m","Record Paper04 fast-skip and physical microbatch measurements").stdout.strip()
            if git("push","origin",commit+":"+BRANCH,check=False).returncode==0:break
            if git("ls-remote","--exit-code","origin",BRANCH).stdout.split()[0]==head:
                raise RuntimeError("Scoped push failed")
        else:raise RuntimeError("Remote branch changed during each scoped push")
        assert git("ls-remote","--exit-code","origin",BRANCH).stdout.split()[0]==commit
    (ROOT/"backup_status.json").write_text(json.dumps(dict(status="PASS",scope=receipt["scope"],commit=commit,count=len(rel)),indent=2))
    print(commit)
if __name__=="__main__":main()

