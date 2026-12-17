"""Bounded diagnostics; never returns raw response bodies or authentication headers."""
import json
import re
from urllib.parse import quote

USER_AGENT = 'RegulaPlus/2.3.4'

def clean(value, secret):
    if not isinstance(value, str): return ''
    if secret:
        for variant in (secret, quote(secret, safe=''), 'Bearer '+secret):
            value=value.replace(variant,'[oculto]')
    value=re.sub(r'(?i)\b(?:bearer\s+\S+|abc_(?:dev|prod)_[\w.-]+)', '[oculto]',value)
    value=re.sub(r'https?://\S+|[^\s<>]+@[^\s<>]+|\b[\w.-]{24,}\b|\b\d{11,}\b','[oculto]',value)
    return ' '.join(value.split())[:220]

def describe_http(provider, err, secret, method, endpoint, body=None):
    # Only display the fixed route components, never the query or identifiers.
    route=endpoint.split('?',1)[0]
    route=re.sub(r'(/[a-fA-F0-9-]{20,})(?=/|$)','/[id]',route)
    parts=[f'{provider} HTTP {err.code} · {method} {route}']
    try:
        raw=err.read(16384)
        ctype=err.headers.get('Content-Type','').lower()
        if 'html' in ctype or raw.lstrip().lower().startswith((b'<!doctype html',b'<html')):
            parts.append('Resposta HTML, não JSON da API. Pode ser bloqueio de proxy, firewall ou proteção do provedor.')
        else:
            try: obj=json.loads(raw)
            except (ValueError,UnicodeError):obj=None
            if isinstance(obj,dict):
                # Only list endpoint tests show provider message; no client/signatory data.
                if method=='GET' and route in ('/products/list','/checkouts/list','/envelopes'):
                    candidates=[obj.get('message'),obj.get('detail'),obj.get('error')]
                    for item in (obj.get('error'),*(obj.get('errors') if isinstance(obj.get('errors'),list) else [])):
                        if isinstance(item,dict):candidates.extend(item.get(k) for k in ('code','title','detail','message'))
                    found=[]
                    for x in candidates:
                        v=clean(x,secret)
                        if v and v not in found: found.append(v)
                    parts.append('API respondeu: '+(' / '.join(found)[:280] if found else 'sem detalhe textual.'))
                elif method=='POST' and route=='/envelopes/[id]/signers' and provider.startswith('Clicksign'):
                    # A signatário POST may echo customer data. Remove submitted identity fields and only expose structured errors.
                    attrs=((body or {}).get('data') or {}).get('attributes') or {}
                    sensitive=[attrs.get(k) for k in ('name','email','phone_number','documentation','birthday')]
                    details=[]
                    for item in (obj.get('errors') if isinstance(obj.get('errors'),list) else []):
                        if not isinstance(item,dict):continue
                        src=item.get('source') or {}
                        pointer=src.get('pointer','') if isinstance(src,dict) else ''
                        if isinstance(pointer,str) and re.fullmatch(r'/data/(?:attributes)(?:/[a-zA-Z_]+){0,3}',pointer):
                            details.append('Campo: '+pointer)
                        for key in ('code','title','detail'):
                            val=item.get(key)
                            if isinstance(val,str):
                                for private in sensitive:
                                    if isinstance(private,str) and private:
                                        val=re.sub(re.escape(private),'[oculto]',val,flags=re.I)
                                val=clean(val,secret)
                                if val and val not in details:details.append(val)
                    parts.append('Validação do signatário: '+(' / '.join(details)[:280] if details else 'sem detalhe estruturado; confira se WhatsApp está habilitado na conta.'))
                else:parts.append('Resposta JSON da API; confira o painel antes de repetir.')
            else:parts.append('Resposta sem JSON reconhecível.')
        if err.code==403:
            parts.append('Acesso recusado pelo serviço ou intermediário; confira ambiente, conta e rede.')
        elif err.code==401:parts.append('Autenticação recusada; confira a chave e o ambiente.')
        for key in ('X-Request-Id','X-Correlation-Id','CF-Ray'):
            val=err.headers.get(key,'')
            if val and secret not in val and re.fullmatch(r'[a-zA-Z0-9_-]{1,80}',val):
                parts.append(key+': '+val)
                break
    except Exception: parts.append('Sem detalhes adicionais do provedor.')
    return ' | '.join(parts)
