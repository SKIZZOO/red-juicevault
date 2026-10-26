"""Measured daily history, reload persistence, isolation and interrupted writes."""
import asyncio
import copy
import datetime
import secrets
import time
import unittest
from types import SimpleNamespace as NS
from test_security import ConfigValue, extracted


def method(name):
    return extracted('web_remote.py', name, dict(asyncio=asyncio, copy=copy,
        datetime=datetime, time=time, secrets=secrets))


class TelemetryTests(unittest.IsolatedAsyncioTestCase):
    def server(self, config=None):
        fields=dict(total_views=0, all_time_stats={}, daily_history={}, guild_stats={},
                    favorites={}, sessions={}, token='secret', security_version=1,
                    require_auth=True, enabled=False, custom_url=None, tunnel_token=None)
        config=config or NS(**{k:ConfigValue(v) for k,v in fields.items()})
        server=NS(bot=NS(_jv_data={}, voice_clients=[]), config=config,
            _stats_save_lock=asyncio.Lock(), _total_views=0, _all_time_stats={},
            _daily_history={}, _guild_stats={}, _user_favorites={}, _vc_session_start={},
            _today_ips=set(), _recent_view_ips={}, _current_day=None, _stats_dirty=False,
            _saver_task=None, _tracker_task=None, ws_clients=set())
        for name in ['_ensure_today','get_telemetry_stats','_save_stats','record_action','record_view','record_playback','_record_stream_seconds']:
            setattr(server, name, lambda *args, _fn=method(name), **kw: _fn(server,*args,**kw))
        return server

    def test_server_history_isolated_and_read_does_not_inflate(self):
        s=self.server()
        s.record_action('queue_add',guild_id=1)
        s._record_stream_seconds(120,guild_id=1);s.record_playback(120,completed=True,guild_id=1)
        s._record_stream_seconds(600,guild_id=2);s.record_playback(600,completed=True,guild_id=2)
        before=copy.deepcopy(s._daily_history)
        stats=s.get_telemetry_stats(1,include_history=True)
        self.assertEqual(stats['daily_usage']['listening_seconds'],120)
        self.assertEqual(stats['history'][0]['tracks'],1)
        self.assertEqual(stats['history'][0]['requests'],1)
        self.assertEqual(stats['views']['active_sessions'],0)
        self.assertEqual(s._daily_history,before)
        self.assertNotIn('history',s.get_telemetry_stats(1))
        self.assertEqual(s.get_telemetry_stats(3)['daily_usage']['listening_seconds'],0)

    async def test_saved_days_survive_fresh_initialization_and_rollover(self):
        s=self.server()
        s._record_stream_seconds(123,guild_id=1);s.record_playback(123,completed=True,guild_id=1)
        s._daily_history['2026-01-01']={'seconds':17,'tracks':2,'hourly_activity':[1]*24}
        await s._save_stats()
        # A real fresh initialize reads the persisted Config rather than bot runtime.
        restored=self.server(s.config)
        async def sleeping(): await asyncio.Future()
        restored._stats_saver_loop=sleeping; restored._playback_tracker_loop=sleeping
        await method('initialize')(restored)
        try:
            self.assertEqual(restored._daily_history['2026-01-01']['seconds'],17)
            self.assertEqual(restored.get_telemetry_stats(1)['daily_usage']['listening_seconds'],123)
            self.assertEqual(restored.get_telemetry_stats()['daily_usage']['listening_seconds'],123)
            # Rollover creates a zero day and retains the earlier day.
            restored._current_day='1900-01-01'
            restored._daily_history.pop(datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d'))
            self.assertEqual(restored.get_telemetry_stats()['daily_usage']['listening_seconds'],0)
            self.assertIn('2026-01-01',restored._daily_history)
        finally:
            for task in [restored._saver_task,restored._tracker_task]: task.cancel()
            await asyncio.gather(restored._saver_task,restored._tracker_task,return_exceptions=True)

    async def test_updates_during_save_remain_dirty_and_snapshot_is_consistent(self):
        s=self.server();s._record_stream_seconds(10,guild_id=1)
        original=s.config.total_views.set
        async def mutate(value):
            s._record_stream_seconds(20,guild_id=1)
            await original(value)
        s.config.total_views.set=mutate
        await s._save_stats()
        self.assertTrue(s._stats_dirty)
        self.assertEqual((await s.config.daily_history())[s._current_day]['seconds'],10)
        s.config.total_views.set=original
        await s._save_stats()
        self.assertFalse(s._stats_dirty)
        self.assertEqual((await s.config.daily_history())[s._current_day]['seconds'],30)

    async def test_failed_save_remains_retryable(self):
        s=self.server();s._record_stream_seconds(10,guild_id=1)
        async def fail(_): raise OSError('Disk unavailable')
        original=s.config.total_views.set;s.config.total_views.set=fail
        with self.assertRaises(OSError): await s._save_stats()
        self.assertTrue(s._stats_dirty)
        s.config.total_views.set=original
        await s._save_stats()
        self.assertFalse(s._stats_dirty)

    async def test_clock_excludes_pauses_and_completion_does_not_double_count(self):
        s=self.server(); tick=0
        vc=NS(guild=NS(id=1),is_connected=lambda:True,is_playing=lambda:tick!=2,is_paused=lambda:tick==2)
        s.bot.voice_clients=[vc]
        async def sleep(_):
            nonlocal tick
            tick+=1
            if tick>3: raise asyncio.CancelledError()
        clock=NS(monotonic=lambda:float(tick),time=time.time)
        fn=extracted('web_remote.py','_playback_tracker_loop',dict(
            asyncio=NS(sleep=sleep,CancelledError=asyncio.CancelledError),time=clock,datetime=datetime))
        await fn(s)
        s.record_playback(elapsed_seconds=99,completed=True,guild_id=1)
        stats=s.get_telemetry_stats(1,include_history=True)
        self.assertEqual(stats['daily_usage']['listening_seconds'],2)
        self.assertEqual(stats['daily_usage']['tracks_played'],1)
        self.assertEqual(sum(stats['history'][0]['hourly_activity']),2)


if __name__=='__main__': unittest.main()
