"""Regression tests for Red updates and voice privacy without a Discord connection."""
import asyncio
import json
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

from test_security import ROOT, extracted


class VoiceRuntimeTests(unittest.IsolatedAsyncioTestCase):
    def test_downloader_does_not_replace_native_voice_or_require_whisper(self):
        metadata = json.loads((ROOT / "juicevault" / "info.json").read_text("utf8"))
        for requirement in metadata["requirements"]:
            self.assertFalse(requirement.lower().startswith(("pynacl", "davey", "faster-whisper", "imageio-ffmpeg")))
        self.assertIn("jv installvc", metadata["install_msg"])

    def problem(self, ffmpeg=True, version="2.7.1", dave=None, **flags):
        check = extracted("juicevault.py", "voice_problem", {
            "discord": NS(__version__=version, voice_state=NS(davey=dave), voice_client=NS(**flags)), "shutil": NS(which=lambda path: ffmpeg)
        })
        return check(NS(_ffmpeg_executable=lambda: "ffmpeg"))

    def test_incompatible_davey_reports_offline_repair_only_on_affected_discord(self):
        new = NS(__version__="0.2.1", DaveSession=NS(prepare_transition=Mock()))
        self.assertIn("davey==0.1.7", self.problem(dave=new))
        self.assertIsNone(self.problem(dave=NS(__version__="0.1.7", DaveSession=NS())))
        self.assertIsNone(self.problem(version="2.8.0", dave=new))

    def test_missing_ffmpeg_reports_repair(self):
        self.assertIn("jv installvc playback", self.problem(ffmpeg=False))

    def test_discord_import_flags(self):
        self.assertIn("PyNaCl", self.problem(has_nacl=False, has_dave=True))
        self.assertIn("davey", self.problem(has_nacl=True, has_dave=False))
        self.assertIsNone(self.problem(has_nacl=True, has_dave=True))
        self.assertIsNone(self.problem(has_nacl=True))

    async def test_restore_keeps_all_sessions_when_dependencies_missing(self):
        log = Mock()
        restore = extracted("juicevault.py", "_restore_players", {"asyncio": asyncio, "log": log})
        sessions = {1: {"position": 45}, 2: {"position": 19}}
        bot = NS(wait_until_ready=AsyncMock(), guilds=[], _jv_data={"saved_sessions": sessions})
        config = NS(all_guilds=AsyncMock(return_value={1: {"enabled": True}}), guild=Mock())
        cog = NS(bot=bot, config=config, voice_problem=lambda: "PyNaCl", tasks={})
        with patch("asyncio.sleep", new=AsyncMock()):
            await restore(cog)
        log.error.assert_called_once()
        config.guild.assert_not_called()
        self.assertEqual(sessions, {1: {"position": 45}, 2: {"position": 19}})
        self.assertFalse(cog.tasks)

    async def test_disabled_listener_stays_disabled_on_reuse(self):
        attach = Mock()
        connect = extracted("voice_patch.py", "stay_in_current_voice", {
            "is_voice_recognition_supported": lambda: (True, ""),
            "is_voice_commands_enabled_for_guild": AsyncMock(return_value=False),
            "attach_voice_command_sink": attach,
        })
        voice = NS(is_connected=lambda: True, listen=Mock(), _jv_connected_at=0)
        self.assertIs(await connect(NS(voice_problem=lambda: None), NS(id=1, voice_client=voice), None), voice)
        attach.assert_not_called()

    async def test_missing_voice_never_attempts_handshake(self):
        connect = extracted("voice_patch.py", "stay_in_current_voice")
        channel = NS(connect=AsyncMock())
        with self.assertRaisesRegex(RuntimeError, "PyNaCl"):
            await connect(NS(voice_problem=lambda: "PyNaCl"), None, channel)
        channel.connect.assert_not_awaited()

    async def test_install_pins_discord_and_hides_pip_errors(self):
        install = extracted("juicevault.py", "install_vc_cmd", {"asyncio": asyncio, "discord": NS(__version__="2.7.1")})
        msg = NS(edit=AsyncMock())
        ctx = NS(send=AsyncMock(return_value=msg))
        cog = NS()
        with patch("subprocess.run", return_value=NS(returncode=1, stderr="private-url")) as run:
            await install(cog, ctx, "playback")
            self.assertIn("discord.py[voice]==2.7.1", run.call_args.args[0])
            self.assertNotIn("SpeechRecognition", run.call_args.args[0])
            self.assertIn("imageio-ffmpeg>=0.5", run.call_args.args[0])
            self.assertIn("davey==0.1.7", run.call_args.args[0])
            self.assertNotIn("private-url", str(msg.edit.await_args))
            await install(cog, ctx, "--upgrade")
            run.assert_called_once()
        self.assertFalse(cog._installing_voice)

    async def test_member_cannot_change_listening(self):
        toggle = extracted("juicevault.py", "voice_commands_cmd")
        cog = NS(bot=NS(is_owner=AsyncMock(return_value=False)))
        ctx = NS(author=NS(guild_permissions=NS(manage_guild=False)), send=AsyncMock())
        for mode in ("on", "disable", "TRUE"):
            await toggle(cog, ctx, mode)
            self.assertIn("Manage Server", ctx.send.await_args.args[0])

    async def test_skip_keeps_voice_receiver_running(self):
        skip = extracted("juicevault.py", "_request_skip")
        voice = NS(stop=Mock(), stop_playing=Mock(), is_playing=lambda: True)
        cog = NS(bot=NS(get_guild=lambda gid: NS(voice_client=voice)),
                 skip_events={1: asyncio.Event()}, tasks={1: asyncio.current_task()},
                 skip_counts={}, playback_ready={}, play_positions={})
        self.assertTrue(await skip(cog, 1))
        voice.stop_playing.assert_called_once()
        voice.stop.assert_not_called()

    def test_voice_diagnostics_distinguish_mute_encryption_and_pcm(self):
        status = extracted("juicevault.py", "_voice_output_status", {"time": NS(monotonic=lambda: 10)})
        state = NS(mute=True, suppress=False, self_mute=False)
        voice = NS(channel=NS(permissions_for=lambda member: NS(speak=True)),
                   is_connected=lambda: True, is_playing=lambda: True, is_paused=lambda: False,
                   _connection=NS(dave_protocol_version=1, can_encrypt=False),
                   _jv_mixer=NS(frames_read=100, last_signal=None))
        guild = NS(id=1, me=NS(voice=state), voice_client=voice)
        cog = NS(get_guild_volume=lambda gid: 0)
        self.assertIn("Server muted", status(cog, guild))
        state.mute = False
        self.assertIn("volume", status(cog, guild))
        cog.get_guild_volume = lambda gid: 1
        self.assertIn("encryption", status(cog, guild))
        voice._connection.can_encrypt = True
        self.assertIn("No recent signal", status(cog, guild))
        voice._jv_mixer.last_signal = 9
        self.assertIn("100 frames", status(cog, guild))
