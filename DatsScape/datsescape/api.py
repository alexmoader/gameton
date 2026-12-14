"""One sequential, logged game server connection; no blind POST retries."""
import hashlib
import http.client
import json
import os
import shutil
import subprocess
from pathlib import Path
import ssl
import time

from .server import API_HOST


class ApiClient:
    def __init__(self, output, token=None, interval=0.40, timeout=8):
        self.token = token or os.environ['DATSESCAPE_TOKEN']
        self.output = Path(output)
        self.output.mkdir(parents=True, exist_ok=True)
        self.interval = max(interval, 0.36)
        self.timeout = timeout
        self.last = 0.0
        self.connection = None
        self.backend=os.environ.get('DATSESCAPE_HTTP_BACKEND','python')
        self.transport_process=None
        if self.backend not in ('python','curl','powershell'):
            raise ValueError('Unknown HTTP backend')
        self.ssl_context = ssl.create_default_context()
        if os.environ.get('DATSESCAPE_TLS12')=='1':
            self.ssl_context.maximum_version=ssl.TLSVersion.TLSv1_2
        # A token-specific OS lock protects cooperating local processes.
        key = hashlib.sha256(self.token.encode()).hexdigest()[:16]
        self.lock = open(Path(__file__).resolve().parents[1] / ('.api-' + key + '.lock'), 'a+b')
        self.lock.seek(0)
        self.lock.write(b'0')
        self.lock.flush()
        self.lock.seek(0)
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(self.lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def request(self, method, path, body=None):
        attempts = 3 if method == 'GET' else 1
        for attempt in range(attempts):
            try:
                return self._request_once(method,path,body)
            except (OSError,http.client.HTTPException):
                if attempt+1 == attempts:
                    raise
                time.sleep(1+attempt)

    def _request_once(self, method, path, body=None):
        if path not in ('/api/arena', '/api/move', '/api/logs', '/api/rounds'):
            raise ValueError('Only documented API paths are allowed')
        time.sleep(max(0, self.last + self.interval - time.monotonic()))
        self.last = time.monotonic()
        started = time.time()
        record = {'time': started, 'method': method, 'path': path, 'request': body}
        record['backend']=self.backend
        try:
            if self.backend=='powershell':
                if self.transport_process is None or self.transport_process.poll() is not None:
                    executable=shutil.which('pwsh') or shutil.which('powershell')
                    if not executable:
                        raise RuntimeError('PowerShell HTTP backend is unavailable')
                    environment=os.environ.copy()
                    environment['DATSESCAPE_TOKEN']=self.token
                    environment['DATSESCAPE_API_HOST']=API_HOST
                    self.transport_process=subprocess.Popen(
                        [executable,'-NoLogo','-NoProfile','-NonInteractive','-File',str(Path(__file__).with_name('transport.ps1'))],
                        stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                        text=True,encoding='utf-8',env=environment,
                        creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
                transport=self.transport_process
                transport.stdin.write(json.dumps(dict(method=method,path=path,body=body,timeout=self.timeout))+'\n')
                transport.stdin.flush()
                line=transport.stdout.readline()
                if not line:
                    raise OSError('PowerShell transport exited')
                envelope=json.loads(line)
                if envelope.get('error'):
                    raise OSError('PowerShell transport '+envelope['error'])
                record.update(status=envelope['status'],response=envelope['response'])
                return envelope['status'],envelope['response']
            if self.backend=='curl':
                # Schannel is a fallback for transient OpenSSL handshake failures
                # on Windows. The token is sent over stdin, never argv or a file.
                binary=shutil.which('curl.exe' if os.name=='nt' else 'curl')
                if binary is None:
                    raise RuntimeError('curl backend requested but unavailable')
                lines=[
                    'url = '+json.dumps('https://'+API_HOST+path),
                    'request = '+json.dumps(method),
                    'header = '+json.dumps('X-Auth-Token: '+self.token),
                    'header = "Content-Type: application/json"',
                    'max-time = '+str(self.timeout),
                    'connect-timeout = '+str(self.timeout),
                    'silent','show-error','write-out = "\\n%{http_code}"']
                if body is not None:
                    lines.append('data-binary = '+json.dumps(json.dumps(body)))
                completed=subprocess.run([binary,'-q','--config','-'],
                    input='\n'.join(lines)+'\n',text=True,capture_output=True,
                    timeout=self.timeout+2,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
                if completed.returncode:
                    raise OSError('curl transport failure '+str(completed.returncode))
                raw,code=completed.stdout.rsplit('\n',1)
                status=int(code)
                try:
                    payload=json.loads(raw)
                except json.JSONDecodeError:
                    payload={'raw':raw[:2000]}
                record.update(status=status,response=payload)
                return status,payload
            if self.connection is None:
                self.connection = http.client.HTTPSConnection(
                    API_HOST, timeout=self.timeout,
                    context=self.ssl_context)
            self.connection.request(method, path,
                None if body is None else json.dumps(body),
                {'X-Auth-Token': self.token, 'Content-Type': 'application/json'})
            response = self.connection.getresponse()
            raw = response.read().decode('utf-8')
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                payload = {'raw': raw[:2000]}
            record.update(status=response.status, response=payload)
            return response.status, payload
        except Exception as exc:
            # A POST may already have reached the server. Caller must reconcile.
            record['error'] = type(exc).__name__
            if self.connection:
                self.connection.close()
            self.connection = None
            raise
        finally:
            record['latency'] = time.time() - started
            with (self.output / 'http.jsonl').open('a', encoding='utf-8') as stream:
                stream.write(json.dumps(record, ensure_ascii=False) + '\n')

    def logs_once(self):
        old_timeout = self.timeout
        self.timeout = 0.4
        try:
            if self.connection and self.connection.sock:
                self.connection.sock.settimeout(self.timeout)
            return self._request_once("GET", "/api/logs")
        finally:
            self.timeout = old_timeout
            if self.connection:
                self.connection.timeout = old_timeout
                if self.connection.sock:
                    self.connection.sock.settimeout(old_timeout)

    def arena(self):
        status, state = self.request('GET', '/api/arena')
        if status != 200 or 'roundId' not in state:
            raise RuntimeError('Arena unavailable: HTTP %s %s' % (status, state))
        return state

    def close(self):
        if self.connection:
            self.connection.close()
        if self.transport_process:
            self.transport_process.stdin.close()
            try:
                self.transport_process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.transport_process.terminate()
                self.transport_process.wait(timeout=3)
        self.lock.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
