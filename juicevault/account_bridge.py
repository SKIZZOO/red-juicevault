"""Verified Discord-to-juice.v links; account credentials remain in memory only."""
import asyncio
import re
import secrets
import time
from urllib.parse import quote

from .account_client import AccountError, account_likes, account_refresh, account_request, account_user


class AccountBridge:
    def __init__(self, config, runtime):
        self.config = config
        self.sessions = runtime.setdefault("sessions", {})
        self.codes = runtime.setdefault("codes", {})
        self.lock = runtime.setdefault("lock", asyncio.Lock())

    @staticmethod
    def identity(user):
        return str(user.get("id") or user.get("_id") or user["username"]).casefold()

    def remember(self, session, *, new_session=False):
        key = self.identity(session["user"])
        old = {} if new_session else self.sessions.get(key, {})
        aliases = {token: expiry for token, expiry in old.get("aliases", {}).items() if expiry > time.time()}
        old_refresh = old.get("refreshToken")
        refresh = session.get("refreshToken") or old_refresh
        if refresh in aliases and old_refresh:
            refresh = old_refresh
        if old_refresh and old_refresh != refresh:
            aliases[old_refresh] = time.time() + 30 * 86400
        aliases = dict(list(aliases.items())[-128:])
        self.sessions[key] = {"user": session["user"], "accessToken": session["accessToken"],
                              "refreshToken": refresh, "aliases": aliases}
        return key

    async def bindings(self):
        links = await self.config.garmin_account_links()
        return dict(links) if isinstance(links, dict) else {}

    async def begin(self, token, refresh=""):
        user = await account_user(token)
        key = self.remember({"user": user, "accessToken": token, "refreshToken": refresh})
        async with self.lock:
            for code in list(self.codes):
                if self.codes[code]["expires"] <= time.monotonic():
                    self.codes.pop(code)
            # One pending code per account, and a bounded set across the remote.
            for code in list(self.codes):
                if self.codes[code]["account"] == key:
                    self.codes.pop(code)
            if len(self.codes) >= 100:
                raise AccountError(429, "Too many pending links. Try again shortly.")
            code = secrets.token_hex(5).upper()
            self.codes[code] = {"account": key, "username": user["username"], "expires": time.monotonic() + 300}
        return code

    async def claim(self, discord_id, code):
        code = str(code).replace("-", "").strip().upper()
        async with self.lock:
            entry = self.codes.get(code)
            if not entry or entry["expires"] <= time.monotonic():
                raise AccountError(400, "That link code is invalid or expired. Create a new one in the web account panel.")
            links = await self.bindings()
            links[str(discord_id)] = {"account": entry["account"], "username": entry["username"]}
            await self.config.garmin_account_links.set(links)
            self.codes.pop(code, None)
            return entry["username"]

    async def unlink_discord(self, discord_id):
        async with self.lock:
            links = await self.bindings()
            links.pop(str(discord_id), None)
            await self.config.garmin_account_links.set(links)

    async def status(self, token):
        user = await account_user(token)
        key = self.identity(user)
        links = await self.bindings()
        return [uid for uid, link in links.items() if link.get("account") == key]

    async def unlink_account(self, token):
        user = await account_user(token)
        key = self.identity(user)
        async with self.lock:
            links = await self.bindings()
            await self.config.garmin_account_links.set({uid: link for uid, link in links.items() if link.get("account") != key})
            for code in list(self.codes):
                if self.codes[code]["account"] == key:
                    self.codes.pop(code)
            self.sessions.pop(key, None)

    def forget(self, token="", refresh=""):
        for key, session in list(self.sessions.items()):
            if (token and session["accessToken"] == token) or (refresh and (refresh == session.get("refreshToken") or refresh in session.get("aliases", {}))):
                self.sessions.pop(key, None)
                for code in list(self.codes):
                    if self.codes[code]["account"] == key:
                        self.codes.pop(code)

    async def _renew(self, key):
        current = self.sessions.get(key)
        if not current or not current.get("refreshToken"):
            raise AccountError(401, "Reconnect your juice.v account on the Web Remote to sync Garmin.")
        session = await account_refresh(current["refreshToken"])
        if self.identity(session["user"]) != key:
            raise AccountError(401, "Account identity changed. Reconnect Garmin.")
        self.remember(session)
        return session

    async def refresh(self, refresh):
        # Garmin and the browser share one rotating provider session. Recognize the
        # previously issued cookie so background renewal cannot strand the browser.
        async with self.lock:
            for key, session in self.sessions.items():
                if refresh and (session.get("refreshToken") == refresh or session.get("aliases", {}).get(refresh, 0) > time.time()):
                    return await self._renew(key)
            session = await account_refresh(refresh)
            self.remember(session, new_session=True)
            return session

    async def revoke(self, token, refresh):
        async with self.lock:
            current_refresh = refresh
            for session in self.sessions.values():
                if session["accessToken"] == token or (refresh and (session.get("refreshToken") == refresh or refresh in session.get("aliases", {}))):
                    current_refresh = session.get("refreshToken") or refresh
                    break
            try:
                if current_refresh:
                    await account_request("POST", "/user/auth/logout", body={"refreshToken": current_refresh})
            finally:
                self.forget(token, refresh)

    async def _run(self, discord_id, operation):
        async with self.lock:
            link = (await self.bindings()).get(str(discord_id))
            if not link:
                return None
            key = link["account"]
            session = self.sessions.get(key)
            if not session:
                raise AccountError(401, "Sign in to your linked juice.v account on the Web Remote to reconnect Garmin.")
            try:
                return await operation(session["accessToken"])
            except AccountError as error:
                if error.status != 401:
                    raise
                session = await self._renew(key)
                return await operation(session["accessToken"])

    async def favorites(self, discord_id):
        return await self._run(discord_id, account_likes)

    async def set_favorite(self, discord_id, track, action):
        async def update(token):
            song_id = str(track.get("id") or track.get("songId") or "")
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", song_id) or action not in ("add", "remove"):
                raise AccountError(400, "This track cannot be saved on juice.v.")
            await account_request("POST" if action == "add" else "DELETE", "/user/likes/" + quote(song_id, safe=""), token)
            return True
        return await self._run(discord_id, update)
