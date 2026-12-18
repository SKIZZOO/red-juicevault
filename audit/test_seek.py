"""Run the real playback worker with controlled Discord/FFmpeg boundaries."""
import asyncio
import os
import secrets
import subprocess
import unittest
from types import SimpleNamespace as NS
from test_security import ConfigValue, extracted, result, remote

class SeekTests(unittest.IsolatedAsyncioTestCase):
    async def playback(self, delta=0, position=None, paused=False, initial=20, pending=False, reconnect=False):
        starts, joins, checkpoints = [], [], asyncio.Queue()
        catalog_calls = []
        async def fetch_tracks(category):
            catalog_calls.append(category)
            return [{"id":"next","length":"2:00"}]
        class Voice:
            channel = NS(id=2)
            async def disconnect(self, force):
                joins.append(self.channel.id)
            def is_connected(self): return True
            playing = False
            paused = False
            def is_playing(self): return self.playing
            def is_paused(self): return self.paused
            def play(self, source, after):
                self.playing, self.paused, self.after = True, False, after
                starts.append(source)
            def stop(self):
                self.playing, self.paused = False, False
                if hasattr(self, 'after'): self.after(None)
            def pause(self): self.playing, self.paused = False, True
        voice = Voice()
        guild = NS(id=1, voice_client=voice)
        loop = asyncio.get_running_loop()
        clock = NS(monotonic=lambda: 100)
        config = NS(guild=lambda g: NS(enabled=ConfigValue(),channel_id=ConfigValue(),category=ConfigValue('all')))
        player = NS(_voice_rejoins=set(),tasks={},stop_events={1:asyncio.Event()},skip_events={1:asyncio.Event()},
            seek_events={1:asyncio.Event()},seek_targets={},pause_after_seek={},manual_queues={},
            queues={1:[{'id':'song','length':'2:00','_resume_position':initial,'_resume_was_playing':not paused}]},
            CATEGORY_URLS={'all':'fixture'},fetch_tracks=fetch_tracks,
            effects={},current={},play_positions={},playback_ids={},playback_ready={},current_files={},
            current_file_keys={},current_file_sessions={},history={},history_pos={},last_error={},
            skip_counts={},failure_counts={},_prefetched={},config=config,
            bot=NS(loop=loop,get_guild=lambda gid:guild,get_cog=lambda name:None),
            voice_problem=lambda:None,_connect=lambda *args:result(voice),_disconnect=lambda *args:result(None),
            _download_track=lambda track:result('cached-song.wav'),
            _wait_for_voice_idle=lambda v:result(None),_ffmpeg_executable=lambda:'ffmpeg',
            _effect_filter=lambda effect:'anull',get_guild_volume=lambda gid:1,
            _save_last_track_state=lambda *args:None,_trigger_next_prefetch=lambda gid:None,
            _get_last_track_to_resume=lambda guild:result(None),
            _parse_duration=lambda value:120,_track_text=lambda t:'Song',
            _schedule_file_removal=lambda *args:None,_preserved_files=set())
        notified = set()
        async def broadcast(gid):
            identity = player.playback_ids.get(gid)
            if player.playback_ready.get(gid) and identity not in notified:
                notified.add(identity)
                checkpoints.put_nowait((player.play_positions[gid],voice.is_paused(),player.playback_ids[gid]))
        player.web_remote = NS(broadcast_state=broadcast,record_playback=lambda **kw:None)
        get_position = extracted('juicevault.py','get_position',{'time':clock})
        player.get_position = lambda gid: get_position(player,gid)
        request = extracted('juicevault.py','_request_seek')
        worker = extracted('juicevault.py','_player',dict(subprocess=subprocess,asyncio=asyncio,time=clock,secrets=secrets,os=os,
            __package__='seek_fixture',discord=NS(FFmpegPCMAudio=lambda path,**kw:kw)))
        if pending:
            player.current[1] = {'id':'song','length':'2:00'}
            player.play_positions[1] = initial
            player.seek_targets[1] = initial + delta if position is None else position
            player.seek_events[1].set()
            player.pause_after_seek[1] = paused
            # The worker's top-of-loop recovery path must carry the target too.
            player.queues[1].append({'id':'next','length':'2:00'})
        task = asyncio.create_task(worker(player,guild,NS(id=2)))
        player.tasks[1] = task
        try:
            first = await asyncio.wait_for(checkpoints.get(),1)
            if pending:
                expected = max(0,min(119.75,initial+delta if position is None else position))
                resumed = first
            else:
                self.assertEqual(first[:2],(initial,paused))
                if reconnect:
                    player._request_seek = lambda gid, delta: request(player, gid, delta=delta)
                    async def send(message): pass
                    ctx = NS(guild=guild, author=NS(voice=voice), send=send)
                    await extracted("juicevault.py", "reconnect_voice")(player, ctx)
                    target = player.seek_targets[1]
                else:
                    target = await request(player,1,delta=delta,target_position=position)
                expected = max(0,min(119.75,initial+delta if position is None else position))
                self.assertEqual(target,expected)
                resumed = await asyncio.wait_for(checkpoints.get(),1)
                self.assertNotEqual(first[2],resumed[2],'a seek must create a new browser audio session')
            self.assertEqual(resumed[:2],(expected,paused))
            self.assertEqual(joins, [2] if reconnect else [])
            self.assertFalse(player._voice_rejoins)
            options = starts[-1]['before_options']
            if expected: self.assertIn(f'-ss {expected:.3f}',options)
            else: self.assertNotIn('-ss ',options)
            self.assertEqual(player.current[1]['id'],'song')
            self.assertEqual(catalog_calls,[],'seeking cached audio must not wait for a catalog fetch')
            self.assertFalse(player.history.get(1),'seeking must not add another history entry')
        finally:
            player.stop_events[1].set()
            voice.stop()
            await asyncio.wait_for(task,2)


    async def test_reconnect_resumes_same_song_and_pause_state(self):
        for paused in (False, True):
            await self.playback(reconnect=True, paused=paused)

    async def test_forward_and_rewind_use_ffmpeg_target(self):
        for delta in (10,-10):
            with self.subTest(delta=delta): await self.playback(delta=delta)

    async def test_absolute_timeline_and_bounds(self):
        for position in (0,65,-20,500):
            with self.subTest(position=position): await self.playback(position=position)

    async def test_paused_seeks_stay_paused(self):
        for delta in (10,-10):
            with self.subTest(delta=delta): await self.playback(delta=delta,paused=True)

    async def test_pending_seek_recovery_keeps_target(self):
        await self.playback(delta=10,pending=True)

    async def test_discord_buttons_send_relative_seeks(self):
        for name,expected in [('seek_back',-10),('seek_forward',10)]:
            calls=[]
            cog=NS(_request_seek=lambda gid,delta:result(calls.append((gid,delta)) or 30))
            button=NS(guild_id=1,_cog=lambda:cog,panel=NS(update_panel=lambda gid:result(None)))
            interaction=NS(response=NS(defer=lambda:result(None)),followup=NS(send=lambda *a,**kw:result(None)))
            await extracted('ui_patch.py',name)(button,interaction)
            self.assertEqual(calls,[(1,expected)])

    async def test_http_seek_and_absolute_seek_reach_shared_player(self):
        calls=[]
        player=NS(_request_seek=lambda gid,**kw:result(calls.append((gid,kw)) or 30))
        remote_obj=NS(_authenticate=lambda req:result(True),_resolve_guild=lambda req:NS(id=1),
                      _get_main_cog=lambda:player,broadcast_state=lambda gid:result(None))
        handler=remote('_api_seek')
        for query in ({'delta':'-10'},{'position':'65'}):
            response=await handler(remote_obj,NS(query=query,can_read_body=False))
            self.assertTrue(response.data['success'])
        self.assertEqual(calls[0],(1,{'delta':-10,'target_position':None}))
        self.assertEqual(calls[1][1]['target_position'],65)

if __name__ == '__main__': unittest.main(verbosity=2)
