"""Real Ethernet capture of a finite, isolated authentication-fixture schedule in WSL."""
from contextlib import ExitStack
from http.client import HTTPResponse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import select
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time

from protocol_v2 import HERE, NS, RUN, read, save, sha
sys.path.append(str(HERE.parent/"p4_login_pilot_v1_20261121"))
from collect import SERVER, CLIENTS, PORT, SERVER_MAC, DEVICE, isolate, open_capture

COOKIE_SIZE=32


def log(path,row):
    with path.open("a",encoding="utf8") as f:
        f.write(json.dumps(row,separators=(",",":"))+"\n")


def namespace_guard(ctl,name):
    current=os.stat("/proc/self/ns/net").st_ino
    assert current==read(ctl/"identity.json")[name]
    routes=json.loads(subprocess.check_output(["ip","-j","route","show"]))
    assert routes and all(r.get("dev")==DEVICE and r.get("dst")=="10.254.240.0/24" for r in routes)


class Service(BaseHTTPRequestHandler):
    protocol_version="HTTP/1.1"
    def log_message(self,*args):
        pass

    def setup(self):
        super().setup()
        self.request_index=0

    def reply(self,code,body,cookie):
        body=body.ljust(80,b".")
        header=(f"HTTP/1.1 {code} Result\r\nContent-Type: text/plain\r\nContent-Length: {len(body)}\r\n"
                f"Set-Cookie: session={cookie}\r\nConnection: keep-alive\r\n\r\n").encode("ascii")
        self.connection.sendall(header+body)
        return len(header)+len(body)

    def do_POST(self):
        length=int(self.headers.get("Content-Length","0"))
        if self.path!="/login" or not 1<=length<=240:
            self.close_connection=True
            return
        from urllib.parse import parse_qs
        form=parse_qs(self.rfile.read(length).decode("ascii"),strict_parsing=True)
        token=form.get("ticket",[""])[0]
        with self.server.lock:
            item=self.server.tickets.pop(token,None)
            if item is None or self.client_address[0]!=item["client_ip"]:
                self.close_connection=True
                return
            accepted=item["allow"]
            cookie=secrets.token_hex(16)
            if accepted:
                self.server.sessions.add((self.client_address[0],cookie))
        self.request_index+=1
        when=time.time_ns()
        code=200 if accepted else 401
        n=self.reply(code,b"fixture login accepted" if accepted else b"fixture login declined",cookie)
        with self.server.lock:
            log(self.server.folder/"server.jsonl",dict(event="auth",peer=list(self.client_address),item=item["id"],
                ordinal=self.request_index,at=when,status=code,authenticated=accepted,response_bytes=n))

    def do_GET(self):
        if self.path!="/account/read":
            self.close_connection=True
            return
        cookie=self.headers.get("Cookie","").removeprefix("session=")
        with self.server.lock:
            allowed=(self.client_address[0],cookie) in self.server.sessions
        when=time.time_ns()
        code=200 if allowed else 403
        n=self.reply(code,b"account balance: fixture read only" if allowed else b"access denied",secrets.token_hex(16))
        with self.server.lock:
            log(self.server.folder/"server.jsonl",dict(event="read",peer=list(self.client_address),ordinal=self.request_index,
                at=when,status=code,authenticated=allowed,response_bytes=n))


def serve(folder,ctl):
    namespace_guard(ctl,"server")
    with ThreadingHTTPServer((SERVER,PORT),Service) as s:
        s.folder,s.lock,s.sessions=folder,threading.Lock(),set()
        s.tickets=read(ctl/"authority.json")
        (ctl/"ready").touch()
        s.serve_forever()


def wait_until(start,offset):
    remaining=start+int(offset*NS)-time.monotonic_ns()
    if remaining>0:
        time.sleep(remaining/NS)


