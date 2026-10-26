"""Offline regression tests of actual methods with fake network/Discord I/O."""
import ast
import asyncio
import ipaddress
import json
import os
from pathlib import Path
import secrets
import socket
import tempfile
import unittest
from types import SimpleNamespace as NS
from urllib.parse import quote, urlsplit

ROOT = Path(__file__).resolve().parents[1]

def extracted(filename, name, scope=None):
    tree = ast.parse((ROOT / 'juicevault' / filename).read_text(encoding='utf-8'))
    node = next(n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.name == name)
    node.decorator_list = []
    env = dict(scope or {})
    exec(compile(ast.Module(body=[node], type_ignores=[]), filename, 'exec'), env)
    return env[name]

async def result(value): return value

class HTTPError(Exception):
    def __init__(self, **kwargs): super().__init__(kwargs.get('text'))

WEB = NS(json_response=lambda data, **kw: NS(data=data, status=kw.get('status', 200)),
         HTTPException=HTTPError, HTTPUnauthorized=HTTPError, HTTPServiceUnavailable=HTTPError)
NET = {'ipaddress': ipaddress, 'urlsplit': urlsplit, 'socket': socket}
for name in ('public_address', 'validate_media_url', 'validate_external_url'):
    NET[name] = extracted('network_safety.py', name, NET)

def remote(name, **extra):
    return extracted('web_remote.py', name, {'web': WEB, 'secrets': secrets, 'quote': quote, **NET, **extra})

class ConfigValue:
    def __init__(self, value=None): self.value = value
    async def __call__(self): return self.value
    async def set(self, value): self.value = value

class Context:
    def __init__(self, value): self.value = value
    async def __aenter__(self): return self.value
    async def __aexit__(self, *args): pass

