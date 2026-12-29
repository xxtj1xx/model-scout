"""User-started loopback chat, tools, embeddings, rerank & knowledge API."""
import fcntl
import hmac
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time

import agent_loop
import capability_broker
import catalog
import conversation
import council
import embeddings
import fleet
import fleet_cluster
import inference
import inventory
import knowledge
import mcp_bridge
import observability
import routing
import smart_router
import swarm_local
import vitals

MAX_API_TOKENS=2048
DEFAULT_API_TOKENS=1024
WARM_IDLE_SECONDS=180

def files():
    root=catalog.state_dir()/"api"
    if root.is_symlink():raise ValueError("Invalid API state")
    return root

def running():
    lock=files()/"service.lock"
    if lock.is_symlink() or not lock.is_file():return False
    with lock.open("r") as f:
        try:fcntl.flock(f,fcntl.LOCK_SH|fcntl.LOCK_NB)
        except BlockingIOError:return True
    return False

def record_error(kind,message):
    try:
        root=files()
        if not root.is_dir() or root.is_symlink():return
        log=inventory.small_json(root/"errors.json",{}).get("rows",[])
        if not isinstance(log,list):log=[]
        entry=dict(at=int(time.time()),kind=str(kind)[:40],message=str(message)[:160])
        catalog.save(root/"errors.json",dict(rows=(log+[entry])[-20:]))
    except (OSError,ValueError,TypeError):pass

def status():
    root=files()
    info=inventory.small_json(root/"endpoint.json",{})
    port=info.get("port")
    active=running() and isinstance(port,int) and 0<port<65536
    errs=inventory.small_json(root/"errors.json",{}).get("rows",[])
    last=errs[-1] if isinstance(errs,list) and errs and isinstance(errs[-1],dict) else None
    return dict(active=active,url=f"http://127.0.0.1:{port}/v1" if active else "",
                keyFile=inventory.display_path(root/"key"),stopping=active and (root/"stop").exists(),
                pi=(Path.home()/".pi/agent/extensions/model-scout-api.ts").is_file(),
                lastError=last,port=port if active else 0)

def control(action):
    if action=="stop":
        if running():(files()/"stop").touch(mode=0o600)
        return "API stops after the current request"
    if action!="start":raise ValueError("Invalid API control")
    if running():return "API already active"
    child=subprocess.Popen([sys.executable,"-B",__file__],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL,start_new_session=True)
    for _ in range(60):
        if status()["active"]:return "Local API ready"
        if child.poll() is not None:break
        time.sleep(.05)
    raise ValueError("Could not start local API · check permissions and loopback access")

def extract_text(content,allow_empty=False):
    if content is None and allow_empty:return ""
    if isinstance(content,str):return content
    if isinstance(content,list):
        parts=[]
        for item in content:
            if not isinstance(item,dict):raise ValueError("Invalid message content")
            if item.get("type")!="text" or not isinstance(item.get("text"),str):
                raise ValueError("This endpoint provides text chat without files")
            parts.append(item["text"])
        return "\n".join(parts)
    raise ValueError("Use up to 12000 characters")

def parse_tools(raw_tools):
    if raw_tools is None:return None
    if not isinstance(raw_tools,list) or len(raw_tools)>64:
        raise ValueError("Provide up to 64 function tools")
    clean_tools=[]
    for item in raw_tools:
        if not isinstance(item,dict) or item.get("type")!="function" or not isinstance(item.get("function"),dict):
            raise ValueError("Invalid tool definition")
        fn=item["function"]
        name=fn.get("name")
        if not isinstance(name,str) or not name.strip() or len(name)>128:
            raise ValueError("Tool function name required")
        clean_tools.append(dict(type="function",function=fn))
    return clean_tools

