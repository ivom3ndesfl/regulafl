/* Regula+ 2.6 — gestão operacional, sem dependências externas */
let opsState={tasks:[],notes:[],extra:[],orders:[],trash:[]};
let opsDemo=structuredClone(opsState);
const opTitle={11:'Minhas tarefas',12:'Agenda',13:'Ordens de Serviço',14:'Pagamentos',15:'Auditoria e backup',16:'Arquivados',17:'Central de notificações'};
function opItem(key){return db.items.find(x=>x.attachmentKey===key)}
function opExtra(key){return opsState.extra.find(x=>x.process_key===key)||{priority:'Normal',agency_due:'',reason:'',archived:0}}
function opOpen(key){let i=db.items.findIndex(x=>x.attachmentKey===key);if(i>=0){if($('modal').open)$('modal').close();edit(i)}}
function opDate(v){return v?fmt(v.slice(0,10)):'—'}
function opMoney(v){return osCurrency(Number(v||0)/100)}
function opTable(head,body){return '<div class="scroll"><table><thead><tr>'+head.map(h=>'<th>'+esc(h)+'</th>').join('')+'</tr></thead><tbody>'+body.join('')+'</tbody></table></div>'}
function opEmpty(s){return '<div class="empty">'+esc(s)+'</div>'}
function opCompany(key){let x=opItem(key);return x?'<button class="link" data-op-open="'+esc(key)+'">'+esc(x.id)+'</button><small>'+esc(x.c?.name)+'</small>':'Processo indisponível'}
function opBind(root){root.querySelectorAll('[data-op-open]').forEach(b=>b.onclick=()=>opOpen(b.dataset.opOpen))}
async function opLoad(){if(standalone){opsState=opsDemo;return}opsState=await api('/ops/list',{})}
async function opWrite(route,data){
 if(!canEdit())throw Error('Acesso somente para consulta.');
 if(!standalone){await api('/ops/'+route,data);await opLoad();return}
 const id=randomHex(16),base={id,process_key:data.key,author:currentUser.name,created:new Date().toISOString()};
 if(route==='task')opsDemo.tasks.push({...base,title:data.title,owner:data.owner,due:data.due,done:0});
 if(route==='note')opsDemo.notes.unshift({...base,body:data.body});
 if(route==='extra'){opsDemo.extra=opsDemo.extra.filter(x=>x.process_key!==data.key);opsDemo.extra.push({...data,process_key:data.key})}
 if(route==='task-toggle'){let t=opsDemo.tasks.find(x=>x.id===data.id);if(t)t.done=Number(data.done)}
 await opLoad()
}
function opCard(label,value){return '<section class="plot opMetric"><small>'+esc(label)+'</small><strong>'+esc(value)+'</strong></section>'}
async function operationsPage(p){
 const body=$('body');body.innerHTML='<div class="panel pad"><p>Carregando…</p></div>';
 try{await opLoad();if(page!==p||$('body')!==body)return;opDraw(p)}catch(e){body.innerHTML=opEmpty(e.message)}
}
function opDraw(p){
 const root=$('body');let html='';
 if(p===11){
  let who=filter.opWho||'',tasks=opsState.tasks.filter(t=>!who||t.owner===who);
  html='<div class="panel pad"><div class="row spread"><h2>Checklist de processos</h2><select id="taskWho"><option value="">Todos os responsáveis</option>'+opts([...new Set(opsState.tasks.map(t=>t.owner))],who)+'</select></div><p><small>Inclua tarefas manuais na ficha de cada processo.</small></p>'+
   (tasks.length?opTable(['Concluída','Tarefa','Processo','Responsável','Prazo'],tasks.map(t=>'<tr><td><input type="checkbox" data-task-toggle="'+esc(t.id)+'" '+(t.done?'checked ':'')+(!canEdit()?'disabled':'')+'></td><td>'+esc(t.title)+'</td><td>'+opCompany(t.process_key)+'</td><td>'+esc(t.owner)+'</td><td>'+opDate(t.due)+'</td></tr>')):opEmpty('Nenhuma tarefa cadastrada.'))+'</div>'
 }else if(p===12){
  let rows=db.items.filter(x=>openItem(x)&&!opExtra(x.attachmentKey).archived).flatMap(x=>[{x,date:x.due,kind:'Prazo interno'},{x,date:opExtra(x.attachmentKey).agency_due,kind:'Prazo do órgão'}]).filter(v=>v.date);
  rows.push(...opsState.tasks.filter(t=>!t.done&&t.due&&opItem(t.process_key)).map(t=>({x:opItem(t.process_key),date:t.due,kind:'Tarefa: '+t.title})));
  rows.sort((a,b)=>a.date.localeCompare(b.date));html='<div class="panel pad"><h2>Agenda de vencimentos</h2>'+opTable(['Prazo','Tipo','Processo','Responsável'],rows.map(r=>'<tr><td class="'+(r.date<day()?'late':'')+'">'+opDate(r.date)+'</td><td>'+esc(r.kind)+'</td><td>'+opCompany(r.x.attachmentKey)+'</td><td>'+esc(r.x.owner)+'</td></tr>'))+'</div>'
 }else if(p===13||p===14){
  let orders=opsState.orders.map(o=>({...o,meta:typeof o.payment==='string'?JSON.parse(o.payment):o.payment||{}})),paid=orders.filter(o=>o.payment_status==='PAID'),pending=orders.filter(o=>o.payment_status==='PENDING');
  html='<div class="opMetrics">'+opCard('Ordens de serviço',orders.length)+opCard('Aguardando assinatura',orders.filter(o=>!o.signature||o.signature==='running').length)+opCard('A receber',opMoney(pending.reduce((a,o)=>a+(o.meta.amount||0),0)))+opCard('Recebido',opMoney(paid.reduce((a,o)=>a+(o.meta.amount||0),0)))+'</div><div class="panel pad"><div class="row spread"><h2>'+opTitle[p]+'</h2><button onclick="operationsPage('+p+')">Atualizar</button></div>'+
  (orders.length?opTable(['Documento','Processo','Valor','Assinatura','Pagamento','Ações'],orders.map(o=>'<tr><td><b>'+esc(o.name)+'</b><small>'+opDate(o.created)+'</small></td><td>'+opCompany(o.process_key)+'</td><td>'+opMoney(o.meta.amount)+'</td><td>'+esc(({running:'Aguardando',closed:'Finalizada',canceled:'Cancelada'})[o.signature]||o.signature||'Não enviada')+'</td><td>'+esc(({PENDING:'Pendente',PAID:'Pago',EXPIRED:'Expirado',CANCELLED:'Cancelado',REFUNDED:'Estornado'})[o.payment_status]||'Sem cobrança')+'</td><td><button data-preview="'+esc(o.id)+'">Visualizar</button><button data-op-sign="'+esc(o.id)+'" data-key="'+esc(o.process_key)+'">Assinaturas</button></td></tr>')):opEmpty('Nenhuma ordem de serviço encontrada.'))+'</div>'
 }else if(p===15){
  html='<div class="panel pad"><div class="row spread"><h2>Backup e auditoria</h2><button id="opBackup" class="primary" '+(standalone?'disabled':'')+'>Criar backup agora</button></div><p>Os backups incluem os dois bancos SQLite e ficam na pasta Backups da instalação.</p><div id="opAudit">'+opEmpty('Carregando registros…')+'</div></div><div class="panel pad"><h2>Lixeira de documentos</h2>'+opTable(['Arquivo','Excluído em','Autor',''],(opsState.trash||[]).map(t=>'<tr><td>'+esc(t.name)+'</td><td>'+opDate(t.deleted_at)+'</td><td>'+esc(t.deleted_by)+'</td><td><button data-restore="'+esc(t.id)+'">Restaurar</button></td></tr>'))+'</div>'
 }else if(p===16){
  html='<div class="panel pad"><h2>Processos arquivados</h2>'+opTable(['Processo','Responsável','Status'],db.items.filter(x=>opExtra(x.attachmentKey).archived).map(x=>'<tr><td>'+opCompany(x.attachmentKey)+'</td><td>'+esc(x.owner)+'</td><td>'+pill(x.status)+'</td></tr>'))+'</div>'
 }else if(p===17){
  const rows=db.items.filter(x=>openItem(x)&&!opExtra(x.attachmentKey).archived&&(late(x)||x.status===states[5]||deadline(x,deadlineTypes[3])));
  html='<div class="panel pad"><h2>Pendências operacionais</h2>'+opTable(['Processo','Alerta','Responsável'],rows.map(x=>'<tr><td>'+opCompany(x.attachmentKey)+'</td><td>'+esc(late(x)?'Prazo vencido':x.status===states[5]?'Exigência':'Sem movimentação')+'</td><td>'+esc(x.owner)+'</td></tr>'))+'</div>'
 }
 root.innerHTML=html;opBind(root);
 if($('taskWho'))$('taskWho').onchange=e=>{filter.opWho=e.target.value;opDraw(p)};
 root.querySelectorAll('[data-task-toggle]').forEach(b=>b.onchange=async()=>{try{await opWrite('task-toggle',{id:b.dataset.taskToggle,done:b.checked});opDraw(p)}catch(e){toast(e.message);b.checked=!b.checked}});
 root.querySelectorAll('[data-preview]').forEach(b=>b.onclick=()=>opPreview(b.dataset.preview));
 root.querySelectorAll('[data-op-sign]').forEach(b=>b.onclick=()=>openSignatures(b.dataset.key,b.dataset.opSign));
 root.querySelectorAll('[data-restore]').forEach(b=>b.onclick=async()=>{try{await opWrite('restore-document',{id:b.dataset.restore});opDraw(p)}catch(e){toast(e.message)}});
 if($('opBackup'))$('opBackup').onclick=async()=>{try{let r=await api('/ops/backup',{});toast('Backup criado: '+r.name)}catch(e){toast(e.message)}};
 if(p===15){if(standalone)$('opAudit').textContent='Auditoria disponível somente no servidor.';else api('/ops/audit',{}).then(r=>{if($('opAudit'))$('opAudit').innerHTML=opTable(['Data','Autor','Ação','Registro'],r.rows.map(v=>'<tr><td>'+esc(new Date(v.at).toLocaleString('pt-BR'))+'</td><td>'+esc(v.actor.split(' · ').at(-1))+'</td><td>'+esc(v.action)+'</td><td>'+esc(v.target)+'</td></tr>'))}).catch(e=>toast(e.message))}
}
async function opProcess(key){
 let x=opItem(key);if(!x)return;const m=$('opsModal');m.innerHTML='<div class="row spread"><h2>Gestão do processo · '+esc(x.id)+'</h2><button onclick="$(\'opsModal\').close()">Fechar ×</button></div><p>Carregando…</p>';if(!m.open)m.showModal();
 try{await opLoad();if(!m.open)return;let extra=opExtra(key),tasks=opsState.tasks.filter(t=>t.process_key===key),notes=opsState.notes.filter(t=>t.process_key===key);
 m.innerHTML='<div class="row spread"><div><h2>'+esc(x.id)+'</h2><small>'+esc(x.c.name)+'</small></div><button onclick="$(\'opsModal\').close()">Fechar ×</button></div><section class="opSection"><h3>Prioridade e prazos</h3><form id="opExtraForm" class="form"><label>Prioridade<select name="priority">'+opts(['Baixa','Normal','Alta','Urgente'],extra.priority)+'</select></label><label>Prazo do órgão<input type="date" name="agency_due" value="'+esc(extra.agency_due)+'"></label><label class="wide">Motivo de atraso / pendência<input name="reason" maxlength="500" value="'+esc(extra.reason)+'"></label><label><input type="checkbox" name="archived" '+(extra.archived?'checked':'')+'> Arquivar processo</label><button class="primary" '+(!canEdit()?'disabled':'')+'>Salvar ajustes</button></form></section><section class="opSection"><h3>Checklist manual</h3>'+tasks.map(t=>'<label class="opTask"><input type="checkbox" data-task-toggle="'+esc(t.id)+'" '+(t.done?'checked ':'')+(!canEdit()?'disabled':'')+'> '+esc(t.title)+' <small>'+esc(t.owner)+' · '+opDate(t.due)+'</small></label>').join('')+(canEdit()?'<form id="opTaskForm" class="form"><label class="wide">Nova tarefa<input name="title" maxlength="200" required></label><label>Responsável<input name="owner" value="'+esc(x.owner)+'" required></label><label>Prazo<input name="due" type="date"></label><button class="primary">Adicionar tarefa</button></form>':'')+'</section><section class="opSection"><h3>Comentários internos</h3>'+notes.map(n=>'<div class="box"><small>'+esc(n.author)+' · '+opDate(n.created)+'</small><p>'+esc(n.body)+'</p></div>').join('')+(canEdit()?'<form id="opNoteForm"><textarea name="body" maxlength="2000" required placeholder="Comentário visível somente à equipe"></textarea><button class="primary">Registrar comentário</button></form>':'')+'</section>';
 const bind=(id,route,transform)=>{const f=$(id);if(f)f.onsubmit=async e=>{e.preventDefault();try{const d=Object.fromEntries(new FormData(f));await opWrite(route,{key,...(transform?transform(d):d)});toast('Registro salvo.');opProcess(key)}catch(e){toast(e.message)}}};
 bind('opExtraForm','extra',d=>({...d,archived:!!d.archived}));bind('opTaskForm','task');bind('opNoteForm','note');
 m.querySelectorAll('[data-task-toggle]').forEach(b=>b.onchange=async()=>{try{await opWrite('task-toggle',{id:b.dataset.taskToggle,done:b.checked});opProcess(key)}catch(e){toast(e.message)}});
 }catch(e){m.innerHTML=opEmpty(e.message)+'<button onclick="$(\'opsModal\').close()">Fechar</button>'}
}
async function opPreview(id){
 try{let d=standalone?demoDocuments.get(id):await api('/documents/download',{id});if(!d)throw Error('Documento indisponível.');let mime=d.mime||documentRows.find(v=>v.id===id)?.mime||'';if(!/^image\//.test(mime)&&mime!=='application/pdf'){downloadBytes(d);return}
 let bytes=Uint8Array.from(atob(d.data),c=>c.charCodeAt(0)),url=URL.createObjectURL(new Blob([bytes],{type:mime})),m=$('previewModal');m.innerHTML='<div class="row spread"><h2>'+esc(d.name)+'</h2><button onclick="$(\'previewModal\').close()">Fechar ×</button></div>';let frame=document.createElement(mime==='application/pdf'?'iframe':'img');frame.src=url;frame.className='opPreview';m.append(frame);m.onclose=()=>URL.revokeObjectURL(url);m.showModal()
 }catch(e){toast(e.message)}
}
function opDashboard(){
 const el=$('home');if(!el||page!==0)return;
 let old=$('opDashboard');if(old)old.remove();
 let a=db.items.filter(x=>byName(x,filter.owner)&&!opExtra(x.attachmentKey).archived);
 let closed=a.filter(x=>x.status==='Concluído'),duration=closed.map(x=>{let dates=x.log.map(eventDay).filter(Boolean).sort();return (Date.parse(dates.at(-1))-Date.parse(dates[0]))/86400000}).filter(Number.isFinite);
 let ontime=closed.filter(x=>x.due&&eventDay(x.log[0])<=x.due).length,withdue=closed.filter(x=>x.due).length;
 el.insertAdjacentHTML('beforeend','<div id="opDashboard" class="opMetrics">'+opCard('Tempo médio (dias)',duration.length?Math.round(duration.reduce((a,b)=>a+b,0)/duration.length*10)/10:'—')+opCard('Concluídos no prazo',withdue?Math.round(ontime/withdue*100)+'%':'—')+opCard('Tarefas pendentes',opsState.tasks.filter(t=>!t.done).length)+opCard('Assinaturas pendentes',opsState.orders.filter(t=>t.signature==='running').length)+'</div>')
}
function opGlobalSearch(){
 const m=$('opsModal');m.innerHTML='<div class="row spread"><h2>Busca global</h2><button onclick="$(\'opsModal\').close()">Fechar ×</button></div><input class="opSearch" id="globalSearch" placeholder="Empresa, protocolo, documento ou serviço"><div id="globalResults"></div>';m.showModal();
 $('globalSearch').oninput=()=>{let q=$('globalSearch').value.toLowerCase().trim();let a=q?db.items.filter(x=>[x.id,x.c.name,x.c.doc,x.service,x.owner].join(' ').toLowerCase().includes(q)).slice(0,30):[],c=q?db.clients.filter(x=>[x.name,x.doc,x.code].join(' ').toLowerCase().includes(q)).slice(0,20):[];$('globalResults').innerHTML=a.map(x=>'<div class="box">'+opCompany(x.attachmentKey)+'</div>').join('')+c.map(x=>'<div class="box"><b>'+esc(x.name)+'</b><small>'+esc(x.doc)+'</small><button data-client-card="'+db.clients.indexOf(x)+'">Ficha do cliente</button></div>').join('')||opEmpty(q?'Nenhum resultado.':'Digite para buscar.');$('globalResults').querySelectorAll('[data-client-card]').forEach(b=>b.onclick=()=>opClient(+b.dataset.clientCard));$('globalResults').querySelectorAll('[data-op-open]').forEach(b=>b.onclick=()=>{m.close();opOpen(b.dataset.opOpen)})};$('globalSearch').focus()
}
function opClient(i){
 let c=db.clients[i];if(!c)return;let m=$('opsModal'),a=db.items.filter(x=>x.c.code===c.code||x.c.doc&&x.c.doc===c.doc);
 m.innerHTML='<div class="row spread"><h2>'+esc(c.name)+'</h2><button onclick="$(\'opsModal\').close()">Fechar ×</button></div><div class="box"><p>'+esc([c.doc,c.branch,c.city,c.uf,c.sit].filter(Boolean).join(' · '))+'</p><small>'+esc([c.email,c.phone].filter(Boolean).join(' · '))+'</small></div><div class="opMetrics">'+opCard('Processos',a.length)+opCard('Em aberto',a.filter(openItem).length)+'</div><div class="row"><button class="primary" onclick="$(\'opsModal\').close();edit(null,'+i+')" '+(!canEdit()?'disabled':'')+'>Novo processo</button><button onclick="$(\'opsModal\').close();go(9,{client:'+JSON.stringify(String(c.code)).replaceAll('"','&quot;')+'})">Documentos</button></div>'+opTable(['Processo','Serviço','Status','Prazo'],a.map(x=>'<tr><td>'+opCompany(x.attachmentKey)+'</td><td>'+esc(x.service)+'</td><td>'+pill(x.status)+'</td><td>'+opDate(x.due)+'</td></tr>'));m.querySelectorAll('[data-op-open]').forEach(b=>b.onclick=()=>{m.close();opOpen(b.dataset.opOpen)});if(!m.open)m.showModal()
}
function opBatchDownload(){let selected=[...document.querySelectorAll('.opDocTick:checked')];if(!selected.length)return toast('Selecione os arquivos.');for(let b of selected)downloadDocument(b.value)}
function opBadge(x){let e=opExtra(x.attachmentKey);return '<span class="opPriority" data-level="'+esc(e.priority)+'">'+esc(e.priority)+'</span>'+(e.reason?'<small title="'+esc(e.reason)+'">Pendência registrada</small>':'')}
function opStageDays(x){let logs=x.log||[],stage=logs[0]?.status,old=logs.findIndex(l=>l.status!==stage),date=eventDay(logs[(old<0?logs.length:old)-1]);if(!date)return '';let n=Math.max(0,Math.floor((Date.parse(day())-Date.parse(date))/86400000));return n+' dia(s) na etapa'}
