"""Exercise real welcome/event methods with persistent Config and Discord doubles."""
import asyncio
import copy
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock
from test_security import ConfigValue, extracted


class HTTPException(Exception): pass


class Embed:
    def __init__(self, **kwargs): self.__dict__.update(kwargs); self.fields=[]
    def add_field(self, **kwargs): self.fields.append(kwargs)
    def set_thumbnail(self, **kwargs): self.thumbnail=kwargs
    def set_footer(self, **kwargs): self.footer=kwargs


class UserGroup:
    def __init__(self): self.data={};self.lock=asyncio.Lock();self.fail=False
    def all(self): return self
    async def __aenter__(self):
        await self.lock.acquire()
        self.snapshot=copy.deepcopy(self.data)
        return self.snapshot
    async def __aexit__(self, kind, value, traceback):
        try:
            if not kind:
                if self.fail: raise OSError('Config write unavailable')
                self.data=self.snapshot
        finally: self.lock.release()


class Config:
    def __init__(self): self.users={};self.enabled=True
    def user(self, member): return self.users.setdefault(member.id,UserGroup())
    def guild(self, guild): return NS(voice_commands_enabled=ConfigValue(self.enabled))


def method(name):
    return extracted('juicevault.py',name,dict(asyncio=asyncio,time=time,
        discord=NS(Embed=Embed,HTTPException=HTTPException),log=Mock()))


class VoiceWelcomeTests(unittest.IsolatedAsyncioTestCase):
    def make_server(self, config=None):
        server=NS(config=config or Config(),bot=NS(user=NS(id=999),
            cog_disabled_in_guild=AsyncMock(return_value=False)),_voice_welcome_tasks={},
            _is_skizzoo=lambda m:False,_is_vip=lambda m:False)
        for name in ['_send_voice_welcome','_schedule_voice_welcome','on_voice_state_update']:
            setattr(server,name,lambda *args,_fn=method(name),**kwargs:_fn(server,*args,**kwargs))
        return server
    def member(self, uid=1, guild=None, bot=False):
        return NS(id=uid,bot=bot,guild=guild or NS(id=10),send=AsyncMock())

    async def test_once_across_rejoins_reloads_and_other_servers(self):
        server=self.make_server();member=self.member()
        await server._send_voice_welcome(member)
        await server._send_voice_welcome(member)
        persisted=Config()
        for uid,group in server.config.users.items():
            restored=UserGroup();restored.data=copy.deepcopy(group.data);persisted.users[uid]=restored
        reloaded=self.make_server(persisted)
        another_server_member=self.member(guild=NS(id=20))
        await reloaded._send_voice_welcome(another_server_member)
        another_server_member.send.assert_not_awaited()
        member.send.assert_awaited_once()
        self.assertGreater(server.config.user(member).data['voice_welcome_attempted_at'],0)
        self.assertIsNot(reloaded._voice_welcome_tasks,server._voice_welcome_tasks)

    async def test_concurrent_events_claim_once_and_persist_before_send(self):
        server=self.make_server();member=self.member()
        async def send(**kwargs):
            self.assertIsNotNone(server.config.user(member).data.get('voice_welcome_attempted_at'))
            await asyncio.sleep(.01)
        member.send.side_effect=send
        await asyncio.gather(*(server._send_voice_welcome(member) for _ in range(20)))
        member.send.assert_awaited_once()

    async def test_blocked_dms_and_timeout_do_not_retry(self):
        for error in [HTTPException('Forbidden'),asyncio.TimeoutError()]:
            server=self.make_server();member=self.member();member.send.side_effect=error
            await server._send_voice_welcome(member)
            await server._send_voice_welcome(member)
            member.send.assert_awaited_once()

    async def test_failed_claim_never_sends_without_persistence(self):
        server=self.make_server();member=self.member();server.config.user(member).fail=True
        await server._send_voice_welcome(member)
        member.send.assert_not_awaited()
        server.config.user(member).fail=False
        await server._send_voice_welcome(member)
        member.send.assert_awaited_once()

    async def test_contents_and_disabled_voice_status(self):
        server=self.make_server();server.config.enabled=False;member=self.member()
        await server._send_voice_welcome(member)
        embed=member.send.call_args.kwargs['embed']
        for text in ['Garmin, pause music','Garmin, play one of my favorite songs',
                     'https://github.com/SKIZZOO/red-juicevault#readme','Speak a command','confirmation']:
            self.assertIn(text,embed.description)
        self.assertIn('off',embed.fields[0]['name'])
        self.assertIn('One-time welcome',embed.footer['text'])

    async def test_bots_and_disabled_cog_receive_nothing(self):
        server=self.make_server();bot=self.member(bot=True)
        await server._send_voice_welcome(bot)
        bot.send.assert_not_awaited()
        member=self.member();server.bot.cog_disabled_in_guild.return_value=True
        await server._send_voice_welcome(member)
        member.send.assert_not_awaited()
        self.assertNotIn(member.id,server.config.users)

    async def test_only_real_channel_joins_meeting_bot_trigger(self):
        server=self.make_server();channel=NS(id=50);other=NS(id=51)
        guild=NS(id=10,voice_client=NS(channel=channel,is_connected=lambda:True))
        member=self.member(guild=guild)
        for before,after in [(channel,channel),(channel,None),(None,other)]:
            await server.on_voice_state_update(member,NS(channel=before),NS(channel=after))
        member.send.assert_not_awaited()
        await server.on_voice_state_update(member,NS(channel=None),NS(channel=channel))
        tasks=list(server._voice_welcome_tasks.values());await asyncio.gather(*tasks)
        member.send.assert_awaited_once()
        await asyncio.sleep(0)
        self.assertFalse(server._voice_welcome_tasks)

    async def test_bot_join_welcomes_waiting_humans_only(self):
        server=self.make_server();human=self.member();otherbot=self.member(3,bot=True)
        selfbot=self.member(999,bot=True)
        channel=NS(id=50,members=[human,selfbot,otherbot])
        await server.on_voice_state_update(selfbot,NS(channel=None),NS(channel=channel))
        await asyncio.gather(*list(server._voice_welcome_tasks.values()))
        human.send.assert_awaited_once();otherbot.send.assert_not_awaited();selfbot.send.assert_not_awaited()

    async def test_scheduler_coalesces_pending_events(self):
        server=self.make_server();member=self.member()
        for _ in range(30): server._schedule_voice_welcome(member)
        self.assertEqual(len(server._voice_welcome_tasks),1)
        await asyncio.gather(*list(server._voice_welcome_tasks.values()))
        member.send.assert_awaited_once()


if __name__=='__main__': unittest.main()
