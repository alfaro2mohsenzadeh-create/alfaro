#!/usr/bin/env python3
"""Private loopback-only voice studio. Run using existing pilot venv."""
import base64, binascii, hmac, io, json, os, secrets, subprocess, tempfile, threading, wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
import numpy as np
import soundfile as sf

ROOT=Path.home()/"alfaro-voice-pilot-v02"
CLI=ROOT/"venv/bin/pocket-tts"
CFG="hf://mehdi-hf/pocket-tts-farsi/farsi.yaml@3c59d06b3177b21c5cd0df9e9e3e899f4d361c1c"
PORT=8765
HOSTS={f"127.0.0.1:{PORT}", f"localhost:{PORT}", "alfaro.cam"}
PUBLIC_HOST="alfaro.cam"
PUBLIC_BASE="/voice-studio"
TOKEN=secrets.token_urlsafe(24)
LOCK=threading.Lock()
MAX_BODY=5*1024*1024
HTML=r"""<!doctype html><html lang="fa" dir="rtl"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>استودیو خصوصی آلفارو ۰.۳</title>
<style>
*{box-sizing:border-box}body{background:#0d1221;color:#f4efff;font:16px/1.8 Tahoma,sans-serif;margin:0}main{max-width:620px;margin:auto;padding:20px}section{background:#1a2237;border:1px solid #394563;border-radius:20px;padding:17px;margin:12px 0}h1{font-size:23px}h2{font-size:18px;margin:0}label{display:block;margin:10px 0 4px}input:not([type=checkbox]),textarea{display:block;width:100%;padding:12px;color:white;background:#0e1526;border:1px solid #53607c;border-radius:10px;font:inherit}textarea{min-height:100px}button,a{display:inline-block;background:#7756cb;color:white;border:0;border-radius:10px;padding:12px;margin:5px 0;font:inherit;text-decoration:none}button:disabled{opacity:.45}audio{width:100%}small{color:#bec6dd}#status{overflow-wrap:anywhere;color:#bcebdc} [hidden]{display:none!important}
</style><main><h1>🎙 استودیو خصوصی آلفارو ۰.۳</h1><small>تولید گفتار مصنوعی با نمونه صدای مجاز · اتصال خصوصی</small>
<section><label for="key">کلید موقت نشست (از ترمینال خودتان)</label><input id="key" type="password" autocomplete="off" autocapitalize="off" spellcheck="false"><label><input id="consent" type="checkbox"> نمونه، صدای خودم است یا اجازه استفاده از آن را دارم.</label></section>
<section><h2>۱. نمونه صدا</h2><small>نمونه واضح ۳ تا ۶۰ ثانیه؛ ترجیحاً ۱۰ تا ۲۰ ثانیه بدون موسیقی.</small><label for="file">انتخاب فایل از گوشی</label><input id="file" type="file" accept="audio/*,.m4a,.wav,.mp3,.webm"><button id="record">ضبط</button> <button id="stop" disabled>توقف</button> <button id="clear">حذف نمونه</button><audio id="reference" controls hidden></audio></section>
<section><h2>۲. جمله جدید</h2><textarea id="text" maxlength="300" placeholder="سلام، این اولین آزمایش صدای من در آلفارو است."></textarea><button id="generate">تولید صدای مصنوعی</button><p id="status" role="status">نمونه صوتی و متن را وارد کنید.</p></section>
<section id="result" hidden><h2>۳. خروجی مصنوعی</h2><audio id="output" controls></audio><a id="save" download="alfaro-synthetic.wav">ذخیره WAV</a> <button id="erase">حذف خروجی</button></section>
<small>نمونه و خروجی در پوشه موقت خصوصی موتور پردازش و پس از درخواست حذف می‌شوند. فایل ذخیره‌شده روی گوشی با حذف این صفحه پاک نمی‌شود. این نسخه به سایت عمومی متصل نیست.</small></main>
<script>
'use strict';
const $=id=>document.getElementById(id),status=t=>$('status').textContent=t;
let sample=null,refURL=null,outURL=null,rec=null,stream=null,parts=[],timer=null,epoch=0,busy=false,request=null,ac=null;
function stopTracks(){if(stream){stream.getTracks().forEach(t=>t.stop());stream=null}clearTimeout(timer)}
function clearOutput(){const a=$('output');a.pause();a.removeAttribute('src');a.load();if(outURL)URL.revokeObjectURL(outURL);outURL=null;$('save').removeAttribute('href');$('result').hidden=true}
function clearSample(){epoch++;const old=rec;rec=null;if(old&&old.state!=='inactive')try{old.stop()}catch{}stopTracks();parts=[];sample=null;$('file').value='';const a=$('reference');a.pause();a.removeAttribute('src');a.load();if(refURL)URL.revokeObjectURL(refURL);refURL=null;a.hidden=true;$('record').disabled=false;$('stop').disabled=true}
function showSample(b){clearSample();sample=b;refURL=URL.createObjectURL(b);$('reference').src=refURL;$('reference').hidden=false;status('نمونه آماده است.')}
$('file').onchange=()=>{const f=$('file').files[0];if(!f)return;if(!$('consent').checked||f.size>20*1024*1024){clearSample();status('رضایت لازم است؛ حجم حداکثر ۲۰ مگابایت.');return}showSample(f)};
$('record').onclick=async()=>{if(!$('consent').checked){status('رضایت را تأیید کنید.');return}if(!navigator.mediaDevices?.getUserMedia||typeof MediaRecorder==='undefined'){status('ضبط در این مرورگر ممکن نیست؛ فایل ذخیره شده را انتخاب کنید.');return}clearSample();const e=++epoch;$('record').disabled=true;try{const s=await navigator.mediaDevices.getUserMedia({audio:true});if(e!==epoch){s.getTracks().forEach(t=>t.stop());return}stream=s;const r=new MediaRecorder(s);rec=r;parts=[];r.ondataavailable=x=>{if(e===epoch&&x.data.size)parts.push(x.data)};r.onerror=()=>{clearSample();status('خطا در ضبط')};r.onstop=()=>{if(e!==epoch)return;const b=new Blob(parts,{type:r.mimeType||'audio/mp4'});showSample(b)};r.start();$('stop').disabled=false;timer=setTimeout(()=>{if(r.state!=='inactive')r.stop()},60000);status('در حال ضبط…')}catch{clearSample();status('میکروفون در دسترس نیست.')}};
$('stop').onclick=()=>{if(rec&&rec.state!=='inactive')rec.stop()};
$('clear').onclick=()=>{clearSample();status('نمونه حذف شد.')};$('erase').onclick=clearOutput;
$('consent').onchange=()=>{if(!$('consent').checked){if(request)request.abort();clearSample();clearOutput()}};
async function toWav(blob){
  const Audio=window.AudioContext||window.webkitAudioContext;
  if(!Audio)throw Error('مرورگر تبدیل صوت را پشتیبانی نمی‌کند.');
  ac=new Audio();
  let b;
  try{b=await ac.decodeAudioData(await blob.arrayBuffer())}finally{await ac.close();ac=null}
  if(b.duration<3||b.duration>60.05)throw Error('مدت نمونه باید ۳ تا ۶۰ ثانیه باشد.');
  const n=Math.min(1440000,Math.floor(b.duration*24000));
  const off=new OfflineAudioContext(1,n,24000),src=off.createBufferSource();src.buffer=b;src.connect(off.destination);src.start();
  const mono=(await off.startRendering()).getChannelData(0),buf=new ArrayBuffer(44+2*n),v=new DataView(buf);
  const str=(p,s)=>{for(let i=0;i<s.length;i++)v.setUint8(p+i,s.charCodeAt(i))};
  str(0,'RIFF');v.setUint32(4,36+2*n,true);str(8,'WAVE');str(12,'fmt ');v.setUint32(16,16,true);v.setUint16(20,1,true);v.setUint16(22,1,true);v.setUint32(24,24000,true);v.setUint32(28,48000,true);v.setUint16(32,2,true);v.setUint16(34,16,true);str(36,'data');v.setUint32(40,n*2,true);
  for(let i=0;i<n;i++){const x=Math.max(-1,Math.min(1,mono[i]));v.setInt16(44+2*i,x<0?x*32768:x*32767,true)}
  const a=new Uint8Array(buf);let s='';for(let i=0;i<a.length;i+=8192)s+=String.fromCharCode(...a.subarray(i,i+8192));return btoa(s);
}
$('generate').onclick=async()=>{if(busy)return;const t=$('text').value.trim(),k=$('key').value.trim(),b=sample;if(!k||!t||!b||!$('consent').checked){status('کلید موقت، نمونه مجاز و متن لازم است.');return}busy=true;$('generate').disabled=true;clearOutput();request=new AbortController();try{status('آماده‌سازی نمونه…');const wav=await toWav(b);if(request.signal.aborted||!$('consent').checked)throw Error('درخواست لغو شد.');status('موتور در حال تولید گفتار است…');const r=await fetch(location.pathname.replace(/\/$/,'')+'/generate',{method:'POST',headers:{'Content-Type':'application/json','X-Studio-Key':k},body:JSON.stringify({text:t,wav,consent:true}),signal:request.signal,cache:'no-store'});if(!r.ok)throw Error((await r.json()).error||'خطای موتور');const audio=await r.blob();if(request.signal.aborted)throw Error('درخواست لغو شد.');outURL=URL.createObjectURL(audio);$('output').src=outURL;$('save').href=outURL;$('result').hidden=false;status('صدای مصنوعی آماده پخش است.')}catch(e){status(e.name==='AbortError'?'درخواست لغو شد.':String(e.message||'خطا'))}finally{request=null;busy=false;$('generate').disabled=false}};
addEventListener('pagehide',()=>{if(request)request.abort();clearSample();clearOutput();$('key').value='';$('text').value='';$('consent').checked=false});
</script></html>"""

