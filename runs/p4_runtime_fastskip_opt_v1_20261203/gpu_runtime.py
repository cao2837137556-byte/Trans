"""Provision an isolated, checksum-verified cu124 PyTorch runtime in this run only."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import threading
import time
from urllib.request import Request, urlopen
import zipfile

ROOT=Path(__file__).resolve().parent
DEST=ROOT/"runtime"
URL="https://download-r2.pytorch.org/whl/cu124/torch-2.5.1%2Bcu124-cp310-cp310-win_amd64.whl"
DIGEST="6f99d8459369cfd6661c2aee14787592fe50156a33faf9ef643ba04e42d6543f"
SIZE=2510729365
CHUNK=16<<20
LOCK=threading.Lock()


def update(stage,**fields):
    path=ROOT/"gpu_setup.json"
    temp=path.with_suffix(".tmp")
    temp.write_text(json.dumps(dict(stage=stage,url=URL,sha256=DIGEST,**fields),indent=2),encoding="utf8")
    os.replace(temp,path)


def install():
    DEST.mkdir(exist_ok=True)
    wheel=DEST/"torch.whl.part"
    meta=DEST/"chunks.json"
    if (DEST/"READY.json").is_file():
        return
    chunks=json.loads(meta.read_bytes()) if meta.exists() and wheel.is_file() and wheel.stat().st_size==SIZE else {}
    if not chunks:
        assert shutil.disk_usage(DEST).free>SIZE+(1<<30)
        with wheel.open("wb") as f:f.truncate(SIZE)
    def fetch(i):
        left=i*CHUNK; right=min(SIZE,left+CHUNK)-1
        for attempt in range(5):
            try:
                with wheel.open("r+b",buffering=0) as f:
                    f.seek(left)
                    if str(i) in chunks and hashlib.sha256(f.read(right-left+1)).hexdigest()==chunks[str(i)]:
                        return
                    req=Request(URL+f"?paper04_chunk={i}",headers={"Range":f"bytes={left}-{right}","Accept-Encoding":"identity"})
                    with urlopen(req,timeout=55) as resp:
                        assert resp.status==206 and resp.headers["Content-Range"]==f"bytes {left}-{right}/{SIZE}"
                        part=resp.read(right-left+2)
                    assert len(part)==right-left+1
                    f.seek(left);f.write(part)
                with LOCK:
                    chunks[str(i)]=hashlib.sha256(part).hexdigest()
                    tmp=meta.with_suffix(".tmp");tmp.write_text(json.dumps(chunks));os.replace(tmp,meta)
                    update("downloading",chunks=len(chunks),total=(SIZE+CHUNK-1)//CHUNK)
                return
            except Exception:
                if attempt==4:raise
                time.sleep(1+attempt)
    update("downloading",chunks=len(chunks),total=(SIZE+CHUNK-1)//CHUNK)
    with ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(fetch,range((SIZE+CHUNK-1)//CHUNK)))
    h=hashlib.sha256()
    with wheel.open("rb") as f:
        for b in iter(lambda:f.read(4<<20),b""): h.update(b)
    assert h.hexdigest()==DIGEST
    update("extracting",wheel_verified=True)
    lib=DEST/"cu124"
    lib.mkdir(exist_ok=True)
    # Discard consumed archive suffixes to avoid keeping the complete wheel and extracted DLLs simultaneously.
    with wheel.open("r+b") as raw,zipfile.ZipFile(raw) as arc:
        members=sorted(arc.infolist(),key=lambda item:item.header_offset,reverse=True)
        for item in members:
            path=PurePosixPath(item.filename)
            assert not path.is_absolute() and ".." not in path.parts
            if not item.is_dir() and path.parts[0] in ("torch","torch-2.5.1+cu124.dist-info","torchgen","functorch") and path.suffix not in (".lib",".pdb",".exp") and path.parts[:2]!=("torch","include"):
                assert shutil.disk_usage(DEST).free>item.file_size+(768<<20),"DISK_HEADROOM"
                target=lib.joinpath(*path.parts)
                target.parent.mkdir(parents=True,exist_ok=True)
                with arc.open(item) as src,target.open("wb") as dst:shutil.copyfileobj(src,dst,1<<20)
            raw.truncate(item.header_offset)
    wheel.unlink();meta.unlink(missing_ok=True)
    assert (lib/"torch/lib/torch_cuda.dll").is_file()
    (DEST/"READY.json").write_text(json.dumps(dict(wheel_sha256=DIGEST,torch="2.5.1+cu124",library=str(lib))))
    update("ready",wheel_verified=True)


if __name__=="__main__":
    try:install()
    except Exception as exc:
        update("failed",error=repr(exc));raise

