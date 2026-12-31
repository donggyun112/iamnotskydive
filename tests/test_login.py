"""Sign in with ChatGPT against a made-up service. Nothing leaves this computer."""
import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from unittest import mock

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from engine import login

KEY, WRONG = (rsa.generate_private_key(public_exponent=65537, key_size=2048) for _ in range(2))


class Login(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name)/'app'/'chatgpt.json'
        self.posts, self.key, self.claims, self.scope, self.callback = [], KEY, {}, login.SCOPE, {}
        for name, value in (('FILE', self.file), ('post', self.post), ('PATIENCE', 3)):
            patch = mock.patch.object(login, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        keys = mock.patch.object(login.jwt, 'PyJWKClient')
        keys.start().return_value.get_signing_key_from_jwt.return_value.key = KEY.public_key()
        self.addCleanup(keys.stop)

    def post(self, url, **form):
        self.posts.append((url, form))
        if url == login.REVOKE:
            return {}
        n = len(self.posts)
        claims = dict(dict(iss=login.ISSUER, aud=form['client_id'], sub='me', email='a@example.com', nonce=self.ask['nonce'], iat=time.time(),
                           exp=time.time()+600), **self.claims)
        return dict(access_token=f'access{n}', refresh_token=f'refresh{n}', id_token=jwt.encode(claims, self.key, 'RS256'), expires_in=3600, scope=self.scope)

    def browser(self, url):
        """Allows everything, as the user would, and comes back to the app."""
        self.ask = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        answer = dict(dict(code='c', state=self.ask['state'], client_id='oaiapp_1'), **self.callback)

        def back():
            for query in (dict(code='bad', state='x'), answer):  # the first is not ours
                try:
                    urllib.request.urlopen(self.ask['redirect_uri']+'?'+urllib.parse.urlencode(query), timeout=3).read()
                except urllib.error.HTTPError as error:
                    error.close()
        threading.Thread(target=back, daemon=True).start()
        return True

    def sign_in(self, **options):
        return login.sign_in(browser=self.browser, **options)

    def test_the_first_time_and_again(self):
        self.assertEqual(self.sign_in(), 'a@example.com')
        self.assertEqual((self.ask['client_id'], self.ask['agent_name_hint']), (login.NEW, login.NAME))
        self.assertTrue(self.ask['redirect_uri'].startswith('http://127.0.0.1:'))
        form = self.posts[0][1]
        self.assertEqual((form['client_id'], form['code'], form['redirect_uri']), ('oaiapp_1', 'c', self.ask['redirect_uri']))
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(login.token(), 'access1')
        host = self.ask['ext_agent_host_id']
        self.sign_in()
        self.assertEqual((self.ask['client_id'], self.ask['ext_agent_host_id'], 'agent_name_hint' in self.ask), ('oaiapp_1', host, False))
        self.assertIn('id_token_hint', self.ask)

    def test_an_answer_that_is_not_right_is_refused(self):
        for change in (dict(key=WRONG), dict(claims=dict(nonce='x')), dict(claims=dict(aud='other')), dict(claims=dict(iss='https://x')),
                       dict(claims=dict(exp=1)), dict(callback=dict(error='access_denied')), dict(callback=dict(client_id=login.NEW)),
                       dict(callback=dict(iss='https://x'))):
            with self.subTest(change), mock.patch.multiple(self, **change), self.assertRaises((RuntimeError, jwt.PyJWTError)):
                self.sign_in()
            with self.assertRaises(login.SignedOut):
                login.token()
        with mock.patch.object(self, 'callback', dict(state='x')), mock.patch.object(login, 'PATIENCE', .5), self.assertRaises(RuntimeError):
            self.sign_in()

    def test_without_the_plan_there_is_no_token(self):
        self.scope = 'openid email'
        with self.assertRaises(RuntimeError):
            self.sign_in()
        with self.assertRaises(login.SignedOut):
            login.token()

    def test_another_account_does_not_replace_the_first(self):
        self.sign_in()
        self.claims = dict(sub='you', email='b@example.com')
        with self.assertRaises(RuntimeError):
            self.sign_in()
        self.assertEqual(login.token(), 'access1')
        self.callback = dict(client_id='oaiapp_2')
        self.assertEqual(self.sign_in(other=True), 'b@example.com')
        saved = json.loads(self.file.read_text())
        self.assertEqual((saved['active'], sorted(saved['accounts'])), ('oaiapp_2', ['oaiapp_1', 'oaiapp_2']))

    def test_a_token_near_its_end_is_replaced_once(self):
        self.sign_in()
        with mock.patch.object(login.time, 'time', return_value=time.time()+3500):
            found = []
            threads = [threading.Thread(target=lambda: found.append(login.token())) for _ in range(4)]
            [t.start() for t in threads]
            [t.join() for t in threads]
        self.assertEqual((set(found), len(self.posts), self.posts[1][1]['refresh_token']), ({'access2'}, 2, 'refresh1'))

    def test_a_refused_refresh(self):
        self.sign_in()

        def refuse(url, **form):
            error = RuntimeError('no')
            error.code = self.code
            raise error
        with mock.patch.object(login.time, 'time', return_value=time.time()+3500), mock.patch.object(login, 'post', refuse):
            self.code = None  # the service is down for a moment
            with self.assertRaises(RuntimeError) as raised:
                login.token()
            self.assertNotIsInstance(raised.exception, login.SignedOut)
            self.assertIn('refresh1', self.file.read_text())
            self.code = 'invalid_grant'
            with self.assertRaises(login.SignedOut):
                login.token()
        self.assertNotIn('refresh1', self.file.read_text())

    def test_signing_out(self):
        self.sign_in()
        self.assertTrue(login.sign_out())
        self.assertEqual((self.posts[-1][0], self.posts[-1][1]['token']), (login.REVOKE, 'refresh1'))
        self.assertNotIn('access1', self.file.read_text())
        self.assertIn('oaiapp_1', self.file.read_text())  # the registration stays
        with self.assertRaises(login.SignedOut):
            login.token()
