#!/usr/bin/env python3
"""Owner-operated bounded Caddy route install. No core application changes."""
import copy, getpass, json, os, re, shutil, stat, subprocess, tempfile
from pathlib import Path

CONF=Path("/etc/caddy/Caddyfile")
HOST="alfaro.cam"
PREFIX="/voice-studio/"
BACKEND="127.0.0.1:8765"
MARK="alfaro_voice_studio_private_v031"
def require(ok,msg):
    if not ok: raise RuntimeError(msg)
def run(args,data=None):
    r=subprocess.run(args,input=data,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=60)
    if r.returncode: raise RuntimeError("Command failed: "+args[0]+" "+(args[1] if len(args)>1 else ""))
    return r.stdout
def adapt(p):
    return json.loads(run(["caddy","adapt","--adapter","caddyfile","--config",str(p)]))
def probe(path,auth=None,post=False):
    a=["curl","--silent","--show-error","--max-time","15","--resolve",HOST+":443:127.0.0.1","--output","/dev/null","--write-out","%{http_code}"]
    data=None
    if auth is not None:
        a+=["--config","-"];data=('user = "voiceowner:'+auth+'"\n').encode()
    if post:a+=["-X","POST","-H","Origin: https://"+HOST,"-H","Content-Type: application/json","--data","{}"]
    return int(run(a+["https://"+HOST+path],data))
def exact_match(x):
    return x.get("match")==[{"host":[HOST],"path":[PREFIX+"*"]}]
def strip_new(x,found):
    if isinstance(x,list):
        out=[]
        for a in x:
            if isinstance(a,dict) and exact_match(a):
                s=json.dumps(a)
                if BACKEND in s and '"authentication"' in s and '"reverse_proxy"' in s:
                    found.append(a);continue
            out.append(strip_new(a,found))
        return out
    if isinstance(x,dict): return {k:strip_new(v,found) for k,v in x.items()}
    return x
def normalize(x):
    if isinstance(x,list):
        out=[];groups={}
        for a in x:
            b=normalize(a)
            if isinstance(b,dict) and isinstance(b.get("group"),str):
                g=b["group"];b["group"]=groups.setdefault(g,str(len(groups)))
            out.append(b)
        return out
    if isinstance(x,dict): return {k:normalize(v) for k,v in x.items()}
    return x
def canonical_candidate(x,temp):
    # Caddy automatically hides the Caddyfile it adapted. Translate ONLY
    # the exact temporary filename in file_server.hide, not other values.
    if isinstance(x,list): return [canonical_candidate(v,temp) for v in x]
    if not isinstance(x,dict): return x
    y={k:canonical_candidate(v,temp) for k,v in x.items()}
    if y.get("handler")=="file_server" and isinstance(y.get("hide"),list):
        exact={str(temp):str(CONF),temp.name:CONF.name}
        y["hide"]=[exact.get(v,v) if isinstance(v,str) else v for v in y["hide"]]
    return y
