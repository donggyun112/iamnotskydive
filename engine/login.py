"""Sign in with ChatGPT, so that the requests count against the user's own plan instead of an API key.

    python -m engine.login          sign in, in the browser
    python -m engine.login other    the same with one more account, which is used from then on
    python -m engine.login out      sign out

OpenAI's flow for open-source apps on the user's own computer: developers.openai.com/siwc/token-sharing-open-source.
The first sign-in registers this app for the account. There is no secret of ours. The tokens stay in one file only the
user can read, and are never printed or logged."""
import base64
import fcntl
import hashlib
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import jwt

NAME = 'I Am Not Skydive'
FILE = Path.home()/'Library/Application Support'/NAME/'chatgpt.json'
ISSUER = 'https://auth.openai.com'
AUTHORIZE, TOKEN, REVOKE = (f'{ISSUER}/api/accounts/{x}' for x in ('authorize', 'oauth/token', 'oauth/revoke'))
KEYS = f'{ISSUER}/.well-known/jwks.json'
API = 'https://api.openai.com/v1'
PLAN = 'chatgpt.tokens.use.direct'
SCOPE = f'openid profile email offline_access resource.invoke {PLAN}'
NEW = 'dynamic_agent_client'  # stands for an app that is not registered yet
PATIENCE = 300  # seconds for the user to finish in the browser
EARLY = 300  # a token is replaced this long before it ends
OVER = ('invalid_grant', 'invalid_refresh_token', 'token_expired', 'refresh_token_expired', 'refresh_token_invalidated', 'refresh_token_reused')
TOKENS = ('access_token', 'refresh_token', 'id_token', 'ends', 'scope')


class SignedOut(RuntimeError):
    def __init__(self, why='not signed in with ChatGPT'):
        super().__init__(f'{why}. Sign in with: python -m engine.login')


