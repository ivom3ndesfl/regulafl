"""Iniciador local. Requer Python 3.10+."""
import operations, protected_config
import portal, questor, clicksign, payments, socket, sys
import os, json, re, ssl, sqlite3, smtplib, threading, webbrowser
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from email.message import EmailMessage
from urllib.request import Request, urlopen
from urllib.error import HTTPError
ROOT = Path(__file__).resolve().parent
HOST = '127.0.0.1:8765'
URL = 'http://' + HOST
cfg = protected_config.read(ROOT/'config.json',{})
def val(k):
    return os.environ.get(k) or str(cfg.get(k,'')).strip()
def config():
    return dict(live=cfg.get('envio_real') is True,
        wa=all(val(k) for k in ['WA_TOKEN','WA_PHONE_ID','WA_TEMPLATE','WA_VERSION']),
        mail=all(val(k) for k in ['SMTP_HOST','SMTP_PORT','SMTP_USER','SMTP_PASSWORD','SMTP_FROM']))
def database():
    return sqlite3.connect(ROOT / 'avisos.sqlite', timeout=10)
def init():
    portal.init(ROOT,cfg.get("PUBLIC_ORIGIN",""))
    clicksign.init(ROOT,portal)
    payments.init(ROOT,portal)
    with database() as db:
        db.execute("CREATE TABLE IF NOT EXISTS avisos (evento TEXT PRIMARY KEY, resultado TEXT, hora TEXT DEFAULT CURRENT_TIMESTAMP)")
def whatsapp(to,fields):
    ver,phone=val('WA_VERSION'),val('WA_PHONE_ID')
    if not re.fullmatch(r'v\d+\.\d+',ver) or not phone.isdigit():
        raise ValueError()
    data=dict(messaging_product='whatsapp',to=to,type='template',template=dict(
        name=val('WA_TEMPLATE'),language={'code':'pt_BR'},components=[
        dict(type='body',parameters=[dict(type='text',text=t) for t in fields])]))
    req=Request(f'https://graph.facebook.com/{ver}/{phone}/messages',json.dumps(data).encode(),
        {'Content-Type':'application/json','Authorization':'Bearer '+val('WA_TOKEN')})
    with urlopen(req,timeout=20) as res:
        if not json.load(res)['messages'][0]['id']:
            raise ValueError()
def email(to,fields):
    code,service,status=fields
    m=EmailMessage()
    m['From']=val('SMTP_FROM')
    m['To']=to
    m['Subject']='FL Rangel | Atualização do processo '+code
    m.set_content(f'Olá!\n\nRegistramos uma movimentação no processo {code} ({service}).\nStatus atual: {status}.\n\nEm caso de dúvidas, entre em contato com a equipe de Regularização da FL Rangel.')
    ctx=ssl.create_default_context()
    port=int(val('SMTP_PORT'))
    host=val('SMTP_HOST')
    with (smtplib.SMTP_SSL(host,port,timeout=20,context=ctx) if port==465 else smtplib.SMTP(host,port,timeout=20)) as smtp:
        if port!=465:
            smtp.starttls(context=ctx)
        smtp.login(val('SMTP_USER'),val('SMTP_PASSWORD'))
        smtp.send_message(m)
def send(d):
    ch=d['channel']
    fields=[d[k] for k in ('id','service','status')]
    to=d['to']
    if ch not in ('mail','wa') or not re.fullmatch('[0-9a-f-]{36}',d['event']):
        raise ValueError()
    if not re.fullmatch(r'REG-[0-9]{5}',fields[0]) or not all(re.fullmatch(r'[\w À-ÿ/.-]{1,70}',s) for s in fields):
        raise ValueError()
    if not re.fullmatch(r'55[1-9]\d{9,10}' if ch=='wa' else r'[a-zA-Z0-9._+%-]+@[a-zA-Z0-9.-]+\.[A-Za-z]{2,}',to):
        raise ValueError()
    if not config()['live']:return 'Simulado'
    if not config()[ch]:return 'Não configurado'
    k=d['event']+ch
    with database() as db:
        if not db.execute('INSERT OR IGNORE INTO avisos(evento,resultado) VALUES (?,?)',(k,'Sem confirmação')).rowcount:
            return db.execute('SELECT resultado FROM avisos WHERE evento=?',(k,)).fetchone()[0]
    try:
        (whatsapp if ch=='wa' else email)(to,fields)
        result='Aceito pelo provedor'
    except HTTPError as e:
        result='Erro Meta '+str(e.code)
    except smtplib.SMTPResponseException as e:
        result='Erro SMTP '+str(e.smtp_code)
    except Exception:
        result='Sem confirmação'
    with database() as db:
        db.execute('UPDATE avisos SET resultado=? WHERE evento=?',(result,k))
    return result
