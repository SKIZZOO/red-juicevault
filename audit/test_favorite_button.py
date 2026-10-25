"""The Discord save button uses the clicker's identity and confirmed persistence."""
import asyncio
import time
import unittest
from types import SimpleNamespace as NS
from test_security import ConfigValue, extracted, result, remote

AccountError = extracted('account_client.py','AccountError')

class FavoriteButtonTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.config=ConfigValue({})
        self.bot=NS(_jv_data={'favorites':{}},get_cog=lambda name:self.cog)
        self.cog=NS(bot=self.bot,current={1:{'id':'song-1','title':'First song'}},
                    web_remote=NS(config=NS(favorites=self.config)))
        method=extracted('juicevault.py','_update_discord_favorite',{'asyncio':asyncio,'time':time,'AccountError':AccountError})
        self.cog._update_discord_favorite=lambda *args,**kw:method(self.cog,*args,**kw)

    async def test_button_save_is_idempotent_and_scoped_to_discord_id(self):
        for _ in range(2):
            saved=await self.cog._update_discord_favorite(111,{'id':'song-1','title':'One'},'Alice',toggle=False)
            self.assertTrue(saved['added'])
        self.assertTrue(saved['already_saved'])
        self.assertEqual(list(self.config.value),['111'])
        self.assertEqual(len(self.config.value['111']),1)
        self.assertNotIn('alice',self.config.value)

    async def test_explicit_save_remove_is_idempotent_under_concurrent_requests(self):
        song={'id':'song-1'}
        # Remove must never add a missing favorite, including concurrent repeats.
        await asyncio.gather(*(self.cog._update_discord_favorite(111,song,desired=False) for _ in range(2)))
        self.assertEqual(self.config.value,{})
        await asyncio.gather(*(self.cog._update_discord_favorite(111,song,desired=True) for _ in range(2)))
        self.assertEqual(len(self.config.value['111']),1)
        await asyncio.gather(*(self.cog._update_discord_favorite(111,song,desired=False) for _ in range(2)))
        self.assertEqual(self.config.value['111'],[])

    async def test_text_command_toggle_behavior_is_preserved(self):
        self.assertTrue((await self.cog._update_discord_favorite(111,{'id':'song-1'}))['added'])
        self.assertFalse((await self.cog._update_discord_favorite(111,{'id':'song-1'}))['added'])
        self.assertEqual(self.config.value['111'],[])

    async def test_linked_button_uses_upstream_without_touching_local_favorites(self):
        calls=[]
        async def write(uid,track,action): calls.append((uid,track,action));return True
        self.cog.web_remote.account_bridge=NS(favorites=lambda uid:result([]),set_favorite=write)
        saved=await self.cog._update_discord_favorite(222,{'id':'private-song'},toggle=False)
        self.assertEqual(calls[0][0],222)
        self.assertEqual(calls[0][2],'add')
        self.assertEqual(saved['source'],'juice.v')
        self.assertEqual(self.bot._jv_data['favorites'],{})
        self.cog.web_remote.account_bridge.favorites=lambda uid:result([{'id':'private-song'}])
        saved=await self.cog._update_discord_favorite(222,{'id':'private-song'},toggle=False)
        self.assertTrue(saved['already_saved'])
        self.assertEqual(len(calls),1)

    async def test_failed_linked_write_never_falls_back_to_local(self):
        async def failure(*args): raise AccountError(503,'Unavailable')
        self.cog.web_remote.account_bridge=NS(favorites=lambda uid:result([]),set_favorite=failure)
        with self.assertRaises(AccountError):
            await self.cog._update_discord_favorite(111,{'id':'song-1'},toggle=False)
        self.assertEqual(self.bot._jv_data['favorites'],{})
        self.assertEqual(self.config.value,{})

    async def test_concurrent_clicks_preserve_both_users(self):
        async def save(value):
            await asyncio.sleep(0)
            self.config.value=value
        self.config.set=save
        await asyncio.gather(self.cog._update_discord_favorite(111,{'id':'song-a'},toggle=False),
                             self.cog._update_discord_favorite(222,{'id':'song-b'},toggle=False))
        self.assertEqual(self.config.value['111'][0]['id'],'song-a')
        self.assertEqual(self.config.value['222'][0]['id'],'song-b')

    async def test_click_captures_current_song_and_responds_privately(self):
        responses=[]
        async def defer(**kwargs):
            responses.append(kwargs)
            self.cog.current[1]={'id':'next-song','title':'Next song'}
        interaction=NS(user=NS(id=111,display_name='Alice'),response=NS(defer=defer),
                       followup=NS(send=lambda *args,**kw:result(responses.append((args,kw)))))
        view=NS(panel=NS(bot=self.bot),guild_id=1)
        await extracted('eq_ui_patch.py','favorite_current_callback',{'AccountError':AccountError})(view,interaction)
        self.assertEqual(self.config.value['111'][0]['id'],'song-1')
        self.assertTrue(responses[0]['ephemeral'])
        self.assertTrue(responses[1][1]['ephemeral'])

    async def test_no_current_song_does_not_save(self):
        self.cog.current={}
        sent=[]
        interaction=NS(response=NS(send_message=lambda *a,**kw:result(sent.append((a,kw)))))
        await extracted('eq_ui_patch.py','favorite_current_callback',{'AccountError':AccountError})(NS(panel=NS(bot=self.bot),guild_id=1),interaction)
        self.assertTrue(sent[0][1]['ephemeral'])
        self.assertEqual(self.config.value,{})

    def test_final_discord_panel_has_persistent_button_within_row_limits(self):
        class View:
            def __init__(self,**kwargs):self.children=[]
            def add_item(self,button):self.children.append(button)
        class Button:
            def __init__(self,**kwargs):self.__dict__.update(kwargs)
        fake=NS(ui=NS(View=View,Button=Button),ButtonStyle=NS(primary=1,secondary=2,danger=3,success=4))
        initialize=extracted('eq_ui_patch.py','final_init',{'discord':fake})
        for has_track in (True,False):
            cog=NS(tasks={1:object()},current={1:{'id':'song'}} if has_track else {},queues={})
            panel=NS(bot=NS(get_guild=lambda gid:NS(voice_client=NS(is_playing=lambda:True,is_paused=lambda:False)),get_cog=lambda name:cog),
                     history={},repeat_enabled={})
            view=View()
            for name in ('category','search','refresh','lyrics','eq','start','stop','pause','previous','next','favorite','repeat','shuffle','seek_back','seek_forward'):
                setattr(view,'_'+name,object())
            initialize(view,panel,1)
            button=next(b for b in view.children if b.custom_id=='juicevault:favorite:1')
            self.assertEqual(button.disabled,not has_track)
            self.assertIsNone(button.label)
            self.assertEqual(button.emoji,'❤️')
            self.assertEqual(len({b.custom_id for b in view.children}),len(view.children))
            for row in range(5): self.assertLessEqual(sum(b.row==row for b in view.children),5)

    async def test_link_command_uses_actual_prefix_and_has_safe_fallback(self):
        method=remote('_garmin_link_command')
        obj=NS(bot=NS(get_valid_prefixes=lambda guild:result(['<@123> ','4'])),_resolve_guild=lambda req:object())
        command=await method(obj,object(),'CODE')
        self.assertEqual(command,{'command':'4jv linkaccount CODE','prefix_required':False})
        command=await method(NS(bot=NS(),_resolve_guild=lambda req:None),object(),'CODE')
        self.assertEqual(command['command'],'[p]jv linkaccount CODE')
        self.assertTrue(command['prefix_required'])

if __name__=='__main__': unittest.main(verbosity=2)
