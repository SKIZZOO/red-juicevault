"""Public account login must never act as a Discord controller credential."""
import re
import secrets
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
from urllib.parse import urlsplit
from test_security import ConfigValue, remote, result


class AccountError(Exception):
    def __init__(self,status,message): self.status=status;super().__init__(message)


class PublicAccountTests(unittest.IsolatedAsyncioTestCase):
    def auth_server(self):
        return NS(_account_auth_attempts={},account_bridge=NS(remember=lambda *args,**kw:None),
                  _account_response=lambda request,session:session,
                  _account_error=lambda error:NS(status=error.status,data={'error':str(error)}))
    def request(self,body=None):
        return NS(remote='127.0.0.1',json=lambda:result(body or {'login':'alice','password':'secret'}),cookies={})

    async def test_password_login_without_remote_link_and_limits(self):
        server=self.auth_server();login=AsyncMock(return_value={'user':{'username':'alice'},'accessToken':'account-only'})
        fn=remote('_api_user_auth',re=re,time=time,AccountError=AccountError,account_login=login)
        for _ in range(10):
            reply=await fn(server,self.request())
            self.assertEqual(reply['accessToken'],'account-only')
        limited=await fn(server,self.request());self.assertEqual(limited.status,429)
        self.assertEqual(login.await_count,10)
        # Handoff polling does not spend the password-attempt budget.
        pending=remote('_api_user_auth',re=re,time=time,AccountError=AccountError,
            account_request=AsyncMock(return_value={'data':{}}))
        reply=await pending(server,self.request({'verifier':'A'*43}));self.assertEqual(reply.status,202)

    async def test_upstream_rejection_is_not_accepted_as_a_session(self):
        server=self.auth_server()
        fn=remote('_api_user_auth',re=re,time=time,AccountError=AccountError,
                  account_login=AsyncMock(side_effect=AccountError(401,'Incorrect credentials')))
        reply=await fn(server,self.request());self.assertEqual(reply.status,401)
        self.assertEqual(reply.data['error'],'Incorrect credentials')

    async def test_account_bearer_is_only_allowed_on_account_routes(self):
        server=NS(config=NS(require_auth=ConfigValue(True),token=ConfigValue('controller-secret')),
                  member_controllers=NS(authorize=AsyncMock(return_value=None)))
        def validate(token):
            if token=='bad':raise AccountError(401,'Invalid token')
        fn=remote('_authenticate',AccountError=AccountError,account_headers=validate)
        for path in ['/api/user/likes','/api/user/playlists','/api/user/playlist','/api/user/favorite','/api/user/garmin-link']:
            self.assertTrue(await fn(server,NS(path=path,headers={'X-JuiceVault-Account-Token':'account-only'},query={})))
        for path in ['/api/status','/api/playback/skip','/api/queue/add','/ws']:
            self.assertFalse(await fn(server,NS(path=path,headers={'X-JuiceVault-Account-Token':'account-only'},query={})))
        self.assertFalse(await fn(server,NS(path='/api/user/likes',headers={'X-JuiceVault-Account-Token':'bad'},query={})))
        # A valid controller still cannot read an account's likes without its bearer.
        likes=remote('_api_user_likes',AccountError=AccountError,
            account_likes=AsyncMock(side_effect=AccountError(401,'Sign in first')))
        handler=NS(_authenticate=AsyncMock(return_value=True),_account_error=lambda e:NS(status=e.status))
        self.assertEqual((await likes(handler,NS(headers={}))).status,401)

    async def test_account_origin_checks_reject_foreign_and_malformed_origins(self):
        def response(data=None,**kwargs):return NS(data=data,status=kwargs.get('status',200),headers={})
        fn=remote('_cors_middleware',urlsplit=urlsplit,web=NS(Response=response,json_response=response))
        handler=AsyncMock(return_value=response())
        for origin in ['https://evil.test','null','http://[invalid']:
            request=NS(path='/api/user/auth',method='POST',headers={'Origin':origin},host='juicevault.test')
            self.assertEqual((await fn(NS(),request,handler)).status,403)
        handler.assert_not_awaited()
        request=NS(path='/api/user/auth',method='POST',headers={'Origin':'https://juicevault.test'},host='juicevault.test')
        reply=await fn(NS(),request,handler)
        self.assertNotIn('Access-Control-Allow-Origin',reply.headers)
        self.assertEqual(reply.headers['Cache-Control'],'private, no-store')


if __name__=='__main__':unittest.main()
