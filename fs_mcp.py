#!/usr/bin/env python3
"""Linux-only, Streamable HTTP MCP. No dependencies. Run under a restricted OS account."""
import os, sys, json, stat, fnmatch, secrets, hashlib
from contextlib import contextmanager

ROOT = None
LIMIT = 2 * 1024 * 1024
DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


CONFIG = None
EXCLUDES = []
INCLUDES = ["**"]
def glob_match(path, pattern):
    from functools import lru_cache
    a, b = path.split('/'), pattern.split('/')
    @lru_cache(None)
    def match(i,j):
        if j == len(b): return i == len(a)
        if b[j] == '**': return match(i,j+1) or (i<len(a) and match(i+1,j))
        return i<len(a) and fnmatch.fnmatchcase(a[i],b[j]) and match(i+1,j+1)
    return match(0,0)

def visible(path, directory=False):
    if path == '.': return True
    p = path.split('/')
    if any(glob_match('/'.join(p[:i]), rule) for i in range(1,len(p)+1) for rule in EXCLUDES):
        return False
    return directory or any(glob_match(path, rule) for rule in INCLUDES)

def load_config(path):
    global CONFIG, EXCLUDES, INCLUDES, LIMIT, PORT, HOST, SPECS
    with open(path, encoding='utf-8') as stream:
        c = json.load(stream)
    if not isinstance(c,dict) or set(c) - {'instance','server','tools','paths','limits','logging'}:
        raise ValueError('Invalid configuration keys')
    def section(name, keys):
        v=c.get(name,{})
        if not isinstance(v,dict) or set(v)-set(keys): raise ValueError('Invalid '+name)
        return v
    server=section('server',['port'])
    tools=section('tools',SPECS)
    paths=section('paths',['include','exclude'])
    limits=section('limits',DEFAULT_LIMITS)
    logging=section('logging',['requests','operations','errors'])
    if any(type(v) is not bool for v in [*tools.values(),*logging.values()]): raise ValueError('Expected boolean')
    port=server.get('port',8765)
    if type(port) is not int or not 1<=port<=65535: raise ValueError('Invalid port')
    for k,v in limits.items():
        if type(v) is not int or v<1: raise ValueError('Invalid limit '+k)
    for k in ('include','exclude'):
        v=paths.get(k,['**'] if k=='include' else [])
        if not isinstance(v,list) or any(not isinstance(x,str) or not x or any(y in ('','.','..') for y in x.split('/')) for x in v):
            raise ValueError('Invalid path patterns')
    INCLUDES=paths.get('include',['**'])
    EXCLUDES=paths.get('exclude',[])
    CONFIG=c
    LIMIT=limits.get('file_bytes',DEFAULT_LIMITS['file_bytes'])
    PORT=port
    HOST=f'127.0.0.1:{PORT}'
    SPECS={k:v for k,v in SPECS.items() if tools.get(k,False)}

DEFAULT_LIMITS={'file_bytes':2097152,'directory_entries':2000,'search_files':5000,'search_results':200,'request_bytes':16777216,'timeout_seconds':10}
def cap(key):
    return (CONFIG or {}).get('limits',{}).get(key,DEFAULT_LIMITS[key])
def log_event(kind, data):
    if (CONFIG or {}).get('logging',{}).get(kind,True):
        print(json.dumps(data),file=sys.stderr,flush=True)

def parts(path):
    if path == '.': return []
    p = path.split('/')
    if any(x in ('', '.', '..', '.git') or x.startswith('.fs-mcp-') or '\x00' in x for x in p):
        raise ValueError('Invalid or protected relative path')
    return p

@contextmanager
def directory(p):
    if not visible('/'.join(p) or '.', True): raise PermissionError('Excluded directory')
    fd = os.dup(ROOT)
    try:
        for name in p:
            new = os.open(name, DIR, dir_fd=fd)
            os.close(fd); fd = new
        yield fd
    finally: os.close(fd)

@contextmanager
def file_fd(path, flags):
    if not visible(path): raise PermissionError('Excluded file')
    p = parts(path)
    if not p: raise ValueError('File required')
    with directory(p[:-1]) as d:
        fd = os.open(p[-1], flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=d)
        try:
            s = os.fstat(fd)
            if not stat.S_ISREG(s.st_mode) or s.st_nlink != 1:
                raise ValueError('Only regular, non-hardlinked files allowed')
            yield fd
        finally: os.close(fd)

