"""Regula+ — autenticação local, caixa de solicitações e armazenamento."""
import operations
import base64,binascii,hashlib,hmac,json,re,secrets,sqlite3,time,threading
from collections import deque
from datetime import datetime,timezone
from pathlib import Path
from urllib.parse import urlsplit

SERVICES=['Abertura de empresa','Alteração contratual','Baixa de empresa','Abertura de filial','Alteração de filial','Baixa de filial','Transferência de sede','Transformação','Regularização cadastral','Licenciamento','Certidão','Outro']
lock=threading.RLock()
sessions={}
attempts={}
setup=secrets.token_hex(5).upper()
def db():
    return sqlite3.connect(path,timeout=10)
def init(root,public_url):
    global path,public
    path=Path(root)/'regula.sqlite'
    public=str(public_url or '').strip().rstrip('/')
    if public and not re.fullmatch(r'https://[a-zA-Z0-9.-]+(:[0-9]+)?',public):
        raise ValueError('Use uma origem HTTPS sem caminho em PUBLIC_ORIGIN.')
    with db() as c:
        c.executescript('''
        CREATE TABLE IF NOT EXISTS account(id INTEGER PRIMARY KEY CHECK(id=1), email TEXT, salt BLOB, digest BLOB);
        CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL COLLATE NOCASE UNIQUE, salt BLOB NOT NULL, digest BLOB NOT NULL, role TEXT NOT NULL CHECK(role IN ('master','member')), status TEXT NOT NULL CHECK(status IN ('pending','approved','rejected','blocked')), created TEXT NOT NULL, decided TEXT NOT NULL DEFAULT '', decided_by TEXT NOT NULL DEFAULT '');
        CREATE UNIQUE INDEX IF NOT EXISTS users_master ON users(role) WHERE role='master';
        CREATE TABLE IF NOT EXISTS data(id INTEGER PRIMARY KEY CHECK(id=1), rev INTEGER, body TEXT);
        INSERT OR IGNORE INTO data VALUES(1,0,'{"version":1,"clients":[],"items":[],"sync":""}');
        CREATE TABLE IF NOT EXISTS inbox(code TEXT PRIMARY KEY, created TEXT, body TEXT, state TEXT, process TEXT);
        CREATE TABLE IF NOT EXISTS protocol_alias(old_code TEXT PRIMARY KEY, new_code TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS attachments(id TEXT PRIMARY KEY, process_key TEXT NOT NULL, name TEXT NOT NULL, mime TEXT NOT NULL, size INTEGER NOT NULL, created TEXT NOT NULL, author TEXT NOT NULL, content BLOB NOT NULL);
        CREATE INDEX IF NOT EXISTS attachments_process ON attachments(process_key,created);
        ''')
        legacy=c.execute('SELECT email,salt,digest FROM account WHERE id=1').fetchone()
        if legacy and not ready(c):
            c.execute('INSERT INTO users(id,name,email,salt,digest,role,status,created) VALUES(?,?,?,?,?,?,?,?)',(secrets.token_hex(16),'Master',legacy[0].strip().lower(),legacy[1],legacy[2],'master','approved',timestamp()))
        if 'access_level' not in {r[1] for r in c.execute('PRAGMA table_info(users)')}:
            c.execute("ALTER TABLE users ADD COLUMN access_level TEXT NOT NULL DEFAULT 'operational'")
        columns={row[1] for row in c.execute('PRAGMA table_info(attachments)')}
        if 'os_payment' not in columns:
            c.execute("ALTER TABLE attachments ADD COLUMN os_payment TEXT NOT NULL DEFAULT '{}'")
        if 'shared' not in columns:c.execute('ALTER TABLE attachments ADD COLUMN shared INTEGER NOT NULL DEFAULT 0')
        if 'original_name' not in columns:
            c.execute("ALTER TABLE attachments ADD COLUMN original_name TEXT NOT NULL DEFAULT ''")
            c.execute('UPDATE attachments SET original_name=name')
        if 'signature_hint' not in columns:
            c.execute("ALTER TABLE attachments ADD COLUMN signature_hint TEXT NOT NULL DEFAULT '{}'") 
        rev,body=c.execute('SELECT rev,body FROM data').fetchone()
        obj=json.loads(body)
        migrated=unify_codes(c,obj)
        if ensure_keys(obj) or migrated:c.execute('UPDATE data SET rev=?,body=? WHERE id=1',(rev+1,json.dumps(obj,ensure_ascii=False)))
        operations.init(c)
        operations.project(c,obj)
        if not ready(c):print('Primeiro acesso - codigo de configuracao:',setup,flush=True)
