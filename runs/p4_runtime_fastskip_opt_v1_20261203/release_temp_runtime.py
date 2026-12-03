"""Release only the temporary CUDA library created by gpu_runtime.py after both GPU jobs pass."""
import json
from pathlib import Path
import shutil
from datetime import datetime,timezone

ROOT=Path(__file__).resolve().parent
def run():
    signature="6f99d8459369cfd6661c2aee14787592fe50156a33faf9ef643ba04e42d6543f"
    runtime=ROOT/"runtime";token=runtime/"READY.json";folder=runtime/"cu124"
    if not token.is_file() or not folder.is_dir():
        return
    info=json.loads(token.read_bytes())
    assert info["wheel_sha256"]==signature and Path(info["library"]).resolve()==folder.resolve()
    assert runtime.resolve().parent==ROOT and folder.resolve().parent==runtime.resolve()
    assert not runtime.is_symlink() and not folder.is_symlink()
    for n in (1,16):
        f=ROOT/f"C_GPU_B2_b{n}.json"
        result=json.loads(f.read_bytes())
        assert result["timing"]["queries"]==128 and result["cuda_device"] and result["torch_version"]=="2.5.1+cu124"
    assert json.loads((ROOT/"benchmark_status.json").read_bytes())["phase"]=="B_C_ACCEPTED"
    measured=sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())
    shutil.rmtree(folder)
    token.unlink()
    receipt=dict(source="gpu_runtime.py",wheel_sha256=signature,released_bytes=measured,
                 time=datetime.now(timezone.utc).isoformat(),rebuild="python -B gpu_runtime.py")
    (ROOT/"cuda_runtime_receipt.json").write_text(json.dumps(receipt,indent=2)+"\n",encoding="utf8")
if __name__=="__main__":run()

