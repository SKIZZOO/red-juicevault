"""Real parser/dispatcher regression tests, with only Discord and network I/O stubbed."""
import ast
import asyncio
import functools
import re
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock
from test_security import ROOT, extracted, remote

source=ast.parse((ROOT/'juicevault/assistant.py').read_text(encoding='utf-8'))
source.body=[node for node in source.body if not isinstance(node,ast.ImportFrom)]
class AccountError(Exception): pass
ENV={'AccountError':AccountError}
exec(compile(source,'assistant.py','exec'),ENV)
parse=ENV['parse_command'];execute=ENV['execute_command']

class AssistantTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.guild=NS(id=1,voice_client=NS(is_playing=lambda:True,is_paused=lambda:False))
        self.cog=NS(current={1:{'id':'abc','title':'Lucid Dreams'}},tasks={1:NS(done=lambda:False)},
            _request_seek=AsyncMock(return_value=30),_request_skip=AsyncMock(return_value=True),
            pause_playback=Mock(return_value=True),resume_playback=Mock(return_value=True),
            get_guild_volume=lambda gid:.8,set_guild_volume=Mock(),
            manual_queues={},queues={},history={},bot=NS(_jv_data={}),web_remote=None)
    def test_natural_commands_and_titles(self):
        for phrase,action,value in [('Garmin, can you skip ten seconds please','seek',10),
            ('go back twenty seconds','seek',-20),('skip ten songs','skip',10),
            ('jump to one minute and thirty seconds','seek_to',90),('seek to 1:30','seek_to',90),
            ('set volume to fifty percent','volume',50),('play Rude','search','rude'),
            ('play Skip This Song','search','skip this song')]:
            intent=parse(phrase);self.assertEqual(intent['action'],action,phrase)
            self.assertIn(value,intent.values(),phrase)
        self.assertEqual(parse('skip 10')['action'],'reply')
        self.assertEqual(parse("don't rewind")['action'],'reply')
        self.assertIsNone(parse('pause then skip'))
        self.assertEqual(parse('use bass boost')['effect'],'bass')
    async def test_duration_never_skips_tracks(self):
        reply=await execute(self.cog,self.guild,parse('skip ten seconds'))
        self.assertTrue(reply['ok']);self.cog._request_seek.assert_awaited_once_with(1,delta=10)
        self.cog._request_skip.assert_not_called()
    async def test_failed_seek_and_busy_skip_are_not_success(self):
        self.cog._request_seek.return_value=None
        self.assertFalse((await execute(self.cog,self.guild,parse('rewind')))['ok'])
        self.cog._request_skip.return_value=False
        self.assertFalse((await execute(self.cog,self.guild,parse('skip')))['ok'])
    async def test_offline_and_volume(self):
        self.guild.voice_client=None
        self.assertFalse((await execute(self.cog,self.guild,parse('pause')))['ok'])
        await execute(self.cog,self.guild,parse('volume fifty'))
        self.cog.set_guild_volume.assert_called_once_with(1,.5)
    async def test_private_account_not_remote_identity(self):
        self.assertTrue((await execute(self.cog,self.guild,parse('save this song')))['needs_account'])
        calls=[]
        async def likes(token):calls.append(token);return []
        async def request(*args):calls.append(args)
        ENV.update(account_likes=likes,account_request=request)
        reply=await execute(self.cog,self.guild,parse('save this song'),account_token='verified-alice')
        self.assertTrue(reply['library_changed']);self.assertEqual(calls,[('POST','/user/likes/abc','verified-alice')])
    async def test_removal_uses_explicit_desired_state(self):
        self.cog._favorites_for_discord=AsyncMock(return_value=[{'id':'abc'}])
        self.cog._update_discord_favorite=AsyncMock(return_value={'added':False})
        await execute(self.cog,self.guild,parse('remove this song'),discord_user_id=42)
        self.cog._update_discord_favorite.assert_awaited_once_with(42,self.cog.current[1],toggle=True,desired=False)
    async def test_endpoint_auth_and_body_identity_ignored(self):
        run=AsyncMock(return_value={'ok':True,'message':'Paused.'})
        handler=remote('_api_voice_command',asyncio=asyncio,parse_command=parse,execute_command=run,HELP=ENV['HELP'],AccountError=AccountError)
        server=NS(_authenticate=AsyncMock(return_value=False))
        req=NS(headers={},json=AsyncMock(return_value={'text':'pause','discord_user_id':999}))
        self.assertEqual((await handler(server,req)).status,401);run.assert_not_called()
        server._authenticate.return_value=True;server._resolve_guild=lambda r:self.guild
        server._get_main_cog=lambda:self.cog;server.broadcast_state=AsyncMock()
        req.headers={'X-JuiceVault-Account-Token':'alice'}
        self.assertTrue((await handler(server,req)).data['ok'])
        self.assertEqual(run.await_args.kwargs,{'account_token':'alice'})
        req.json.return_value={'text':'x'*501}
        self.assertEqual((await handler(server,req)).status,400)
    async def test_endpoint_failure_has_reply(self):
        handler=remote('_api_voice_command',asyncio=asyncio,parse_command=parse,execute_command=AsyncMock(side_effect=RuntimeError()),HELP=ENV['HELP'],AccountError=AccountError)
        server=NS(_authenticate=AsyncMock(return_value=True),_resolve_guild=lambda r:self.guild,_get_main_cog=lambda:self.cog)
        reply=await handler(server,NS(headers={},json=AsyncMock(return_value={'text':'pause'})))
        self.assertFalse(reply.data['ok']);self.assertIn('could not finish',reply.data['message'])
    async def test_utterances_keep_order_and_bound_followups(self):
        import threading
        loop=extracted('voice_recognition.py','_process_silence_loop',dict(asyncio=asyncio,time=time,log=NS(debug=lambda *a:None)))
        calls=[];gate=asyncio.Event()
        async def dispatch(uid,audio):
            calls.append(audio[:1])
            if len(calls)==1:await gate.wait()
        sink=NS(_active=True,_lock=threading.Lock(),_last_speech={42:time.monotonic()-2},
            _buffers={42:bytearray(b'a'*12000)},cog=NS(),guild_id=1,_dispatch_tasks={},_all_dispatch_tasks=set(),_transcribe_and_dispatch=dispatch)
        worker=asyncio.create_task(loop(sink))
        async def until(predicate):
            async def wait():
                while not predicate():await asyncio.sleep(.005)
            await asyncio.wait_for(wait(),1)
        try:
            await until(lambda:len(calls)==1)
            sink._last_speech[42]=time.monotonic()-2;sink._buffers[42]=bytearray(b'b'*12000)
            await until(lambda:len(sink._all_dispatch_tasks)==2)
            sink._last_speech[42]=time.monotonic()-2;sink._buffers[42]=bytearray(b'c'*12000)
            await until(lambda:42 not in sink._buffers)
            self.assertEqual(len(sink._all_dispatch_tasks),2)
            gate.set();await until(lambda:len(calls)==2)
            self.assertEqual(calls,[b'a',b'b'])
        finally:
            sink._active=False;worker.cancel();await worker

    async def test_lazy_transcription_runs_off_event_loop(self):
        import threading
        main_thread=threading.get_ident();threads=[]
        def segments():
            threads.append(threading.get_ident());time.sleep(.04);yield NS(text='pause')
        model=NS(transcribe=lambda *a,**k:(segments(),None))
        fn=extracted('voice_recognition.py','_recognize_speech_ai',dict(asyncio=asyncio,_get_local_whisper_model=lambda:model,_pcm16_to_wav_bytes=lambda *a,**k:b'bytes'))
        ticks=[]
        async def heartbeat():
            for _ in range(5):await asyncio.sleep(.005);ticks.append(1)
        answer,_=await asyncio.gather(fn(NS(),b'pcm'),heartbeat())
        self.assertEqual(answer,('pause','en-US'));self.assertTrue(all(t!=main_thread for t in threads));self.assertEqual(len(ticks),5)
    async def test_addressed_exception_replies(self):
        decorator=extracted('voice_recognition.py','_safe_voice_dispatch',dict(functools=functools,time=time))
        sink=NS(_is_locked_to_other=lambda u:False,_active_session_uid=42,_wake_windows={},bot=NS(get_guild=lambda gid:self.guild),guild_id=1,_notify=AsyncMock(),_unlock_session=Mock())
        @decorator
        async def broken(self,uid,pcm):raise RuntimeError('fixture')
        await broken(sink,42,b'pcm');sink._notify.assert_awaited_once();sink._unlock_session.assert_called_once()

if __name__=='__main__':unittest.main()
