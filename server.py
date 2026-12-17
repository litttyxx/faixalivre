import hmac
import json, os, re, secrets, shutil, subprocess, tempfile, threading, time, zipfile
from pathlib import Path
from urllib.parse import urlsplit,parse_qs,quote
from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler

origin='https://faixalivre.hardyhero128.chatgpt.site'
key=os.environ['ONDA_KEY']
if len(key)<24: raise ValueError('Use uma chave aleatória de pelo menos 24 caracteres')
jobs={}
slot=threading.Lock()

def authorized(header):
    token=header.removeprefix('Bearer ')
    if token==header: return False
    if secrets.compare_digest(token.encode(),key.encode()): return True
    ts,_,sig=token.partition('.')
    if not re.fullmatch('[0-9]{10}',ts) or not 0<int(ts)-time.time()<=7320: return False
    return secrets.compare_digest(sig.encode(),hmac.digest(key.encode(),ts.encode(),'sha256').hex().encode())

def target(url,playlist):
    u=urlsplit(url)
    if u.scheme!='https' or u.netloc not in ('www.youtube.com','youtube.com','music.youtube.com','m.youtube.com','youtu.be'):
        raise ValueError()
    q=parse_qs(u.query)
    if playlist:
        code=q.get('list',[''])[0]
        if not re.fullmatch('[A-Za-z0-9_-]{2,100}',code): raise ValueError()
        return 'https://www.youtube.com/playlist?list='+code
    code=u.path[1:] if u.netloc=='youtu.be' else q.get('v',[''])[0]
    if u.path.startswith(('/shorts/','/live/','/embed/')): code=u.path.split('/')[2]
    if not re.fullmatch('[A-Za-z0-9_-]{11}',code): raise ValueError()
    return 'https://www.youtube.com/watch?v='+code

def package(folder,ext,playlist):
    files=sorted(folder.glob('*.'+ext))
    if not files or (not playlist and len(files)!=1): raise ValueError()
    if not playlist: return files[0]
    out=folder/'FaixaLivre.zip'
    with zipfile.ZipFile(out,'w') as archive:
        for f in files: archive.write(f,f.name)
    return out

def run(j,url,playlist,fmt):
    d=Path(tempfile.mkdtemp())
    state=jobs[j]
    ext='mp3'
    opts=['-f','ba/b','-x','--audio-format','mp3','--audio-quality',fmt[1:]+'K','--embed-metadata']
    try:
        args=['yt-dlp','--ignore-config','--js-runtimes','node','--no-simulate','--newline','--progress',
              '--progress-template','download:P%(progress._percent_str)s','--print','before_dl:M%(id)s %(duration_string)s %(title)s',
              '--extractor-retries','1','--sleep-requests','1','--sleep-interval','3','--max-sleep-interval','5','--windows-filenames','--abort-on-error','--socket-timeout','20','--yes-playlist' if playlist else '--no-playlist',
              '-o','%(autonumber)04d - %(title).100B [%(id)s].%(ext)s',*opts,'--',url]
        with subprocess.Popen(args,cwd=d,env={'PATH':os.environ['PATH'],'HOME':str(d),'LANG':'C.UTF-8'},stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True) as proc:
            blocked=set()
            for line in proc.stdout:
                if 'HTTP Error 429' in line or 'HTTP Error 403' in line or 'not a bot' in line:
                    blocked.add('429' if 'HTTP Error 429' in line else '403' if 'HTTP Error 403' in line else 'login')
                if line.startswith('ERROR:'): print(line.strip(),flush=True)
                m=re.match(r'M([\w-]{11}) (\S+) (.+)',line)
                if m: state.update(video=m[1],duration=m[2],title=m[3],message='Baixando…',percent=None)
                p=re.match(r'P\s*([\d.]+)%',line)
                if p: state.update(percent=float(p[1]),message='Processando item…')
            if proc.wait():
                if blocked:
                    codes=', '.join(sorted(blocked))
                    print('YouTube: '+codes,flush=True)
                    state.update(error=True,message=f'O YouTube recusou o acesso ({codes}). Nenhum arquivo foi gerado. Tente novamente mais tarde.')
                    return
                raise ValueError()
        state.update(message='Preparando arquivo…',percent=None)
        path=package(d,ext,playlist)
        state.update(path=path,ready=True,message='Pronto')
    except Exception:
        state.update(error=True,message='Falha no processamento. Confira a disponibilidade dos itens e o espaço no servidor.')
    finally:
        slot.release()
        time.sleep(1800)
        jobs.pop(j,None)
        shutil.rmtree(d,ignore_errors=True)

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def end_headers(self):
        self.send_header('Access-Control-Allow-Origin',origin)
        self.send_header('Access-Control-Allow-Headers','Authorization, Content-Type')
        self.send_header('Access-Control-Allow-Methods','POST, GET, OPTIONS')
        self.send_header('Cache-Control','no-store')
        super().end_headers()
    def do_OPTIONS(self):
        self.send_response(204)
        self.end_headers()
    def reply(self,data,code=200):
        self.send_response(code)
        self.send_header('Content-Type','application/json')
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())
    def auth(self):
        return authorized(self.headers.get('Authorization',''))
    def do_POST(self):
        if self.path!='/start' or not self.auth(): return self.reply({},403)
        try:
            n=int(self.headers.get('Content-Length',0))
            if not 0<n<=8192: raise ValueError()
            data=json.loads(self.rfile.read(n))
            fmt=data['format']
            playlist=data['list']
            if type(playlist)!=bool or fmt not in ('a128','a192','a320'): raise ValueError()
            url=target(data['url'],playlist)
        except (ValueError,TypeError,KeyError,AttributeError): return self.reply({},400)
        if not slot.acquire(False): return self.reply({},429)
        j=secrets.token_hex(24)
        jobs[j]=dict(message='Lendo informações…')
        threading.Thread(target=run,args=(j,url,playlist,fmt),daemon=True).start()
        self.reply(dict(id=j))
    def do_GET(self):
        if self.path=='/': return self.reply({'service':'FaixaLivre'})
        route,_,j=self.path.rpartition('/')
        state=jobs.get(j,{}).copy()
        if route=='/job' and self.auth() and state:
            state.pop('path',None)
            return self.reply(state)
        if route!='/file' or not state.get('ready'): return self.reply({},404)
        path=state['path']
        with path.open('rb') as f:
            self.send_response(200)
            self.send_header('Content-Type','application/octet-stream')
            name=path.name if path.suffix=='.zip' else re.sub(r'^\d+ - ','',path.name)
            self.send_header('Content-Disposition',f"""attachment; filename="FaixaLivre{path.suffix}"; filename*=UTF-8''{quote(name)}""")
            self.send_header('Content-Length',str(os.fstat(f.fileno()).st_size))
            self.end_headers()
            shutil.copyfileobj(f,self.wfile)

if __name__=='__main__':
    import importlib.metadata as meta
    print('FaixaLivre yt-dlp='+meta.version('yt-dlp')+' ejs='+meta.version('yt-dlp-ejs')+' node='+subprocess.check_output(['node','-v'],text=True).strip(),flush=True)
    ThreadingHTTPServer(('0.0.0.0',int(os.getenv('PORT','10000'))),Handler).serve_forever()