@contextmanager
def store():
    """What is saved, for one process at a time: a refresh token works only once. Changes are written at the end."""
    FILE.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with open(os.open(FILE.with_suffix('.lock'), os.O_CREAT | os.O_RDWR, 0o600), 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        before = FILE.read_text() if FILE.is_file() else ''
        saved = json.loads(before) if before else dict(host=f'urn:uuid:{uuid.uuid4()}', active=None, accounts={})
        try:
            yield saved
        finally:
            if (now := json.dumps(saved)) != before:
                new = FILE.with_suffix('.new')
                new.unlink(missing_ok=True)
                with open(os.open(new, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), 'w') as file:
                    file.write(now)
                new.replace(FILE)


def post(url, **form):
    """The answer, or a RuntimeError whose `code` is the service's. Never contains what was sent."""
    try:
        with urllib.request.urlopen(url, urllib.parse.urlencode(form).encode(), timeout=20) as answer:
            body = answer.read()
            return json.loads(body) if body else {}
    except urllib.error.HTTPError as error:
        try:
            code = json.loads(error.read())['error']
            code = code.get('code') if isinstance(code, dict) else code
        except (ValueError, KeyError, TypeError):
            code = None
        failed = RuntimeError(f'the ChatGPT sign-in service answered {error.code} {code or ""}'.strip())
        failed.code = code
        raise failed from None


def identity(token, client, nonce):
    """Who signed in, once the signature and everything else about the ID token is right."""
    key = jwt.PyJWKClient(KEYS, timeout=20).get_signing_key_from_jwt(token).key
    claims = jwt.decode(token, key, algorithms=['RS256'], audience=client, issuer=ISSUER, leeway=30,
                        options=dict(require=['exp', 'iat', 'sub', 'aud', 'iss']))
    if not secrets.compare_digest(str(claims.get('nonce', '')), nonce):
        raise RuntimeError('the sign-in answer belongs to another attempt')
    return claims


class Callback(BaseHTTPRequestHandler):
    """Takes what the browser brings back. Anything without our own `state` is somebody else's and is ignored."""
    timeout = 5  # a browser may open a connection and say nothing

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        given = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
        ours = url.path == '/auth/callback' and secrets.compare_digest(given.get('state', '').encode(), self.server.state.encode())
        if ours:
            self.server.given = given
        text = ('Not signed in. You can close this page.' if 'error' in given else 'You can close this page and go back to the app.') if ours else 'Not found.'
        self.send_response(200 if ours else 404)
        self.send_header('Content-Type', 'text/plain; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(text.encode())

    def log_message(self, *args):
        """The address contains the code."""


def wait_for(server, seconds):
    end = time.monotonic()+seconds
    while server.given is None:
        if (left := end-time.monotonic()) <= 0:
            raise RuntimeError('nobody finished the sign-in in the browser')
        server.timeout = left
        server.handle_request()
    return server.given


def keep(account, answer):
    account.update({k: answer[k] for k in ('access_token', 'refresh_token', 'id_token', 'scope') if answer.get(k)})
    account['ends'] = time.time()+float(answer.get('expires_in', 3600))


def sign_in(other=False, browser=webbrowser.open):
    """Returns the email of the account. The browser asks the user to allow the use of the plan."""
    with store() as saved:
        host, client = saved['host'], None if other else saved['active']
        known = dict(saved['accounts'].get(client) or {})
    state, nonce, verifier = (secrets.token_urlsafe(48) for _ in range(3))
    with HTTPServer(('127.0.0.1', 0), Callback) as server:
        server.state, server.given = state, None
        back = f'http://127.0.0.1:{server.server_port}/auth/callback'
        ask = dict(client_id=client or NEW, ext_agent_host_id=host, response_type='code', redirect_uri=back, scope=SCOPE, resource=API, state=state,
                   nonce=nonce, code_challenge_method='S256',
                   code_challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode())
        if not client:
            ask['agent_name_hint'] = NAME
        if known.get('id_token'):
            ask['id_token_hint'] = known['id_token']
        elif known.get('email'):
            ask['login_hint'] = known['email']
        if not browser(AUTHORIZE+'?'+urllib.parse.urlencode(ask)):
            raise RuntimeError('the browser did not open')
        given = wait_for(server, PATIENCE)
    if 'error' in given:
        raise RuntimeError('the sign-in was not allowed' if given['error'] == 'access_denied' else 'the sign-in failed')
    issued = given.get('client_id') or client
    if given.get('iss', ISSUER) != ISSUER or not issued or issued == NEW or client and issued != client or not given.get('code'):
        raise RuntimeError('the sign-in answer is not complete')
    answer = post(TOKEN, grant_type='authorization_code', client_id=issued, code=given['code'], code_verifier=verifier, redirect_uri=back, resource=API)
    who = identity(answer['id_token'], issued, nonce)
    if known.get('subject', who['sub']) != who['sub']:
        raise RuntimeError('that is another account. To add it: python -m engine.login other')
    with store() as saved:
        account = saved['accounts'].setdefault(issued, {})
        account.update(subject=who['sub'], email=who.get('email'))
        keep(account, answer)
        saved['active'] = issued
    if PLAN not in answer.get('scope', '').split():
        raise RuntimeError('signed in, but the use of the ChatGPT plan was not allowed')
    return who.get('email')


def token():
    """An access token that is good for the next minutes."""
    with store() as saved:
        account = saved['accounts'].get(saved['active']) or {}
        if not account.get('refresh_token'):
            raise SignedOut()
        if PLAN not in account.get('scope', '').split():
            raise SignedOut('the use of the ChatGPT plan was not allowed')
        if account['ends']-time.time() < EARLY:
            try:
                keep(account, post(TOKEN, grant_type='refresh_token', client_id=saved['active'], refresh_token=account['refresh_token'], resource=API))
            except RuntimeError as error:
                if error.code not in OVER:
                    raise
                for name in TOKENS:
                    account.pop(name, None)
                raise SignedOut('the ChatGPT sign-in has ended') from None
        return account['access_token']


def models():
    """The models the plan can use that see pictures, in the order of OpenAI."""
    asked = urllib.request.Request(API+'/models', headers={'Authorization': 'Bearer '+token()})
    with urllib.request.urlopen(asked, timeout=15) as answer:
        found = json.load(answer)['models']
    return [m['slug'] for m in found if m.get('visibility') == 'list' and 'image' in m.get('input_modalities', ())]


def who():
    """The email of the account in use, or nothing when nobody is signed in. Asks no service and waits for no other process."""
    try:
        saved = json.loads(FILE.read_text())
    except (OSError, ValueError):
        return ''
    account = saved['accounts'].get(saved['active']) or {}
    return account.get('email') or 'Signed in' if account.get('refresh_token') else ''


def sign_out():
    """Whether the service confirmed it. The account is forgotten here either way, except for its registration."""
    with store() as saved:
        account, confirmed = saved['accounts'].get(saved['active']) or {}, True
        if refresh := account.get('refresh_token'):
            try:
                post(REVOKE, token=refresh, token_type_hint='refresh_token', client_id=saved['active'])
            except (RuntimeError, OSError):
                confirmed = False
        for name in TOKENS:
            account.pop(name, None)
    return confirmed


def main(what=''):
    if what == 'out':
        print('signed out' if sign_out() else
              'signed out here, but OpenAI did not confirm it. Disconnect the app in the settings of ChatGPT as well.')
    elif what in ('', 'other'):
        print('Continue in the browser.', flush=True)
        print('signed in as', sign_in(other=what == 'other'))
    else:
        sys.exit(__doc__)


if __name__ == '__main__':
    try:
        main(*sys.argv[1:2])
    except (RuntimeError, OSError, jwt.PyJWTError) as error:
        sys.exit(f'not signed in: {error}')