def _read_text(path):
    with file_fd(path, os.O_RDONLY) as fd:
        with os.fdopen(os.dup(fd), 'rb') as f: data = f.read(LIMIT+1)
    if len(data)>LIMIT: raise ValueError('File too large')
    return data.decode('utf-8')

def lf_lines(text):
    chunks = text.split('\n')
    return [chunk + '\n' for chunk in chunks[:-1]] + ([chunks[-1]] if chunks[-1] else [])

def read_file(path, line_start=1, line_end=None):
    text = _read_text(path)
    lines = lf_lines(text)
    total = len(lines)
    if line_start < 1 or (line_end is not None and line_end < line_start):
        raise ValueError('Invalid line range: use 1-based inclusive line numbers')
    if line_start > max(1, total):
        raise ValueError(f'line_start exceeds total lines ({total})')
    end = min(total, line_end if line_end is not None else total)
    return f'Path: {path}\nTotal lines: {total}\nReturned lines: {line_start if total else 0}-{end}\n\n' + ''.join(lines[line_start-1:end])

class Conflict(ValueError): pass
class UncertainWrite(OSError): pass

def write_file(path, content, expected_sha256=None, create_only=False):
    if not visible(path): raise PermissionError('Excluded file')
    data = content.encode('utf-8')
    if len(data)>LIMIT: raise ValueError('Content too large')
    p = parts(path)
    if not p:
        raise ValueError('File required')
    with directory(p[:-1]) as d:
        name = p[-1]
        def snapshot():
            try:
                st = os.stat(name, dir_fd=d, follow_symlinks=False)
            except FileNotFoundError:
                return None
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
                raise ValueError('Only regular, non-hardlinked files allowed')
            return st
        before = snapshot()
        if create_only and before is not None:
            raise FileExistsError(name)
        if expected_sha256 is not None:
            if before is None or hashlib.sha256(_read_text(path).encode('utf-8')).hexdigest() != expected_sha256:
                raise Conflict('Original hash mismatch')
        temp = '.fs-mcp-' + secrets.token_hex(16)
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=d)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(data)
                stream.flush()
                if before is not None:
                    os.fchmod(stream.fileno(), stat.S_IMODE(before.st_mode) & 0o777)
                os.fsync(stream.fileno())
            after = snapshot()
            def identity(st):
                return None if st is None else (st.st_dev, st.st_ino, st.st_ctime_ns, st.st_size)
            if identity(before) != identity(after):
                raise Conflict('Destination changed during write')
            if create_only:
                os.link(temp, name, src_dir_fd=d, dst_dir_fd=d, follow_symlinks=False)
                try:
                    os.unlink(temp, dir_fd=d)
                except OSError as exc:
                    raise UncertainWrite('Published but cleanup failed') from exc
            else:
                os.replace(temp, name, src_dir_fd=d, dst_dir_fd=d)
            try:
                os.fsync(d)
            except OSError as exc:
                raise UncertainWrite('Published but durability not confirmed') from exc
        finally:
            try:
                os.unlink(temp, dir_fd=d)
            except FileNotFoundError:
                pass
    log_event('operations', {'operation':'write','path':path,'bytes':len(data)})
    return {'bytes':len(data), 'sha256':hashlib.sha256(data).hexdigest()}

def edit_file(path, old_text, new_text):
    text = _read_text(path)
    if not old_text or text.count(old_text)!=1: raise ValueError('old_text must occur exactly once')
    return write_file(path, text.replace(old_text,new_text,1), expected_sha256=hashlib.sha256(text.encode('utf-8')).hexdigest())

def create_file(path, content):
    return write_file(path, content, create_only=True)

def replace_file(path, content, expected_sha256):
    if len(expected_sha256) != 64 or any(c not in '0123456789abcdef' for c in expected_sha256):
        raise ValueError('Expected lowercase SHA-256')
    return write_file(path, content, expected_sha256=expected_sha256)