class Handler(BaseHTTPRequestHandler):
    def respond(self,data,code=200):
        html=isinstance(data,bytes)
        body=data if html else json.dumps(data).encode()
        self.send_response(code)
        self.send_header('Content-Type',('text/html' if html else 'application/json')+'; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Content-Length',str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def do_GET(self):
        if self.headers.get('Host')!=HOST:return self.respond({},403)
        if self.path=='/':
            with portal.db() as c:
                state=b'existing' if portal.ready(c) else b'new'
            return self.respond((ROOT/'RegulaPlus.html').read_bytes().replace(b'__REGULA_ACCOUNT_STATE__',state))
        if self.path=='/solicitar':return self.respond((ROOT/'RegulaPlus.html').read_bytes())
        if self.path in ('/operations.js','/operations.css'):
            file=ROOT/self.path[1:]
            self.send_response(200);self.send_header('Content-Type','text/javascript; charset=utf-8' if self.path.endswith('.js') else 'text/css; charset=utf-8');self.end_headers();self.wfile.write(file.read_bytes());return
        if self.path=='/ready':
            with portal.db() as c:return self.respond(dict(ready=portal.ready(c)))
        if self.path=='/config' and portal.valid(self.headers.get('X-Regula-Session','')):return self.respond(config())
        self.respond({},404)
    def do_POST(self):
        if self.headers.get('Host')!=HOST or (self.headers.get('Origin')!=URL and not (self.path in ('/request','/track','/track/file') and portal.public and self.headers.get('Origin')==portal.public)) or self.headers.get_content_type()!='application/json':
            return self.respond({},403)
        try:
            n=int(self.headers['Content-Length'])
            if not 0<n<=(85*1024*1024 if self.path=='/save' else 56*1024*1024 if self.path=='/documents/add' else 8192):return self.respond({'error':'Envio acima do limite permitido.'},413)
            token=self.headers.get('X-Regula-Session','')
            if self.path not in ('/login','/register','/request','/track','/track/file') and not portal.valid(token):return self.respond({'error':'Sessão encerrada.'},401)
            d=json.loads(self.rfile.read(n))
            if not isinstance(d,dict):raise ValueError()
            user=portal.session_user(token)
            if user and user['role']=='viewer' and self.path not in ('/load','/logout','/inbox','/documents/list','/documents/download','/clicksign/config','/clicksign/list','/clicksign/signed','/payments/list','/ops/list'):
                return self.respond({'error':'Acesso somente para consulta.'},403)
            if self.path.startswith('/ops/'):
                code,answer=operations.api(self.path,d,token,portal,ROOT)
                return self.respond(answer,code)
            if self.path.startswith('/payments/'):
                code,answer=payments.api(self.path,portal,d,token)
                return self.respond(answer,code)
            if self.path.startswith('/clicksign/'):
                code,answer=clicksign.api(self.path,ROOT,portal,d,token)
                return self.respond(answer,code)
            if self.path.startswith('/questor/'):
                code,answer=questor.api(self.path,ROOT,portal,d,token)
                return self.respond(answer,code)
            if self.path!='/send':
                code,answer=portal.api(self.path,d,token)
                return self.respond(answer,code)
            with portal.db() as c:
                obj=json.loads(c.execute('SELECT body FROM data WHERE id=1').fetchone()[0])
                match=next((x for x in obj['items'] if x.get('protocol')==d.get('id') and x.get('status')==d.get('status') and x.get('service')==d.get('service') and x.get('notify',{}).get(d.get('channel'))==d.get('to') and any(l.get('event')==d.get('event') and l.get('actorId')==user['id'] for l in x.get('log',[]))),None)
                if not match:return self.respond({'error':'Aviso não autorizado.'},403)
            result=send(d)
            with portal.db() as c:
                c.execute("BEGIN IMMEDIATE")
                rev,raw=c.execute("SELECT rev,body FROM data WHERE id=1").fetchone();obj=json.loads(raw)
                for x in obj["items"]:
                    for l in x.get("log",[]):
                        if l.get("event")==d["event"]:
                            l.setdefault("result",{})[d["channel"]]=result
                operations.project(c,obj)
                c.execute("UPDATE data SET rev=?,body=? WHERE id=1",(rev+1,json.dumps(obj,ensure_ascii=False)))
                operations.audit(c,user,"Aviso",d["id"],result)
        except (ValueError,KeyError,TypeError,IndexError,AttributeError) as exc:
            msg=str(exc) if self.path.startswith('/documents/') or self.path=='/save' else ''
            if msg not in ('Formato de documento incompatível.','Processo inexistente.','Confira autor e arquivos.','Nome de arquivo inválido.','Arquivo inválido.','Limite de 25 MB por arquivo e 40 MB por envio.'):msg='Confira os campos enviados.'
            return self.respond({'error':msg,'result':'Dados inválidos'},400)
        except (sqlite3.Error,OSError):
            return self.respond({'error':'Falha ao gravar ou ler o banco. Confira o espaço e a pasta de dados.'},500)
        self.respond({'result':result})
class LocalServer(ThreadingHTTPServer):
    def server_bind(self):
        if os.name=='nt':
            self.allow_reuse_address=False
            self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        super().server_bind()

if __name__=='__main__':
    try:
        server=LocalServer(('127.0.0.1',8765),Handler)
    except OSError as exc:
        print('Nao foi possivel abrir a porta 8765. Erro:',exc)
        sys.exit('Se outra janela do Regula+ estiver aberta, feche-a e execute Iniciar.bat novamente. Se persistir, envie o erro acima ao suporte.')
    with server:
        try:
            marker=ROOT/".regula-2.6-migrated"
            if (ROOT/"regula.sqlite").exists() and not marker.exists():operations.backup(ROOT)
            init()
            marker.touch()
        except (OSError,sqlite3.Error,ValueError) as exc:
            sys.exit('Erro ao abrir os dados. Confira as permissoes da pasta e a configuracao. '+str(exc))
        operations.backup(ROOT,automatic=True)
        threading.Thread(target=operations.backup_worker,args=(ROOT,),daemon=True).start()
        threading.Thread(target=payments.worker,args=(portal,clicksign),daemon=True).start()
        print('Regula+ 2.6.2',URL,' - Mantenha esta janela aberta.',flush=True)
        threading.Timer(.6,lambda:webbrowser.open(URL)).start()
        try:server.serve_forever()
        except KeyboardInterrupt:pass
