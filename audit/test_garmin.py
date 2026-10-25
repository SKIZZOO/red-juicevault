"""Account pairing, isolation, rotating sessions and Garmin command regressions."""
import ast
import asyncio
import json
import re
import secrets
import time
import unittest
from types import SimpleNamespace as NS
from urllib.parse import quote
from test_security import ROOT, ConfigValue, extracted, result, remote

AccountError = extracted('account_client.py','AccountError')

class GarminTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.calls=[]
        self.user={'id':'account-alice','username':'alice'}
        self.likes=[{'id':'song-1','title':'One'}]
        self.counter=0
        async def user(token):
            if token=='alice-token' or token.startswith('renewed-'): return dict(self.user)
            if token=='bob-token': return {'id':'account-bob','username':'bob'}
            raise AccountError(401,'Invalid account')
        async def likes(token):
            self.calls.append(('likes',token))
            if token=='expired': raise AccountError(401,'Expired')
            if token=='unavailable': raise AccountError(503,'Unavailable')
            return list(self.likes)
        async def request(method,path,token='',body=None):
            self.calls.append((method,path,token,body))
            if method=='DELETE': self.likes=[]
            return {'success':True}
        async def refresh(token):
            self.calls.append(('refresh',token))
            self.counter+=1
            return {'user':self.user,'accessToken':f'renewed-{self.counter}','refreshToken':f'rotated-{self.counter}'}
        env=dict(asyncio=asyncio,re=re,secrets=secrets,time=time,quote=quote,AccountError=AccountError,
                 account_user=user,account_likes=likes,account_request=request,account_refresh=refresh)
        self.Bridge=extracted('account_bridge.py','AccountBridge',env)
        self.config=NS(garmin_account_links=ConfigValue({}))
        self.runtime={}
        self.bridge=self.Bridge(self.config,self.runtime)

    async def pair(self,uid=111):
        code=await self.bridge.begin('alice-token','alice-refresh')
        await self.bridge.claim(uid,code)
        return code

    async def test_code_is_single_use_expiring_and_bound_to_verified_account(self):
        code=await self.pair()
        self.assertEqual(self.config.garmin_account_links.value['111']['account'],'account-alice')
        with self.assertRaises(AccountError): await self.bridge.claim(222,code)
        second=await self.bridge.begin('alice-token')
        self.bridge.codes[second]['expires']=0
        with self.assertRaises(AccountError): await self.bridge.claim(222,second)
        for secret in ('alice-token','alice-refresh','accessToken','refreshToken'):
            self.assertNotIn(secret,json.dumps(self.config.garmin_account_links.value))

    async def test_reissuing_code_invalidates_previous_and_survives_cog_reload(self):
        old=await self.bridge.begin('alice-token')
        current=await self.bridge.begin('alice-token')
        reloaded=self.Bridge(self.config,self.runtime)
        with self.assertRaises(AccountError): await reloaded.claim(111,old)
        await reloaded.claim(111,current)
        with self.assertRaises(AccountError): await self.bridge.claim(222,current)

    async def test_live_likes_do_not_merge_local_data_or_other_accounts(self):
        await self.pair()
        self.assertEqual((await self.bridge.favorites(111))[0]['id'],'song-1')
        self.likes=[]
        self.assertEqual(await self.bridge.favorites(111),[])
        self.assertIsNone(await self.bridge.favorites(222))
        cog=NS(bot=NS(_jv_data={'favorites':{'111':[{'id':'stale'}],'default':[{'id':'shared'}]}}),
               web_remote=NS(account_bridge=self.bridge))
        read=extracted('juicevault.py','_favorites_for_discord')
        self.assertEqual(await read(cog,111,'alice'),[])

    async def test_add_remove_use_upstream_account_not_shared_library(self):
        await self.pair()
        await self.bridge.set_favorite(111,{'id':'song-1'},'add')
        self.assertIn(('POST','/user/likes/song-1','alice-token',None),self.calls)
        await self.bridge.set_favorite(111,{'id':'song-1'},'remove')
        self.assertIn(('DELETE','/user/likes/song-1','alice-token',None),self.calls)
        self.assertEqual(await self.bridge.favorites(111),[])
        before=list(self.calls)
        self.assertIsNone(await self.bridge.set_favorite(222,{'id':'song-2'},'add'))
        self.assertEqual(before,self.calls)
        with self.assertRaises(AccountError): await self.bridge.set_favorite(111,{'id':'../private'},'add')

    async def test_expired_voice_session_refresh_does_not_strand_browser_cookie(self):
        await self.pair()
        self.bridge.sessions['account-alice']['accessToken']='expired'
        await self.bridge.favorites(111)
        self.assertIn(('refresh','alice-refresh'),self.calls)
        session=await self.bridge.refresh('alice-refresh')
        self.assertEqual(session['accessToken'],'renewed-2')
        self.assertIn(('refresh','rotated-1'),self.calls)
        await self.bridge.revoke('alice-token','alice-refresh')
        self.assertIn(('POST','/user/auth/logout','',{'refreshToken':'rotated-2'}),self.calls)
        self.assertEqual(self.bridge.sessions,{})

    async def test_restart_requires_verified_reconnect_and_errors_never_fall_back(self):
        await self.pair()
        fresh=self.Bridge(self.config,{})
        with self.assertRaises(AccountError): await fresh.favorites(111)
        fresh.remember({'user':self.user,'accessToken':'alice-token','refreshToken':'alice-refresh'})
        self.assertEqual(len(await fresh.favorites(111)),1)
        self.bridge.sessions['account-alice']['accessToken']='unavailable'
        cog=NS(web_remote=NS(account_bridge=self.bridge),bot=NS(_jv_data={'favorites':{'default':[{'id':'wrong'}]}}))
        with self.assertRaises(AccountError): await extracted('juicevault.py','_favorites_for_discord')(cog,111,'alice')

    async def test_unlink_only_changes_verified_owners_bindings(self):
        await self.pair(111)
        code=await self.bridge.begin('bob-token')
        await self.bridge.claim(222,code)
        self.assertEqual(await self.bridge.status('alice-token'),['111'])
        await self.bridge.unlink_account('alice-token')
        self.assertEqual(list(self.config.garmin_account_links.value),['222'])
        self.assertIn('account-bob',self.bridge.sessions)
        await self.bridge.unlink_discord(222)
        self.assertEqual(self.config.garmin_account_links.value,{})

    async def test_discord_claim_command_uses_author_not_supplied_identity(self):
        calls=[]
        context=NS(author=NS(id=111),send=lambda message:result(calls.append(message)))
        code=await self.bridge.begin('alice-token')
        cog=NS(web_remote=NS(account_bridge=self.bridge))
        await extracted('juicevault.py','link_account_cmd',{'AccountError':AccountError})(cog,context,code)
        self.assertIn('111',self.config.garmin_account_links.value)
        self.assertTrue(calls)

    async def test_voice_write_failure_is_reported_without_false_success(self):
        notices=[]
        async def failure(*args): raise AccountError(503,'Unavailable')
        engine=NS(cog=NS(web_remote=NS(account_bridge=NS(set_favorite=failure))),
                  _unlock_session=lambda:None,_notify=lambda guild,message:result(notices.append(message)))
        helper=extracted('voice_recognition.py','sync_garmin_favorite',{'AccountError':AccountError})
        self.assertTrue(await helper(engine,object(),111,{'id':'song-1'},'add','natural'))
        self.assertEqual(len(notices),1)
        self.assertIn('sync failed',notices[0])
        self.assertNotIn('Saved',notices[0])

    async def test_new_login_does_not_inherit_another_session_refresh_aliases(self):
        await self.pair()
        self.bridge.remember({'user':self.user,'accessToken':'new-login','refreshToken':'new-refresh'},new_session=True)
        await self.bridge.revoke('alice-token','alice-refresh')
        self.assertEqual(self.bridge.sessions['account-alice']['refreshToken'],'new-refresh')
        self.assertEqual(self.bridge.sessions['account-alice']['aliases'],{})

    async def test_website_voice_playback_uses_header_account_not_shared_favorites(self):
        player = NS(tasks={1:object()},manual_queues={},_request_skip=lambda *args:result(True))
        obj = NS(_authenticate=lambda req:result(True),_resolve_guild=lambda req:NS(id=1),
                 _get_main_cog=lambda:player,_favorite_owner=lambda req:result('alice'),
                 broadcast_state=lambda gid:result(None),
                 bot=NS(_jv_data={'favorites':{'default':[{'id':'wrong-account'}]}}))
        handler = remote('_api_playfav', account_likes=lambda token:result([{'id':'private-like'}]),AccountError=AccountError)
        response = await handler(obj,NS(query={'item':'1','play_now':'1'},can_read_body=False,
                                       headers={'X-JuiceVault-Account-Token':'alice-token'}))
        self.assertEqual(response.data['track']['id'],'private-like')
        self.assertEqual(player.manual_queues[1][0]['id'],'private-like')

    async def test_actual_voice_play_branch_reads_linked_account_library(self):
        await self.pair()
        tree = ast.parse((ROOT/'juicevault/voice_recognition.py').read_text(encoding='utf-8'))
        branch = next(node for node in ast.walk(tree) if isinstance(node,ast.If) and isinstance(node.test,ast.Name) and node.test.id=='is_play_fav')
        wrapper = ast.parse('async def run(self,user_id,user_name,guild,persona,text): pass').body[0]
        wrapper.body = branch.body
        async def speech(*args,**kwargs): pass
        env = {'asyncio':asyncio,'AccountError':AccountError,'get_persona_response':lambda *a,**k:'Ready', 'speak_in_voice':speech}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[wrapper],type_ignores=[])),'voice-branch','exec'),env)
        played=[]
        cog=NS(web_remote=NS(account_bridge=self.bridge),bot=NS(_jv_data={'favorites':{'default':[{'id':'wrong'}]}}))
        read=extracted('juicevault.py','_favorites_for_discord')
        cog._favorites_for_discord=lambda uid,name:read(cog,uid,name)
        engine=NS(cog=cog,_unlock_session=lambda:None,_notify=lambda *args:result(None),
                  _play_track_now=lambda guild,track:result(played.append(track)))
        await env['run'](engine,111,'Alice',object(),'natural','play my favorites')
        await asyncio.sleep(0)
        self.assertEqual(played[0]['id'],'song-1')

if __name__=='__main__': unittest.main(verbosity=2)
