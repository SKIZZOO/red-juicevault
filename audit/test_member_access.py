"""Server-scoped member links exercise the real HTTP and WebSocket authorization paths."""
import ast
import asyncio
import json
import secrets
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock
from urllib.parse import parse_qs, urlsplit
from test_security import ROOT, ConfigValue, extracted, remote

ENV={}
exec(compile(ast.parse((ROOT/'juicevault/member_access.py').read_text(encoding='utf-8')),'member_access.py','exec'),ENV)
MemberControllers=ENV['MemberControllers'];allowed=ENV['member_target_allowed']

class MemberControllerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.member=NS(id=42,bot=False)
        self.guild=NS(id=1,name='My server',get_member=lambda uid:self.member if uid==42 else None,
                      fetch_member=AsyncMock(side_effect=RuntimeError('Not found')))
        self.other=NS(id=2,name='Other server',get_member=lambda uid:None)
        self.bot=NS(_jv_data={},guilds=[self.guild,self.other],voice_clients=[],is_owner=AsyncMock(return_value=False),
                    get_guild=lambda gid:{1:self.guild,2:self.other}.get(gid))
        self.controllers=MemberControllers(self.bot)
        self.token=await self.controllers.issue(1,42,'owner-secret')
        self.server=NS(bot=self.bot,config=NS(token=ConfigValue('owner-secret'),require_auth=ConfigValue(True)),
                       member_controllers=self.controllers,_get_main_cog=lambda:NS(tasks={}))
        self.auth=remote('_authenticate',member_target_allowed=allowed)
        self.resolve=remote('_resolve_guild',member_target_allowed=allowed)
        self.server._authenticate=lambda request:self.auth(self.server,request)
        self.server._resolve_guild=lambda request=None,target_id=None:self.resolve(self.server,request,target_id)
    def request(self,query=None,headers=None,token=None):
        return NS(query={'token':self.token if token is None else token,**(query or {})},headers=headers or {})
    async def test_member_token_is_distinct_and_not_stored_raw(self):
        self.assertNotEqual(self.token,'owner-secret')
        self.assertNotIn(self.token,json.dumps(self.bot._jv_data))
        self.assertNotIn('owner-secret',json.dumps(self.bot._jv_data))
        request=self.request();self.assertTrue(await self.server._authenticate(request))
        self.assertIs(self.server._resolve_guild(request),self.guild)
    async def test_cross_server_query_header_and_body_target_are_rejected(self):
        for request in (self.request({'guild_id':'2'}),self.request(headers={'X-Guild-ID':'2'}),
                        self.request({'guild_id':'1'},headers={'X-Guild-ID':'2'})):
            self.assertFalse(await self.server._authenticate(request))
        request=self.request({'guild_id':'1'})
        self.assertTrue(await self.server._authenticate(request))
        self.assertIsNone(self.server._resolve_guild(request,target_id=2))
        self.assertIsNone(self.server._resolve_guild(request,target_id='bad'))
        self.assertIs(self.server._resolve_guild(request,target_id=1),self.guild)
    async def test_only_member_server_is_listed(self):
        request=self.request();self.assertTrue(await self.server._authenticate(request))
        response=await remote('_api_guilds')(self.server,request)
        self.assertEqual([g['id'] for g in response.data['guilds']],['1'])
    async def test_shortcuts_never_disclose_owner_secret(self):
        self.server.get_remote_url=AsyncMock(return_value='https://remote.test/')
        response=await remote('_api_shortcuts')(self.server,self.request())
        for item in response.data['shortcuts']:
            query=parse_qs(urlsplit(item['url']).query)
            self.assertEqual(query['token'],[self.token]);self.assertEqual(query['guild_id'],['1'])
            self.assertNotIn('owner-secret',item['url'])
    async def test_rotation_expiration_and_membership_removal_revoke(self):
        request=self.request();self.server.config.token.value='new-secret'
        self.assertFalse(await self.server._authenticate(request))
        self.server.config.token.value='owner-secret'
        entry=next(iter(self.controllers.tokens.values()));entry['expires']=0
        self.assertFalse(await self.server._authenticate(request))
        self.token=await self.controllers.issue(1,42,'owner-secret')
        self.guild.get_member=lambda uid:None
        self.assertFalse(await self.server._authenticate(self.request()))
    async def test_reload_preserves_runtime_links_and_reissuing_revokes_old_link(self):
        again=MemberControllers(self.bot)
        self.assertIsNotNone(await again.authorize(self.token,'owner-secret'))
        new=await again.issue(1,42,'owner-secret')
        self.assertIsNone(await again.authorize(self.token,'owner-secret'))
        self.assertIsNotNone(await again.authorize(new,'owner-secret'))
    async def test_outsiders_and_bots_cannot_get_links(self):
        with self.assertRaises(ValueError):await self.controllers.issue(1,99,'owner-secret')
        self.member.bot=True
        with self.assertRaises(ValueError):await self.controllers.issue(1,42,'owner-secret')
    async def test_owner_keeps_all_server_scope(self):
        request=self.request({'guild_id':'2'},token='owner-secret')
        self.assertTrue(await self.server._authenticate(request))
        self.assertIsNone(request._jv_member_controller)
        self.assertIs(self.server._resolve_guild(request),self.other)
    async def test_member_controller_url_contains_only_scoped_credential(self):
        self.server.get_remote_url=AsyncMock(return_value='https://remote.test/')
        url,owner=await remote('controller_url')(self.server,self.guild,self.member)
        self.assertFalse(owner);self.assertNotIn('owner-secret',url)
        query=parse_qs(urlsplit(url).query)
        self.assertEqual(query['guild_id'],['1'])
        self.assertIsNotNone(await self.controllers.authorize(query['token'][0],'owner-secret'))
    async def test_panel_button_delivers_ephemerally_without_master_token(self):
        embed_type=lambda **kwargs:NS(**kwargs,add_field=lambda **kw:None,set_footer=lambda **kw:None)
        self.server.controller_url=lambda guild,user:remote('controller_url')(self.server,guild,user)
        self.server.get_remote_url=AsyncMock(return_value='https://remote.test/')
        self.bot.get_cog=lambda name:NS(web_remote=self.server)
        interaction=NS(guild=self.guild,user=self.member,response=NS(defer=AsyncMock()),followup=NS(send=AsyncMock()))
        view=NS(guild_id=1,panel=NS(bot=self.bot,PANEL_COLOR=1))
        await remote('_remote_button_callback',discord=NS(Interaction=object,Embed=embed_type))(view,interaction)
        interaction.response.defer.assert_awaited_once_with(ephemeral=True,thinking=True)
        sent=interaction.followup.send.await_args.kwargs
        self.assertTrue(sent['ephemeral']);self.assertNotIn('owner-secret',sent['embed'].description)
    async def test_websocket_cannot_switch_or_act_on_other_server(self):
        messages=[{'action':'set_guild','guild_id':2},{'action':'skip','guild_id':2},{'action':'playfav'},
                  {'action':'skip','guild_id':1}]
        class WS:
            def __init__(self):self.sent=[];self.close=AsyncMock();self.prepare=AsyncMock()
            async def send_str(self,text):self.sent.append(json.loads(text))
            def __aiter__(self):
                async def iterator():
                    for body in messages:yield NS(type=1,data=json.dumps(body))
                return iterator()
        ws=WS();web=NS(WebSocketResponse=lambda **kw:ws,WSMsgType=NS(TEXT=1,ERROR=2))
        self.server.ws_clients=set();self.server._get_player_state=AsyncMock(return_value={'guild':{'id':'1'}})
        self.server._dispatch_ws_action=AsyncMock();self.server._get_client_ip=lambda req:'fixture'
        self.server.record_view=Mock()
        await remote('_handle_ws',web=web,json=json,time=ENV['time'])(self.server,self.request())
        self.assertEqual(self.server._dispatch_ws_action.await_count,1)
        self.assertIs(self.server._dispatch_ws_action.await_args.args[1],self.guild)
        self.assertEqual(ws._guild_id,1)
    async def test_expired_member_websocket_is_closed_before_broadcast(self):
        request=self.request();await self.server._authenticate(request)
        class WS:
            _member_request=request;_guild_id=1
            close=AsyncMock();send_str=AsyncMock()
        ws=WS();self.server.ws_clients={ws};self.server._get_player_state=AsyncMock(return_value={})
        next(iter(self.controllers.tokens.values()))['expires']=0
        await remote('broadcast_state',json=json)(self.server,1)
        ws.close.assert_awaited_once();ws.send_str.assert_not_called()
    async def test_member_links_clear_with_owner_rotation(self):
        self.server.ws_clients=set()
        await remote('revoke_clients')(self.server)
        self.assertEqual(self.controllers.tokens,{})

    async def test_member_command_dms_link_without_posting_it_publicly(self):
        fake_discord=NS(Embed=lambda **kw:NS(**kw),Forbidden=type('Forbidden',(Exception,),{}))
        author=NS(id=42,send=AsyncMock())
        self.server.controller_url=lambda guild,user:remote('controller_url')(self.server,guild,user)
        self.server.get_remote_url=AsyncMock(return_value='https://remote.test/')
        context=NS(guild=self.guild,author=author,send=AsyncMock())
        await remote('send_remote_embed',discord=fake_discord)(self.server,context)
        self.assertNotIn('owner-secret',author.send.await_args.kwargs['embed'].description)
        self.assertNotIn('jvm_',context.send.await_args.args[0])
        author.send.side_effect=fake_discord.Forbidden()
        await remote('send_remote_embed',discord=fake_discord)(self.server,context)
        self.assertIn('Remote button',context.send.await_args.args[0])
        self.assertNotIn('jvm_',context.send.await_args.args[0])

    def test_only_controller_entry_is_open_admin_commands_keep_owner_checks(self):
        tree=ast.parse((ROOT/'juicevault/juicevault.py').read_text(encoding='utf-8'))
        entry=next(node for node in ast.walk(tree) if isinstance(node,ast.AsyncFunctionDef) and node.name=='remote')
        self.assertNotIn('commands.is_owner()',[ast.unparse(item) for item in entry.decorator_list])
        for node in ast.walk(tree):
            if isinstance(node,ast.AsyncFunctionDef):
                decorators=[ast.unparse(item) for item in node.decorator_list]
                if any(item.startswith('remote.command(') for item in decorators):
                    self.assertIn('commands.is_owner()',decorators,node.name)

if __name__=='__main__':unittest.main()
