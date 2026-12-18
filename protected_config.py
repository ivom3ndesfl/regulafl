"""DPAPI protection on Windows. Unix fallback uses owner-only permissions."""
import os,json,tempfile,base64
from pathlib import Path
def crypt(data,decode=False):
    if os.name!='nt':raise OSError('DPAPI disponível somente no Windows.')
    import ctypes
    from ctypes import wintypes
    class Blob(ctypes.Structure):_fields_=[('cbData',wintypes.DWORD),('pbData',ctypes.c_void_p)]
    buf=ctypes.create_string_buffer(data);src=Blob(len(data),ctypes.cast(buf,ctypes.c_void_p));out=Blob()
    fn=ctypes.windll.crypt32.CryptUnprotectData if decode else ctypes.windll.crypt32.CryptProtectData
    if not fn(ctypes.byref(src),None,None,None,None,1,ctypes.byref(out)):raise OSError('Não foi possível acessar o cofre do usuário Windows.')
    try:return ctypes.string_at(out.pbData,out.cbData)
    finally:
        free=ctypes.windll.kernel32.LocalFree;free.argtypes=[ctypes.c_void_p];free.restype=ctypes.c_void_p;free(out.pbData)
def write(path,obj):
    path=Path(path);data=json.dumps(obj,ensure_ascii=False).encode()
    if os.name=='nt':data=json.dumps({'dpapi':base64.b64encode(crypt(data)).decode()}).encode()
    fd,name=tempfile.mkstemp(dir=path.parent,prefix='.regula-')
    try:
        with os.fdopen(fd,'wb') as f:f.write(data);f.flush();os.fsync(f.fileno())
        os.replace(name,path)
        if os.name!='nt':os.chmod(path,0o600)
    finally:
        if os.path.exists(name):os.unlink(name)
def read(path,default=None):
    path=Path(path)
    if not path.exists():return default
    obj=json.loads(path.read_text(encoding='utf-8-sig'))
    if 'dpapi' in obj:return json.loads(crypt(base64.b64decode(obj['dpapi']),True))
    if os.name=='nt':write(path,obj)
    else:os.chmod(path,0o600)
    return obj
