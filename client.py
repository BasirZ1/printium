import json
import threading
from urllib.parse import urlparse
from uuid import uuid4

import keyring
import requests


class ApiError(Exception):
    def __init__(self, status, detail):
        super().__init__(str(detail))
        self.status = status


class Client:
    def __init__(self, server, tenant):
        parsed = urlparse(server)
        if parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1"}):
            raise ValueError("Use an HTTPS API address (HTTP is allowed only for localhost).")
        if not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError("Enter the API base address without credentials, query, or fragment.")
        self.server = server.rstrip("/")
        self.tenant = tenant.strip().lower()
        self.service = f"Printium:{self.server}:{self.tenant}"
        self.http = requests.Session()
        self.tokens = None
        self.signed_out = False
        self.initial_jobs = None
        self.lock = threading.RLock()
        self.local = threading.local(); self.local.http = self.http
        self.sessions = [self.http]

    def session(self):
        if not hasattr(self.local, 'http'):
            self.local.http = requests.Session()
            with self.lock: self.sessions.append(self.local.http)
        return self.local.http

    def close_thread_session(self):
        session = getattr(self.local, 'http', None)
        if session is None: return
        session.close()
        with self.lock:
            if session in self.sessions: self.sessions.remove(session)
        del self.local.http

    def request(self, method, path, body=None, authenticated=True, *, binary=False, cancel=None, timeout=15):
        with self.lock:
            if authenticated and self.signed_out: raise ApiError(401, 'Sign in again.')
            if authenticated: self.load_tokens()
            access = self.tokens['accessToken'] if authenticated else None
        session = self.session()
        for attempt in range(2):
            if cancel and cancel.is_set(): return None
            headers = {'Authorization': f'Bearer {access}'} if access else {}
            queue_read = method == 'GET' and path.strip('/') == 'printium/queue'
            if queue_read and getattr(self.local, 'queue_tag', None): headers['If-None-Match'] = self.local.queue_tag
            response = session.request(method, f"{self.server}/{path.lstrip('/')}", json=body,
                                       headers=headers, timeout=(5, timeout), stream=binary, allow_redirects=False)
            try:
                if response.status_code == 401 and authenticated and attempt == 0:
                    # Only token rotation is serialized; large transfers never own the auth lock.
                    with self.lock:
                        if self.signed_out or not self.tokens: raise ApiError(401, 'Sign in again.')
                        if cancel and cancel.is_set(): return None
                        if self.tokens['accessToken'] == access: self.refresh()
                        access = self.tokens['accessToken']
                    continue
                if queue_read and response.status_code in (200, 304) and response.headers.get('X-Printium-Protocol') != '2':
                    raise ApiError(426, 'printium_update_required')
                if response.status_code == 304 and queue_read: return self.local.queue_jobs
                if not 200 <= response.status_code < 300:
                    try: detail = response.json().get('detail', f'HTTP {response.status_code}')
                    except (ValueError, AttributeError): detail = f'HTTP {response.status_code}'
                    raise ApiError(response.status_code, detail)
                if binary:
                    data = bytearray()
                    for chunk in response.iter_content(65536):
                        if cancel and cancel.is_set(): return None
                        data.extend(chunk)
                        if len(data) > 32 * 1024 * 1024: raise ValueError('Preview or print document is too large.')
                    return bytes(data)
                result = response.json()
                if queue_read:
                    self.local.queue_tag = response.headers.get('ETag')
                    self.local.queue_jobs = result
                return result
            finally:
                response.close()

    def download_document(self, job_id, size=0):
        from io import BytesIO
        from zipfile import ZipFile
        raw = self.request('GET', f'printium/jobs/{job_id}/bundle', binary=True,
                           timeout=min(180, max(60, 30 + size / 262144)))
        with ZipFile(BytesIO(raw)) as archive:
            data = json.loads(archive.read('manifest.json'))
            count = data['pages']
            if type(count) is not int or not 1 <= count <= 1000 or str(data['requestId']) != job_id:
                raise ValueError('Invalid print document.')
            entries = [archive.getinfo(f'{index}.png') for index in range(count)]
            if sum(entry.file_size for entry in entries) > 24 * 1024 * 1024: raise ValueError('Print document is too large.')
            data['pages'] = [archive.read(entry) for entry in entries]
            return data

    def preview_document(self, job_id, cancel):
        from collections import OrderedDict
        data = self.request('GET', f'printium/jobs/{job_id}/manifest', cancel=cancel)
        if data is None or cancel.is_set(): return None
        count = data['pages']
        if type(count) is not int or not 1 <= count <= 1000: raise ValueError('Invalid preview document.')
        cache, gate = OrderedDict(), threading.Lock()
        def load_page(index, stopped):
            with gate:
                if index in cache: cache.move_to_end(index); return cache[index]
            raw = self.request('GET', f'printium/jobs/{job_id}/pages/{index}', binary=True, cancel=stopped)
            if raw is not None and not stopped.is_set():
                with gate:
                    cache[index] = raw
                    while len(cache) > 2: cache.popitem(last=False)
            return raw
        return {**data, 'pages': [None] * count, 'loadPage': load_page, 'closePages': self.close_thread_session}

    def load_tokens(self):
        if self.tokens is None:
            saved = keyring.get_password(self.service, "session")
            if not saved:
                raise ApiError(401, "Sign in to connect this shop.")
            self.tokens = json.loads(saved)

    def save_tokens(self):
        keyring.set_password(self.service, "session", json.dumps(self.tokens))

    def login(self, username, password):
        data = self.request("POST", "/login", {"tenant": self.tenant, "username": username,
                                               "password": password}, authenticated=False)
        self.tokens = {**data, 'username': username.strip().lower()}
        try:
            self.initial_jobs = self.request('GET', '/printium/queue')
            user = {'tenant': self.tenant, 'username': self.tokens['username'], 'level': self.tokens.get('level')}
        except Exception:
            self.tokens = None
            self.initial_jobs = None
            raise
        self.save_tokens()
        return user

    def refresh(self):
        with self.lock: return self._refresh()

    def _refresh(self):
        # Persist the same recovery key before rotating, so a lost reply can be recovered after restart.
        self.tokens.setdefault("recoveryKey", str(uuid4()))
        self.save_tokens()
        data = self.request("POST", "/refresh-token", {"refreshToken": self.tokens["refreshToken"],
                            "idempotencyKey": self.tokens["recoveryKey"]}, authenticated=False)
        data['username'] = self.tokens.get('username', '')
        self.tokens = data
        self.save_tokens()

    def logout(self):
        with self.lock:
            self.signed_out = True
            try:
                keyring.delete_password(self.service, 'session')
            except keyring.errors.PasswordDeleteError:
                pass
            self.tokens = None; self.initial_jobs = None
            sessions = self.sessions[:]; self.sessions.clear()
        for session in sessions: session.close()
