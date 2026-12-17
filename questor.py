"""Regula+ 2.0.2 — consulta CRM via sessão autenticada, adaptada do FL-Monitor 1.18.2.
Somente domínio do escritório e consultas GET. Sem cookies ou credenciais em logs.
"""
import json,os,re,unicodedata,tempfile,threading,time
from pathlib import Path
from urllib.parse import urlsplit,urlencode
from datetime import datetime

BASE='https://flrangel.app.questorpublico.com.br'
CRM_PATH='/empresa/crm/listagem'
CRM_FIELDS=('function','Enabled','Name','FederalRegistration','Type','Status','Phone')
COMPANY_KEYS=('Id','CompanyId','SubsidiaryId','Name','FederalRegistration','Type','Status','Phone','Email','Enabled')
CRM_ID=re.compile(r'[0-9a-fA-F]{24}\Z')
job_lock=threading.Lock()
state_lock=threading.Lock()
job_state={'running':False,'message':''}
def set_state(running,message):
    with state_lock:job_state.update(running=running,message=message)
def status():
    with state_lock:return dict(job_state)
ALIASES={
 'code':('codigoempresa','codempresa','companyid','code','codigo','empresa.codigoempresa'),
 'branch':('codigofilial','codfilial','subsidiaryid','filial','estabelecimento','branch'),
 'name':('razaosocial','nomeempresa','nome','name'),
 'doc':('cnpj','cnpjempresa','federalregistration','cnpjcpf','cpfcnpj','cpf','doc','documento'),
 'uf':('uf','estado','siglauf','endereco.uf','endereco.estado'),
 'city':('municipio','cidade','city','endereco.municipio','endereco.cidade'),
 'regime':('regimetributario','regime','regimefiscal'),
 'sit':('situacao','status','situacaocadastral'),
 'phone':('telefone','celular','fone','phone'),
 'email':('email','emailempresa'),
}
def config_path(root):return Path(root)/'questor.json'
def load(root):
    path=config_path(root)
    saved=json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    # Migrate previous Bearer configuration by retaining only the token.
    return {'token':saved.get('token','')}
def public_config(root):
    token=load(root)['token']
    return dict(base=BASE,mode='browser',configured=bool(token),tokenSaved=bool(token))
def configure(root,d):
    token=d.get('token','')
    if not isinstance(token,str) or len(token)>2048 or any(ord(c)<33 or ord(c)>126 for c in token):raise ValueError('Token inválido.')
    token=token or load(root)['token']
    if not token:raise ValueError('Informe o token do Questor Zen.')
    target=config_path(root)
    fd,tmp=tempfile.mkstemp(prefix='.questor-',dir=target.parent)
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f:
            json.dump({'token':token},f,ensure_ascii=False);f.flush();os.fsync(f.fileno())
        os.replace(tmp,target)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
    return public_config(root)

def canonical(s):return re.sub(r'[^a-z0-9]','',unicodedata.normalize('NFKD',str(s)).encode('ascii','ignore').decode().lower())
def get_path(obj,path):
    for part in path.split('.'):
        if not isinstance(obj,dict):return None
        idx={canonical(k):v for k,v in obj.items()}
        obj=idx.get(canonical(part))
    return obj
def first(obj,paths):
    for path in paths:
        value=get_path(obj,path)
        if value is not None and value!='':return value
    return None
def as_string(v):
    if v is None or isinstance(v,(dict,list,bool)):return ''
    return str(v).strip()[:500]

def normalize_company(row,fields):
    if not isinstance(row,dict):raise ValueError('A resposta não contém registros de empresas.')
    out={k:as_string(get_path(row,fields[k]) if k in fields else first(row,aliases)) for k,aliases in ALIASES.items()}
    out['code']=re.sub(r'^0+(?=\d)','',out['code'])
    if not out['name']:
        raise ValueError('Cadastro ativo sem razão social. A base atual foi mantida.')
    if not re.fullmatch(r'\d{1,20}',out['code']):
        out['code']='zen:'+str(row.get('Id',''))
    out['uf']=out['uf'].upper()
    if out['uf'] not in ('AC','AL','AP','AM','BA','CE','DF','ES','GO','MA','MT','MS','MG','PA','PB','PR','PE','PI','RJ','RN','RS','RO','RR','SC','SP','SE','TO'):out['uf']=''
    out['doc']=out['doc'].strip()
    return out