def unify_codes(c,obj):
    """One public REG code per process/request; keep historical codes as lookup aliases."""
    items=obj.get('items',[])
    inbox=list(c.execute('SELECT code,process FROM inbox'))
    used=set()
    for x in items:
        for value in (x.get('id'),x.get('protocol')):
            if isinstance(value,str) and re.fullmatch(r'REG-\d{5}',value):used.add(value)
    for code,_ in inbox:
        if re.fullmatch(r'REG-\d{5}',code):used.add(code)
    next_num=1
    def allocate():
        nonlocal next_num
        while f'REG-{next_num:05d}' in used:next_num+=1
        if next_num>99999:raise ValueError('Limite de protocolos REG atingido.')
        code=f'REG-{next_num:05d}';used.add(code);next_num+=1
        return code
    aliases={}
    changed=False
    for x in items:
        old_id=x.get('id','');old_protocol=x.get('protocol','')
        preferred=old_id if re.fullmatch(r'REG-\d{5}',old_id or '') else (old_protocol if re.fullmatch(r'REG-\d{5}',old_protocol or '') else allocate())
        if old_id!=preferred or old_protocol!=preferred:
            changed=True
            for old in (old_id,old_protocol):
                if old and old!=preferred:aliases[old]=preferred
            x['id']=x['protocol']=preferred
    for code,process in inbox:
        target=aliases.get(process,process)
        if not re.fullmatch(r'REG-\d{5}',code):
            new=target if re.fullmatch(r'REG-\d{5}',target or '') and target not in {r[0] for r in inbox} else allocate()
            aliases[code]=new
            c.execute('UPDATE inbox SET code=?,process=? WHERE code=?',(new,target,code))
            changed=True
        elif target!=process:
            c.execute('UPDATE inbox SET process=? WHERE code=?',(target,code));changed=True
    for x in items:
        old=x.get('requestCode')
        if old in aliases:x['requestCode']=aliases[old];changed=True
    for old,new in aliases.items():
        c.execute('INSERT OR IGNORE INTO protocol_alias(old_code,new_code) VALUES(?,?)',(old,new))
    return changed

def ready(c):
    return bool(c.execute("SELECT 1 FROM users WHERE role='master' AND status='approved'").fetchone())
def limit(key,count,seconds):
    with lock:
        q=attempts.setdefault(key,deque())
        now=time.monotonic()
        while q and q[0]<now-seconds:q.popleft()
        if len(q)>=count:return False
        q.append(now)
        return True
def timestamp():
    return datetime.now(timezone.utc).isoformat()

def session_user(token):
    with lock:
        now=time.monotonic()
        for k in list(sessions):
            if sessions[k][1]<now:del sessions[k]
        stored=sessions.get(token)
        if not stored:return None
        with db() as c:
            row=c.execute("SELECT id,name,email,CASE WHEN role='master' THEN 'master' ELSE access_level END,status FROM users WHERE id=? AND status='approved'",(stored[0],)).fetchone()
        if not row:
            sessions.pop(token,None)
            return None
        return dict(zip(('id','name','email','role','status'),row))

def valid(token):
    return session_user(token) is not None

def digest(pw,salt):
    return hashlib.scrypt(pw.encode(),salt=salt,n=32768,r=8,p=3,maxmem=67108864)

def credentials(d):
    email=d.get('email')
    pw=d.get('password')
    if not isinstance(email,str) or not isinstance(pw,str):raise ValueError()
    email=email.strip().lower()
    if len(email)>254 or not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',email) or len(pw)>256:raise ValueError()
    return email,pw