def parse(body):
    if not isinstance(body,dict):raise ValueError("Expected a chat request")
    if any(k in body for k in ("image","documents","path","audio","functions")):
        raise ValueError("This endpoint provides text chat without files")
    rows=body.get("messages")
    if not isinstance(rows,list) or not rows:raise ValueError("Provide chat messages")
    tools=parse_tools(body.get("tools"))
    tool_choice=body.get("tool_choice")
    if tool_choice is not None and not (isinstance(tool_choice,str) and tool_choice in ("auto","none","required") or isinstance(tool_choice,dict)):
        raise ValueError("Invalid tool_choice")
    response_format=body.get("response_format")
    if response_format is not None:
        if not isinstance(response_format,dict) or response_format.get("type") not in ("text","json_object","json_schema"):
            raise ValueError("Invalid response_format")
    has_tool_turns=any(isinstance(r,dict) and (r.get("role")=="tool" or r.get("tool_calls")) for r in rows)
    systems=[]
    turns=[]
    raw_messages=[]
    for row in rows:
        if not isinstance(row,dict):raise ValueError("Unexpected message order")
        role=row.get("role")
        if role in ("system","developer"):
            txt=conversation.clean(extract_text(row.get("content")),1600)
            systems.append(txt)
            raw_messages.append(dict(role="system",content=txt))
        elif role=="tool":
            tc_id=row.get("tool_call_id")
            if not isinstance(tc_id,str) or not tc_id:raise ValueError("tool_call_id required")
            raw_messages.append(dict(role="tool",tool_call_id=tc_id,content=conversation.clean(extract_text(row.get("content")),12000,empty=True)))
        elif role=="assistant" and row.get("tool_calls"):
            tcs=row["tool_calls"]
            if not isinstance(tcs,list) or len(tcs)>32:raise ValueError("Invalid tool_calls")
            raw_messages.append(dict(role="assistant",content=extract_text(row.get("content"),allow_empty=True),tool_calls=tcs))
        elif role in ("user","assistant"):
            cleaned=conversation.clean(extract_text(row.get("content")),12000)
            raw_messages.append(dict(role=role,content=cleaned))
            if not has_tool_turns:
                if turns and turns[-1]["role"]==role:
                    merged=turns[-1]["content"]+"\n\n"+cleaned
                    turns[-1]["content"]=conversation.clean(merged,12000)
                else:
                    turns.append(dict(role=role,content=cleaned))
        else:
            raise ValueError("Unexpected message order")
    if not raw_messages or (not has_tool_turns and not turns):
        raise ValueError("Provide chat messages")
    system=conversation.clean("\n\n".join(systems),1600,empty=True)
    model=body.get("model","auto")
    if not isinstance(model,str) or len(model)>100:raise ValueError("Invalid model")
    if not isinstance(body.get("stream",False),bool):raise ValueError("Invalid stream option")
    limit=body.get("max_tokens",body.get("max_completion_tokens",DEFAULT_API_TOKENS))
    if type(limit) is not int or limit<1:raise ValueError("Invalid token count")
    req=dict(key="" if model in ("auto","smart","council") else model,system=system,limit=min(limit,MAX_API_TOKENS))
    if model=="smart":req["smart"]=True
    if model=="council":req["_council"]=True
    if has_tool_turns or tools:
        req["messages"]=[dict(role="user",content="tool turn")]
        req["raw_messages"]=raw_messages
    else:
        req["messages"]=conversation.transcript(turns)
    if tools is not None:req["tools"]=tools
    if tool_choice is not None:req["tool_choice"]=tool_choice
    if response_format is not None:req["response_format"]=response_format
    if body.get("adapters") is not None:
        raw_ad=body["adapters"]
        if not isinstance(raw_ad,list) or len(raw_ad)>4:
            raise ValueError("Attach up to 4 adapters")
        req["adapters"]=raw_ad
    return req

