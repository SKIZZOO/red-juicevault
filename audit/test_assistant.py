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
        self.guild=NS(id=1,get_member=lambda uid:NS(display_name='Listener'),voice_client=NS(is_playing=lambda:True,is_paused=lambda:False))
        ENV['search_archive']=AsyncMock(return_value=None)
        ENV['search_youtube']=AsyncMock(return_value={'id':'youtube-song','title':'External song'})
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
    def test_favorite_and_volume_phrases_from_host_log(self):
        for phrase in ('play my favorite music','shuffle my favorite music','play one of my favorite songs',
                       'play one of my fav songs','playone of my favorite songs','play a random song from my favorites'):
            self.assertEqual(parse(phrase)['action'],'favorites',phrase)
        self.assertEqual(parse('play one of my favorite songs')['item'],'random')
        self.assertEqual(parse('shuffle my favorite music')['item'],'all')
        self.assertEqual(parse('turn up the volume to 20%'),{'action':'volume','value':20})
        self.assertEqual(parse('turn down the volume to fifty percent'),{'action':'volume','value':50})
        for phrase in ('search youtube for missing song','play missing song on youtube','play from youtube missing song'):
            self.assertEqual(parse(phrase),{'action':'youtube','query':'missing song'})

    async def test_single_skip_is_short_and_never_prompts(self):
        self.cog.queues[1]=[{'id':str(i)} for i in range(10)]
        answer=await execute(self.cog,self.guild,parse('skip'),discord_user_id=42)
        self.assertEqual(answer['message'],'Skip.')
        self.assertNotIn('confirmation',answer)
        self.cog._request_skip.assert_awaited_once_with(1,1)

    async def test_multiple_skips_require_same_speaker_confirmation_once(self):
        prompt=await execute(self.cog,self.guild,parse('skip ten songs'),discord_user_id=42)
        self.assertTrue(prompt['confirmation']);self.cog._request_skip.assert_not_called()
        other=await execute(self.cog,self.guild,parse('yes'),discord_user_id=99)
        self.assertFalse(other['ok']);self.cog._request_skip.assert_not_called()
        answers=await asyncio.gather(*(execute(self.cog,self.guild,parse('yes'),discord_user_id=42) for _ in range(2)))
        self.assertEqual(sum(answer['ok'] for answer in answers),1)
        self.cog._request_skip.assert_awaited_once_with(1,10)

    async def test_no_and_expired_or_changed_playback_do_not_skip(self):
        for reason in ('no','expired','track_changed','new_command'):
            await execute(self.cog,self.guild,parse('skip ten songs'),discord_user_id=42)
            if reason=='no':await execute(self.cog,self.guild,parse('no'),discord_user_id=42)
            elif reason=='expired':next(iter(self.cog._assistant_confirmations.values()))['expires']=0
            elif reason=='track_changed':self.cog.current[1]={'id':'new-song'}
            else:await execute(self.cog,self.guild,parse('status'),discord_user_id=42)
            self.assertFalse((await execute(self.cog,self.guild,parse('yes'),discord_user_id=42))['ok'])
        self.cog._request_skip.assert_not_called()

    async def test_web_confirmation_isolated_by_client_and_account(self):
        session='a'*32
        prompt=await execute(self.cog,self.guild,parse('skip ten songs'),confirmation_session=session,account_token='alice')
        self.assertTrue(prompt['confirmation'])
        for options in ({'confirmation_session':'b'*32,'account_token':'alice'},
                        {'confirmation_session':session,'account_token':'bob'}):
            self.assertFalse((await execute(self.cog,self.guild,parse('yes'),**options))['ok'])
        self.cog._request_skip.assert_not_called()
        await execute(self.cog,self.guild,parse('yes'),confirmation_session=session,account_token='alice')
        self.cog._request_skip.assert_awaited_once_with(1,10)

    async def test_archive_miss_never_searches_youtube_without_consent(self):
        prompt=await execute(self.cog,self.guild,parse('play missing song'),discord_user_id=42)
        self.assertTrue(prompt['confirmation']);self.assertIn('YouTube',prompt['message'])
        ENV['search_youtube'].assert_not_called();self.cog._request_skip.assert_not_called()
        await execute(self.cog,self.guild,parse('no'),discord_user_id=42)
        await execute(self.cog,self.guild,parse('yes'),discord_user_id=42)
        ENV['search_youtube'].assert_not_called()
        await execute(self.cog,self.guild,parse('play missing song'),discord_user_id=42)
        await execute(self.cog,self.guild,parse('yes'),discord_user_id=42)
        ENV['search_youtube'].assert_awaited_once_with('missing song')
        self.assertEqual(self.cog.manual_queues[1][0]['id'],'youtube-song')

    async def test_explicit_youtube_and_archive_hits(self):
        await execute(self.cog,self.guild,parse('search youtube for requested song'),discord_user_id=42)
        ENV['search_youtube'].assert_awaited_once_with('requested song');ENV['search_archive'].assert_not_called()
        ENV['search_archive'].return_value={'id':'archive-song','title':'Archive song'}
        answer=await execute(self.cog,self.guild,parse('play archive song'),discord_user_id=42)
        self.assertNotIn('confirmation',answer)
        self.assertEqual(ENV['search_youtube'].await_count,1)

    async def test_favorite_requests_never_use_search_providers(self):
        self.cog._favorites_for_discord=AsyncMock(return_value=[{'id':'private-like','title':'Favorite'}])
        answer=await execute(self.cog,self.guild,parse('play one of my favorite songs'),discord_user_id=42)
        self.assertTrue(answer['ok']);self.assertEqual(self.cog.manual_queues[1][0]['id'],'private-like')
        ENV['search_archive'].assert_not_called();ENV['search_youtube'].assert_not_called()
        self.cog._favorites_for_discord.return_value=[]
        answer=await execute(self.cog,self.guild,parse('play my favorite music'),discord_user_id=42)
        self.assertFalse(answer['ok']);ENV['search_youtube'].assert_not_called()

    async def test_actual_discord_dispatch_routes_favorites_and_followup_yes(self):
        import threading
        tree=ast.parse((ROOT/'juicevault/voice_recognition.py').read_text(encoding='utf-8'))
        fn=next(node for node in ast.walk(tree) if isinstance(node,ast.AsyncFunctionDef) and node.name=='_transcribe_and_dispatch')
        fn.decorator_list=[]
        class RemoveRelativeImports(ast.NodeTransformer):
            def visit_ImportFrom(self,node):return None if node.level else node
        fn=RemoveRelativeImports().visit(fn)
        speech=AsyncMock();transcribe=AsyncMock(return_value=('Garmin play my favorite music','en-US'))
        env={**ENV,'asyncio':asyncio,'time':time,'parse_command':parse,'execute_command':execute,
             '_normalize_speech':lambda text:text.lower(),'_calculate_rms':lambda pcm:1000,
             '_get_groq_api_key':AsyncMock(return_value=None),'_LOCAL_WHISPER_MODEL':None,'_LOCAL_WHISPER_TRIED':True,
             'get_learned_wake_words':AsyncMock(return_value={'garmin'}),'get_guild_persona':AsyncMock(return_value='natural'),
             '_match_wake_word':lambda text,custom:(text.startswith('garmin '),text.removeprefix('garmin '),'garmin'),
             'speak_in_voice':speech}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[fn],type_ignores=[])),'dispatch','exec'),env)
        sink=NS(cog=self.cog,guild_id=1,bot=NS(get_guild=lambda gid:self.guild),_wake_windows={},_lock=threading.Lock(),
                _is_locked_to_other=lambda uid:False,_downsample_to_16k_mono=lambda pcm:pcm,_recognize_speech_google=transcribe,
                _recognize_speech_ai=transcribe,_lock_session=Mock(),_unlock_session=Mock(),_notify=AsyncMock())
        self.cog._favorites_for_discord=AsyncMock(return_value=[{'id':'like','title':'Liked song'}])
        await env['_transcribe_and_dispatch'](sink,42,b'pcm')
        self.assertEqual(self.cog.manual_queues[1][0]['id'],'like');ENV['search_youtube'].assert_not_called()
        self.cog._request_skip.reset_mock()
        transcribe.return_value=('Garmin skip ten songs','en-US')
        await env['_transcribe_and_dispatch'](sink,42,b'pcm');self.cog._request_skip.assert_not_called()
        transcribe.return_value=('yes','en-US')
        await env['_transcribe_and_dispatch'](sink,42,b'pcm')
        self.cog._request_skip.assert_awaited_once_with(1,10)
        await asyncio.sleep(0)

    def test_wake_phrases_and_chatter_from_host_log(self):
        import unicodedata
        env={'re':re,'unicodedata':unicodedata}
        for name in ('_resolve_command_phonetics','_normalize_speech','_levenshtein'):
            env[name]=extracted('voice_recognition.py',name,env)
        # Recursive distance matching uses its own global name.
        env['_levenshtein'].__globals__['_levenshtein']=env['_levenshtein']
        tree=ast.parse((ROOT/'juicevault/voice_recognition.py').read_text(encoding='utf-8'))
        for node in tree.body:
            if isinstance(node,ast.Assign) and any(isinstance(t,ast.Name) and t.id in ('_MULTI_WORD_WAKE_REGEX','_SINGLE_WORD_WAKE_REGEX') for t in node.targets):
                exec(compile(ast.Module(body=[node],type_ignores=[]),'wake-patterns','exec'),env)
        match=extracted('voice_recognition.py','_match_wake_word',env)
        for phrase,command in [("Okay, gotta mean skip.",'skip'),("Hey, God, I'm in skip.",'skip'),
            ('got me and play one of my favorite songs.','play one of my favorite songs'),
            ("No! I'm not sure if I can. Okay. Garmin, skip.",'skip')]:
            found,actual,_=match(phrase,set());self.assertTrue(found,phrase);self.assertEqual(actual,command)
        self.assertFalse(match('you got me and the other person confused',set())[0])

    async def test_youtube_lookup_disables_other_provider_fallback(self):
        import sys
        from unittest.mock import patch
        lookup=Mock(return_value={'id':'youtube-song','title':'Requested song'})
        fn=extracted('assistant.py','search_youtube',dict(asyncio=asyncio,__name__='fixture.assistant',__package__='fixture'))
        with patch.dict(sys.modules,{'fixture.external_search_patch':NS(_extract_search=lookup)}):
            result=await fn('requested song')
        self.assertEqual(result['id'],'youtube-song')
        lookup.assert_called_once_with('requested song',skip_sources=('SoundCloud','Bandcamp'),max_playlist_items=1)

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
        self.assertEqual(run.await_args.kwargs,{'account_token':'alice','confirmation_session':''})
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