def login(d):
    email,pw=credentials(d)
    with lock,db() as c:
        if not limit(('login',email),10,300) or not limit('login-total',100,300):return 429,{'error':'Aguarde cinco minutos e tente novamente.'}
        if not ready(c):
            value=d.get('setup','')
            if not isinstance(value,str) or not hmac.compare_digest(value.strip().upper().encode(),setup.encode()):
                return 403,{'error':'Confira o código exibido na janela do servidor.'}
            if len(pw.strip())<12:return 400,{'error':'Crie uma senha com pelo menos 12 caracteres.'}
            salt=secrets.token_bytes(16);hashed=digest(pw,salt);uid=secrets.token_hex(16)
            c.execute('INSERT INTO users(id,name,email,salt,digest,role,status,created) VALUES(?,?,?,?,?,?,?,?)',(uid,'Master',email,salt,hashed,'master','approved',timestamp()))
            # Preserve the legacy master record for compatibility with existing installations.
            c.execute('INSERT OR IGNORE INTO account(id,email,salt,digest) VALUES(1,?,?,?)',(email,salt,hashed))
        row=c.execute("SELECT id,name,email,CASE WHEN role='master' THEN 'master' ELSE access_level END,status,salt,digest FROM users WHERE email=?",(email,)).fetchone()
        if not row or not hmac.compare_digest(digest(pw,row[5]),row[6]):
            return 401,{'error':'E-mail ou senha inválidos.'}
        if row[4]=='pending':return 403,{'error':'Cadastro aguardando aprovação do master.'}
        if row[4]!='approved':return 403,{'error':'Cadastro sem autorização de acesso. Entre em contato com o master.'}
        attempts.pop(('login',email),None)
        token=secrets.token_urlsafe(32)
        sessions[token]=(row[0],time.monotonic()+8*3600)
        return 200,dict(token=token,user=dict(zip(('id','name','email','role','status'),row[:5])))

def register(d):
    email,pw=credentials(d)
    raw=d.get('name')
    if not isinstance(raw,str) or len(raw)>100:raise ValueError()
    name=' '.join(raw.split())
    if len(name)<2:return 400,{'error':'Informe seu nome completo.'}
    if len(pw.strip())<12:return 400,{'error':'Crie uma senha com pelo menos 12 caracteres.'}
    with lock,db() as c:
        if not ready(c):return 409,{'error':'O master precisa concluir o primeiro acesso.'}
        if not limit('signup',20,300):return 429,{'error':'Aguarde cinco minutos para tentar novamente.'}
        if c.execute('SELECT 1 FROM users WHERE email=?',(email,)).fetchone():
            return 409,{'error':'Já existe um cadastro com esse e-mail. Fale com o master se precisar de ajuda.'}
        salt=secrets.token_bytes(16)
        c.execute('INSERT INTO users(id,name,email,salt,digest,role,status,created) VALUES(?,?,?,?,?,?,?,?)',(secrets.token_hex(16),name,email,salt,digest(pw,salt),'member','pending',timestamp()))
        return 201,{'status':'pending'}