def exchange(sock,method,data,cookie):
    if method=="POST":
        head=(f"POST /login HTTP/1.1\r\nHost: fixture.local\r\nContent-Type: application/x-www-form-urlencoded\r\n"
              f"Content-Length: {len(data)}\r\nConnection: keep-alive\r\n\r\n").encode("ascii")
    else:
        head=(f"GET /account/read HTTP/1.1\r\nHost: fixture.local\r\nCookie: session={cookie}\r\n"
              "Connection: keep-alive\r\n\r\n").encode("ascii")
    before=time.time_ns()
    sock.sendall(head+data)
    with HTTPResponse(sock) as reply:
        reply.begin()
        body=reply.read()
        token=reply.getheader("Set-Cookie").split("=",1)[1]
        assert len(body)==80 and len(token)==COOKIE_SIZE
        return dict(start_ns=before,done_ns=time.time_ns(),status=reply.status,request_bytes=len(head)+len(data)),token,body


def client(folder,ctl,index,begin):
    namespace_guard(ctl,f"c{index}")
    plan=read(folder/"PLAN.json")
    tickets=read(ctl/f"client{index}.json")
    cookie="0"*COOKIE_SIZE
    has_cookie=False
    for item in plan["events"]:
        if item["client"]!=index:
            continue
        wait_until(begin,item["at"])
        with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as conn:
            conn.settimeout(5)
            conn.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
            start=time.time_ns()
            conn.connect((SERVER,PORT))
            peer=list(conn.getsockname())
            assert peer[0]==CLIENTS[index]
            for j,allow in enumerate(item["outcomes"],1):
                token=tickets[item["id"]][j-1]
                data=("account=fixture&ticket="+token+"&pad="+"x"*item["pad"]).encode("ascii")
                res,issued,_=exchange(conn,"POST",data,cookie)
                assert res["status"]==(200 if allow else 401)
                if allow:
                    cookie,has_cookie=issued,True
                log(folder/f"client{index}.jsonl",dict(**res,method="POST",id=item["id"],ordinal=j,peer=peer,
                    connect_start=start,expected=bool(allow)))
            if item["page"]:
                res,_,body=exchange(conn,"GET",b"",cookie)
                assert res["status"]==(200 if has_cookie else 403)
                assert body.startswith(b"account balance" if has_cookie else b"access denied")
                log(folder/f"client{index}.jsonl",dict(**res,method="GET",id=item["id"],ordinal=len(item["outcomes"]),
                    peer=peer,connect_start=start,expected=has_cookie))
            wait_until(begin,item["close_at"])
            if item["close"]=="RST":
                conn.setsockopt(socket.SOL_SOCKET,socket.SO_LINGER,struct.pack("ii",1,0))
            closed=time.time_ns()
        log(folder/f"client{index}.jsonl",dict(method="close",id=item["id"],peer=peer,at=closed,mode=item["close"]))


def child(stack,namespace,mode,*args):
    task=subprocess.Popen(["ip","netns","exec",namespace,sys.executable,"-B",str(HERE/"fixture_capture.py"),mode,*map(str,args)])
    def stop():
        if task.poll() is None:
            task.terminate()
            try:
                task.wait(3)
            except subprocess.TimeoutExpired:
                task.kill()
                task.wait()
    stack.callback(stop)
    return task


