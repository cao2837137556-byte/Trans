"""Read-only progress page for this WSL v2 run; serves no collection or control endpoints."""
from datetime import datetime
from html import escape
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import os
from pathlib import Path
from urllib.parse import urlsplit
from protocol_v2 import HERE,RUN,read,save

LINKS={"/protocol":(HERE/"REGISTRATION.md","采集与分析登记"),"/registry":(RUN/"PROTOCOL.json","批次与种子"),
       "/pilot":(RUN/"PREFLIGHT_ACCEPTED.json","真实小切片回执"),"/pilot-table":(RUN/"PILOT_BALANCE.csv","计划与实测"),
       "/cut":(RUN/"THRESHOLD_SEAL.json","冻结阈值"),"/paper":(RUN/"results/RESULTS_FOR_PAPER.md","一页结论"),
       "/summary":(RUN/"results/SUMMARY.csv","逐批汇总"),"/paired":(RUN/"results/CONNECTION_DECISIONS.csv","同连接配对"),
       "/first":(RUN/"results/FIRST_ALARM.csv","首次告警"),"/wire":(RUN/"results/BALANCE_BY_BATCH.csv","正式配平"),
       "/index":(RUN/"results/RAW_INDEX.csv","原始数据索引"),"/sha":(RUN/"results/SHA256SUMS","SHA-256 清单")}
PHASES=[("REGISTER","协议登记"),("PILOT","真实包预检"),("REFERENCE","两小时正常建档"),
        ("CAL","独立正常校准"),("CAPTURE","正式配对采集"),("SCORE","冻结留出评分"),("ACCEPTED","验收与结果")]


def page():
    statepath=RUN/"STATE.json"
    state=read(statepath) if statepath.is_file() else dict(phase="PILOT",detail="两组真实抓包的配平与评分预检")
    phase=state.get("phase","REGISTER")
    step=state.get("at_phase",phase)
    pos=next((i for i,(k,_) in enumerate(PHASES) if k==step),0)
    items=""
    for i,(code,label) in enumerate(PHASES):
        mark="已完成" if i<pos or phase=="ACCEPTED" else ("需处理" if phase=="STOP" and i==pos else "进行中" if i==pos else "待开始")
        items+=f'<li class="{"on" if i==pos else ""}"><span>{label}</span><small>{mark}</small></li>'
    detail=escape(str(state.get("detail","")))
    anchors="".join(f'<a href="{u}">{lab}</a>' for u,(f,lab) in LINKS.items() if f.is_file())
    active=""
    for rel in state.get("active",[]):
        f=RUN/rel/"CAPTURE_PROGRESS.json"
        if f.is_file():
            p=read(f)
            active+=f'<p>{escape(Path(rel).parent.name)}　{p["seconds"]/60:.1f} / {p["scheduled_seconds"]/60:.1f} 分钟 · {p["frames"]:,} 帧</p>'
    stamp=datetime.fromtimestamp(statepath.stat().st_mtime).strftime("%m-%d %H:%M:%S") if statepath.exists() else ""
    return ("""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="refresh" content="12"><title>WSL v2 · 同服务配对验证</title>
<style>:root{color-scheme:light dark}body{font:16px/1.55 Inter,"Microsoft YaHei",sans-serif;background:#101c22;color:#e4edf1;max-width:730px;margin:5vh auto;padding:0 22px}h1{font-size:27px}section{border:1px solid #3f555d;border-radius:8px;padding:18px 22px;margin-bottom:16px}h2{font-size:19px;margin:0}ul{padding:0;list-style:none}li{display:flex;justify-content:space-between;padding:6px 0;border-bottom:1px solid #2b414a}li.on,li.on small{color:#7de1c5}p{margin:.6em 0}small{color:#b0bdc2}nav{display:flex;gap:12px 18px;flex-wrap:wrap}a{color:#a2d7ff}</style>
<h1>WSL v2 · 同服务配对验证</h1><section><h2>冻结 CCNR-MS 与计数＋节奏</h2>"""+
            "<p>"+detail+"</p>"+active+"<small>"+stamp+"</small></section><section><ul>"+items+"</ul><nav>"+anchors+"</nav></section></html>").encode("utf8")


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        route=urlsplit(self.path).path
        if route=="/":
            content,kind=page(),"text/html; charset=utf-8"
        elif route in LINKS and LINKS[route][0].is_file():
            content,kind=LINKS[route][0].read_bytes(),"text/plain; charset=utf-8"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type",kind)
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Length",str(len(content)))
        self.end_headers()
        try:
            self.wfile.write(content)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def log_message(self,*args):
        pass


if __name__=="__main__":
    with ThreadingHTTPServer(("127.0.0.1",0),Handler) as http:
        save(RUN/"PAGE.json",dict(url=f"http://127.0.0.1:{http.server_port}/",pid=os.getpid()))
        http.serve_forever()

