"""AbacatePay v2. Checkout único após finalização automática da O.S."""
import protected_config
import json,os,re,sqlite3,threading,time,tempfile
from pathlib import Path
from urllib.parse import urlencode,urlsplit
from urllib.request import Request,build_opener,HTTPRedirectHandler
from urllib.error import HTTPError,URLError
from api_diagnostics import USER_AGENT, describe_http
LOCK=threading.RLock()
HOST='https://api.abacatepay.com/v2'
class PayError(ValueError):pass
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kw):return None
def init(root,portal):
    global path
    path=Path(root)/'abacatepay.json'
    with portal.db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS os_charges(
        attachment_id TEXT PRIMARY KEY, signature_id TEXT NOT NULL, process_key TEXT NOT NULL,
        amount INTEGER NOT NULL, mode TEXT NOT NULL, installments INTEGER NOT NULL,
        product_id TEXT NOT NULL DEFAULT '', checkout_id TEXT NOT NULL DEFAULT '', url TEXT NOT NULL DEFAULT '',
        phase TEXT NOT NULL DEFAULT 'new', status TEXT NOT NULL DEFAULT 'PENDING', notification TEXT NOT NULL DEFAULT 'pending',
        error TEXT NOT NULL DEFAULT '', updated TEXT NOT NULL)""")
def config():
    return protected_config.read(path,{'token':'','enabled':False,'wa_template':'','environment':'sandbox'})
def public():
    c=config();return {'configured':bool(c.get('token')),'enabled':c.get('enabled') is True,'waTemplate':c.get('wa_template',''),'environment':c.get('environment','sandbox')}
def configure(d):
    c=config();token=d.get('token','').strip();template=d.get('waTemplate','').strip()
    if len(token)>512 or any(ord(ch)<33 or ord(ch)>126 for ch in token) or (template and not re.fullmatch(r'[a-z0-9_]{1,100}',template)):raise PayError('Confira token e nome do template.')
    if token:c['token']=token
    if not c.get('token') and d.get('enabled'):raise PayError('Informe a chave da API.')
    env=d.get('environment','sandbox')
    if env not in ('sandbox','production'):raise PayError('Ambiente inválido.')
    if env!=c.get('environment','sandbox') and not token:raise PayError('Informe uma chave própria do ambiente selecionado.')
    c.update(enabled=d.get('enabled') is True,wa_template=template,environment=env)
    protected_config.write(path,c)
    return public()
def request(token,method,endpoint,body=None):
    if not token:raise PayError('Chave AbacatePay não configurada.')
    req=Request(HOST+endpoint,headers={'Authorization':'Bearer '+token,'Content-Type':'application/json','Accept':'application/json','User-Agent':USER_AGENT},data=json.dumps(body).encode() if body is not None else None,method=method)
    try:
        with build_opener(NoRedirect()).open(req,timeout=25) as r:
            z=json.loads(r.read(2*1024*1024))
        if z.get('success') is not True:raise PayError('Resposta não confirmada pela AbacatePay.')
        return z['data']
    except HTTPError as e:raise PayError(describe_http('AbacatePay',e,token,method,endpoint)) from None
    except (URLError,OSError,ValueError,KeyError,TypeError) as e:
        if isinstance(e,PayError):raise
        raise PayError('Resposta da AbacatePay não confirmada. Não repita a criação sem conferir o painel.') from None
def put(portal,aid,**fields):
    fields['updated']=portal.timestamp()
    with portal.db() as c:c.execute('UPDATE os_charges SET '+','.join(k+'=?' for k in fields)+' WHERE attachment_id=?',(*fields.values(),aid))
def get(portal,aid):
    with portal.db() as c:
        c.row_factory=sqlite3.Row;r=c.execute('SELECT * FROM os_charges WHERE attachment_id=?',(aid,)).fetchone()
    return dict(r) if r else None
def find_external(token,kind,external):
    data=request(token,'GET','/'+kind+'/list?'+urlencode({'externalId':external,'limit':10}))
    if not isinstance(data,list):raise PayError('Lista de cobranças não reconhecida.')
    hits=[x for x in data if x.get('externalId')==external]
    if len(hits)>1:raise PayError('Mais de um registro para a O.S.; confira o painel.')
    return hits[0] if hits else None
def validate_link(value):
    u=urlsplit(value or '')
    if u.scheme!='https' or u.hostname!='app.abacatepay.com' or u.username or u.password or not u.path.startswith('/pay/'):raise PayError('URL de checkout não reconhecida.')
    return value
def signed_auto(portal,clicksign,r):
    # Finalização manual ou por prazo NÃO basta para cobrar.
    env=r['environment']
    if env not in ('sandbox','production'):return False
    token=clicksign.config()['tokens'].get(env)
    if not token:return False
    base='/envelopes/'+r['envelope_id']
    z=clicksign.request(env,token,'GET',base)
    status=z.get('data',{}).get('attributes',{}).get('status')
    if status in clicksign.STATES:clicksign.update(portal,r['id'],status=status)
    if status!='closed':return False
    doc=base+'/documents/'+r['document_id']
    events=clicksign.request(env,token,'GET',doc+'/events?filter%5Bname%5D=auto_close')
    # Filter is official; require explicit auto_close or an explicit event name in payload.
    ev=events.get('data')
    def is_auto(e):
        if not isinstance(e,dict):return False
        a=e.get('attributes') or {}
        if not isinstance(a,dict):return False
        event=a.get('event')
        return 'auto_close' in (e.get('name'),a.get('name'),a.get('event_name'),event if isinstance(event,str) else event.get('name') if isinstance(event,dict) else None)
    if not isinstance(ev,list) or not any(is_auto(e) for e in ev):return False
    z=clicksign.request(env,token,'GET',doc)
    return isinstance(z.get('data',{}).get('links',{}).get('files',{}).get('signed'),str)
def send_notice(signer,protocol,link,cfg):
    # Separate approved WhatsApp template; don't reuse status template.
    import servidor as srv
    from email.message import EmailMessage
    import smtplib, ssl
    if not srv.config()['live']:return 'not_configured'
    if signer['channel']=='email':
        if not srv.config()['mail']:return 'not_configured'
        m=EmailMessage();m['From']=srv.val('SMTP_FROM');m['To']=signer['contact'];m['Subject']='Regula+ | Pagamento da O.S. '+protocol
        m.set_content('Olá! A assinatura da ordem de serviço '+protocol+' foi concluída.\n\nPague pelo checkout seguro (PIX ou cartão):\n'+link+'\n\nEquipe de Regularização')
        ctx=ssl.create_default_context();port=int(srv.val('SMTP_PORT'));host=srv.val('SMTP_HOST')
        with (smtplib.SMTP_SSL(host,port,timeout=20,context=ctx) if port==465 else smtplib.SMTP(host,port,timeout=20)) as smtp:
            if port!=465:smtp.starttls(context=ctx)
            smtp.login(srv.val('SMTP_USER'),srv.val('SMTP_PASSWORD'));smtp.send_message(m)
    else:
        ver,phone,token=srv.val('WA_VERSION'),srv.val('WA_PHONE_ID'),srv.val('WA_TOKEN')
        if not cfg.get('wa_template') or not re.fullmatch(r'v\d+\.\d+',ver) or not phone.isdigit() or not token:return 'not_configured'
        body={'messaging_product':'whatsapp','to':'55'+signer['contact'],'type':'template','template':{'name':cfg['wa_template'],'language':{'code':'pt_BR'},'components':[{'type':'body','parameters':[{'type':'text','text':protocol},{'type':'text','text':link}]}]}}
        req=Request('https://graph.facebook.com/'+ver+'/'+phone+'/messages',data=json.dumps(body).encode(),headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'})
        with build_opener(NoRedirect()).open(req,timeout=20) as r:
            if not json.load(r).get('messages'):raise PayError('Envio WhatsApp sem confirmação.')
    return 'accepted'
def process_one(portal,clicksign,r,meta):
    cfg=config()
    if not cfg.get('enabled') or not cfg.get('token'):return
    if cfg.get('environment')!=r['environment']:return
    # Never create a checkout in an unverified sandbox account. Production requires explicit deployment opt-in.
    if r['environment']!='production' or os.environ.get('REGULA_ENABLE_LIVE_PAYMENTS')!='1':return
    token=cfg['token'];aid=r['attachment_id'];external='regula-os-'+aid
    charge=get(portal,aid)
    if not charge:
        if not signed_auto(portal,clicksign,r):return
        with portal.db() as c:c.execute('INSERT OR IGNORE INTO os_charges(attachment_id,signature_id,process_key,amount,mode,installments,updated) VALUES(?,?,?,?,?,?,?)',(aid,r['id'],r['process_key'],meta['amount'],meta['mode'],meta['installments'],portal.timestamp()))
        charge=get(portal,aid)
    if charge['signature_id']!=r['id']:return
    try:
        proc=clicksign.process(portal,r['process_key'])
        protocol=proc.get('protocol') or proc['id']
        # Hosted checkout requires a product. Generate it from the immutable signed O.S., not a manually registered price.
        if not charge['product_id']:
            product=find_external(token,'products',external)
            if product is None:
                if charge['phase']!='new':raise PayError('Criação de produto não confirmada. Verifique o painel; não haverá duplicação automática.')
                put(portal,aid,phase='product_attempt')
                product=request(token,'POST','/products/create',{'externalId':external,'name':('O.S. '+protocol+' • '+meta['service'])[:100],'price':charge['amount'],'currency':'BRL'})
            if product.get('price')!=charge['amount'] or not isinstance(product.get('id'),str):raise PayError('Produto com valor divergente.')
            put(portal,aid,product_id=product['id'],phase='product_ready');charge=get(portal,aid)
        if not charge['checkout_id']:
            checkout=find_external(token,'checkouts',external)
            if checkout is None:
                if charge['phase']!='product_ready':raise PayError('Criação de checkout não confirmada. Confira o painel; não haverá duplicação automática.')
                put(portal,aid,phase='checkout_attempt')
                checkout=request(token,'POST','/checkouts/create',{'externalId':external,'items':[{'id':charge['product_id'],'quantity':1}],'methods':['PIX','CARD'],'card':{'maxInstallments':charge['installments']},'metadata':{'source':'regula-os','protocol':protocol}})
            if checkout.get('amount')!=charge['amount'] or not isinstance(checkout.get('id'),str):raise PayError('Checkout com valor divergente.')
            link=validate_link(checkout.get('url'))
            # Never distribute test checkout; explicit provider devMode=false required.
            notification='pending' if r['environment']=='production' and checkout.get('devMode') is False else 'test'
            put(portal,aid,checkout_id=checkout['id'],url=link,phase='ready',status=checkout.get('status','PENDING'),notification=notification,error='')
            charge=get(portal,aid)
        if charge['status'] not in ('PAID','EXPIRED','CANCELLED','REFUNDED'):
            z=request(token,'GET','/checkouts/get?'+urlencode({'id':charge['checkout_id']}))
            if z.get('id')!=charge['checkout_id'] or z.get('amount')!=charge['amount']:raise PayError('Checkout com identificação ou valor divergente.')
            put(portal,aid,status=z.get('status','PENDING'),error='')
            charge=get(portal,aid)
        if r['environment']=='production' and charge['notification'] in ('pending','not_configured') and charge['status']=='PENDING':
            signer=r['signers'][0]
            put(portal,aid,notification='sending')
            try:result=send_notice(signer,protocol,charge['url'],cfg)
            except Exception:result='unconfirmed'
            put(portal,aid,notification=result,error='')
    except Exception as e:
        put(portal,aid,error=str(e)[:300] if isinstance(e,PayError) else 'Falha na integração. Confira o painel AbacatePay.')
def sync(portal,clicksign,key=None):
    with LOCK:
        if not config().get('enabled'):return
        query="""SELECT s.*,a.os_payment FROM clicksign_requests s JOIN attachments a ON a.id=s.attachment_id
                 WHERE s.environment IN ('sandbox','production') AND s.status IN ('running','closed') AND s.envelope_id!='' AND s.document_id!='' AND a.os_payment!='{}'"""
        args=()
        if key:query+=' AND s.process_key=?';args=(key,)
        with portal.db() as c:
            c.row_factory=sqlite3.Row
            candidates=[dict(r) for r in c.execute(query,args)]
        for r in candidates:
            try:r['signers']=json.loads(r['signers']);process_one(portal,clicksign,r,json.loads(r['os_payment']))
            except Exception:continue
def worker(portal,clicksign):
    while True:
        try:
            clicksign.sync_statuses(portal)
            sync(portal,clicksign)
        except Exception as exc:
            print('Sincronização automática:',type(exc).__name__,str(exc)[:200],flush=True)
        time.sleep(30)
def api(route,portal,d,session):
    user=portal.session_user(session)
    if not user:return 401,{'error':'Sessão encerrada.'}
    if route in ('/payments/config','/payments/configure','/payments/test') and user['role']!='master':return 403,{'error':'Somente o master.'}
    try:
        if route=='/payments/config':return 200,public()
        if route=='/payments/configure':
            with LOCK:return 200,configure(d)
        if route=='/payments/test':
            token=config().get('token');request(token,'GET','/products/list?limit=1');request(token,'GET','/checkouts/list?limit=1');return 200,{'ok':True}
        if route in ('/payments/list','/payments/sync'):
            import clicksign
            key=d.get('key');clicksign.process(portal,key)
            if route=='/payments/sync':
                if user['role']=='viewer':return 403,{'error':'Acesso somente para consulta.'}
                sync(portal,clicksign,key)
            with portal.db() as c:
                c.row_factory=sqlite3.Row
                return 200,{'rows':[dict(r) for r in c.execute('SELECT * FROM os_charges WHERE process_key=?',(key,))]}
        return 404,{'error':'Operação inexistente.'}
    except (PayError,ValueError,OSError) as e:return 422,{'error':str(e) if isinstance(e,PayError) else 'Confira a configuração de pagamentos.'}