def capture_batch(folder):
    assert folder.resolve().is_relative_to(RUN.resolve()) and not (folder/"login.pcap").exists()
    plan=read(folder/"PLAN.json")
    assert sha(folder/"PLAN.json")==read(RUN/"PROTOCOL.json")["batches"][plan["key"]]["sha256"]
    token=secrets.token_hex(4)
    with ExitStack() as stack, tempfile.TemporaryDirectory(prefix="p4v2-") as scratch:
        ctl=Path(scratch)
        ns,clients,addresses=isolate(stack,"b2"+token)
        ns_map={"server":ns,**{f"c{i}":v for i,v in enumerate(clients)}}
        save(ctl/"identity.json",{k:os.stat("/run/netns/"+v).st_ino for k,v in ns_map.items()})
        auth={}
        for i in range(3):
            creds={}
            for e in plan["events"]:
                if e["client"]==i:
                    creds[e["id"]]=[]
                    for decision in e["outcomes"]:
                        t=secrets.token_hex(16)
                        creds[e["id"]].append(t)
                        auth[t]=dict(id=e["id"],client_ip=CLIENTS[i],allow=decision)
            save(ctl/f"client{i}.json",creds)
            (folder/f"client{i}.jsonl").touch(exist_ok=False)
        save(ctl/"authority.json",auth)
        server=child(stack,ns,"server",folder,ctl)
        for _ in range(150):
            if (ctl/"ready").exists():
                break
            assert server.poll() is None
            time.sleep(.04)
        assert (ctl/"ready").exists()
        raw=stack.enter_context(open_capture(ns))
        begin=time.monotonic_ns()+NS
        start_ns=time.time_ns()+(begin-time.monotonic_ns())
        workers=[child(stack,n,"client",folder,ctl,i,begin) for i,n in enumerate(clients)]
        duration=max(r["close_at"] for r in plan["events"])+.85
        deadline=begin+int(duration*NS)
        first=cross=None
        count=dropped=0
        total=[0,0]
        tick=0
        with (folder/"login.pcap").open("xb") as stream:
            stream.write(struct.pack("<IHHIIII",0xa1b23c4d,2,4,0,0,65535,1))
            while time.monotonic_ns()<deadline or any(p.poll() is None for p in workers):
                now=time.monotonic_ns()
                assert now<deadline+12*NS and server.poll() is None
                if now>=tick:
                    free=shutil.disk_usage(folder).free
                    assert free>1024**3 and stream.tell()<96*1024**2
                    save(folder/"CAPTURE_PROGRESS.json",dict(frames=count,seconds=max(0,(now-begin)/NS),scheduled_seconds=duration))
                    tick=now+2*NS
                if not select.select([raw],[],[],.05)[0]:
                    continue
                data,anc,flags,address=raw.recvmsg(65535,socket.CMSG_SPACE(16))
                assert not flags&(socket.MSG_TRUNC|socket.MSG_CTRUNC)
                ts,=[struct.unpack("@ll",val) for level,typ,val in anc if level==socket.SOL_SOCKET and typ==35]
                ns_time=ts[0]*NS+ts[1]
                stream.write(struct.pack("<IIII",*ts,len(data),len(data))+data)
                count+=1
                total[int(address[2]==socket.PACKET_OUTGOING)]+=1
                if len(data)>=54 and data[:6]==bytes.fromhex(SERVER_MAC.replace(":","")) and data[12:14]==b"\x08\x00" and data[23]==6 and data[30:34]==socket.inet_aton(SERVER):
                    if first is None:
                        first=(count,ns_time)
                    if cross is None and ns_time>first[1]+7200*NS:
                        cross=(count,ns_time)
            _,dropped=struct.unpack("II",raw.getsockopt(263,6,8))
        codes=[p.wait() for p in workers]
        cap=dict(start_ns=start_ns,end_ns=time.time_ns(),captured_frames=count,capture_kernel_drops=dropped,
                 captured_ingress=total[0],captured_egress=total[1],client_exit=codes,
                 first_qualifying_frame=first[0] if first else None,first_qualifying_ns=first[1] if first else None)
        if cross:
            cap.update(crossing_frame=cross[0],crossing_ns=cross[1],reference_end_ns=first[1]+7200*NS)
        save(folder/"CAPTURE.json",dict(scope=plan["key"],service_instance=token,server_port=PORT,endpoints=addresses,capture=cap))
        assert first and all(total) and dropped==0 and codes==[0,0,0]
        if plan["split"]=="reference":
            assert cross


if __name__=="__main__":
    mode=sys.argv[1]
    if mode=="batch":
        capture_batch(Path(sys.argv[2]))
    elif mode=="server":
        serve(*map(Path,sys.argv[2:4]))
    elif mode=="client":
        client(*map(Path,sys.argv[2:4]),*map(int,sys.argv[4:]))

