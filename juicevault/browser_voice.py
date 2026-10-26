"""Short, authenticated browser recordings; audio stays in memory."""
import array
import asyncio
import io
import math

MAX_AUDIO_BYTES = 1024 * 1024
MAX_RECORD_SECONDS = 12


async def decode_audio(data):
    from .voice_recognition import _get_ffmpeg_exe
    process = await asyncio.create_subprocess_exec(
        _get_ffmpeg_exe(), '-hide_banner', '-loglevel', 'error',
        '-protocol_whitelist', 'pipe', '-i', 'pipe:0', '-t', str(MAX_RECORD_SECONDS),
        '-vn', '-ac', '1', '-ar', '16000', '-f', 's16le', 'pipe:1',
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        pcm, _ = await asyncio.wait_for(process.communicate(data), timeout=8)
        if process.returncode or not pcm:
            raise ValueError('The recording could not be decoded. Try recording again.')
        return pcm
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


async def transcribe_audio(cog, data):
    from .voice_recognition import (_get_local_whisper_model, _pcm16_to_wav_bytes,
                                    _get_groq_api_key, _recognize_speech_groq)
    pcm = await decode_audio(data)
    samples = array.array('h', pcm)
    if len(samples) < 3200 or math.sqrt(sum(value * value for value in samples) / len(samples)) < 75:
        raise ValueError('I could not hear speech. Check the selected microphone and speak closer to it.')

    def local():
        model = _get_local_whisper_model()
        if model is None:
            return None
        wav = io.BytesIO(_pcm16_to_wav_bytes(pcm, sample_rate=16000, channels=1))
        segments, _ = model.transcribe(wav, beam_size=1, language='en', vad_filter=True)
        return ' '.join(segment.text for segment in segments).strip()

    try:
        text = await asyncio.wait_for(asyncio.to_thread(local), timeout=8)
        if text:
            return text
    except Exception:
        pass
    key = await _get_groq_api_key(cog)
    if key:
        try:
            text, _ = await asyncio.wait_for(_recognize_speech_groq(pcm, key), timeout=5)
            if text:
                return text
        except Exception:
            pass

    def google():
        try:
            import speech_recognition as sr
            return sr.Recognizer().recognize_google(sr.AudioData(pcm, 16000, 2), language='en-US')
        except Exception:
            return None
    try:
        text = await asyncio.wait_for(asyncio.to_thread(google), timeout=4)
        if text:
            return text
    except Exception:
        pass
    raise ValueError('Transcription is unavailable or no speech was understood. Try a shorter command. The bot needs local Whisper, a configured Groq key, or SpeechRecognition with access to Google.')
