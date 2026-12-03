"""Refresh verified deliverables when a pending scientific return arrives; no model or capture polling."""
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT=Path(__file__).resolve().parent
def read(p):
    return json.loads(p.read_bytes())

def main():
    signature=None
    while True:
        names=("a_local.json","B0.json","B1.json","B2.json","C_CPU_B0_b1.json","C_CPU_B2_b1.json","C_CPU_B2_b16.json")
        if all((ROOT/n).is_file() for n in names):
            ton=(ROOT/"TON_AUDIT.json").is_file() and (ROOT/"ton_status.json").is_file() and read(ROOT/"ton_status.json").get("stage")=="ACCEPTED"
            gpu=all((ROOT/n).is_file() for n in ("C_GPU_B2_b1.json","C_GPU_B2_b16.json"))
            phase=read(ROOT/"benchmark_status.json").get("phase")
            current=(ton,gpu,phase in ("STOP","GPU_SETUP_ERROR"),phase=="B_C_ACCEPTED")
            if signature!=current:
                if gpu and phase=="B_C_ACCEPTED":
                    subprocess.run([sys.executable,"-B","release_temp_runtime.py"],cwd=ROOT,check=True)
                for script in ("publish_results.py","verify_delivery.py"):
                    subprocess.run([sys.executable,"-B","-X","utf8",script],cwd=ROOT,check=True)
                signature=current
                if gpu and phase=="B_C_ACCEPTED":
                    subprocess.run([sys.executable,"-B","-X","utf8","backup.py"],cwd=ROOT,check=True)
                    if ton:return
        time.sleep(12)

if __name__=="__main__":main()