class SafetyTests(unittest.IsolatedAsyncioTestCase):
    def test_python_and_install_metadata(self):
        for path in (ROOT / 'juicevault').glob('*.py'):
            compile(path.read_text(encoding='utf-8'), str(path), 'exec')
        data = json.loads((ROOT / 'juicevault/info.json').read_text())
        self.assertTrue(any(x.startswith('yt-dlp') for x in data['requirements']))

    async def test_auth_fails_closed(self):
        auth = remote('_authenticate')
        config = NS(require_auth=ConfigValue(True), token=ConfigValue('secret'))
        for query, headers, expected in [({}, {}, False), ({'token': 'wrong'}, {}, False),
                                         ({'token': '\u00e9'}, {}, False),
                                         ({'token': 'secret'}, {}, True),
                                         ({}, {'Authorization': 'Bearer secret'}, True)]:
            self.assertEqual(await auth(NS(config=config), NS(query=query, headers=headers)), expected)
        for missing in (None, '', '   '):
            config.token.value = missing
            self.assertFalse(await auth(NS(config=config), NS(query={}, headers={})))
        config.require_auth.value = False
        self.assertFalse(await auth(NS(config=config), NS(query={}, headers={})))

    def test_remote_commands_have_owner_gates(self):
        tree = ast.parse((ROOT / 'juicevault/juicevault.py').read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            if not isinstance(node, ast.AsyncFunctionDef): continue
            decorators = [ast.unparse(d) for d in node.decorator_list]
            if any(d.startswith('remote.command(') for d in decorators):
                self.assertIn('commands.is_owner()', decorators, node.name)

    async def test_pairing_button_denies_non_guild_context(self):
        sent = []
        obj = NS(guild_id=1,panel=NS(bot=NS(is_owner=lambda user: result(False))))
        interaction = NS(guild=None,user=object(), response=NS(send_message=lambda *a, **kw: result(sent.append((a, kw)))))
        await remote('_remote_button_callback', discord=NS(Interaction=object))(obj, interaction)
        self.assertTrue(sent[0][1]['ephemeral'])

    async def test_rotation_closes_websockets(self):
        calls = []
        class WS:
            async def close(self, **kwargs): calls.append(kwargs)
        obj = NS(ws_clients={WS(), WS()})
        await remote('revoke_clients')(obj)
        self.assertEqual(len(calls), 2)
        self.assertFalse(obj.ws_clients)

    async def test_security_upgrade_rotates_token_once(self):
        tree = ast.parse((ROOT / 'juicevault/web_remote.py').read_text(encoding='utf-8'))
        node = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == 'initialize')
        # Run initialization through auth migration, before unrelated telemetry and server startup.
        node.body = node.body[:4]
        env = {'secrets': secrets}
        exec(compile(ast.Module(body=[node], type_ignores=[]), 'migration', 'exec'), env)
        config = NS(token=ConfigValue('previously-exposed'), security_version=ConfigValue(0),
                    require_auth=ConfigValue(False))
        await env['initialize'](NS(config=config))
        new_token = config.token.value
        self.assertNotEqual(new_token, 'previously-exposed')
        self.assertGreaterEqual(len(new_token), 24)
        self.assertEqual(config.security_version.value, 1)
        self.assertTrue(config.require_auth.value)
        await env['initialize'](NS(config=config))
        self.assertEqual(config.token.value, new_token)

    def test_explicit_guild_never_switches_servers(self):
        active, idle = NS(id=1), NS(id=2, voice_client=None)
        bot = NS(voice_clients=[NS(guild=active, is_playing=lambda: True)],
                 get_guild=lambda gid: {1: active, 2: idle}.get(gid))
        obj = NS(bot=bot, _get_main_cog=lambda: NS(tasks={}))
        resolve = remote('_resolve_guild')
        self.assertIs(resolve(obj, NS(query={'guild_id': '2'}, headers={})), idle)
        self.assertIsNone(resolve(obj, NS(query={'guild_id': '999'}, headers={})))
        self.assertIsNone(resolve(obj, target_id='bad'))
        self.assertIs(resolve(obj), active)

    def test_private_url_variants(self):
        for url in ('file:///etc/passwd', 'http://localhost/', 'http://127.0.0.1/',
                    'http://10.0.0.1/', 'http://169.254.169.254/', 'http://[::1]/',
                    'http://[::ffff:127.0.0.1]/', 'http://user:pass@example.com/',
                    'https://example.com:8080/', 'http://device.local/'):
            with self.subTest(url=url), self.assertRaises(ValueError): NET['validate_media_url'](url)
        NET['validate_media_url']('https://cdn.example.com/audio.mp3')
        for url in ('https://youtube.com.evil.example/', 'https://example.com/?youtube.com'):
            with self.assertRaises(ValueError): NET['validate_external_url'](url)
        NET['validate_external_url']('https://www.youtube.com/watch?v=example')

    async def test_connector_checks_literal_redirects_and_dns_answers(self):
        class Connector:
            async def _resolve_host(self, host, port, traces=None): return [{'host': host}]
        cls = extracted('network_safety.py', 'PublicConnector', {**NET, 'aiohttp': NS(TCPConnector=Connector)})
        for host in ('127.0.0.1', '10.0.0.1', '::1', '::ffff:127.0.0.1', '169.254.169.254'):
            with self.assertRaises(OSError): await cls()._resolve_host(host, 80)
        self.assertEqual((await cls()._resolve_host('8.8.8.8', 443))[0]['host'], '8.8.8.8')
        class Resolver:
            async def resolve(self, *args): return [{'host': '8.8.8.8'}, {'host': '192.168.1.2'}]
        fake = NS(abc=NS(AbstractResolver=object), resolver=NS(ThreadedResolver=Resolver))
        cls = extracted('network_safety.py', 'PublicResolver', {**NET, 'aiohttp': fake})
        with self.assertRaises(OSError): await cls().resolve('rebound.example', 443)

    async def test_queue_rejects_loopback_accepts_public(self):
        player = NS(tasks={1: True}, manual_queues={})
        obj = NS(_authenticate=lambda req: result(True), _resolve_guild=lambda *a, **kw: NS(id=1),
                 _get_main_cog=lambda: player, _get_ui_cog=lambda: None,
                 record_action=lambda *a, **kw: None, broadcast_state=lambda *a: result(None))
        queue = remote('_api_queue_add')
        response = await queue(obj, NS(json=lambda: result({'track': {'url': 'http://127.0.0.1/'}})))
        self.assertEqual(response.status, 400)
        self.assertFalse(player.manual_queues)
        response = await queue(obj, NS(json=lambda: result({'track': {'url': 'https://cdn.example.com/a.mp3'}})))
        self.assertEqual(response.status, 200)
        self.assertEqual(len(player.manual_queues[1]), 1)

    async def test_favorites_ignore_claimed_username(self):
        obj = NS(bot=NS(_jv_data={'favorites': {'victim': [{'id': 'private'}], 'alice': [{'id': 'mine'}]}}),
                 _authenticate=lambda req: result(True), _favorite_owner=lambda req: result('alice'))
        response = await remote('_api_user_get_favorites')(obj, NS(query={'username': 'victim'}, headers={}))
        self.assertEqual(response.data['favorites'], [{'id': 'mine'}])

    async def test_favorite_writes_do_not_mirror_to_shared(self):
        favs = {'victim': [{'id': 'private'}], 'default': []}
        obj = NS(bot=NS(_jv_data={'favorites': favs}), config=NS(favorites=ConfigValue()),
                 _authenticate=lambda req: result(True), _favorite_owner=lambda req: result('alice'))
        response = await remote('_api_user_favorite', time=NS(time=lambda: 1))(obj,
            NS(headers={}, json=lambda: result({'username': 'victim', 'track': {'id': 'mine'}})))
        self.assertEqual(response.status, 200)
        self.assertEqual(favs['victim'], [{'id': 'private'}])
        self.assertEqual(favs['default'], [])
        self.assertEqual(favs['alice'][0]['id'], 'mine')

    async def test_favorite_identity_verification(self):
        for status, raw, expected in ((200, {'data': {'username': 'Alice'}}, 'alice'),
                                       (401, {}, None), (200, {'data': {}}, None)):
            response = NS(status=status, json=lambda: result(raw))
            session = NS(get=lambda *a, **kw: Context(response))
            method = remote('_favorite_owner', public_session=lambda: Context(session),
                            aiohttp=NS(ClientTimeout=lambda **kw: None),
                            account_headers=lambda token: {'Authorization': 'Bearer ' + token})
            req = NS(headers={'X-JuiceVault-Account-Token': 'account-secret'})
            if expected: self.assertEqual(await method(NS(), req), expected)
            else:
                with self.assertRaises(HTTPError): await method(NS(), req)
        self.assertEqual(await remote('_favorite_owner')(NS(), NS(headers={})), 'default')

    async def test_download_limits_and_cancel_cleanup(self):
        class Content:
            def __init__(self, cancel): self.cancel = cancel
            async def iter_chunked(self, size):
                yield b'a' * 8
                if self.cancel: raise asyncio.CancelledError()
                yield b'b' * 8
        for cancel in (False, True):
            with tempfile.TemporaryDirectory() as directory:
                paths = []
                def create(**kwargs):
                    handle = tempfile.NamedTemporaryFile(dir=directory, **kwargs)
                    paths.append(handle.name)
                    return handle
                response = NS(status=200, content_length=None, content=Content(cancel))
                obj = NS(_prefetched={}, _prefetch_tasks={}, AUDIO_EXTENSIONS={'.mp3'},
                         _ensure_session=lambda: result(None), session=NS(get=lambda *a, **kw: Context(response)),
                         _remove_file=lambda path: os.remove(path))
                scope = {**NET, 'os': os, 'asyncio': asyncio, 'MAX_MEDIA_BYTES': 10,
                         'MEDIA_TIMEOUT_SECONDS': 180, 'tempfile': NS(NamedTemporaryFile=create),
                         'aiohttp': NS(ClientTimeout=lambda **kw: None)}
                download = extracted('juicevault.py', '_download_track', scope)
                with self.assertRaises(asyncio.CancelledError if cancel else RuntimeError):
                    await download(obj, {'url': 'https://cdn.example.com/a.mp3'})
                self.assertTrue(paths)
                self.assertFalse(any(Path(path).exists() for path in paths))

    def test_no_credential_qr_export_or_remote_proxy(self):
        source = (ROOT / 'juicevault/web_remote.py').read_text(encoding='utf-8')
        self.assertNotIn('api.qrserver.com', source)
        stream = ast.unparse(next(n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.AsyncFunctionDef) and n.name == '_api_stream'))
        self.assertNotIn('ClientSession', stream)
        self.assertNotIn('HTTPTemporaryRedirect', stream)

    async def test_stream_never_serves_a_previous_track(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'audio.mp3'
            path.write_bytes(b'a' * 2048)
            player = NS(current={1: {'id': 'new'}}, current_files={1: str(path)},
                        current_file_keys={1: 'old'})
            obj = NS(_authenticate=lambda req: result(True), _resolve_guild=lambda req: NS(id=1),
                     _get_main_cog=lambda: player)
            web = NS(Response=lambda **kw: NS(**kw),
                     FileResponse=lambda path, **kw: NS(status=200, path=path, **kw))
            method = remote('_api_stream', os=os, web=web, asyncio=NS(sleep=lambda seconds: result(None)))
            request = NS(query={'t': 'new'}, headers={})
            self.assertEqual((await method(obj, request)).status, 503)
            player.current_file_keys[1] = 'new'
            self.assertEqual((await method(obj, request)).status, 200)
            request.query['t'] = 'old'
            self.assertEqual((await method(obj, request)).status, 503)

    async def test_state_snapshot_reads_track_after_async_config(self):
        voice = NS(is_playing=lambda: True, is_paused=lambda: False, channel=NS(name='Voice'))
        guild = NS(id=1, name='Guild', voice_client=voice)
        player = NS(tasks={1: NS(done=lambda: False)}, current={1: {'id': 'old', 'length': '2:00'}},
                    effects={}, queues={}, manual_queues={}, _categories_cache={'all': 'All'},
                    _parse_duration=lambda value: 120, get_position=lambda gid: 4.5,
                    playback_ids={1: 'new-session'}, playback_ready={1: True})
        async def category():
            await asyncio.sleep(0)
            player.current[1] = {'id': 'new', 'length': '2:00'}
            return 'all'
        player.config = NS(guild=lambda g: NS(category=category))
        obj = NS(_get_main_cog=lambda: player, _get_ui_cog=lambda: None,
                 get_telemetry_stats=lambda **kw: {})
        method = remote('_get_player_state', category_label=lambda x: x, EQ_OPTIONS=[],
                        time=NS(time=lambda: 10), asyncio=asyncio)
        state = await method(obj, guild)
        self.assertEqual(state['track']['id'], 'new')
        self.assertEqual(state['track']['position_seconds'], 4.5)
        self.assertEqual(state['playback_id'], 'new-session')
        player.skip_events = {1: asyncio.Event()}
        player.skip_events[1].set()
        state = await method(obj, guild)
        self.assertEqual(state['track']['duration_seconds'], 120)
        self.assertEqual(state['track']['position_seconds'], 0)
        self.assertFalse(state['is_playing'])
        self.assertTrue(state['is_buffering'])
        self.assertFalse(state['stream_ready'])

    def test_late_discord_callback_cannot_finish_next_track(self):
        tree = ast.parse((ROOT / 'juicevault/juicevault.py').read_text(encoding='utf-8'))
        callback = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == 'after')
        wrapper = ast.parse('def create_callback():\n    finished = old_event\n    playback_error = old_error\n    pass\n    saved = after\n    finished = new_event\n    playback_error = new_error\n    return saved\n').body[0]
        wrapper.body[2] = callback
        old_event, new_event = asyncio.Event(), asyncio.Event()
        old_error, new_error = {'value': None}, {'value': None}
        scope = {'old_event': old_event, 'new_event': new_event, 'old_error': old_error, 'new_error': new_error,
                 'self': NS(bot=NS(loop=NS(call_soon_threadsafe=lambda f: f())), _track_text=lambda track: 'old'),
                 'track': {}}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[wrapper], type_ignores=[])), 'callback', 'exec'), scope)
        error = RuntimeError('late completion')
        scope['create_callback']()(error)
        self.assertTrue(old_event.is_set())
        self.assertFalse(new_event.is_set())
        self.assertIs(old_error['value'], error)
        self.assertIsNone(new_error['value'])

    async def test_stream_rejects_old_session_of_same_song(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'audio.mp3'
            path.write_bytes(b'a' * 2048)
            player = NS(current={1: {'id': 'same'}}, current_files={1: str(path)},
                        current_file_keys={1: 'same'}, current_file_sessions={1: 'new'},
                        playback_ids={1: 'new'}, playback_ready={1: True})
            obj = NS(_authenticate=lambda req: result(True), _resolve_guild=lambda req: NS(id=1),
                     _get_main_cog=lambda: player)
            web = NS(Response=lambda **kw: NS(**kw), FileResponse=lambda path, **kw: NS(status=200, **kw))
            method = remote('_api_stream', os=os, web=web, asyncio=NS(sleep=lambda seconds: result(None)))
            request = NS(query={'t': 'same', 'p': 'old'}, headers={})
            self.assertEqual((await method(obj, request)).status, 503)
            request.query['p'] = 'new'
            self.assertEqual((await method(obj, request)).status, 200)
            player.playback_ready[1] = False
            self.assertEqual((await method(obj, request)).status, 503)

    def test_external_downloader_budget_and_extractor_restriction(self):
        for oversized in (False, True):
            with tempfile.TemporaryDirectory() as directory:
                captured = []
                class YDL:
                    def __init__(self, options): self.options = options; captured.append(options)
                    def __enter__(self): return self
                    def __exit__(self, *args): pass
                    def extract_info(self, url, download):
                        self.options['progress_hooks'][0]({'downloaded_bytes': 11 if oversized else 1})
                        path = Path(directory) / 'audio.mp3'
                        path.write_bytes(b'a')
                        return {'path': str(path)}
                    def prepare_filename(self, info): return info['path']
                scope = {**NET, 'os': os, 'time': NS(monotonic=lambda: 0),
                         'MAX_MEDIA_BYTES': 10, 'MEDIA_TIMEOUT_SECONDS': 180,
                         '_find_youtube_cookiefile': lambda: None,
                         '_get_available_cookie_browsers': lambda: [],
                         '_SilentYTDLPLogger': lambda: None, 'yt_dlp': NS(YoutubeDL=YDL)}
                download = extracted('external_search_patch.py', '_download_with_ytdlp', scope)
                if oversized:
                    with self.assertRaises(RuntimeError): download('https://youtube.com/watch?v=test', directory)
                else:
                    self.assertTrue(Path(download('https://youtube.com/watch?v=test', directory)).exists())
                self.assertTrue(captured)
                self.assertNotIn('generic', captured[0]['allowed_extractors'])

if __name__ == '__main__': unittest.main(verbosity=2)
