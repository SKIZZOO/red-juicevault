"""Expiring, per-member controllers; never expose the bot-wide credential."""
import asyncio
import hashlib
import secrets
import time

MEMBER_LINK_SECONDS = 12 * 60 * 60


class MemberControllers:
    def __init__(self, bot):
        self.bot = bot
        if not hasattr(bot, '_jv_data'):
            bot._jv_data = {}
        self.tokens = bot._jv_data.setdefault('member_controllers', {})

    @staticmethod
    def digest(value):
        return hashlib.sha256(str(value).encode('utf-8')).hexdigest()

    async def member(self, guild_id, user_id):
        guild = self.bot.get_guild(int(guild_id))
        if guild is None:
            return None
        member = guild.get_member(int(user_id))
        if member is None:
            try:
                member = await asyncio.wait_for(guild.fetch_member(int(user_id)), timeout=3)
            except Exception:
                return None
        return member if not getattr(member, 'bot', False) else None

    async def issue(self, guild_id, user_id, master):
        if not master or not await self.member(guild_id, user_id):
            raise ValueError('Unable to verify your server membership. Try the Remote button again.')
        now = time.time()
        # One current controller per member/server; bounded memory, no credentials on disk.
        for key, entry in list(self.tokens.items()):
            if entry['expires'] <= now or (entry['guild_id'] == guild_id and entry['user_id'] == user_id):
                self.tokens.pop(key, None)
        if len(self.tokens) >= 2048:
            raise ValueError('Too many active controllers. Please try again later.')
        token = 'jvm_' + secrets.token_urlsafe(32)
        self.tokens[self.digest(token)] = {'guild_id': guild_id, 'user_id': user_id,
            'expires': now + MEMBER_LINK_SECONDS, 'generation': self.digest(master)}
        return token

    async def authorize(self, token, master):
        if not isinstance(token, str) or not token.startswith('jvm_') or len(token) > 100:
            return None
        entry = self.tokens.get(self.digest(token))
        if not entry or entry['expires'] <= time.time() or entry['generation'] != self.digest(master):
            return None
        if not await self.member(entry['guild_id'], entry['user_id']):
            self.tokens.pop(self.digest(token), None)
            return None
        return entry


def member_target_allowed(request, scope, target_id=None):
    targets = [target_id]
    if request is not None:
        targets.extend((request.query.get('guild_id'), request.headers.get('X-Guild-ID')))
    for target in targets:
        if target is not None and target != '':
            try:
                if int(target) != scope['guild_id']:
                    return False
            except (ValueError, TypeError):
                return False
    return True