def crm_params(offset,length,echo):
    p={'sEcho':str(echo),'iColumns':str(len(CRM_FIELDS)),'sColumns':'','iDisplayStart':str(offset),'iDisplayLength':str(length),'sSearch':'','bRegex':'false','_':str(int(time.time()*1000))}
    for i,field in enumerate(CRM_FIELDS):
        p.update({f'mDataProp_{i}':field,f'sSearch_{i}':'',f'bRegex_{i}':'false',f'bSearchable_{i}':'true'})
    p.update(Status='',State='',City='',Type='',CompanyId='',SubsidiaryId='',SortBy='',IsClient='False',Name='')
    return p

def crm_pages(fetch,progress=lambda message:None,delay=.8):
    rows=[];seen=set();total=None
    for echo in range(1,501):
        progress(f'Consultando CRM · {len(rows)} de '+(str(total) if total is not None else '…'))
        data=fetch(crm_params(len(rows),100,echo))
        try:
            count=int(data['iTotalDisplayRecords']);raw=data['aaData'];all_count=int(data['iTotalRecords'])
            if count<0 or count>100000 or all_count<count or not isinstance(raw,list) or int(data['sEcho'])!=echo:raise ValueError()
        except (KeyError,TypeError,ValueError):raise ValueError('Resposta CRM paginada inválida. A base atual foi mantida.') from None
        if total is None:total=count
        if total!=count or len(rows)+len(raw)>total or (not raw and len(rows)<total):
            raise ValueError('A listagem CRM mudou durante a consulta. A base atual foi mantida.')
        for row in raw:
            if not isinstance(row,dict) or not CRM_ID.fullmatch(str(row.get('Id',''))) or not isinstance(row.get('Name'),str) or not isinstance(row.get('Enabled'),bool):
                raise ValueError('Cadastro CRM com estrutura inesperada. A base atual foi mantida.')
            key=row['Id']
            if key in seen:raise ValueError('A paginação repetiu um cadastro. A base atual foi mantida.')
            seen.add(key);rows.append({k:row[k] for k in COMPANY_KEYS if k in row and (row[k] is None or isinstance(row[k],(str,bool,int)))})
        if len(rows)==total:return rows
        time.sleep(delay)
    raise ValueError('Limite de páginas CRM atingido. A base atual foi mantida.')

def check_status(code,operation):
    if code in (401,403,429):raise ValueError(f'{operation} recusada (HTTP {code}). Confira as permissões do token com a Questor.')
    if not 200<=code<300:raise ValueError(f'{operation}: HTTP {code}.')

