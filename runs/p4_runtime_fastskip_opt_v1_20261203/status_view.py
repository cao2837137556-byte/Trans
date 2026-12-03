"""Local read-only results dashboard. All figures come from the accepted JSON."""
from html import escape
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

HERE=Path(__file__).resolve().parent
STYLE="""
:root{font-family:Inter,"Segoe UI","Microsoft YaHei UI",sans-serif;color:#18362f;background:#f6f8f5;font-size:15px;font-variant-numeric:tabular-nums}
*{box-sizing:border-box}body{margin:0}main{max-width:920px;margin:auto;padding:clamp(16px,3.8vw,42px)}
header{background:#163c34;color:white;border-radius:16px;padding:clamp(19px,4vw,34px);border-top:4px solid #73c7a2}
.kicker{font-size:.82rem;color:#c5e1d5;margin-bottom:8px}h1{font-size:clamp(23px,4vw,34px);line-height:1.32;margin:0 0 13px;letter-spacing:-.025em}
.status{display:inline-flex;align-items:center;gap:8px;font-size:.88rem;background:#285548;color:#e4ffee;border:1px solid #5d8a75;border-radius:999px;padding:4px 11px}
.dot{width:8px;height:8px;border-radius:50%;background:#95e6b3}.commit{margin-left:12px;font-size:.84rem;color:#c5e1d5;white-space:nowrap}
nav{display:flex;flex-wrap:wrap;gap:8px;margin:15px 0 18px}a{color:#12644e}nav a,.back{display:inline-block;text-decoration:none;padding:9px 13px;border:1px solid #c2d2c8;border-radius:8px;background:white;font-weight:600;font-size:.88rem}
nav a:first-child{background:#216c54;color:white;border-color:#216c54}a:hover,summary:hover{filter:brightness(.93)}a:focus-visible,summary:focus-visible{outline:3px solid #dc9443;outline-offset:2px}
section{padding:clamp(15px,3vw,25px);background:white;border:1px solid #ccd9d0;border-radius:13px;margin-bottom:12px}
h2{font-size:1.14rem;line-height:1.4;margin:0 0 11px}h3{font-size:1.02rem;margin:1.3em 0 .5em}
p{margin:6px 0;color:#455d52;line-height:1.65}.big{font-size:clamp(23px,4.9vw,35px);color:#1e5845;letter-spacing:-.035em;font-weight:700}
.highlight{display:flex;align-items:baseline;flex-wrap:wrap;gap:4px 12px;margin:0 0 6px}.hint{color:#546d60;font-size:.88rem}
.bars{display:grid;gap:7px;margin:14px 0}.row{display:grid;grid-template-columns:8.1em 1fr 5.1em;align-items:center;gap:8px;font-size:.88rem}.track{height:10px;border-radius:6px;background:#edf1ec;overflow:hidden}.fill{height:100%;border-radius:6px}
.value{text-align:right}details{margin-top:10px}summary{color:#21694e;cursor:pointer;font-size:.88rem;font-weight:600;padding:6px 0}
.scroll{overflow-x:auto}table{width:100%;border-collapse:collapse;font-size:.88rem}th,td{border-bottom:1px solid #e0e8df;text-align:right;padding:7px 4px;white-space:nowrap}td:first-child,th:first-child{text-align:left}
th{color:#476257;font-weight:600}.paper{background:white;line-height:1.65}.paper table{font-size:.82rem}.paper td,.paper th{padding:8px}.paper h2{margin-top:25px}.paper p{line-height:1.8}
@media(max-width:420px){main{padding:12px}.commit{display:block;margin:8px 0 0}.row{grid-template-columns:6.9em 1fr 4.8em;gap:4px}nav a{padding:7px 8px}}
"""
def read(name):return json.loads((HERE/name).read_bytes())
def layout(title,inner,cls=""):
    return (f'<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{escape(title)}</title><style>{STYLE}</style><main class="{cls}">'+inner+"</main></html>").encode("utf8")


def table(headers,items):
    return '<div class="scroll"><table><thead><tr>'+"".join(f"<th>{escape(str(v))}</th>" for v in headers)+'</tr></thead><tbody>'+"".join("<tr>"+"".join(f"<td>{escape(str(v))}</td>" for v in row)+"</tr>" for row in items)+"</tbody></table></div>"