class Handler(BaseHTTPRequestHandler):
    server_version="VoiceStudio"
    sys_version=""
    def setup(self):
        super().setup()
        self.connection.settimeout(30)
    def log_message(self,*args):
        pass
    def send_data(self,status,data,content_type):
        self.send_response(status)
        self.send_header("Content-Type",content_type)
        self.send_header("Content-Length",str(len(data)))
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Content-Security-Policy","default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; media-src blob:; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        self.send_header("Connection","close")
        self.end_headers()
        try: self.wfile.write(data)
        except (BrokenPipeError,ConnectionResetError): pass
    def error(self,code,msg):
        self.send_data(code,json.dumps({"error":msg},ensure_ascii=False).encode(),"application/json; charset=utf-8")
    def do_GET(self):
        host=self.headers.get("Host","")
        expected=PUBLIC_BASE+"/" if host==PUBLIC_HOST else "/"
        # Ignore query parameters on the page only; the POST gate is unchanged.
        if host not in HOSTS or self.path.partition("?")[0]!=expected:
            return self.error(404,"Not found")
        self.send_data(200,HTML.encode(),"text/html; charset=utf-8")
    def do_POST(self):
        host=self.headers.get("Host","")
        expected=PUBLIC_BASE+"/generate" if host==PUBLIC_HOST else "/generate"
        origin=("https://" if host==PUBLIC_HOST else "http://")+host
        if host not in HOSTS or self.path!=expected or self.headers.get("Origin")!=origin:
            return self.error(403,"درخواست غیرمجاز")
        if not hmac.compare_digest(self.headers.get("X-Studio-Key","").encode(),TOKEN.encode()):
            return self.error(403,"کلید موقت صحیح نیست.")
        if not LOCK.acquire(blocking=False):
            return self.error(429,"موتور مشغول درخواست دیگری است.")
        try:
            if self.headers.get("Content-Type")!="application/json" or self.headers.get("Transfer-Encoding"):
                return self.error(400,"قالب درخواست نامعتبر است.")
            try:
                n=int(self.headers.get("Content-Length","0"))
                if not 0<n<=MAX_BODY: raise ValueError()
                d=json.loads(self.rfile.read(n))
                t=d["text"].strip()
                if d["consent"] is not True or not 0<len(t)<=300 or "\x00" in t: raise ValueError()
                raw=base64.b64decode(d["wav"],validate=True)
                with wave.open(io.BytesIO(raw),"rb") as w:
                    frames=w.getnframes()
                    if (w.getnchannels(),w.getsampwidth(),w.getframerate())!=(1,2,24000) or not 72000<=frames<=1440000: raise ValueError()
                    pcm=w.readframes(frames)
                    if len(pcm)!=frames*2: raise ValueError()
                if np.max(np.abs(np.frombuffer(pcm,dtype="<i2").astype(np.int32)))<100: raise ValueError()
            except (ValueError,KeyError,TypeError,AttributeError,EOFError,wave.Error,binascii.Error,TimeoutError):
                return self.error(400,"نمونه WAV یا متن معتبر نیست.")
            with tempfile.TemporaryDirectory(prefix="studio-",dir=ROOT) as tmp:
                ref=Path(tmp)/"reference.wav"
                out=Path(tmp)/"synthetic.wav"
                with wave.open(str(ref),"wb") as w:
                    w.setparams((1,2,24000,0,"NONE","not compressed"));w.writeframes(pcm)
                env=dict(os.environ,HF_HOME=str(ROOT/"hf-cache"),HF_HUB_OFFLINE="1",HF_HUB_DISABLE_TELEMETRY="1",OMP_NUM_THREADS="2",MKL_NUM_THREADS="2",OPENBLAS_NUM_THREADS="2")
                for k in ("HF_TOKEN","HUGGING_FACE_HUB_TOKEN","OPENAI_API_KEY","OPENROUTER_API_KEY"):env.pop(k,None)
                try:
                    subprocess.run([str(CLI),"generate","--config",CFG,"--voice",str(ref),"--text",t,"--temperature","0.3","--eos-threshold","-2","--frames-after-eos","0","--output-path",str(out)],cwd=ROOT,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=240,check=True)
                    if not out.is_file() or out.stat().st_size>12*1024*1024: raise ValueError()
                    info=sf.info(out)
                    if info.format!="WAV" or not .3<=info.duration<=120: raise ValueError()
                    x,sr=sf.read(out,dtype="float32")
                    if not x.size or not np.isfinite(x).all() or float(np.sqrt(np.mean(x*x)))<=.0001:raise ValueError()
                    audio=out.read_bytes()
                except (OSError,subprocess.SubprocessError,ValueError,RuntimeError):
                    return self.error(500,"موتور خروجی معتبر تولید نکرد. نمونه کوتاه‌تر را امتحان کنید.")
            self.send_data(200,audio,"audio/wav")
        finally:
            LOCK.release()

if __name__=="__main__":
    os.umask(0o077)
    if os.getuid()==0 or not (ROOT/"smoke.ok").is_file() or not CLI.is_file():
        raise SystemExit("STOP: successful non-root V0.2 installation required")
    server=ThreadingHTTPServer(("127.0.0.1",PORT),Handler)
    print("PRIVATE_STUDIO_READY",flush=True)
    print(f"URL=http://127.0.0.1:{PORT}/",flush=True)
    print("SESSION_KEY="+TOKEN,flush=True)
    print("HTTPS route requires separately configured authenticated reverse proxy.",flush=True)
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: server.server_close()