class Handler(BaseHTTPRequestHandler):
    server_version=catalog.USER_AGENT
    sys_version=""
    def log_message(self,*_):pass
    def setup(self):
        super().setup()
        self.connection.settimeout(15)
    def response(self,data,code=200):
        output=json.dumps(data,ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type","application/json")
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Length",str(len(output)))
        self.end_headers()
        self.wfile.write(output)
    def fail(self,msg,code,kind="invalid_request_error"):
        self.response(dict(error=dict(message=msg,type=kind)),code)
    def allowed(self):
        client_ip=self.client_address[0]
        serve_peers=bool(getattr(self.server,"serve_peers",False))
        is_loopback=client_ip in ("127.0.0.1","::1")
        if not is_loopback and (not serve_peers or not fleet.is_private_ip(client_ip)):
            self.fail("Local or private fleet clients only",403)
            return False
        if self.headers.get("Origin") is not None:
            self.fail("Local clients only",403)
            return False
        host=self.headers.get("Host","")
        if is_loopback and host not in (f"127.0.0.1:{self.server.server_port}",f"localhost:{self.server.server_port}"):
            if not (serve_peers and fleet.is_private_ip(host.rsplit(":",1)[0])):
                self.fail("Local clients only",403)
                return False
        elif not is_loopback:
            if not fleet.is_private_ip(host.rsplit(":",1)[0]):
                self.fail("Private fleet clients only",403)
                return False
        self._broker_grant=None
        self._local_master=False
        header_auth=self.headers.get("Authorization","")
        actual=header_auth.encode()
        if hmac.compare_digest(actual,b"Bearer "+self.server.token.encode()):
            self._local_master=True
            return True
        if header_auth.startswith("Bearer "+capability_broker.TOKEN_PREFIX):
            raw_tok=header_auth[7:].strip()
            ok,code,msg,grant=capability_broker.authorize_request(raw_tok,self.command,self.path)
            if not ok:
                self.fail(msg,code,"invalid_request_error" if code in (401,403) else "rate_limit_error")
                return False
            self._broker_grant=grant
            return True
        if header_auth.startswith("Bearer ") and fleet.allowed_peer_key(header_auth[7:].strip()):
            if self.path not in ("/v1/models", "/v1/chat/completions", "/v1/fleet/status", "/v1/fleet/prewarm") and not self.path.startswith("/v1/fleet/blob/"):
                self.fail("Fleet key restricted to model and fleet operations",403)
                return False
            return True
        self.fail("Invalid API key",401)
        return False
    def do_GET(self):
        if not self.allowed():return
        match=re.fullmatch(r"/v1/projects/([a-f0-9]{16})/status",self.path)
        if match:
            if self.client_address[0] not in ("127.0.0.1","::1"):
                return self.fail("Local clients only",403)
            import patch_lab
            workspace=None if self._local_master else (self._broker_grant or {}).get("allowedWorkspace","")
            try:
                return self.response(patch_lab.status(match[1],workspace))
            except (OSError,ValueError):
                return self.fail("Project unavailable",404)
        if self.path=="/v1/models":
            models=["auto","smart","council"]+[m.key for m in inventory.discover().values() if m.complete and m.kind in routing.TEXT and m.fmt in ("GGUF","OpenVINO")]
            return self.response(dict(object="list",data=[dict(id=k,object="model",created=0,owned_by="local") for k in models]))
        if self.path=="/v1/fleet/status":
            return self.response(fleet.local_snapshot())
        m=re.fullmatch(r"/v1/fleet/blob/([a-zA-Z0-9._-]{1,64})/(\d+)",self.path)
        if m:
            model=inventory.discover().get(m[1])
            idx=int(m[2])
            if not model or not model.complete or idx>=len(model.parts) or not model.parts[idx].digest:
                return self.fail("Model file unavailable",404)
            path=model.parts[idx].path
            size=model.parts[idx].size
            start=0
            end=size-1
            rng=self.headers.get("Range","")
            code=200
            if rng:
                rm=re.fullmatch(r"bytes=(\d+)-(\d*)",rng.strip())
                if not rm:return self.fail("Invalid range",416)
                start=int(rm[1])
                end=int(rm[2]) if rm[2] else size-1
                if start>=size or end<start:return self.fail("Range not satisfiable",416)
                end=min(end,size-1)
                code=206
            length=end-start+1
            self.send_response(code)
            self.send_header("Content-Type","application/octet-stream")
            self.send_header("Accept-Ranges","bytes")
            self.send_header("Cache-Control","no-store")
            self.send_header("Content-Length",str(length))
            if code==206:self.send_header("Content-Range",f"bytes {start}-{end}/{size}")
            self.end_headers()
            try:
                with path.open("rb") as f:
                    f.seek(start)
                    remaining=length
                    while remaining>0:
                        chunk=f.read(min(1024*1024,remaining))
                        if not chunk:break
                        self.wfile.write(chunk)
                        remaining-=len(chunk)
            except (BrokenPipeError,ConnectionResetError,OSError):
                return
            return
        return self.fail("Unknown route",404)
    def event(self,value):
        raw=value if isinstance(value,str) else json.dumps(value)
        self.wfile.write(("data: "+raw+"\n\n").encode())
        self.wfile.flush()
    def _read_json(self):
        if self.headers.get_content_type()!="application/json" or self.headers.get("Transfer-Encoding"):
            self.fail("JSON with a content length required",415)
            return None
        length=int(self.headers.get("Content-Length","0"))
        if not 0<length<=512000:
            self.fail("Request exceeds the local limit",413)
            return None
        body=json.loads(self.rfile.read(length))
        if not isinstance(body,dict):
            raise ValueError("Expected JSON object")
        return body
    def do_POST(self):
        if not self.allowed():return
        if self.path not in ("/v1/chat/completions","/v1/embeddings","/v1/rerank","/v1/collections/search","/v1/mcp","/v1/responses","/v1/council","/v1/fleet/prewarm","/v1/swarm"):
            return self.fail("Unknown route",404)
        try:
            body=self._read_json()
            if body is None:return
        except (ConnectionError,TimeoutError):
            return
        except (ValueError,TypeError):
            return self.fail("Invalid JSON payload",400)
        if getattr(self,"_broker_grant",None) is not None:
            ok,code,msg=capability_broker.check_payload_policy(self._broker_grant,self.path,body)
            if not ok:
                return self.fail(msg,code)
        if self.path=="/v1/swarm":
            ws=str(body.get("workspace","") or "").strip()
            is_loopback=self.client_address[0] in ("127.0.0.1","::1")
            ws_allowed=bool(getattr(self,"_local_master",False) or getattr(self,"_broker_grant",None) is not None)
            if ws and (not is_loopback or not ws_allowed):
                return self.fail("Workspace access is restricted to local loopback clients",403)
            try:
                warm=getattr(self.server,"warm",None)
                res=swarm_local.run_swarm(dict(body,_warm=warm))
                return self.response(res)
            except ValueError as exc:
                return self.fail(str(exc)[:160],400)
            except (OSError,subprocess.SubprocessError):
                record_error("swarm","Swarm runtime unavailable")
                return self.fail("Swarm runtime unavailable",503,"server_error")
        if self.path=="/v1/fleet/prewarm":
            try:
                warm=getattr(self.server,"warm",None)
                res=fleet_cluster.prewarm_local(
                    str(body.get("model","auto")),
                    device=str(body.get("device","Auto")),
                    warm=warm,
                )
                return self.response(res)
            except ValueError as exc:
                return self.fail(str(exc)[:160],400)
            except (OSError,subprocess.SubprocessError):
                record_error("prewarm","Prewarm runtime unavailable")
                return self.fail("Prewarm runtime unavailable",503,"server_error")
        if self.path=="/v1/council":
            try:
                warm=getattr(self.server,"warm",None)
                res=council.run_council(dict(body,_warm=warm))
                return self.response(res)
            except ValueError as exc:
                return self.fail(str(exc)[:160],400)
            except (OSError,subprocess.SubprocessError):
                record_error("council","Council runtime unavailable")
                return self.fail("Council runtime unavailable",503,"server_error")
        if self.path=="/v1/mcp":
            resp=mcp_bridge.handle_rpc(body)
            if resp is None:
                self.send_response(204)
                self.send_header("Content-Length","0")
                self.end_headers()
                return
            return self.response(resp)
        if self.path=="/v1/responses":
            ws=str(body.get("workspace","") or "").strip()
            is_loopback=self.client_address[0] in ("127.0.0.1","::1")
            local_auth=bool(getattr(self,"_local_master",False) or getattr(self,"_broker_grant",None) is not None)
            if ws and (not is_loopback or not local_auth):
                return self.fail("Workspace access is restricted to local loopback clients",403)
            try:
                warm=getattr(self.server,"warm",None)
                grant=getattr(self,"_broker_grant",None)
                res=agent_loop.run_agent(dict(body,_warm=warm,_allow_memory=grant is None or "knowledge" in grant["scopes"]))
                return self.response(dict(
                    id="resp_"+secrets.token_hex(10),
                    object="response",
                    output_text=res["answer"],
                    steps=res["steps"],
                    model=res["model"],
                    device=res["device"],
                ))
            except ValueError as exc:
                return self.fail(str(exc)[:160],400)
            except (OSError,subprocess.SubprocessError):
                record_error("responses","Agent runtime unavailable")
                return self.fail("Agent runtime unavailable",503,"server_error")
        if self.path=="/v1/embeddings":
            try:
                model_key="" if body.get("model","auto")=="auto" else str(body.get("model",""))
                res=embeddings.embed(body.get("input"),key=model_key,use_gguf=bool(body.get("use_gguf",True)))
                data=[dict(object="embedding",embedding=v,index=i) for i,v in enumerate(res["vectors"])]
                return self.response(dict(object="list",data=data,model=res["model"],backend=res["backend"],
                    usage=dict(prompt_tokens=len(data),total_tokens=len(data))))
            except ValueError as exc:
                return self.fail(str(exc)[:160],400)
            except (OSError,subprocess.SubprocessError):
                record_error("embeddings","Embeddings runtime unavailable")
                return self.fail("Embeddings runtime unavailable",503,"server_error")
        if self.path=="/v1/rerank":
            try:
                model_key="" if body.get("model","auto")=="auto" else str(body.get("model",""))
                res=embeddings.rerank(body.get("query",""),body.get("documents"),top_n=body.get("top_n",5),
                                      key=model_key,use_gguf=bool(body.get("use_gguf",True)))
                return self.response(res)
            except ValueError as exc:
                return self.fail(str(exc)[:160],400)
            except (OSError,subprocess.SubprocessError):
                record_error("rerank","Rerank runtime unavailable")
                return self.fail("Rerank runtime unavailable",503,"server_error")
        if self.path=="/v1/collections/search":
            try:
                res=knowledge.dispatch(dict(action="search",id=body.get("collection",""),query=body.get("query",""),
                                            limit=body.get("limit",5),semantic=bool(body.get("semantic",False)),
                                            graph=bool(body.get("graph",True))))
                return self.response(res)
            except ValueError as exc:
                return self.fail(str(exc)[:160],400)
            except OSError:
                record_error("knowledge","Collection unavailable")
                return self.fail("Collection unavailable",503,"server_error")
        started=False
        try:
            req=parse(body)
            if not getattr(self,"_local_master",False):req["useMemory"]=False
            warm=getattr(self.server,"warm",None)
            if warm is not None:req["_warm"]=warm
            header=dict(id="chatcmpl-"+secrets.token_hex(10),created=int(time.time()),model=body.get("model","auto"))
            def chunk(delta,finish=None):
                self.event(dict(header,object="chat.completion.chunk",choices=[dict(index=0,delta=delta,finish_reason=finish)]))
            def piece(text):
                nonlocal started
                if not started:
                    self.send_response(200)
                    self.send_header("Content-Type","text/event-stream")
                    self.send_header("Cache-Control","no-store")
                    self.end_headers()
                    started=True
                    chunk(dict(role="assistant"))
                chunk(dict(content=text))
            stream=body.get("stream",False)
            self.connection.settimeout(360)
            if req.get("_council"):
                last_user=next((m["content"] for m in reversed(req["messages"]) if m.get("role")=="user"),"")
                c_res=council.run_council(dict(prompt=last_user,mode=body.get("council_mode","judge"),limit=req["limit"],_warm=warm),
                                          lambda _:None,piece if stream else None)
                reply=dict(text=c_res["final"],finish_reason="stop")
            else:
                reply=conversation.reply(req,lambda _:None,piece if stream else None)
            tool_calls=reply.get("tool_calls")
            finish=reply.get("finish_reason") or ("tool_calls" if tool_calls else "stop")
            if stream:
                if not started:
                    self.send_response(200)
                    self.send_header("Content-Type","text/event-stream")
                    self.send_header("Cache-Control","no-store")
                    self.end_headers()
                    started=True
                    chunk(dict(role="assistant"))
                    if reply.get("text"):chunk(dict(content=reply["text"]))
                if tool_calls:
                    delta_tcs=[dict(tc,index=i) for i,tc in enumerate(tool_calls)]
                    chunk(dict(tool_calls=delta_tcs))
                chunk({},finish)
                self.event("[DONE]")
            else:
                msg=dict(role="assistant",content=reply.get("text") or (None if tool_calls else ""))
                if tool_calls:msg["tool_calls"]=tool_calls
                self.response(dict(header,object="chat.completion",choices=[dict(index=0,finish_reason=finish,message=msg)]))
        except (BrokenPipeError,ConnectionResetError):
            return
        except TimeoutError:
            msg="Local model request timed out"
            record_error("timeout",msg)
            try:
                if started:
                    self.event({"error":{"message":msg}})
                    self.event("[DONE]")
                else:self.fail(msg,504,"server_error")
            except OSError:return
        except (ValueError,TypeError,KeyError,RecursionError,OSError,subprocess.SubprocessError) as exc:
            is_user=isinstance(exc,ValueError) and not isinstance(exc,(UnicodeError,json.JSONDecodeError))
            msg=str(exc)[:160] if is_user else "Invalid request or unavailable runtime"
            code=400 if is_user or isinstance(exc,(UnicodeError,json.JSONDecodeError,TypeError,KeyError,RecursionError)) else 503
            kind="invalid_request_error" if code==400 else "server_error"
            record_error(type(exc).__name__,msg)
            try:
                if started:
                    self.event({"error":{"message":msg}})
                    self.event("[DONE]")
                else:self.fail(msg,code,kind)
            except OSError:return

class LocalServer(HTTPServer):
    def handle_error(self,*_):pass

def _bind(preferred,serve_peers=False):
    bind_host="0.0.0.0" if serve_peers else "127.0.0.1"
    if preferred:
        try:
            return LocalServer((bind_host,preferred),Handler)
        except OSError:
            pass
    return LocalServer((bind_host,0),Handler)

def serve():
    os.umask(0o077)
    root=files()
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    if root.stat().st_mode&0o077:raise ValueError("API directory must be private")
    with (root/"service.lock").open("a") as f:
        fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        key=root/"key"
        if not key.exists():
            with key.open("x") as s:s.write(secrets.token_hex(32))
        if key.is_symlink() or key.stat().st_mode&0o077:raise ValueError("API key must be private")
        secret=key.read_text()
        if not re.fullmatch("[a-f0-9]{64}",secret):raise ValueError("Invalid local key")
        warm=inference.WarmPool(idle_seconds=WARM_IDLE_SECONDS)
        serve_peers=fleet.serving() and catalog.state_dir()!=catalog.CACHE
        preferred=0 if catalog.state_dir()==catalog.CACHE else vitals.preferences()["apiPort"]
        with _bind(preferred,serve_peers=serve_peers) as server:
            server.token=secret
            server.warm=warm
            server.serve_peers=serve_peers
            server.timeout=.4
            (root/"stop").unlink(missing_ok=True)
            (root/"yield").unlink(missing_ok=True)
            ctx=vitals.preferences()["context"]
            local_models=[dict(id="smart",name="Scout Smart Router",ctx=ctx),
                          dict(id="council",name="Scout Council",ctx=ctx)]+[
                          dict(id=m.key,name=m.title,ctx=ctx)
                          for m in inventory.discover().values()
                          if m.complete and m.kind in routing.TEXT and m.fmt in ("GGUF","OpenVINO")]
            catalog.save(root/"endpoint.json",dict(port=server.server_port,models=local_models))
            try:
                while not (root/"stop").exists():
                    server.handle_request()
                    if (root/"yield").exists():
                        warm.close()
                        (root/"yield").unlink(missing_ok=True)
                    else:
                        warm.close_expired()
            finally:
                warm.close()
                (root/"endpoint.json").unlink(missing_ok=True)
                (root/"stop").unlink(missing_ok=True)
                (root/"yield").unlink(missing_ok=True)
if __name__=="__main__":serve()
