"""Offline integration contracts for juice.v's published desktop account API."""
import ast
import base64
import json
import re
import time
import unittest
from types import SimpleNamespace as NS
from urllib.parse import quote
from test_security import ROOT, Context, extracted, result, remote, WEB

class AccountTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tree = ast.parse((ROOT / 'juicevault/account_client.py').read_text(encoding='utf-8'))
        tree.body = [node for node in tree.body if not isinstance(node, (ast.Import, ast.ImportFrom))]
        self.calls = []
        async def request(method, path, token='', body=None):
            self.calls.append((method, path, token, body))
            return await self.respond(method, path, token, body)
        self.env = {'base64': base64, 'json': json, 'quote': quote, 'aiohttp': NS(), 'public_session': None}
        exec(compile(tree, 'account_client.py', 'exec'), self.env)
        self.env['account_request'] = request
        self.error = self.env['AccountError']
        self.token = 'header.' + base64.urlsafe_b64encode(json.dumps({'ca': 'signed-grant'}).encode()).decode().rstrip('=') + '.signature'

    async def respond(self, method, path, token, body):
        if path == '/user/auth/me': return {'data': {'username': 'alice', 'displayName': 'Alice'}}
        if path == '/user/auth/token': return {'data': {'token': self.token}}
        if path in ('/user/auth/login', '/user/auth/refresh'): return {'data': {'accessToken': self.token, 'refreshToken': 'rotated'}}
        raise AssertionError(path)

    def test_grant_headers_and_invalid_tokens(self):
        headers = self.env['account_headers'](self.token)
        self.assertEqual(headers['X-CA'], 'signed-grant')
        self.assertEqual(headers['Authorization'], 'Bearer ' + self.token)
        for token in ('broken', 'a.%.c', 'a.W10.c'):
            self.env['account_headers'](token)

    async def test_password_preserved_and_session_verified(self):
        session = await self.env['account_login']('alice', ' pass word ')
        self.assertEqual(self.calls[1][3]['password'], ' pass word ')
        self.assertEqual(self.calls[-1][1], '/user/auth/me')
        self.assertEqual(session['user']['display_name'], 'Alice')
        self.assertEqual(session['refreshToken'], 'rotated')

    async def test_refresh_rotates_and_verifies_identity(self):
        session = await self.env['account_refresh']('old-refresh')
        self.assertEqual(self.calls[0][3], {'refreshToken': 'old-refresh'})
        self.assertEqual(session['refreshToken'], 'rotated')
        self.assertEqual(self.calls[-1][1], '/user/auth/me')

    async def test_private_likes_paginate_and_keep_only_current_server_data(self):
        async def pages(method, path, token, body):
            self.assertEqual(token, self.token)
            if 'offset=0' in path: return {'data': [{'song': {'id': str(i), 'title': 'Song'}} for i in range(100)], 'total': 101}
            return {'data': [{'songId': 'last', 'song': {'title': 'Last'}}], 'total': 101}
        self.respond = pages
        likes = await self.env['account_likes'](self.token)
        self.assertEqual(len(likes), 101)
        self.assertEqual(likes[-1]['id'], 'last')
        self.assertEqual(len(self.calls), 2)
        with self.assertRaises(self.error): await self.env['account_likes']('')

    async def test_playlist_detail_loads_nested_songs_and_rejects_paths(self):
        async def detail(*args): return {'data': {'songs': [{'songId': 'song-1', 'song': {'title': 'Track'}}]}}
        self.respond = detail
        tracks = await self.env['account_playlist'](self.token, 'playlist-1')
        self.assertEqual(tracks[0]['id'], 'song-1')
        self.assertEqual(self.calls[-1][1], '/user/playlists/playlist-1')
        for value in ('..', '../auth/me', 'x?token=bad'):
            with self.assertRaises(self.error): await self.env['account_playlist'](self.token, value)

    async def test_request_consumes_partial_chunks_and_sends_no_get_body(self):
        captured = []
        class Content:
            async def iter_chunked(self, size):
                for part in (b'{"success":', b'true,"data":', b'[]}'): yield part
        response = NS(status=200, content=Content())
        def send(*args, **kwargs): captured.append((args, kwargs)); return Context(response)
        env = dict(self.env, public_session=lambda **kw: Context(NS(request=send)),
                   aiohttp=NS(ClientTimeout=lambda **kw: None, ClientError=OSError))
        request = extracted('account_client.py', 'account_request', env)
        data = await request('GET', '/user/playlists', self.token)
        self.assertTrue(data['success'])
        self.assertNotIn('json', captured[0][1])
        self.assertFalse(captured[0][1]['allow_redirects'])
        self.assertEqual(captured[0][1]['headers']['X-CA'], 'signed-grant')

    async def test_like_writes_go_upstream_without_touching_bot_favorites(self):
        async def write(*args): self.calls.append(args); return {'success': True}
        favorites = {'default': [{'id': 'shared'}], 'victim': [{'id': 'private'}]}
        obj = NS(_authenticate=lambda req: result(True), bot=NS(_jv_data={'favorites': favorites}))
        method = remote('_api_user_favorite', re=re, AccountError=self.error, account_request=write)
        for action, verb in [('add', 'POST'), ('remove', 'DELETE')]:
            response = await method(obj, NS(headers={'X-JuiceVault-Account-Token': self.token},
                json=lambda: result({'username': 'victim', 'track': {'id': 'song-1'}, 'action': action})))
            self.assertTrue(response.data['success'])
            self.assertEqual(self.calls[-1], (verb, '/user/likes/song-1', self.token))
        self.assertEqual(favorites, {'default': [{'id': 'shared'}], 'victim': [{'id': 'private'}]})

    async def test_handoff_pending_then_verified_session_and_refresh_cookie(self):
        replies = [{'data': {}}, {'data': {'accessToken': self.token, 'refreshToken': 'secret-refresh'}}]
        async def handoff(method, path, body):
            self.assertEqual(path, '/user/auth/handoff'); return replies.pop(0)
        sessions = []
        obj = NS(_account_auth_attempts={}, _authenticate=lambda req: result(True), account_bridge=NS(remember=lambda session, **kw: None),
                 _account_response=lambda req, session: sessions.append(session) or session)
        method = remote('_api_user_auth', time=time, re=re, AccountError=self.error, account_request=handoff,
                        verified_tokens=self.env['verified_tokens'])
        req = NS(remote='fixture',json=lambda: result({'verifier': 'A' * 43}), cookies={})
        pending = await method(obj, req)
        self.assertEqual(pending.status, 202)
        self.assertTrue(pending.data['pending'])
        session = await method(obj, req)
        self.assertEqual(session['user']['username'], 'alice')
        class Response:
            def __init__(self, data): self.data, self.cookies, self.headers = data, {}, {}
            def set_cookie(self, name, value, **kwargs): self.cookies[name] = (value, kwargs)
        response = remote('_account_response', web=NS(json_response=Response))(NS(secure=True, headers={}), session)
        self.assertNotIn('refreshToken', response.data)
        value, options = response.cookies['jv_refresh']
        self.assertEqual(value, 'secret-refresh')
        self.assertTrue(options['httponly']); self.assertTrue(options['secure'])
        self.assertEqual(options['samesite'], 'Strict')

if __name__ == '__main__': unittest.main(verbosity=2)