def users_api(route,d,token):
    with lock:
        user=session_user(token)
        if not user:return 401,{'error':'Sessão encerrada. Entre novamente.'}
        if user['role']!='master':return 403,{'error':'Apenas o master pode gerenciar usuários.'}
        with db() as c:
            if route=='/users/list':
                cols=('id','name','email','role','status','created','decided','decidedBy')
                rows=[dict(zip(cols,row)) for row in c.execute("SELECT id,name,email,CASE WHEN role='master' THEN 'master' ELSE access_level END,status,created,decided,decided_by FROM users ORDER BY CASE status WHEN 'pending' THEN 0 WHEN 'approved' THEN 1 ELSE 2 END, created DESC")]
                return 200,dict(rows=rows)
            if route=='/users/level':
                uid,level=d.get('id'),d.get('level')
                if level not in ('manager','operational','viewer') or not isinstance(uid,str):raise ValueError()
                if c.execute("UPDATE users SET access_level=?,decided=?,decided_by=? WHERE id=? AND role!='master'",(level,timestamp(),user['email'],uid)).rowcount!=1:return 403,{'error':'Usuário protegido ou não localizado.'}
                for k in list(sessions):
                    if sessions[k][0]==uid:del sessions[k]
                return 200,{'ok':True}
            if route=='/users/decision':
                uid=d.get('id');action=d.get('action')
                if not isinstance(uid,str) or not re.fullmatch(r'[0-9a-f]{32}',uid) or action not in ('approve','reject','block'):
                    raise ValueError()
                c.execute('BEGIN IMMEDIATE')
                row=c.execute("SELECT role,status FROM users WHERE id=?",(uid,)).fetchone()
                if not row:return 404,{'error':'Cadastro não localizado.'}
                if row[0]=='master':return 403,{'error':'O acesso master não pode ser alterado por aqui.'}
                allowed={'approve':('pending','rejected','blocked'),'reject':('pending',),'block':('approved',)}
                new={'approve':'approved','reject':'rejected','block':'blocked'}[action]
                if row[1] not in allowed[action]:return 409,{'error':'O cadastro foi atualizado. Recarregue a lista.'}
                c.execute('UPDATE users SET status=?,decided=?,decided_by=? WHERE id=?',(new,timestamp(),user['email'],uid))
                for k in list(sessions):
                    if sessions[k][0]==uid:del sessions[k]
                return 200,{'status':new}
        return 404,{}

