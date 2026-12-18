import tempfile, shutil, sqlite3, json
from pathlib import Path
import portal,operations,clicksign,payments
def check(cond,label):
    assert cond,label
    print('PASS',label)
with tempfile.TemporaryDirectory() as temp:
 root=Path(temp);portal.init(root,'');clicksign.init(root,portal);payments.init(root,portal)
 _,auth=portal.login({'email':'master@example.invalid','password':'ExampleLocal123!','setup':portal.setup});master=auth['token']
 _,r=portal.request({'name':'Cliente Fictício','contact':'cliente@example.invalid','service':'Abertura de empresa'})
 code=r['code'];check(portal.track({'code':code})[0]==200,'Consulta de pedido novo')
 _,loaded=portal.api('/load',{},master)
 item={'id':code,'protocol':code,'requestCode':code,'attachmentKey':'a'*32,'c':{'name':'Cliente Fictício','code':'1'},'status':portal.STATES[0],'service':portal.SERVICES[0],'uf':'RJ','owner':'Teste','dest':'','due':'2026-12-30','log':[{'by':'Falso','note':'Triagem'}]}
 obj=loaded['data'];obj['items']=[item]
 status,res=portal.api('/save',{'data':obj,'rev':loaded['rev'],'source':code},master)
 check(status==200,'Conversão de solicitação e persistência')
 check(res['data']['items'][0]['log'][0]['by']=='Master','Autoria do servidor')
 check(operations.api('/ops/task',{'key':'a'*32,'title':'Conferir DBE','owner':'Teste'},master,portal,root)[0]==200,'Criar tarefa')
 check(operations.api('/ops/note',{'key':'a'*32,'body':'Nota interna'},master,portal,root)[0]==200,'Criar comentário')
 check(operations.api('/ops/extra',{'key':'a'*32,'priority':'Alta','agency_due':'2026-12-31','archived':False},master,portal,root)[0]==200,'Prioridade e prazo órgão')
 import base64
 st,docs=portal.api('/documents/add',{'key':'a'*32,'author':'Falso','files':[{'name':'teste.pdf','data':base64.b64encode(b'%PDF-1.4\n').decode(),'shared':True}]},master)
 check(st==201,'Anexo')
 aid=docs['rows'][0]['id'];check(docs['rows'][0]['author']=='Master','Autor de anexo')
 check('secret' not in r,'Solicitação retorna apenas protocolo')
 check(len(portal.track({'code':code})[1]['documents'])==1,'Documento compartilhado consultável somente com protocolo')
 check(portal.public_file({'code':'REG-XXXXX','id':aid})[0]==404,'Protocolo incorreto bloqueado')
 check(portal.public_file({'code':code,'id':aid})[0]==200,'Download compartilhado com protocolo')
 check(portal.api('/documents/delete',{'id':aid},master)[0]==200,'Lixeira')
 check(portal.api('/documents/list',{},master)[1]['rows']==[],'Lixeira oculta')
 check(operations.api('/ops/restore-document',{'id':aid},master,portal,root)[0]==200,'Restaurar documento')
 check(len(portal.api('/documents/list',{},master)[1]['rows'])==1,'Documento restaurado')
 st,private=portal.api('/documents/add',{'key':'a'*32,'author':'Master','files':[{'name':'privado.pdf','data':base64.b64encode(b'%PDF-1.4\n').decode(),'shared':False,'osPayment':{'amount':130584,'baseAmount':100000,'eCPF':True,'eCNPJ':True,'service':portal.SERVICES[0],'mode':'À vista','installments':1}}]},master)
 check(st==201 and private['rows'][0]['osPayment']['amount']==130584,'O.S. com dois certificados: total persistido')
 check(private['rows'][0]['osPayment']['baseAmount']==100000,'Honorários base persistidos')
 check(portal.public_file({'code':code,'id':private['rows'][0]['id']})[0]==404,'Anexo privado não acessível por protocolo')
 check(len(portal.track({'code':code})[1]['documents'])==1,'Listagem pública somente de anexos compartilhados')
 try:
  portal.api('/documents/add',{'key':'a'*32,'author':'Master','files':[{'name':'invalido.pdf','data':base64.b64encode(b'%PDF-1.4\n').decode(),'shared':False,'osPayment':{'amount':100000,'baseAmount':100000,'eCPF':True,'eCNPJ':True,'service':portal.SERVICES[0],'mode':'À vista','installments':1}}]},master)
  raise AssertionError('Total divergente aceito')
 except ValueError:print('PASS Total divergente recusado')
 user={'email':'op@example.invalid','password':'ExampleLocal123!','name':'Operacional'}
 portal.register(user)
 with portal.db() as c:c.execute("UPDATE users SET status='approved' WHERE email=?",(user['email'],))
 _,auth=portal.login(user);op=auth['token'];_,l=portal.api('/load',{},op)
 l['data']['items'][0]['status']='INVALIDO'
 try:portal.api('/save',{'data':l['data'],'rev':l['rev']},op);raise AssertionError('Status inválido aceito')
 except ValueError:print('PASS Status inválido recusado')
 _,l=portal.api('/load',{},op);l['data']['items']=[]
 try:portal.api('/save',{'data':l['data'],'rev':l['rev']},op);raise AssertionError('Exclusão aceita')
 except ValueError:print('PASS Exclusão indevida recusada')
 _,l=portal.api('/load',{},op);l['data']['items'][0]['log'][0]['by']='Falso'
 st,new=portal.api('/save',{'data':l['data'],'rev':l['rev']},op)
 check(st==200 and new['data']['items'][0]['log'][0]['by']=='Master','Histórico anterior protegido')
 check(portal.api('/save',{'data':l['data'],'rev':l['rev']},op)[0]==409,'Conflito de revisão')
 check(operations.api('/ops/audit',{},op,portal,root)[0]==403,'Auditoria somente master')
 check(operations.api('/ops/backup',{},master,portal,root)[0]==200,'Backup manual')
 check(list((root/'Backups').glob('*/regula.sqlite')),'Arquivo de backup')