def dashboard():
    m=read("metrics.json");v=read("verification.json");backup=read("backup_status.json")
    assert m["status"]==v["scope"]=="COMPLETE" and v["status"]==backup["status"]=="PASS"
    a=m["A"]["groups"];b=m["B"]["results"];c=m["C"]["results"]
    keys=[g for g in a if not g.endswith(".attack.payload") and g not in ("DAD.normal.mon","DAD.normal.sun")]
    n=sum(a[k]["n"] for k in keys);diff=sum(a[k]["disagreements"] for k in keys)
    html=f'<header><div class="kicker">Paper04 · 表 12 与部署开销</div><h1>推理加速与双边窄带跳过</h1><span class="status"><i class="dot"></i>3 / 3 项已验收</span><span class="commit">已推送 · {escape(backup["commit"][:8])}</span></header>'
    html+='<nav><a href="/results">查看论文结果</a><a href="/metrics.json" download>下载指标 JSON</a><a href="/verification">验收记录</a></nav>'
    html+=f'<section><h2>A　双边窄带跳过</h2><div class="highlight"><span class="big">{diff} 条</span><span>二值判决差异</span></div><p>五个测试床共核对 {n:,} 条查询。窄带外直接返回判决，窄带内沿用参考匹配。</p>'
    names={"CIC_DEV.normal.q":"CIC 正常","CIC_DEV.flood.q":"CIC 泛洪","UNSW_DEV.normal.q":"UNSW 正常","UNSW_DEV.flood.q":"UNSW 纯 SYN","EDGE.normal.q":"Edge 正常","EDGE.HTTP.q":"Edge HTTP 泛洪","EDGE.UDP.q":"Edge UDP 泛洪","EDGE.password.POST":"Edge 登录 POST","DAD.normal.all":"DAD 正常"}
    for host in ("152","190","195"):
        name="Win10" if host=="195" else "."+host
        names[f"ToN.{host}.normal"]=f"ToN {name} 正常"
        names[f"ToN.{host}.attack.payload"]=f"ToN {name} 带数据攻击"
    html+="<details><summary>查看各组窄带触发率</summary>"+table(["查询组","查询数","窄带率","折算匹配 ms"],[(label,f"{a[k]['n']:,}",f"{a[k]['trigger_rate']:.2%}",f"{a[k]['b2_p50_x_trigger_ms']:.3f}") for k,label in names.items()])+'<p class="hint">折算使用 B2 中位匹配时间乘以窄带率。UNSW 纯 SYN 组还会触发 SYN 弃权，实际匹配数为 0。</p></details></section>'
    top=b["B0"]["timing"]["p50_ms"]
    html+=f'<section><h2>B　CPU 参考匹配</h2><div class="highlight"><span class="big">{top/b["B2"]["timing"]["p50_ms"]:.2f}×</span><span>B2 相对 B0 的中位延迟加速</span></div><div class="bars">'
    for k,label,color in (("B0","B0 原始三分支","#879c90"),("B1","B1 单分支预筛","#69a88b"),("B2","B2 单精度","#216c54")):
        t=b[k]["timing"]["p50_ms"]
        html+=f'<div class="row"><span>{label}</span><div class="track"><div class="fill" style="width:{100*t/top:.2f}%;background:{color}"></div></div><span class="value">{t:.2f} ms</span></div>'
    html+=f'</div><p class="hint">4,096 条参考，393 个组件。B2 对 128 条真实查询的集成最大分差为 {b["B2"]["vs_serial64"]["max_abs_ensemble"]:.2g}。</p></section>'
    html+='<section><h2>C　冻结编码器全链路</h2>'+table(["设备","单查询 / 秒¹","微批 16 / 秒¹","批处理增益"],[(name,f'{c[f"C_{dev}_B2_b1"]["timing"]["qps"]:.2f}',f'{c[f"C_{dev}_B2_b16"]["timing"]["qps"]:.2f}',f'{c[f"C_{dev}_B2_b16"]["timing"]["qps"]/c[f"C_{dev}_B2_b1"]["timing"]["qps"]:.2f}×') for dev,name in (("CPU","i7-12700H"),("GPU","RTX 3060 Laptop"))])+'<p class="hint">¹ 两列均为每秒处理的查询数。每个微批含 16 条不同查询，计时覆盖编码、打分与 B2 匹配。</p></section>'
    return layout("Paper04 · 实验验收总览",html)


def inline(s):
    return re.sub(r"\*\*(.+?)\*\*",r"<strong>\1</strong>",escape(s))


def paper():
    lines=(HERE/"RESULTS_FOR_PAPER.md").read_text("utf8").splitlines()
    out=['<a class="back" href="/">← 实验总览</a>'];i=0
    while i<len(lines):
        line=lines[i]
        if line.startswith("|"):
            rows=[]
            while i<len(lines) and lines[i].startswith("|"):
                row=lines[i].strip("|").split("|");i+=1
                if not all(re.fullmatch(r"[\s:\-]+",v) for v in row):rows.append(row)
            if rows:out.append(table(rows[0],rows[1:]))
            continue
        match=re.match(r"^(#{1,3}) (.*)",line)
        if match:
            lev=len(match[1]);out.append(f"<h{lev}>{inline(match[2])}</h{lev}>")
        elif line:out.append("<p>"+inline(line.removeprefix("- "))+"</p>")
        i+=1
    return layout("Paper04 · 论文结果", "".join(out),"paper")


class UI(BaseHTTPRequestHandler):
    def do_GET(self):
        route=urlsplit(self.path).path
        if route=="/":body,kind=dashboard(),"text/html; charset=utf-8"
        elif route=="/results":body,kind=paper(),"text/html; charset=utf-8"
        elif route in ("/metrics","/metrics.json","/verification","/protocol"):
            path={"/metrics":"metrics.json","/metrics.json":"metrics.json","/verification":"verification.json","/protocol":"README.md"}[route]
            body,kind=(HERE/path).read_bytes(),("application/json; charset=utf-8" if path.endswith(".json") else "text/plain; charset=utf-8")
        else:self.send_error(404);return
        self.send_response(200);self.send_header("Content-Type",kind);self.send_header("Cache-Control","no-store")
        self.send_header("Content-Length",str(len(body)))
        if route=="/metrics.json":self.send_header("Content-Disposition",'attachment; filename="metrics.json"')
        self.end_headers()
        try:self.wfile.write(body)
        except (ConnectionError,BrokenPipeError):pass
    def log_message(self,*args):pass


if __name__=="__main__":
    import argparse
    p=argparse.ArgumentParser();p.add_argument("--port",type=int,default=54677);args=p.parse_args()
    with ThreadingHTTPServer(("127.0.0.1",args.port),UI) as server:server.serve_forever()