def request(d):
    def field(k,n):
        a=d.get(k,'')
        if not isinstance(a,str) or len(a)>n:raise ValueError()
        return ' '.join(a.split())
    data={k:field(k,n) for k,n in [('name',100),('contact',160),('service',80),('note',500),('company',160),('cnpj',22)]}
    data['client']=d.get('client') is True
    if 'ecpf' in d:data['ecpf']=d.get('ecpf') is True
    cnpj=re.sub(r'[./ -]','',data['cnpj']).upper()
    if cnpj:
        if not re.fullmatch(r'[0-9A-Z]{12}[0-9]{2}',cnpj) or len(set(cnpj))==1:
            return 400,{'error':'Confira o CNPJ.'}
        for k in [12,13]:
            total=sum((ord(c)-48)*((k-1-i)%8+2) for i,c in enumerate(cnpj[:k]))
            if (11-total%11)%10!=int(cnpj[k]):return 400,{'error':'Confira os dígitos do CNPJ.'}
    if data['service'] not in SERVICES or len(data['name'])<2:raise ValueError()
    contact=data['contact']
    if not (re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+',contact) or (re.fullmatch(r'[+0-9(). -]+',contact) and 10<=len(re.sub(r'\D','',contact))<=13)):
        return 400,{'error':'Informe um e-mail ou telefone com DDD.'}
    if not limit('request',60,60):return 429,{'error':'Aguarde um minuto antes de tentar novamente.'}
    with lock,db() as c:
        c.execute('BEGIN IMMEDIATE')
        code=protocol(c)
        c.execute('INSERT INTO inbox VALUES(?,?,?,?,?)',(code,datetime.now(timezone.utc).isoformat(),json.dumps(data),'Nova',''))
    return 201,dict(code=code)
MAX_FILE=25*1024*1024
MAX_BATCH=40*1024*1024
KEY_RE=r'[0-9a-f]{32}'
def ensure_keys(obj):
    changed=False
    keys=set()
    for x in obj['items']:
        key=x.get('attachmentKey','')
        if not isinstance(key,str) or not re.fullmatch(KEY_RE,key) or key in keys:
            key=secrets.token_hex(16)
            x['attachmentKey']=key
            changed=True
        keys.add(key)
    return changed

def file_type(name,body):
    ext=Path(name).suffix.lower()
    tests={
        '.pdf':('application/pdf',body.startswith(b'%PDF-')),
        '.zip':('application/zip',body.startswith((b'PK\x03\x04',b'PK\x05\x06',b'PK\x07\x08'))),
        '.png':('image/png',body.startswith(b'\x89PNG\r\n\x1a\n')),
        '.jpg':('image/jpeg',body.startswith(b'\xff\xd8\xff')),
        '.jpeg':('image/jpeg',body.startswith(b'\xff\xd8\xff')),
        '.gif':('image/gif',body.startswith((b'GIF87a',b'GIF89a'))),
        '.webp':('image/webp',body.startswith(b'RIFF') and body[8:12]==b'WEBP'),
        '.bmp':('image/bmp',body.startswith(b'BM')),
        '.tif':('image/tiff',body.startswith((b'II*\x00',b'MM\x00*'))),
        '.tiff':('image/tiff',body.startswith((b'II*\x00',b'MM\x00*')))
    }
    mime,ok=tests.get(ext,('',False))
    if not ok:raise ValueError('Formato de documento incompatível.')
    return mime

def named_file(original,label):
    ext=Path(original).suffix
    if label is None:return original
    if not isinstance(label,str):raise ValueError('Nome de arquivo inválido.')
    label=label.strip()
    if ext and label.lower().endswith(ext.lower()):label=label[:-len(ext)].rstrip()
    if not label or label in ('.','..') or label.endswith('.') or len(label+ext)>240 or any(ord(ch)<32 or ch in '<>:"/\\|?*' for ch in label):
        raise ValueError('Nome de arquivo inválido.')
    if re.fullmatch(r'(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])',label.split('.')[0],re.I):raise ValueError('Nome de arquivo inválido.')
    return label+ext

def document_meta(row):
    id,k,n,m,size,t,a,shared,original,hint,payment=row
    return dict(id=id,key=k,name=n,mime=m,size=size,created=t,author=a,shared=bool(shared),originalName=original or n,signatureHint=json.loads(hint),osPayment=json.loads(payment))
META_SQL='SELECT id,process_key,name,mime,size,created,author,shared,original_name,signature_hint,os_payment FROM attachments'

def write_attachments(c,obj,batch):
    if not batch:return []
    key=batch['key']
    if not any(x.get('attachmentKey')==key for x in obj['items']):raise ValueError('Processo inexistente.')
    author=batch['author'].strip()
    files=batch['files']
    if not author or len(author)>160 or not isinstance(files,list) or not 1<=len(files)<=50:raise ValueError('Confira autor e arquivos.')
    total=0; result=[]
    for f in files:
        name=f['name']
        if not isinstance(name,str) or not 1<=len(name)<=240 or any(ord(ch)<32 or ch in '/\\' for ch in name):raise ValueError('Nome de arquivo inválido.')
        try:body=base64.b64decode(f['data'],validate=True)
        except (ValueError,binascii.Error):raise ValueError('Arquivo inválido.')
        size=len(body);total+=size
        if not 0<size<=MAX_FILE or total>MAX_BATCH:raise ValueError('Limite de 25 MB por arquivo e 40 MB por envio.')
        mime=file_type(name,body)
        original=name
        name=named_file(original,f.get('label'))
        shared=int(f.get('shared') is True)
        hint=f.get('signatureHint') or {}
        if not isinstance(hint,dict):raise ValueError('Dados de assinatura inválidos.')
        if hint:
            if mime!='application/pdf' or hint.get('channel') not in ('email','whatsapp') or any(not isinstance(hint.get(k),str) or len(hint[k])>n or any(ord(ch)<32 for ch in hint[k]) for k,n in [('name',120),('contact',254)]):
                raise ValueError('Dados de assinatura inválidos.')
            hint={k:hint[k] for k in ('name','contact','channel')}
        hint=json.dumps(hint,ensure_ascii=False)
        payment=f.get('osPayment') or {}
        if payment:
            if mime!='application/pdf' or not isinstance(payment,dict) or type(payment.get('amount')) is not int or not 0<payment['amount']<=9999999999 or payment.get('service') not in SERVICES or payment.get('mode') not in ('À vista','Parcelado') or type(payment.get('installments')) is not int or not 1<=payment['installments']<=12 or (payment['mode']=='À vista' and payment['installments']!=1) or (payment['mode']=='Parcelado' and payment['installments']<2):
                raise ValueError('Dados de pagamento inválidos.')
            # Optional itemization for new O.S.; legacy records remain valid.
            if any(k in payment for k in ('baseAmount','eCPF','eCNPJ')):
                base,ecpf,ecnpj=payment.get('baseAmount'),payment.get('eCPF'),payment.get('eCNPJ')
                if type(base) is not int or base<0 or type(ecpf) is not bool or type(ecnpj) is not bool or payment['amount']!=base+12317*ecpf+18267*ecnpj:
                    raise ValueError('Valor dos certificados e da ordem de serviço divergente.')
                payment={k:payment[k] for k in ('amount','service','mode','installments','baseAmount','eCPF','eCNPJ')}
            else:
                payment={k:payment[k] for k in ('amount','service','mode','installments')}
        payment=json.dumps(payment,ensure_ascii=False)

        id=secrets.token_hex(16); created=datetime.now(timezone.utc).isoformat()
        c.execute('INSERT INTO attachments(id,process_key,name,mime,size,created,author,content,shared,original_name,signature_hint,os_payment) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(id,key,name,mime,size,created,author,body,shared,original,hint,payment))
        result.append(document_meta((id,key,name,mime,size,created,author,shared,original,hint,payment)))
    return result

def attachments_api(c,route,d):
    obj=json.loads(c.execute('SELECT body FROM data').fetchone()[0])
    keys={x.get('attachmentKey') for x in obj['items']}
    if route=='/documents/list':
        return 200,dict(rows=[document_meta(row) for row in c.execute(META_SQL+' WHERE id NOT IN (SELECT id FROM document_trash) ORDER BY created DESC') if row[1] in keys])
    if route=='/documents/add':
        c.execute('BEGIN IMMEDIATE')
        obj=json.loads(c.execute('SELECT body FROM data').fetchone()[0])
        return 201,dict(rows=write_attachments(c,obj,d))
    if route=='/documents/update':
        c.execute('BEGIN IMMEDIATE')
        obj=json.loads(c.execute('SELECT body FROM data').fetchone()[0])
        keys={x.get('attachmentKey') for x in obj['items']}
        row=c.execute(META_SQL+' WHERE id=? AND id NOT IN (SELECT id FROM document_trash)',(d['id'],)).fetchone()
        if not row or row[1] not in keys:return 404,{'error':'Documento não localizado.'}
        if type(d.get('shared')) is not bool or not isinstance(d.get('label'),str):raise ValueError('Nome de arquivo inválido.')
        name=named_file(row[8] or row[2],d['label'])
        c.execute('UPDATE attachments SET name=?,shared=? WHERE id=?',(name,int(d['shared']),d['id']))
        updated=c.execute(META_SQL+' WHERE id=? AND id NOT IN (SELECT id FROM document_trash)',(d['id'],)).fetchone()
        return 200,dict(row=document_meta(updated))
    if route=='/documents/delete':
        c.execute('BEGIN IMMEDIATE')
        aid=d.get('id')
        row=c.execute('SELECT process_key FROM attachments WHERE id=?',(aid,)).fetchone()
        if not row or row[0] not in keys:return 404,{'error':'Documento não localizado.'}
        if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='clicksign_requests'").fetchone():
            if c.execute('SELECT 1 FROM clicksign_requests WHERE attachment_id=?',(aid,)).fetchone():
                return 409,{'error':'Este documento possui histórico de assinatura. Preserve o registro e anexe uma nova versão.'}
        if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='os_charges'").fetchone():
            if c.execute('SELECT 1 FROM os_charges WHERE attachment_id=?',(aid,)).fetchone():
                return 409,{'error':'Documento vinculado a cobrança. Não é possível excluir.'}
        c.execute('INSERT OR IGNORE INTO document_trash VALUES(?,?,?)',(aid,operations.stamp(),d.get('author','')))
        return 200,{'deleted':True}
    if route=='/documents/download':
        row=c.execute('SELECT process_key,name,mime,content FROM attachments WHERE id=? AND id NOT IN (SELECT id FROM document_trash)',(d['id'],)).fetchone()
        if not row or row[0] not in keys:return 404,{'error':'Documento não localizado.'}
        return 200,dict(name=row[1],mime=row[2],data=base64.b64encode(row[3]).decode('ascii'))
    return 404,{}

def api(route,d,token):
    if route=='/request':return request(d)
    if route=='/track':return track(d)
    if route=='/track/file':return public_file(d)
    if route=='/login':return login(d)
    if route=='/register':return register(d)
    if route.startswith('/users/'):return users_api(route,d,token)
    user=session_user(token)
    if not user:return 401,{'error':'Sessão encerrada. Entre novamente.'}
    if user['role']=='viewer' and route not in ('/load','/logout','/inbox','/documents/list','/documents/download'):return 403,{'error':'Acesso somente para consulta.'}
    if route=='/logout':
        with lock:sessions.pop(token,None)
        return 200,{}
    with db() as c:
        if route.startswith('/documents/'):
            d['author']=user['name']
            result=attachments_api(c,route,d)
            if route in ('/documents/add','/documents/update','/documents/delete') and result[0]<300:operations.audit(c,user,route,str(d.get('id',d.get('key',''))))
            return result
        if route=='/load':
            rev,body=c.execute('SELECT rev,body FROM data').fetchone()
            return 200,dict(rev=rev,data=json.loads(body))
        if route=='/inbox':
            return 200,dict(rows=[dict(json.loads(b),code=k,created=t,state=s,process=p) for k,t,b,s,p in c.execute('SELECT * FROM inbox ORDER BY created DESC')])
        if route=='/handle':
            if d['state'] not in ('Nova','Arquivada'):raise ValueError()
            if c.execute("UPDATE inbox SET state=? WHERE code=? AND process=''",(d['state'],d['code'])).rowcount!=1:return 409,{'error':'Atualize a lista de solicitações.'}
            return 200,{}
        if route=='/save':
            obj=d['data']
            if obj['version']!=1 or not all(isinstance(obj[k],list) for k in ('clients','items')):raise ValueError()
            ensure_keys(obj)
            seen=set()
            for x in obj['items']:
                pr=normalize(x.get('protocol',''))
                if pr and pr in seen:return 409,{'error':'O protocolo principal já pertence a outro processo.'}
                if pr:seen.add(pr)
            c.execute('BEGIN IMMEDIATE')
            rev=c.execute('SELECT rev FROM data').fetchone()[0]
            if d['rev']!=rev:return 409,{'error':'Outra aba salvou alterações. Recarregue a página e entre novamente.'}
            old=json.loads(c.execute('SELECT body FROM data').fetchone()[0])
            operations.validate(old,obj,user)
            if user['role']!='master' and any(obj.get(k)!=old.get(k) for k in ('clients','sync','clientSource')):
                return 403,{'error':'Somente o master pode alterar a base de clientes.'}
            reserved={r[0] for r in c.execute('SELECT code FROM inbox')}
            prior={x.get('attachmentKey'):x for x in old['items']}
            for x in obj['items']:
                previous=prior.get(x.get('attachmentKey'))
                if previous and (x.get('protocol')!=previous.get('protocol') or x.get('id')!=previous.get('id')):
                    return 409,{'error':'O protocolo e o número do processo são permanentes.'}
                pr=x.get('protocol','')
                if not previous and pr in reserved and pr!=d.get('source'):
                    return 409,{'error':'Protocolo reservado para uma solicitação. Feche e crie novamente.'}
                if not previous and x.get('id')!=pr:
                    return 409,{'error':'O número do processo deve ser o protocolo.'}
            if d.get('source'):
                code=d['source']
                proc=obj['items'][0]
                if proc.get('requestCode')!=code or proc.get('protocol')!=code:raise ValueError()
                if c.execute("UPDATE inbox SET state='Convertida',process=? WHERE code=? AND state='Nova'",(proc['id'],code)).rowcount!=1:
                    return 409,{'error':'Pedido já tratado. Atualize a caixa de solicitações.'}
            batch=d.get('attachments')
            if batch:batch['author']=user['name']
            files=write_attachments(c,obj,batch)
            operations.project(c,obj)
            for x in obj['items']:
                if prior.get(x.get('attachmentKey'))!=x:operations.audit(c,user,'Salvar processo',x['id'])
            c.execute('UPDATE data SET rev=?,body=? WHERE id=1',(rev+1,json.dumps(obj,ensure_ascii=False)))
            return 200,dict(rev=rev+1,documents=files,data=obj)
    return 404,{}

STATES=['Triagem documental','Viabilidade e consultas','Elaboração de atos e DBE','Assinaturas e taxas','Protocolo no órgão','Exigência / saneamento','Deferido / registros','Inscrições e licenças','Concluído','Indeferido','Cancelado']
def protocol(c):
    used={r[0] for r in c.execute('SELECT code FROM inbox')}
    for x in json.loads(c.execute('SELECT body FROM data').fetchone()[0])['items']:
        used.update([x.get('protocol'),x.get('id')])
    if len(used)>=100000:
        free=[f'REG-{n:05d}' for n in range(100000) if f'REG-{n:05d}' not in used]
        if not free:raise ValueError('Todos os protocolos estão em uso.')
        return secrets.choice(free)
    while True:
        v=f'REG-{secrets.randbelow(100000):05d}'
        if v not in used:return v
def normalize(s):
    return ''.join(s.upper().split()) if isinstance(s,str) else ''
def tracked_process(c,code):
    if not isinstance(code,str):return None
    code=normalize(code)
    if not code or len(code)>180:return None
    obj=json.loads(c.execute('SELECT body FROM data').fetchone()[0])
    alias=c.execute('SELECT new_code FROM protocol_alias WHERE old_code=?',(code,)).fetchone()
    if alias:code=normalize(alias[0])
    matches=[x for x in obj['items'] if code in (normalize(x.get('protocol','')),normalize(x.get('id','')),normalize(x.get('requestCode','')))]
    if len(matches)!=1:return None
    x=matches[0]
    if x.get('status') not in STATES or x.get('service') not in SERVICES:return None
    return x

def track(d):
    if not limit('track',60,60):return 429,{'error':'Aguarde um minuto para tentar novamente.'}
    missing=(404,{'error':'Protocolo não localizado. Confira o número com a equipe.'})
    with db() as c:
        c.execute('BEGIN')
        x=tracked_process(c,d.get('code'))
        if x is None:
            entry=c.execute('SELECT body,state FROM inbox WHERE code=?',(normalize(d.get('code','')),)).fetchone()
            if entry and entry[1]!='Convertida':
                return 200,dict(service=json.loads(entry[0])['service'],status='Recebido' if entry[1]=='Nova' else 'Cancelado',events=[],documents=[])
            return missing
        docs=[dict(id=id,name=n,size=size,mime=mime) for id,n,size,mime in c.execute('SELECT id,name,size,mime FROM attachments WHERE process_key=? AND shared=1 AND id NOT IN (SELECT id FROM document_trash) ORDER BY created DESC',(x.get('attachmentKey'),))]
    events=[]
    for l in reversed(x['log']):
        st=l.get('status')
        if st in STATES and (not events or events[-1][0]!=st):
            dt=l.get('at','')
            events.append([st,dt if re.fullmatch(r'\d{2}/\d{2}/\d{4},? \d\d:\d\d(:\d\d)?',dt) else ''])
    return 200,dict(service=x['service'],status=x['status'],events=events,documents=docs)

def public_file(d):
    if not limit('track-file',30,60):return 429,{'error':'Aguarde um minuto para tentar novamente.'}
    missing=(404,{'error':'Documento não disponível. Atualize a consulta.'})
    id=d.get('id')
    if not isinstance(id,str) or not re.fullmatch(KEY_RE,id):return missing
    with db() as c:
        c.execute('BEGIN')
        x=tracked_process(c,d.get('code'))
        if x is None:return missing
        row=c.execute('SELECT name,mime,content FROM attachments WHERE id=? AND process_key=? AND shared=1 AND id NOT IN (SELECT id FROM document_trash)',(id,x.get('attachmentKey'))).fetchone()
        if not row:return missing
        return 200,dict(name=row[0],mime=row[1],data=base64.b64encode(row[2]).decode('ascii'))