def collect_crm(token,progress=lambda message:None):
    if not token:raise ValueError('Informe o token do Questor Zen.')
    try:
        from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout
    except ImportError:raise ValueError('Execute Instalar-Questor.bat uma vez, feche e reabra o Regula+.') from None
    deadline=time.monotonic()+600
    stage='Iniciando Google Chrome'
    def report(message):
        nonlocal stage
        stage=message
        if time.monotonic()>=deadline:raise ValueError('Tempo limite da consulta atingido. A base foi preservada.')
        progress(message)
    def timeout(limit):
        remaining=int((deadline-time.monotonic())*1000)
        if remaining<=0:raise ValueError('Tempo limite da consulta atingido.')
        return min(remaining,limit)
    def same_origin(url):
        try:
            u=urlsplit(url)
            return u.scheme=='https' and u.netloc==urlsplit(BASE).netloc
        except ValueError:return False
    try:
        with sync_playwright() as pw:
            report('Iniciando Google Chrome')
            # Playwright uses the installed stable Google Chrome channel, not its downloaded browser.
            try:
                browser=pw.chromium.launch(channel='chrome',headless=True,timeout=timeout(60000))
            except Exception:
                raise ValueError('Não foi possível abrir o Google Chrome instalado. Confira se o Chrome está instalado e atualizado e se as políticas da empresa permitem inicializá-lo. Execute Instalar-Questor.bat para verificar.') from None
            try:
                context=browser.new_context(locale='pt-BR',ignore_https_errors=False)
                try:
                    page=context.new_page()
                    # As in FL-Monitor, token sign-in and subsequent same-origin browsing.
                    # Prevent navigation away from the configured office domain.
                    def guard(route):
                        if route.request.is_navigation_request() and not same_origin(route.request.url):route.abort()
                        else:route.continue_()
                    page.route('**/*',guard)
                    report('Autenticando por token')
                    res=page.goto(BASE+'/entrarcomtoken?'+urlencode({'token':token}),wait_until='domcontentloaded',timeout=timeout(60000))
                    if res is None:raise ValueError('Nenhuma resposta do Zen na autenticação.')
                    check_status(res.status,'Autenticação')
                    if not same_origin(page.url):raise ValueError('A autenticação saiu do domínio autorizado.')
                    report('Validando sessão no Zen')
                    res=page.goto(BASE+'/empresa/documentos',wait_until='domcontentloaded',timeout=timeout(60000))
                    if res is None:raise ValueError('Não foi possível validar a sessão.')
                    check_status(res.status,'Validação')
                    if not same_origin(page.url) or '/empresa/documentos' not in urlsplit(page.url).path.lower() or page.locator('input[type=password]:visible').count():
                        raise ValueError('O Zen não estabeleceu uma sessão. Confira se o token é válido e possui acesso a E-Docs e CRM.')
                    def fetch(params):
                        result=page.evaluate("""async ({path,params,keys,timeoutMs})=>{
                            const url=new URL(path,location.origin);url.search=new URLSearchParams(params).toString();
                            const ctrl=new AbortController(),timer=setTimeout(()=>ctrl.abort(),timeoutMs);
                            try{
                                const r=await fetch(url,{credentials:'same-origin',redirect:'manual',signal:ctrl.signal,headers:{'Accept':'application/json','X-Requested-With':'XMLHttpRequest'}});
                                if(r.type==='opaqueredirect')return {redirected:true};
                                if(!r.ok)return {status:r.status};
                                const d=await r.json();
                                if(!Array.isArray(d.aaData))return {invalid:true,status:r.status};
                                return {status:r.status,data:{sEcho:d.sEcho,iTotalRecords:d.iTotalRecords,iTotalDisplayRecords:d.iTotalDisplayRecords,aaData:d.aaData.map(row=>Object.fromEntries(keys.filter(k=>Object.hasOwn(row,k)).map(k=>[k,row[k]])))}};
                            }catch{return {failed:true}}finally{clearTimeout(timer)}
                        }""",{'path':CRM_PATH,'params':params,'keys':list(COMPANY_KEYS),'timeoutMs':timeout(45000)})
                        if result.get('redirected'):raise ValueError('A consulta CRM foi redirecionada após o login. Confira as permissões do token.')
                        if result.get('failed') or result.get('invalid'):raise ValueError('Resposta CRM indisponível ou inválida. A base foi mantida.')
                        check_status(result.get('status',0),'Consulta CRM')
                        return result['data']
                    return crm_pages(fetch,progress=report)
                finally:context.close()
            finally:browser.close()
    except PWTimeout:raise ValueError(f'Tempo limite na etapa: {stage}. A base foi preservada.') from None
    except ValueError:raise
    except Exception as e:
        # Never disclose browser exceptions (which may contain token URL, cookies or HTML).
        raise ValueError(f'Falha na etapa: {stage} ({type(e).__name__}). Confira a instalação e as permissões.') from None

