"""Regula+ 2.6 — operational records, audit, backups and relational projection."""
import json, sqlite3, secrets, time, re, os
from pathlib import Path
from datetime import datetime, timezone
def stamp(): return datetime.now(timezone.utc).isoformat()
def dump(v): return json.dumps(v,ensure_ascii=False,separators=(',',':'))
def init(c):
    c.executescript("""
    CREATE TABLE IF NOT EXISTS process_records(key TEXT PRIMARY KEY, protocol TEXT UNIQUE NOT NULL, status TEXT, owner TEXT, due TEXT, body TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS client_records(key TEXT PRIMARY KEY, body TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS audit_events(id INTEGER PRIMARY KEY, at TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, target TEXT NOT NULL, detail TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS work_tasks(id TEXT PRIMARY KEY, process_key TEXT NOT NULL, title TEXT NOT NULL, owner TEXT NOT NULL, due TEXT, done INTEGER DEFAULT 0, created TEXT NOT NULL, author TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS process_notes(id TEXT PRIMARY KEY, process_key TEXT NOT NULL, body TEXT NOT NULL, created TEXT NOT NULL, author TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS process_extra(process_key TEXT PRIMARY KEY, priority TEXT DEFAULT 'Normal', agency_due TEXT DEFAULT '', reason TEXT DEFAULT '', archived INTEGER DEFAULT 0);
    CREATE TABLE IF NOT EXISTS document_trash(id TEXT PRIMARY KEY, deleted_at TEXT NOT NULL, deleted_by TEXT NOT NULL);
    """)
def project(c,obj):
    # Maintain queryable relational records in the same transaction as the legacy snapshot.
    records=[(x['attachmentKey'],x.get('protocol') or x['id'],x.get('status'),x.get('owner'),x.get('due'),dump(x)) for x in obj['items']]
    current={r[0]:r[1:] for r in c.execute('SELECT key,protocol,status,owner,due,body FROM process_records')}
    desired={r[0] for r in records}
    c.executemany('DELETE FROM process_records WHERE key=?',[(k,) for k in current.keys()-desired])
    c.executemany('INSERT INTO process_records VALUES(?,?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET protocol=excluded.protocol,status=excluded.status,owner=excluded.owner,due=excluded.due,body=excluded.body',[r for r in records if current.get(r[0])!=r[1:]])
    clients=[(str(i),dump(x)) for i,x in enumerate(obj['clients'])]
    prior=dict(c.execute('SELECT key,body FROM client_records'))
    c.executemany('DELETE FROM client_records WHERE key=?',[(k,) for k in prior.keys()-{r[0] for r in clients}])
    c.executemany('INSERT INTO client_records VALUES(?,?) ON CONFLICT(key) DO UPDATE SET body=excluded.body',[r for r in clients if prior.get(r[0])!=r[1]])
def audit(c,user,action,target='',detail=''):
    c.execute('INSERT INTO audit_events(at,actor,action,target,detail) VALUES(?,?,?,?,?)',(stamp(),user['id']+' · '+user['name'],action,target,str(detail)[:2000]))
def backup(root,automatic=False):
    root=Path(root); dest=root/'Backups';dest.mkdir(exist_ok=True)
    day=datetime.now().strftime('%Y%m%d')
    if automatic and any(x.name.startswith(day+'-') and (x/'regula.sqlite').exists() for x in dest.iterdir() if x.is_dir()):return 'Backup diário existente'
    label=datetime.now().strftime('%Y%m%d-%H%M%S')+'-'+secrets.token_hex(2)
    folder=dest/label;folder.mkdir()
    for n in ('regula.sqlite','avisos.sqlite'):
        if not (root/n).exists():continue
        with sqlite3.connect(root/n) as src,sqlite3.connect(folder/n) as dst:src.backup(dst)
    return label
def validate(old,obj,user):
    from portal import SERVICES,STATES
    previous={x['attachmentKey']:x for x in old['items']}
    current={x.get('attachmentKey'):x for x in obj['items']}
    if len(current)!=len(obj['items']):raise ValueError('Processos duplicados.')
    if set(previous)-set(current):raise ValueError('Use o arquivamento; exclusão de processos não é permitida.')
    ids=set()
    fields=('status','service','owner','uf','dest','due','action','c','notify')
    for k,x in current.items():
        p=previous.get(k)
        if p and x.get('requestCode')!=p.get('requestCode'):raise ValueError('Vínculo de solicitação permanente.')
        if p==x:continue
        if not isinstance(x.get('c'),dict) or not isinstance(x['c'].get('name'),str) or not x['c']['name'].strip():raise ValueError('Empresa inválida.')
        identifier=x.get('id')
        if not isinstance(identifier,str) or identifier in ids or not re.fullmatch(r'REG-\d{5}',identifier) or identifier!=x.get('protocol'):raise ValueError('Protocolo inválido.')
        ids.add(identifier)
        if x.get('status') not in STATES or x.get('service') not in SERVICES or not isinstance(x.get('owner'),str) or not x['owner'].strip():raise ValueError('Status, serviço ou responsável inválido.')
        if x.get('uf') not in 'AC AL AP AM BA CE DF ES GO MA MT MS MG PA PB PR PE PI RJ RN RS RO RR SC SP SE TO'.split():raise ValueError('UF inválida.')
        if x.get('due'):
            datetime.strptime(x['due'],'%Y-%m-%d')
        oldlog=p.get('log',[]) if p else []
        supplied=x.get('log',[])
        if not isinstance(supplied,list):raise ValueError('Histórico inválido.')
        changed=not p or any(x.get(f)!=p.get(f) for f in fields)
        # Never accept client-supplied historical entries or authors. Only new note and event metadata.
        if changed or len(supplied)>len(oldlog):
            entry=supplied[0] if supplied and isinstance(supplied[0],dict) else {}
            log={f:x.get(f) for f in fields};log.update(id=identifier,protocol=identifier,by=user['name'],actorId=user['id'],at=datetime.now().strftime('%d/%m/%Y, %H:%M:%S'),note=str(entry.get('note',''))[:1000])
            if isinstance(entry.get('event'),str) and re.fullmatch(r'[0-9a-f-]{36}',entry['event']):
                log['event']=entry['event'];log['ts']=int(time.time()*1000);log['result']={ch:'Solicitado' for ch in x.get('notify',{}) if ch in ('mail','wa')}
            x['log']=[log,*oldlog]
        else:x['log']=oldlog
