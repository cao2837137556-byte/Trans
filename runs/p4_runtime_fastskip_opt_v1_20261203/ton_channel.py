"""One-shot scoped audit through an existing authenticated SSH tunnel; remote writes stay under this run."""
import gzip
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import shlex
import sys
import tarfile
import time

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/"p4_ccnr_relative_handshake_v1_20261121"))
from transport_handshake import channel

channel.HERE=HERE
channel.RUN=HERE.name
channel.TAG=HERE.name+"/.transfer"
channel.PORT=18957
channel.PRIVATE=HERE/".private"


def setup():
    pin=hashlib.sha256((channel.OLD/"q12_recovery_relay.py").read_bytes().replace(b"\r\n",b"\n")).hexdigest()
    private=channel.PRIVATE
    private.mkdir(exist_ok=True)
    code=("from pathlib import Path as P; import hmac,sys,relay as r; s=P(sys.argv[1]); "
          f"(s/'token').write_text(hmac.digest((P({channel.OLD_STAGE!r})/'token').read_bytes().strip(),{HERE.name!r}.encode(),'sha256').hex()); "
          "r.RUNS={'ton':'compute'}; r.main()")
    cmd=(f"cd {channel.PROJECT}/runs && umask 077 && mkdir -p {channel.TAG} && "
         f"echo '{pin}  {channel.OLD_STAGE}/relay.py' | sha256sum -c --status && "
         f"PYTHONPATH={channel.OLD_STAGE} nohup flock -n {channel.TAG}/lock {channel.PYTHON} -B -c {shlex.quote(code)} "
         f"{channel.TAG} {channel.PORT} </dev/null >>{channel.TAG}/relay.log 2>&1 &")
    (private/"START.txt").write_bytes((cmd+"\n").encode("ascii"))
    files={name:(HERE/src).read_bytes().replace(b"\r\n",b"\n") for name,src in
           (("launch.py","ton_launch.py"),("ton_audit.py","ton_audit.py"),("basebank.py","basebank.py"))}
    files["PACKAGE_MANIFEST.json"]=json.dumps(dict(run="compute",files={n:hashlib.sha256(b).hexdigest() for n,b in files.items()})).encode()
    buf=io.BytesIO()
    with tarfile.open(fileobj=buf,mode="w") as arc:
        for n,b in files.items():
            t=tarfile.TarInfo(n);t.size=len(b);arc.addfile(t,io.BytesIO(b))
    return gzip.compress(buf.getvalue(),mtime=0)


def status(stage,**fields):
    target=HERE/"ton_status.json";tmp=target.with_suffix(".tmp")
    tmp.write_bytes(json.dumps(dict(stage=stage,**fields),indent=2).encode());os.replace(tmp,target)


def run():
    package=setup()
    api=channel.get_client()
    while True:
        try:
            for port in api.ssh_socks_ports():
                client=api.Relay(channel.config(),port,api.transport())
                try:
                    record=client.request("state-ton",timeout=4)
                    break
                except (OSError,http.client.HTTPException):
                    continue
            else:
                status("WAITING_SSH_OR_RECEIVER");time.sleep(12);continue
            if not record["install"]:
                pin=hashlib.sha256(package).hexdigest()
                r=client.request("install-ton","POST",package,{"X-SHA256":pin},timeout=60)
                assert r["archive_sha256"]==pin
            else:
                assert record["install"]["archive_sha256"] in (hashlib.sha256(package).hexdigest(),
                       "e8cd3990bebf47e49931728d3e793303455a6d0d75028b7e7a92fec71b976f04")
            state=record.get("chain") or {}
            status(state.get("stage","INSTALLED"),remote=state)
            if state.get("stage") in ("COMPLETE","STOP"):
                index=client.request("manifest-ton")
                for n,pin in index["files"].items():
                    assert n in ("TON_AUDIT.json","TON_JOB.json","TON_ERROR.json") and pin["bytes"]<128<<10
                    p=HERE/n;client.request("file-ton-"+n,destination=(p,pin),timeout=20)
                    assert hashlib.sha256(p.read_bytes()).hexdigest()==pin["sha256"]
                status("ACCEPTED" if state["stage"]=="COMPLETE" else "STOP",remote=state)
                return
        except (OSError,http.client.HTTPException) as exc:
            status("CONNECTION_PAUSED",error=type(exc).__name__)
        time.sleep(8)


if __name__=="__main__":
    run()