def fetch_companies(cfg,progress=lambda message:None):
    rows=collect_crm(cfg.get('token',''),progress)
    # Preserve the original Ativos import scope.
    active=[r for r in rows if canonical(r.get('Type',''))=='empresacliente' and canonical(r.get('Status',''))=='ativo' and r.get('Enabled') is True]
    if not active:raise ValueError('Nenhuma empresa cliente ativa foi retornada. A base atual foi mantida.')
    return [normalize_company(row,{}) for row in active]

def merge_clients(old,incoming):
    # Preserve supplementary data on matched active customers and all process snapshots.
    def doc(v):return re.sub(r'[^0-9A-Z]','',str(v or '').upper())
    def keys(row):return (str(row.get('code','')),doc(row.get('doc')),str(row.get('branch','')).strip().casefold())
    previous=[dict(c) for c in old];result=[];added=updated=0
    unique={}
    for row in incoming:
        k=keys(row)
        if not k[1] and not k[2] and any(x[0]==k[0] for x in unique):raise ValueError('Código de empresa repetido sem filial ou documento. Confira a API.')
        if k in unique and unique[k]!=row:raise ValueError('Registros conflitantes no Questor. Confira o código de empresa e filial.')
        unique[k]=row
    for row in unique.values():
        a,b,c=keys(row)
        match=[i for i,x in enumerate(previous) if keys(x)[0]==a and ((b and keys(x)[1]==b) or (not b and c and keys(x)[2]==c))]
        if not match and not b and not c:
            candidates=[i for i,x in enumerate(previous) if keys(x)[0]==a]
            if len(candidates)==1:match=candidates
            elif len(candidates)>1:raise ValueError('Mais de um estabelecimento possui o mesmo código; informe filial ou CNPJ na API.')
        if len(match)>1:raise ValueError('Mais de um cliente corresponde ao mesmo cadastro. Confira a base.')
        if match:
            i=match[0];new={**previous[i],**{k:v for k,v in row.items() if v!=''}}
            if new!=previous[i]:updated+=1
            result.append(new)
        else:result.append(row);added+=1
    return result,added,updated

def api(route,root,portal,d,token):
    user=portal.session_user(token)
    if not user:return 401,{'error':'Sessão encerrada. Entre novamente.'}
    if user['role']!='master':return 403,{'error':'Somente o master pode configurar e sincronizar a base do Zen.'}
    try:
        if route=='/questor/config':return 200,public_config(root)
        if route=='/questor/status':return 200,status()
        if route not in ('/questor/configure','/questor/test','/questor/sync'):return 404,{}
        if not job_lock.acquire(blocking=False):return 409,{'error':'Uma consulta ao Zen já está em andamento.'}
        try:
            if route=='/questor/configure':return 200,configure(root,d)
            set_state(True,'Preparando consulta')
            incoming=fetch_companies(load(root),lambda msg:set_state(True,msg))
            if not portal.session_user(token):return 401,{'error':'Sessão encerrada. Entre novamente.'}
            if route=='/questor/test':
                set_state(False,'Conexão validada')
                return 200,dict(received=len(incoming))
            set_state(True,'Atualizando a base local')
            with portal.db() as c:
                c.execute('BEGIN IMMEDIATE')
                rev,raw=c.execute('SELECT rev,body FROM data WHERE id=1').fetchone()
                if d.get('rev')!=rev:return 409,{'error':'A base foi alterada por outro usuário. Entre novamente antes de sincronizar.'}
                obj=json.loads(raw)
                clients,added,updated=merge_clients(obj['clients'],incoming)
                obj['clients']=clients;obj['sync']=datetime.now().strftime('%d/%m/%Y, %H:%M:%S')+' · Questor Zen';obj['clientSource']='questor'
                c.execute('UPDATE data SET rev=?,body=? WHERE id=1',(rev+1,json.dumps(obj,ensure_ascii=False)))
            set_state(False,'Sincronização concluída')
            return 200,dict(rev=rev+1,data=obj,received=len(incoming),added=added,updated=updated,total=len(clients))
        finally:
            set_state(False,'')
            job_lock.release()
    except ValueError as e:return 422,{'error':str(e)}