def main():
    os.umask(0o077)
    require(os.geteuid()==0,"Run with sudo")
    require(CONF.is_file() and not CONF.is_symlink(),"Unexpected Caddyfile")
    st=CONF.stat();require(st.st_uid==0,"Unexpected Caddyfile owner")
    old=CONF.read_bytes();s=old.decode()
    require(MARK not in s and PREFIX not in s,"Route already exists or needs review")
    require(run(["systemctl","is-active","caddy"]).strip()==b"active","Caddy inactive")
    require(run(["curl","-fsS","--max-time","10","-H","Host: "+HOST,"http://"+BACKEND+PREFIX]).find(b"0.3")>=0 or run(["curl","-fsS","--max-time","10","-H","Host: "+HOST,"http://"+BACKEND+PREFIX]).find(b"\xd8")>=0,"Studio not ready")
    baseline=adapt(CONF)
    require(BACKEND not in json.dumps(baseline),"Backend already configured")
    # Match exactly one conventional top-level site header, not a nested matcher.
    hits=[m for m in re.finditer(r"(?m)^[^\s#{}][^{}\r\n]*\{\s*$",s) if HOST in re.split(r"[\s,]+",m.group().split("{")[0].strip())]
    require(len(hits)==1,"Unexpected site block; no change")
    # The current active configuration must match the disk config.
    active=json.loads(run(["curl","-fsS","--max-time","5","http://127.0.0.1:2019/config/"]))
    require(normalize(active)==normalize(baseline),"Active and disk config differ; no change")
    before={p:probe(p) for p in ("/","/v5-test/")}
    require(all(200<=v<500 for v in before.values()),"Existing site health check failed")
    ver=run(["caddy","version"]).decode()
    m=re.search(r"v?2\.(\d+)",ver);require(m is not None,"Unknown Caddy version")
    modern=int(m.group(1))>=8
    auth="basic_auth" if modern else "basicauth"
    skip="log_skip" if modern else "skip_log"
    pwd=getpass.getpass("Choose NEW studio password (16-64 letters/digits/_/-): ")
    require(re.fullmatch(r"[A-Za-z0-9_-]{16,64}",pwd) is not None,"Password format rejected")
    require(pwd==getpass.getpass("Repeat password: "),"Passwords differ")
    hashed=run(["caddy","hash-password"],(pwd+"\n").encode()).decode().strip()
    require(re.fullmatch(r"[A-Za-z0-9.$/+_=,-]{20,300}",hashed) is not None,"Unexpected password hash")
    block=f"""
    # {MARK}
    @{MARK} {{
        host {HOST}
        path {PREFIX}*
    }}
    route @{MARK} {{
        {skip}
        {auth} {{
            voiceowner {hashed}
        }}
        reverse_proxy {BACKEND} {{
            header_up -Authorization
            header_up -Cookie
        }}
    }}
"""
    pos=hits[0].end()
    candidate=s[:pos]+block+s[pos:]
    fd,name=tempfile.mkstemp(prefix=".voice-studio-",dir=CONF.parent)
    os.close(fd);p=Path(name)
    changed=False;backup=None
    try:
        p.write_text(candidate);os.chown(p,st.st_uid,st.st_gid);os.chmod(p,0o600)
        proposed=canonical_candidate(adapt(p),p);found=[]
        remaining=strip_new(copy.deepcopy(proposed),found)
        require(len(found)==1,"Cannot isolate exactly one new route")
        if normalize(remaining)!=normalize(baseline):
            def differences(a,b,path="$"):
                if type(a)!=type(b): yield path+" TYPE";return
                if isinstance(a,dict):
                    for k in sorted(a.keys()^b.keys()): yield path+"."+k+" FIELD"
                    for k in sorted(a.keys()&b.keys()): yield from differences(a[k],b[k],path+"."+k)
                elif isinstance(a,list):
                    if len(a)!=len(b): yield path+" LENGTH "+str(len(a))+" -> "+str(len(b))
                    for i,(x,y) in enumerate(zip(a,b)): yield from differences(x,y,path+"["+str(i)+"]")
                elif a!=b: yield path+" VALUE_CHANGED"
            for d in list(differences(normalize(baseline),normalize(remaining)))[:12]: print("CONFIG_DIFF",d)
            raise RuntimeError("Existing routes would change; STOP")
        run(["caddy","validate","--adapter","caddyfile","--config",str(p)])
        print("CADDY_CANDIDATE_VALID; EXISTING_ROUTES_UNCHANGED",flush=True)
        require(CONF.read_bytes()==old,"Caddyfile changed during preflight")
        require(input("Type APPLY to activate only this route: ").strip()=="APPLY","Not approved")
        backup=Path(tempfile.mkdtemp(prefix="alfaro-voice-caddy-",dir="/var/backups"))/"Caddyfile"
        shutil.copy2(CONF,backup);os.chmod(backup,0o600)
        require(CONF.read_bytes()==old,"Concurrent config change; STOP")
        # Re-adapt at the actual filename BEFORE reloading. No hide
        # normalization is permitted in this final verification.
        current=json.loads(run(["curl","-fsS","--max-time","5","http://127.0.0.1:2019/config/"]))
        require(normalize(current)==normalize(active),"Active config changed during preflight")
        os.replace(p,CONF);changed=True
        final=adapt(CONF);found_final=[]
        require(normalize(final)==normalize(proposed),"Final config differs from validated candidate")
        remaining_final=strip_new(copy.deepcopy(final),found_final)
        require(len(found_final)==1 and normalize(remaining_final)==normalize(baseline),"Final existing routes differ; rollback")
        run(["caddy","validate","--adapter","caddyfile","--config",str(CONF)])
        os.chmod(CONF,stat.S_IMODE(st.st_mode))
        run(["caddy","reload","--adapter","caddyfile","--config",str(CONF)])
        loaded=json.loads(run(["curl","-fsS","--max-time","5","http://127.0.0.1:2019/config/"]))
        require(normalize(loaded)==normalize(final),"Loaded config differs; rollback")
        require(probe(PREFIX)==401,"Missing authentication gate")
        require(probe(PREFIX,pwd)==200,"Authenticated page failed")
        require(probe(PREFIX+"generate",pwd,True)==403,"Missing engine session-key gate")
        require(all(probe(k)==v for k,v in before.items()),"Existing site response changed")
        print("VOICE_HTTPS_PASS")
        print("BACKUP="+str(backup))
        print("URL=https://"+HOST+PREFIX)
        print("USERNAME=voiceowner")
    except BaseException:
        if changed:
            fd,n=tempfile.mkstemp(prefix=".voice-rollback-",dir=CONF.parent);os.close(fd);restore=Path(n)
            restore.write_bytes(old);os.chown(restore,st.st_uid,st.st_gid);os.chmod(restore,stat.S_IMODE(st.st_mode))
            os.replace(restore,CONF)
            try:
                run(["caddy","reload","--adapter","caddyfile","--config",str(CONF)])
                print("CADDY_ROLLBACK_OK")
            except Exception:
                print("CADDY_ROLLBACK_RELOAD_FAILED; BACKUP="+str(backup))
        raise
    finally:
        p.unlink(missing_ok=True)
if __name__=="__main__":
    try:main()
    except Exception as e:raise SystemExit("STOP: "+str(e))