def list_files(path='.', offset=0, limit=None):
    if limit is None: limit=cap('directory_entries')
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= cap('directory_entries'):
        raise ValueError('Invalid pagination')
    with directory(parts(path)) as fd:
        out=[]
        seen = 0
        for name in sorted(os.listdir(fd)):
            if name=='.git' or name.startswith('.fs-mcp-'): continue
            try:
                s = os.stat(name, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                continue
            child=name if path=='.' else path+'/'+name
            if not visible(child, stat.S_ISDIR(s.st_mode)): continue
            if stat.S_ISDIR(s.st_mode): out.append({'name':name,'type':'directory'})
            elif stat.S_ISREG(s.st_mode) and s.st_nlink==1: out.append({'name':name,'type':'file','bytes':s.st_size})
            if out and out[-1]['name'] == name:
                seen += 1
                if seen <= offset:
                    out.pop()
                elif len(out) > limit:
                    return {'entries':out[:limit], 'truncated':True, 'next_offset':offset+limit}
        return {'entries':out, 'truncated':False, 'next_offset':None}

def create_directory(path):
    if not visible(path, True): raise PermissionError('Excluded directory')
    p=parts(path)
    if not p: raise ValueError('Directory required')
    with directory(p[:-1]) as fd: os.mkdir(p[-1],0o700,dir_fd=fd)
    log_event('operations', {'operation':'mkdir','path':path})
    return 'Created'

def search_files(query, path='.', pattern='*'):
    if not query: raise ValueError('Empty query')
    stack=[path]; hits=[]; scanned=0
    while stack:
        base=stack.pop()
        offset = 0
        while True:
            page = list_files(base, offset)
            for item in page['entries']:
                name=item['name']; p=name if base=='.' else base+'/'+name
                if item['type']=='directory': stack.append(p); continue
                if not fnmatch.fnmatch(name,pattern): continue
                scanned+=1
                if scanned>cap('search_files'): return {'matches':hits,'truncated':True}
                try: content=_read_text(p)
                except (UnicodeError, ValueError, OSError): continue
                for n,line in enumerate(lf_lines(content),1):
                    if query in line: hits.append({'path':p,'line':n,'text':(line[:-1] if line.endswith('\n') else line)[:500]})
                    if len(hits)>=cap('search_results'): return {'matches':hits,'truncated':True}
            if not page['truncated']:
                break
            offset = page['next_offset']
    return {'matches':hits,'truncated':False}

SPECS={
 'list_files':(list_files,'List immediate directory entries; path is relative to workspace root, use . for root',[],{'path':'.','offset':0,'limit':None}),
 'read_file':(read_file,'Read UTF-8 file using a relative workspace path. Optional line_start and line_end are 1-based inclusive integers. Omit both to read entire file.',['path'],{'line_start':1,'line_end':None}),
 'write_file':(write_file,'Create or overwrite UTF-8 file',['path','content'],{}),
 'edit_file':(edit_file,'Replace exactly one literal occurrence',['path','old_text','new_text'],{}),
 'create_file':(create_file,'Atomically publish a new file without overwriting',['path','content'],{}),
 'replace_file':(replace_file,'Replace file conditional on original SHA-256; serialized server requests',['path','content','expected_sha256'],{}),
 'search_files':(search_files,'Search literal text recursively',['query'],{'path':'.','pattern':'*'}),
 'create_directory':(create_directory,'Create one directory',['path'],{})}

def schema(name, spec):
    _,desc,required,optional=spec
    return {'name':name,'description':desc,'inputSchema':{'type':'object','properties':{**{k:{'type':'string'} for k in required},**{k:({'type':'integer','minimum':0 if k=='offset' else 1,**({'default':v} if v is not None else {})} if k in ('line_start','line_end','offset','limit') else {'type':'string','default':v}) for k,v in optional.items()}},'required':required,'additionalProperties':False}}

def handle(m):
    method=m.get('method'); p=m.get('params',{})
    if method=='initialize':
        version=p.get('protocolVersion')
        return {'protocolVersion':version if version in ('2024-11-05','2025-03-26','2025-06-18','2025-11-25') else '2025-06-18','capabilities':{'tools':{}},'serverInfo':{'name':'restricted-filesystem','version':'1.6.0'}}
    if method=='ping': return {}
    if method=='tools/list': return {'tools':[schema(k,v) for k,v in SPECS.items()]}
    if method=='tools/call':
        try:
            fn,_,required,optional=SPECS[p['name']]; args=p.get('arguments',{})
            if not isinstance(args, dict):
                raise ValueError('Arguments must be an object')
            if not set(required) <= args.keys() or not args.keys() <= set(required) | optional.keys():
                raise ValueError('Invalid argument names')
            for k, v in args.items():
                if k in ('line_start', 'line_end', 'offset', 'limit'):
                    minimum = 0 if k == 'offset' else 1
                    if type(v) is not int or v < minimum or (k == 'limit' and v > cap('directory_entries')):
                        raise ValueError('Invalid integer argument: ' + k)
                elif not isinstance(v, str):
                    raise ValueError('Expected string argument: ' + k)
            log_event('requests', {'tool':p['name'],'argument_keys':list(args),'path':args.get('path')})
            result=fn(**args)
            return {'content':[{'type':'text','text':result if isinstance(result,str) else json.dumps(result,ensure_ascii=False)}]}
        except Exception as e:
            if isinstance(e, UncertainWrite):
                code, message = 'UNCERTAIN_WRITE', str(e)
            elif isinstance(e, Conflict):
                code, message = 'CONFLICT', str(e)
            elif isinstance(e, FileNotFoundError):
                code, message = 'NOT_FOUND', 'Path not found'
            elif isinstance(e, PermissionError):
                code, message = 'PERMISSION_DENIED', 'Access denied'
            elif isinstance(e, FileExistsError):
                code, message = 'ALREADY_EXISTS', 'Path already exists'
            elif isinstance(e, UnicodeError):
                code, message = 'INVALID_ENCODING', 'Invalid UTF-8'
            elif isinstance(e, ValueError):
                code, message = 'INVALID_ARGUMENT', str(e)
            elif isinstance(e, KeyError):
                code, message = 'UNKNOWN_TOOL', 'Unknown tool or missing name'
            else:
                code, message = 'IO_ERROR', 'Filesystem operation failed'
            log_event('errors', {'event':'tool_error','code':code,'detail':str(e)})
            return {'isError':True,'content':[{'type':'text','text':code+': '+message}]}
    raise NotImplementedError(method)

from http.server import HTTPServer, BaseHTTPRequestHandler

PORT = 8765
HOST = f'127.0.0.1:{PORT}'

class MCPHandler(BaseHTTPRequestHandler):
    @property
    def timeout(self): return cap('timeout_seconds')
    def log_message(self, format, *args):
        if (CONFIG or {}).get('logging',{}).get('requests',True): super().log_message(format,*args)
    def reply(self, status, data=None):
        body = json.dumps(data, ensure_ascii=False).encode('utf-8') if data is not None else b''
        self.send_response(status)
        if data is not None: self.send_header('Content-Type','application/json')
        self.send_header('Content-Length',str(len(body)))
        self.end_headers()
        if body: self.wfile.write(body)

    def check(self):
        if self.headers.get('Host') not in (HOST, f'localhost:{PORT}') or self.headers.get('Origin') not in (None, f'http://{HOST}', f'http://localhost:{PORT}'):
            self.reply(403); return False
        if self.path != '/mcp': self.reply(404); return False
        return True

    def do_GET(self):
        if self.check(): self.reply(405)

    def do_DELETE(self):
        if self.check(): self.reply(405)

    def do_POST(self):
        if not self.check(): return
        if self.headers.get_content_type() != 'application/json': self.reply(415); return
        try:
            lengths = self.headers.get_all('Content-Length', [])
            if len(lengths) != 1 or self.headers.get('Transfer-Encoding') is not None:
                self.reply(400); return
            n = int(lengths[0])
            if not 0 < n <= cap('request_bytes'): self.reply(413); return
            body = self.rfile.read(n)
            if len(body) != n:
                self.reply(400); return
            m = json.loads(body)
        except TimeoutError:
            self.close_connection = True
            self.reply(408); return
        except (ValueError, UnicodeError):
            self.reply(400, {'jsonrpc':'2.0','id':None,'error':{'code':-32700,'message':'Parse error'}}); return
        if not isinstance(m,dict) or m.get('jsonrpc')!='2.0' or not isinstance(m.get('method'),str):
            self.reply(400, {'jsonrpc':'2.0','id':None,'error':{'code':-32600,'message':'Invalid request'}}); return
        if 'id' not in m: self.reply(202); return
        response={'jsonrpc':'2.0','id':m['id']}
        try: response['result']=handle(m)
        except NotImplementedError: response['error']={'code':-32601,'message':'Method not found'}
        except Exception: response['error']={'code':-32602,'message':'Invalid request parameters'}
        self.reply(200,response)

if __name__ == '__main__':
    if len(sys.argv)!=4: raise SystemExit('Usage: fs_mcp.py ROOT CONFIG.json PORT')
    root=os.path.realpath(sys.argv[1])
    config_path=os.path.realpath(sys.argv[2])
    if os.path.commonpath([root,config_path])==root: raise SystemExit('Configuration must be outside workspace')
    load_config(config_path)
    PORT = int(sys.argv[3])
    if not 1024 <= PORT <= 65535: raise SystemExit('Invalid port')
    HOST = f'127.0.0.1:{PORT}'
    ROOT = os.open(sys.argv[1], DIR)
    print(f'MCP listening on http://{HOST}/mcp',file=sys.stderr,flush=True)
    HTTPServer(('127.0.0.1',PORT),MCPHandler).serve_forever()