def api(route,d,token,portal,root):
    u=portal.session_user(token)
    if not u:return 401,{'error':'Sessão encerrada.'}
    master=u['role']=='master';edit=u['role']!='viewer'
    with portal.db() as c:
        c.row_factory=sqlite3.Row
        if route=='/ops/list':
            return 200,{k:[dict(r) for r in c.execute(q)] for k,q in {
              'tasks':'SELECT * FROM work_tasks ORDER BY done,due,created',
              'notes':'SELECT * FROM process_notes ORDER BY created DESC',
              'extra':'SELECT * FROM process_extra',
              'orders':"""SELECT a.id,a.process_key,a.name,a.created,a.os_payment AS payment,
                  (SELECT status FROM clicksign_requests s WHERE s.attachment_id=a.id ORDER BY created DESC LIMIT 1) AS signature,
                  (SELECT status FROM os_charges p WHERE p.attachment_id=a.id) AS payment_status,
                  (SELECT url FROM os_charges p WHERE p.attachment_id=a.id) AS url
                  FROM attachments a WHERE a.name LIKE 'OS-%' AND a.id NOT IN (SELECT id FROM document_trash) ORDER BY a.created DESC""",
              'trash':'SELECT a.id,a.name,a.process_key,t.deleted_at,t.deleted_by FROM attachments a JOIN document_trash t ON a.id=t.id'
            }.items() if k!='trash' or master}
        if route=='/ops/audit':
            if not master:return 403,{'error':'Apenas master.'}
            return 200,{'rows':[dict(r) for r in c.execute('SELECT * FROM audit_events ORDER BY id DESC LIMIT 500')]}
        if route=='/ops/backup':
            if not master:return 403,{'error':'Apenas master.'}
            label=backup(root);audit(c,u,'Backup',label);return 200,{'name':label}
        if not edit:return 403,{'error':'Acesso somente para consulta.'}
        if route=='/ops/restore-document':
            if not master:return 403,{'error':'Apenas master.'}
            c.execute('DELETE FROM document_trash WHERE id=?',(d['id'],));audit(c,u,'Restaurar documento',d['id']);return 200,{}
        if route=='/ops/task-toggle':
            if c.execute('UPDATE work_tasks SET done=? WHERE id=?',(int(d.get('done') is True),d['id'])).rowcount!=1:return 404,{'error':'Tarefa inexistente.'}
            audit(c,u,'Atualizar tarefa',d['id']);return 200,{}
        key=d.get('key')
        if not c.execute('SELECT 1 FROM process_records WHERE key=?',(key,)).fetchone():return 404,{'error':'Processo inexistente.'}
        if route=='/ops/task':
            title=str(d.get('title','')).strip()[:200]; owner=str(d.get('owner','')).strip()[:120];due=str(d.get('due',''))[:10]
            if not title or not owner:raise ValueError('Informe tarefa e responsável.')
            if due:datetime.strptime(due,'%Y-%m-%d')
            c.execute('INSERT INTO work_tasks VALUES(?,?,?,?,?,0,?,?)',(secrets.token_hex(16),key,title,owner,due,stamp(),u['name']))
        elif route=='/ops/note':
            body=str(d.get('body','')).strip()[:2000]
            if not body:raise ValueError('Informe comentário.')
            c.execute('INSERT INTO process_notes VALUES(?,?,?,?,?)',(secrets.token_hex(16),key,body,stamp(),u['name']))
        elif route=='/ops/extra':
            priority=d.get('priority')
            if priority not in ('Baixa','Normal','Alta','Urgente'):raise ValueError('Prioridade inválida.')
            due=str(d.get('agency_due',''))[:10]
            if due:datetime.strptime(due,'%Y-%m-%d')
            c.execute('INSERT OR REPLACE INTO process_extra VALUES(?,?,?,?,?)',(key,priority,due,str(d.get('reason',''))[:500],int(d.get('archived') is True)))
        else:return 404,{'error':'Operação inexistente.'}
        audit(c,u,route,key);return 200,{'ok':True}


def backup_worker(root):
    while True:
        try:backup(root,automatic=True)
        except (OSError,sqlite3.Error):pass
        time.sleep(3600)
