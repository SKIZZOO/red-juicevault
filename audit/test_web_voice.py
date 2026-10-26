"""Browser voice route bounds, process cleanup and provider fallbacks without network I/O."""
import ast
import asyncio
import array
import threading
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock
from test_security import ROOT, extracted, remote

class RelativeImports(ast.NodeTransformer):
    def visit_ImportFrom(self,node):return None if node.level else node

class WebVoiceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.env={}
        tree=RelativeImports().visit(ast.parse((ROOT/'juicevault/browser_voice.py').read_text(encoding='utf-8')))
        exec(compile(ast.fix_missing_locations(tree),'browser_voice.py','exec'),self.env)
        self.transcribe=AsyncMock(return_value='pause music')
        self.cog=NS()
        self.server=NS(_authenticate=AsyncMock(return_value=True),_get_main_cog=lambda:self.cog)
        self.handler=remote('_api_voice_transcribe',asyncio=asyncio,MAX_AUDIO_BYTES=1024,transcribe_audio=self.transcribe)
    def request(self,chunks=None,kind='audio/webm',length=None):
        async def stream(size):
            for chunk in ([b'fixture-audio'] if chunks is None else chunks):yield chunk
        return NS(content_type=kind,content_length=length,content=NS(iter_chunked=stream))
    async def test_authentication_and_format_precede_recording(self):
        self.server._authenticate.return_value=False
        self.assertEqual((await self.handler(self.server,self.request())).status,401)
        self.server._authenticate.return_value=True
        self.assertEqual((await self.handler(self.server,self.request(kind='text/plain'))).status,415)
        self.transcribe.assert_not_called()
    async def test_stream_limits_and_empty_recordings(self):
        for request,status in [(self.request(length=1025),413),(self.request(chunks=[b'x'*900,b'y'*200]),413),(self.request(chunks=[]),400)]:
            self.assertEqual((await self.handler(self.server,request)).status,status)
        self.transcribe.assert_not_called()
    async def test_transcription_returns_text_without_running_any_command(self):
        answer=await self.handler(self.server,self.request())
        self.assertEqual(answer.data,{'ok':True,'text':'pause music'})
        self.transcribe.assert_awaited_once_with(self.cog,b'fixture-audio')
        self.assertFalse(self.cog._browser_voice_lock.locked())
    async def test_concurrent_uploads_are_bounded(self):
        waiting=asyncio.Event();entered=asyncio.Event()
        async def stream(size):
            entered.set();await waiting.wait();yield b'audio'
        first=asyncio.create_task(self.handler(self.server,NS(content_type='audio/webm',content_length=None,content=NS(iter_chunked=stream))))
        try:
            await entered.wait()
            self.assertEqual((await self.handler(self.server,self.request())).status,429)
        finally:waiting.set();await first
    async def test_failed_and_long_transcriptions_release_lock(self):
        self.transcribe.side_effect=ValueError('Speak closer to the microphone.')
        self.assertEqual((await self.handler(self.server,self.request())).status,422)
        self.assertFalse(self.cog._browser_voice_lock.locked())
        self.transcribe.side_effect=None;self.transcribe.return_value='x'*501
        self.assertEqual((await self.handler(self.server,self.request())).status,422)
    async def test_decoder_has_no_file_or_network_protocols(self):
        process=NS(returncode=0,communicate=AsyncMock(return_value=(b'pcm',b'')),kill=Mock(),wait=AsyncMock())
        runner=AsyncMock(return_value=process)
        env={**self.env,'_get_ffmpeg_exe':lambda:'ffmpeg', 'asyncio':NS(create_subprocess_exec=runner,subprocess=asyncio.subprocess,wait_for=asyncio.wait_for)}
        decoder=extracted('browser_voice.py','decode_audio',env)
        # Remove its relative import while preserving the actual function body.
        tree=RelativeImports().visit(ast.parse((ROOT/'juicevault/browser_voice.py').read_text(encoding='utf-8')))
        node=next(n for n in tree.body if isinstance(n,ast.AsyncFunctionDef) and n.name=='decode_audio')
        exec(compile(ast.fix_missing_locations(ast.Module(body=[node],type_ignores=[])),'decoder','exec'),env)
        self.assertEqual(await env['decode_audio'](b'recording'),b'pcm')
        args=runner.call_args.args
        self.assertEqual(args[args.index('-protocol_whitelist')+1],'pipe')
        self.assertEqual(args[args.index('-t')+1],'12')
        self.assertEqual(args[args.index('-i')+1],'pipe:0')
        process.kill.assert_not_called()
    async def test_cancelled_decode_kills_ffmpeg(self):
        entered=asyncio.Event()
        async def communicate(data):entered.set();await asyncio.Event().wait()
        process=NS(returncode=None,communicate=communicate,kill=Mock(),wait=AsyncMock())
        self.env.update(_get_ffmpeg_exe=lambda:'ffmpeg')
        original=self.env['asyncio']
        fake=NS(create_subprocess_exec=AsyncMock(return_value=process),subprocess=asyncio.subprocess,wait_for=asyncio.wait_for)
        self.env['asyncio']=fake
        task=asyncio.create_task(self.env['decode_audio'](b'audio'))
        await entered.wait();task.cancel()
        with self.assertRaises(asyncio.CancelledError):await task
        process.kill.assert_called_once();process.wait.assert_awaited_once()
        self.env['asyncio']=original
    async def test_local_lazy_inference_runs_in_worker(self):
        pcm=array.array('h',[500,-500]*4000).tobytes();threads=[]
        def segments():threads.append(threading.get_ident());yield NS(text='pause music')
        model=NS(transcribe=lambda *a,**kw:(segments(),None))
        self.env.update(decode_audio=AsyncMock(return_value=pcm),_get_local_whisper_model=lambda:model,
                        _pcm16_to_wav_bytes=lambda *a,**kw:b'wav')
        self.assertEqual(await self.env['transcribe_audio'](self.cog,b'audio'),'pause music')
        self.assertNotEqual(threads[0],threading.get_ident())
    async def test_silence_is_not_sent_to_transcription_provider(self):
        model=Mock();self.env.update(decode_audio=AsyncMock(return_value=b'\0\0'*8000),_get_local_whisper_model=model)
        with self.assertRaisesRegex(ValueError,'could not hear speech'):
            await self.env['transcribe_audio'](self.cog,b'audio')
        model.assert_not_called()
    async def test_configured_groq_fallback(self):
        pcm=array.array('h',[500,-500]*4000).tobytes()
        groq=AsyncMock(return_value=('skip','en-US'))
        self.env.update(decode_audio=AsyncMock(return_value=pcm),_get_local_whisper_model=lambda:None,
                        _get_groq_api_key=AsyncMock(return_value='fixture-key'),_recognize_speech_groq=groq)
        self.assertEqual(await self.env['transcribe_audio'](self.cog,b'audio'),'skip')
        groq.assert_awaited_once_with(pcm,'fixture-key')

    async def test_google_fallback_and_unavailable_provider_feedback(self):
        import sys
        from unittest.mock import patch
        pcm=array.array('h',[500,-500]*4000).tobytes()
        google=Mock(return_value='pause')
        provider=NS(Recognizer=lambda:NS(recognize_google=google),AudioData=lambda *args:args)
        self.env.update(decode_audio=AsyncMock(return_value=pcm),_get_local_whisper_model=lambda:None,
                        _get_groq_api_key=AsyncMock(return_value=None))
        with patch.dict(sys.modules,{'speech_recognition':provider}):
            self.assertEqual(await self.env['transcribe_audio'](self.cog,b'audio'),'pause')
            google.side_effect=RuntimeError('Unavailable')
            with self.assertRaisesRegex(ValueError,'Transcription is unavailable'):
                await self.env['transcribe_audio'](self.cog,b'audio')

if __name__=='__main__':unittest.main()
