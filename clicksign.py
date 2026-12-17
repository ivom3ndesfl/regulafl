"""Clicksign API v3 — credenciais locais e histórico de solicitações de assinatura."""
import base64
import json
import os
import re
import tempfile
import threading
import uuid
from pathlib import Path
from urllib.error import HTTPError, URLError
from api_diagnostics import USER_AGENT, describe_http
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler

HOSTS = {'sandbox': 'https://sandbox.clicksign.com', 'production': 'https://app.clicksign.com'}
MIMES = {'application/pdf', 'image/jpeg', 'image/png'}
MAX_SIZE = 10 * 1024 * 1024
LOCK = threading.RLock()
STATES = {'draft', 'running', 'closed', 'canceled'}

class ClickError(ValueError):
    pass

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

def init(root, portal):
    global config_path
    config_path = Path(root) / 'clicksign.json'
    with portal.db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS clicksign_requests (
            id TEXT PRIMARY KEY, process_key TEXT NOT NULL, attachment_id TEXT NOT NULL,
            filename TEXT NOT NULL, environment TEXT NOT NULL, signers TEXT NOT NULL,
            author TEXT NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL,
            status TEXT NOT NULL, envelope_id TEXT NOT NULL DEFAULT '',
            document_id TEXT NOT NULL DEFAULT '', notification TEXT NOT NULL DEFAULT 'pending',
            error TEXT NOT NULL DEFAULT '')""")
        c.execute('CREATE INDEX IF NOT EXISTS clicksign_process ON clicksign_requests(process_key, created)')

def config():
    if not config_path.exists():
        return {'environment': 'sandbox', 'tokens': {}}
    try:
        x = json.loads(config_path.read_text(encoding='utf-8'))
        if x['environment'] not in HOSTS or not isinstance(x['tokens'], dict):
            raise ValueError()
        return x
    except (ValueError, KeyError, TypeError, OSError):
        raise ClickError('Configuração local do Clicksign inválida.')

def public_config():
    x = config()
    return {'environment': x['environment'], 'configured': bool(x['tokens'].get(x['environment'])),
            'saved': {k: bool(x['tokens'].get(k)) for k in HOSTS}}

def configure(d):
    x = config()
    env, token = d.get('environment'), d.get('token', '')
    if env not in HOSTS or not isinstance(token, str) or len(token)>1000 or any(ord(a)<33 or ord(a)>126 for a in token):
        raise ClickError('Confira o ambiente e o token.')
    if token:
        x['tokens'][env] = token
    if not x['tokens'].get(env):
        raise ClickError('Informe o token deste ambiente.')
    x['environment'] = env
    fd, name = tempfile.mkstemp(dir=config_path.parent, prefix='.clicksign-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(x, f)
        os.replace(name, config_path)
    finally:
        if os.path.exists(name): os.unlink(name)
    return public_config()

def request(env, token, method, path, body=None):
    if env not in HOSTS or not token:
        raise ClickError('O master deve configurar o token deste ambiente.')
    headers = {'Authorization': token, 'Content-Type': 'application/vnd.api+json', 'Accept': 'application/vnd.api+json', 'User-Agent': USER_AGENT}
    req = Request(HOSTS[env]+'/api/v3'+path, data=json.dumps(body).encode('utf-8') if body is not None else None,
                  headers=headers, method=method)
    try:
        with build_opener(NoRedirect()).open(req, timeout=35) as response:
            raw = response.read(5*1024*1024+1)
            if not raw: return {}
            if len(raw)>5*1024*1024: raise ClickError('Resposta da API acima do limite.')
            return json.loads(raw)
    except HTTPError as e:
        raise ClickError(describe_http('Clicksign ('+env+')',e,token,method,path,body)) from None
    except (URLError, TimeoutError, OSError, ValueError) as e:
        if isinstance(e, ClickError): raise
        raise ClickError('Não foi possível confirmar a resposta da Clicksign. Verifique a conexão e o painel da Clicksign antes de reenviar.') from None

def payload(kind, attrs, **extra):
    return {'data': {'type': kind, 'attributes': attrs, **extra}}

def remote_id(r):
    try:
        return str(uuid.UUID(r['data']['id']))
    except (KeyError, TypeError, ValueError, AttributeError):
        raise ClickError('A Clicksign não retornou um identificador válido.') from None

def signers_valid(raw):
    if not isinstance(raw, list) or not 1<=len(raw)<=5:
        raise ClickError('Inclua de 1 a 5 signatários.')
    out=[]; seen=set()
    for s in raw:
        if not isinstance(s, dict): raise ClickError('Signatário inválido.')
        name=str(s.get('name','')).strip()
        channel=s.get('channel')
        if not 2<=len(name)<=120 or any(ord(ch)<32 or ch.isdigit() for ch in name) or len(name.split())<2:
            raise ClickError('Informe nome e sobrenome do signatário, sem números.')
        name=' '.join(name.split())
        if channel=='email':
            contact=str(s.get('contact','')).strip()
            if len(contact)>254 or not re.fullmatch(r'[^\s@<>]+@[^\s@<>]+\.[^\s@<>]+',contact):
                raise ClickError('Informe um e-mail válido.')
        elif channel=='whatsapp':
            rawphone=str(s.get('contact','')).strip()
            if not re.fullmatch(r'[+\d\s().-]+',rawphone): raise ClickError('Confira o telefone.')
            contact=re.sub(r'\D','',rawphone)
            if len(contact)==13 and contact.startswith('55'): contact=contact[2:]
            if not re.fullmatch(r'[1-9]\d9\d{8}',contact):
                raise ClickError('Informe um celular brasileiro com DDD e 11 dígitos.')
        else: raise ClickError('Selecione e-mail ou WhatsApp.')
        key=channel+':'+contact.lower()
        if key in seen: raise ClickError('Há signatários com o mesmo contato.')
        seen.add(key); out.append({'name':name,'channel':channel,'contact':contact})
    return out

def rows(portal, query, args=()):
    with portal.db() as c:
        c.row_factory = __import__('sqlite3').Row
        result=[dict(r) for r in c.execute(query,args)]
    for r in result: r['signers']=json.loads(r['signers'])
    return result

def row(portal, id):
    result=rows(portal,'SELECT * FROM clicksign_requests WHERE id=?',(id,))
    if not result: raise ClickError('Solicitação não localizada.')
    return result[0]

def update(portal, id, **fields):
    fields['updated']=portal.timestamp()
    with portal.db() as c:
        c.execute('UPDATE clicksign_requests SET '+','.join(k+'=?' for k in fields)+' WHERE id=?',(*fields.values(),id))
    return row(portal,id)

def process(portal, key):
    with portal.db() as c:
        obj=json.loads(c.execute('SELECT body FROM data WHERE id=1').fetchone()[0])
    hit=next((x for x in obj['items'] if x.get('attachmentKey')==key),None)
    if not hit: raise ClickError('Processo não encontrado. Salve o processo antes de assinar.')
    return hit

def send(portal, user, d):
    if d.get('confirmed') is not True: raise ClickError('Confirme o envio antes de continuar.')
    x=process(portal,d.get('key'))
    ss=signers_valid(d.get('signers'))
    cfg=config(); env=cfg['environment']; token=cfg['tokens'].get(env)
    if not token: raise ClickError('O master deve configurar o Clicksign.')
    if d.get('environment')!=env: raise ClickError('O ambiente mudou. Abra novamente a tela de assinatura.')
    with portal.db() as c:
        doc=c.execute('SELECT id,name,mime,size,content FROM attachments WHERE id=? AND process_key=?',
                      (d.get('attachmentId'),d.get('key'))).fetchone()
        if not doc: raise ClickError('Selecione um documento salvo neste processo.')
        aid,name,mime,size,content=doc
        if mime not in MIMES or not 0<size<=MAX_SIZE: raise ClickError('Use PDF, JPG ou PNG de até 10 MB.')
        if c.execute("SELECT 1 FROM clicksign_requests WHERE attachment_id=? AND environment=? AND status!='canceled'",(aid,env)).fetchone():
            raise ClickError('Este arquivo já tem uma solicitação neste ambiente. Consulte o histórico antes de reenviar.')
        id=uuid.uuid4().hex; now=portal.timestamp()
        c.execute('INSERT INTO clicksign_requests(id,process_key,attachment_id,filename,environment,signers,author,created,updated,status) VALUES(?,?,?,?,?,?,?,?,?,?)',
                  (id,d['key'],aid,name,env,json.dumps(ss,ensure_ascii=False),user['name'],now,now,'preparing'))
    stage='criação do envelope'
    try:
        envelope=remote_id(request(env,token,'POST','/envelopes',payload('envelopes',{
            'name': ('Regula+ '+str(x.get('protocol') or x.get('id') or '')+' · '+name+' · '+id[:8])[:220],
            'locale':'pt-BR','auto_close':True,'block_after_refusal':True,'remind_interval':3})))
        update(portal,id,envelope_id=envelope,status='draft')
        base='/envelopes/'+envelope
        stage='inclusão do documento'
        document=remote_id(request(env,token,'POST',base+'/documents',payload('documents',{
            'filename':name,'content_base64':'data:'+mime+';base64,'+base64.b64encode(content).decode('ascii')})))
        update(portal,id,document_id=document)
        for s in ss:
            stage='inclusão dos signatários'
            ch=s['channel']
            attrs={'name':s['name'],'has_documentation':False,'refusable':True,'group':1,
                   'communicate_events':{'signature_request':ch,'signature_reminder':'email' if ch=='email' else 'none','document_signed':ch}}
            attrs['email' if ch=='email' else 'phone_number']=s['contact']
            signer=remote_id(request(env,token,'POST',base+'/signers',payload('signers',attrs)))
            relationships={'document':{'data':{'type':'documents','id':document}},
                           'signer':{'data':{'type':'signers','id':signer}}}
            stage='requisitos de assinatura'
            request(env,token,'POST',base+'/requirements',payload('requirements',{'action':'agree','role':'sign'},relationships=relationships))
            request(env,token,'POST',base+'/requirements',payload('requirements',{'action':'provide_evidence','auth':ch},relationships=relationships))
        stage='ativação do envelope'
        r=request(env,token,'PATCH',base,payload('envelopes',{'status':'running'},id=envelope))
        if r.get('data',{}).get('attributes',{}).get('status')!='running':
            raise ClickError('Ativação não confirmada. Atualize o status antes de continuar.')
        update(portal,id,status='running',notification='unconfirmed')
        stage='notificação dos signatários'
        request(env,token,'POST',base+'/notifications',payload('notifications',{'message':None if any(s['channel']=='whatsapp' for s in ss) else 'Olá! A equipe de regularização enviou um documento para sua assinatura.'}))
        return update(portal,id,notification='accepted',error='')
    except ClickError as exc:
        previous=row(portal,id)
        return update(portal,id,status='running' if previous['status']=='running' else 'attention',
                      error=stage.capitalize()+': '+str(exc))

def remote_record(portal, id):
    r=row(portal,id)
    process(portal,r['process_key'])
    if not r['envelope_id']: raise ClickError('Não há ID confirmado. Confira o painel da Clicksign antes de qualquer reenvio.')
    token=config()['tokens'].get(r['environment'])
    if not token: raise ClickError('Configure o token do ambiente original.')
    return r,token

def refresh(portal,id):
    r,token=remote_record(portal,id)
    z=request(r['environment'],token,'GET','/envelopes/'+r['envelope_id'])
    status=z.get('data',{}).get('attributes',{}).get('status')
    if status not in STATES: raise ClickError('Status não reconhecido pela integração.')
    return update(portal,id,status=status)

def sync_statuses(portal):
    """Atualiza automaticamente os envelopes ativos, independentemente do pagamento."""
    with LOCK:
        pending=rows(portal,"SELECT * FROM clicksign_requests WHERE status IN ('running','draft') AND envelope_id!='' ORDER BY created")
        for item in pending:
            try:
                token=config()['tokens'].get(item['environment'])
                if not token:continue
                response=request(item['environment'],token,'GET','/envelopes/'+item['envelope_id'])
                status=response.get('data',{}).get('attributes',{}).get('status')
                if status in STATES and status!=item['status']:
                    update(portal,item['id'],status=status,error='')
            except (ClickError,OSError,ValueError) as exc:
                update(portal,item['id'],error=('Consulta automática: '+str(exc))[:300])

def signed(portal,id):
    r,token=remote_record(portal,id)
    if r['status']!='closed' or not r['document_id']: raise ClickError('Atualize o status e aguarde a finalização.')
    z=request(r['environment'],token,'GET','/envelopes/'+r['envelope_id']+'/documents/'+r['document_id'])
    link=z.get('data',{}).get('links',{}).get('files',{}).get('signed')
    if not isinstance(link,str): raise ClickError('O arquivo assinado ainda não está disponível.')
    url=urlsplit(link)
    if url.scheme!='https' or not url.hostname or url.username or url.password: raise ClickError('Link de arquivo inválido.')
    return {'url':link}

def resend(portal, id):
    r=row(portal,id)
    if not r: raise ClickError('Solicitação não localizada.')
    if r['status']!='running' or not r['envelope_id']:
        raise ClickError('Somente solicitações em andamento podem ser reenviadas. Atualize o status primeiro.')
    cfg=config(); env=r['environment']; token=cfg['tokens'].get(env)
    if not token: raise ClickError('Token do ambiente original não configurado.')
    request(env,token,'POST','/envelopes/'+r['envelope_id']+'/notifications',payload('notifications',{'message':None if any(s['channel']=='whatsapp' for s in r['signers']) else 'Lembrete: há um documento aguardando sua assinatura.'}))
    return update(portal,id,notification='accepted',error='')

def api(route,root,portal,d,session):
    user=portal.session_user(session)
    if not user: return 401,{'error':'Sessão encerrada.'}
    if route in ('/clicksign/configure','/clicksign/test') and user['role']!='master':
        return 403,{'error':'Somente o master pode configurar o Clicksign.'}
    try:
        if route=='/clicksign/config': return 200,public_config()
        if user['role']=='viewer' and route in ('/clicksign/send','/clicksign/resend'):
            return 403,{'error':'Acesso somente para consulta.'}
        with LOCK:
            if route=='/clicksign/configure': return 200,configure(d)
            if route=='/clicksign/test':
                x=config(); request(x['environment'],x['tokens'].get(x['environment']),'GET','/envelopes?page%5Bsize%5D=1')
                return 200,{'ok':True}
            if route=='/clicksign/list':
                process(portal,d.get('key'))
                return 200,{'rows':rows(portal,'SELECT * FROM clicksign_requests WHERE process_key=? ORDER BY created DESC',(d['key'],))}
            if route=='/clicksign/resend': return 200,{'row':resend(portal,d.get('id'))}
            if route=='/clicksign/send': return 200,{'row':send(portal,user,d)}
            if route=='/clicksign/refresh': return 200,{'row':refresh(portal,d.get('id'))}
            if route=='/clicksign/signed': return 200,signed(portal,d.get('id'))
        return 404,{'error':'Operação inexistente.'}
    except ClickError as e:
        return 422,{'error':str(e)}
