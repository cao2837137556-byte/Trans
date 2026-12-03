"""Local progress, verified artifacts and the one outstanding remote dependency."""
from datetime import datetime
from html import escape
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
from pathlib import Path
from urllib.parse import urlsplit

ROOT=Path(__file__).resolve().parent
LINKS={"/results":("RESULTS_FOR_PAPER.md","论文结果"),"/metrics":("metrics.json","metrics.json"),
       "/protocol":("README.md","样本与口径"),"/setup":(".private/START.txt","超算接收命令")}
def data(path):
    f=ROOT/path
    return json.loads(f.read_bytes()) if f.is_file() else {}

def page():
    local=data("a_local.json"); remote=data("ton_status.json");ton=data("TON_AUDIT.json")
    status=data("benchmark_status.json");cuda=data("gpu_setup.json");done=data("metrics.json")
    sub=data("working/worker_progress.json")
    a="正在读取封存分数"
    if local:
        a="CIC、UNSW、Edge 与 DAD 已核验"
    if ton.get("status")=="PASS":a+="；ToN 三台主机已核验"
    elif remote.get("stage")=="WAITING_SSH_OR_RECEIVER":a+="；ToN 等待超算通道"
    elif remote:a+="；ToN "+remote.get("stage","")
    bs=[n for n in ("B0","B1","B2") if (ROOT/(n+".json")).exists()]
    cs=[n for n in ("C_CPU_B0_b1","C_CPU_B2_b1","C_CPU_B2_b16","C_GPU_B2_b1","C_GPU_B2_b16") if (ROOT/(n+".json")).exists()]
    info=status.get("stage",status.get("phase","准备中"))
    if sub.get("stage")==info:info+=f" · {sub['timed_queries_finished']}/{sub['total']} 条，{sub['capture']}"
    if status.get("error"):info+=" · "+status['error'][:200]
    docs="　".join(f'<a href="{u}">{name}</a>' for u,(path,name) in LINKS.items() if (ROOT/path).is_file() and (u!="/setup" or not ton))
    parts=[("A 双边跳过率",a),("B CPU 参考匹配",f"{len(bs)}/3 已实测　"+", ".join(bs)),
           ("C 全链路",f"{len(cs)}/5 已实测　"+", ".join(cs))]
    if cuda.get("stage")=="downloading":parts.append(("CUDA 隔离运行库",f"{cuda['chunks']}/{cuda['total']} 块已保存"))
    body="".join("<section><strong>"+escape(k)+"</strong><p>"+escape(v)+"</p></section>" for k,v in parts)
    return ("""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="refresh" content="10"><title>Paper04 · 推理开销实测</title><style>:root{color-scheme:dark}body{background:#15222a;color:#e4eef2;font:16px/1.6 Inter,Microsoft YaHei,sans-serif;margin:5vh auto;max-width:660px;padding:20px}h1{font-size:26px}section{padding:14px 0;border-top:1px solid #3b5360}p{margin:3px 0}a{color:#9addc8}</style><h1>推理加速与双边窄带跳过</h1>"""+
            "<p>"+escape(info)+"</p>"+body+"<nav>"+docs+"</nav>").encode("utf8")

class UI(BaseHTTPRequestHandler):
    def do_GET(self):
        route=urlsplit(self.path).path
        if route=="/":
            content,typ=page(),"text/html; charset=utf-8"
        elif route in LINKS and (ROOT/LINKS[route][0]).is_file():
            content,typ=(ROOT/LINKS[route][0]).read_bytes(),"text/plain; charset=utf-8"
        else:
            self.send_error(404);return
        self.send_response(200);self.send_header("Content-Type",typ)
        self.send_header("Content-Length",str(len(content)));self.send_header("Cache-Control","no-store");self.end_headers()
        try:self.wfile.write(content)
        except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):pass
    def log_message(self,*args):pass

if __name__=="__main__":
    with ThreadingHTTPServer(("127.0.0.1",0),UI) as server:
        (ROOT/"working/PAGE.json").write_text(json.dumps(dict(url=f"http://127.0.0.1:{server.server_port}/")))
        server.serve_forever()

