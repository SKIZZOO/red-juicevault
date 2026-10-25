"""Bounded, deterministic music intents shared by Discord and the web assistant."""
import asyncio
import hashlib
import random
import time
import re
import unicodedata
import urllib.parse

from .account_client import AccountError, account_likes, account_request

_SMALL = dict(zip('zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen'.split(), range(20)))
_TENS = dict(zip('twenty thirty forty fifty sixty seventy eighty ninety'.split(), range(20, 100, 10)))
HELP = 'Try pause music, resume, skip this song, rewind twenty seconds, volume fifty percent, play my favorites, or play followed by a song title.'


def number(text):
    text = text.strip().replace('-', ' ')
    if re.fullmatch(r'\d+(?:\.\d+)?', text):
        return float(text)
    words = text.split()
    if words == ['a'] or words == ['an']:
        return 1
    value = 0
    for word in words:
        if word in _SMALL: value += _SMALL[word]
        elif word in _TENS: value += _TENS[word]
        elif word == 'hundred' and 0 < value < 10: value *= 100
        elif word == 'and': continue
        else: return None
    return value if words else None


def seconds(text):
    text = text.strip()
    if re.fullmatch(r'\d{1,3}:\d{2}(?::\d{2})?', text):
        parts = [int(part) for part in text.split(':')]
        if any(part >= 60 for part in parts[1:]): return None
        total = 0
        for part in parts: total = total * 60 + part
        return total
    matches = list(re.finditer(r'(.+?)\s+(hours?|minutes?|mins?|seconds?|secs?)(?:\s+and\s+|\s+|$)', text + ' '))
    if matches and ''.join(match.group(0) for match in matches).strip() == text:
        total = 0
        for match in matches:
            value = number(match.group(1))
            if value is None: return None
            unit = match.group(2)
            total += value * (3600 if unit.startswith('hour') else 60 if unit.startswith('min') else 1)
        return total
    return number(text)


def confirmation_key(guild_id, discord_user_id=None, account_token='', confirmation_session=''):
    if discord_user_id is not None:
        return (guild_id, 'discord', str(discord_user_id))
    if not re.fullmatch(r'[A-Za-z0-9_-]{16,80}', confirmation_session):
        return None
    account = hashlib.sha256(account_token.encode()).hexdigest()
    return (guild_id, 'web', confirmation_session, account)


def pending_confirmation(cog, key):
    pending = getattr(cog, '_assistant_confirmations', {})
    entry = pending.get(key)
    return entry if entry and entry['expires'] > time.monotonic() else None


def playback_marker(cog, guild_id):
    return (getattr(cog, 'playback_ids', {}).get(guild_id),
            str((cog.current.get(guild_id) or {}).get('id') or ''))


def request_confirmation(cog, key, intent, message):
    if key is None:
        return {'ok': False, 'message': 'Refresh the web remote before confirming this request.'}
    pending = getattr(cog, '_assistant_confirmations', {})
    now = time.monotonic()
    pending = {k: v for k, v in pending.items() if v['expires'] > now}
    if len(pending) >= 256:
        pending.pop(min(pending, key=lambda k: pending[k]['expires']))
    pending[key] = {'intent': dict(intent), 'expires': now + 60,
                    'playback': playback_marker(cog, key[0])}
    cog._assistant_confirmations = pending
    return {'ok': True, 'message': message + ' Say yes or no.', 'confirmation': True}


async def search_archive(cog, query):
    from .voice_recognition import _find_best_archive_track, _clean_music_query
    tracks = await cog.fetch_tracks('all')
    return _find_best_archive_track(tracks, _clean_music_query(query), cog)


async def search_youtube(query):
    from .external_search_patch import _extract_search
    if query.lower().startswith(('http://', 'https://')):
        host = (urllib.parse.urlsplit(query).hostname or '').casefold()
        if host not in {'youtube.com', 'www.youtube.com', 'm.youtube.com', 'music.youtube.com', 'youtu.be', 'www.youtu.be'}:
            return None
    # A YouTube request never silently falls through to another media provider.
    info = await asyncio.wait_for(asyncio.to_thread(_extract_search, query,
        skip_sources=('SoundCloud', 'Bandcamp'), max_playlist_items=1), timeout=15)
    if not isinstance(info, dict):
        return None
    entries = info.get('entries')
    return next((entry for entry in entries if isinstance(entry, dict)), None) if isinstance(entries, list) else info


def parse_command(text):
    text = unicodedata.normalize('NFKC', str(text)).casefold().replace('’', "'")
    text = re.sub(r'\bplayone\b', 'play one', text)
    text = re.sub(r'\s+', ' ', text).strip(' ,.!?;')
    text = re.sub(r'^(?:(?:hey|ok|okay)\s+)?garmin\b[ ,:]*', '', text)
    for _ in range(3):
        text = re.sub(r'^(?:please|can you|could you|would you|will you)\s+', '', text)
    text = re.sub(r'\s+(?:please|for me|thanks)$', '', text).strip()
    if not text: return {'action':'reply','message':'I am listening. ' + HELP}
    # Negated controls must never fall through to a substring-based action.
    if re.match(r"^(?:don't|do not|never)\b", text) :
        return {'action':'reply','message':'Okay, I will leave playback unchanged.'}
    if text in ('help','commands','help me','what can you do','what can i say','show commands'):
        return {'action':'reply','message':HELP}
    if text in ('hello','hi','are you there','can you hear me','are you listening'):
        return {'action':'reply','message':'I am here and ready. ' + HELP}
    if text in ('thanks','thank you','great','good job'):
        return {'action':'reply','message':'You are welcome. What would you like to hear next?'}
    if text in ('yes','yes please','yes do it','do it','confirm','go ahead','sure','yeah','yep'):
        return {'action':'confirm'}
    if text in ('no','no thanks','no thank you','nope','cancel','never mind','nevermind','cancel search'):
        return {'action':'cancel'}
    if text in ('what song is this','what is playing','what is this song',"what's playing",'song name','current song','status'):
        return {'action':'status'}
    for pattern, action in [(r'(?:pause|pause (?:it|that)|pause (?:the )?(?:music|song|playback)|stop playing|hold on|wait)', 'pause'),
                             (r'(?:resume|unpause|continue|continue (?:the )?music|resume (?:the )?(?:music|song|playback)|play|play music|start)', 'resume'),
                             (r'(?:restart|replay|start over|restart (?:the )?(?:song|track)|play again|from the beginning)', 'restart'),
                             (r'(?:previous|prev|go back|last song|previous (?:song|track)|play (?:the )?previous (?:song|track))', 'previous'),
                             (r'(?:shuffle|shuffle (?:the )?(?:queue|playlist|songs)|mix it up|randomize (?:the )?queue)', 'shuffle'),
                             (r'(?:resync|sync|reconnect|sync (?:the )?(?:audio|player))','resync')]:
        if re.fullmatch(pattern, text): return {'action':action}
    match = re.fullmatch(r'(?:skip|next)(?:\s+(?:this|the|to the next))?(?:\s+(?:song|track|one))?', text)
    if match: return {'action':'skip','count':1}
    match = re.fullmatch(r'skip\s+(.+?)\s+(?:songs|tracks)', text)
    if match:
        count = number(match.group(1))
        return {'action':'skip','count':int(count)} if count is not None and float(count).is_integer() and 1 <= count <= 100 else {'action':'reply','message':'Choose between one and one hundred tracks to skip.'}
    # Duration-bearing seeks are resolved before generic skip/previous commands.
    match = re.fullmatch(r'(?:seek|jump|go|skip)?\s*(?:to|at)\s+(.+)',text)
    if match:
        value=seconds(match.group(1))
        if value is not None and 0 <= value <= 86400: return {'action':'seek_to','position':value}
    match = re.fullmatch(r'(rewind|go back|back|fast forward|go forward|forward|skip forward|skip back|skip)\s*(.*)',text)
    if match and (match.group(1) not in ('skip',) or re.search(r'\b(seconds?|secs?|minutes?|mins?)\b',match.group(2))):
        value=seconds(re.sub(r'^by\s+','',match.group(2))) if match.group(2) else 10
        if value is not None and 0 <= value <= 86400:
            return {'action':'seek','delta':-value if match.group(1) in ('rewind','go back','back','skip back') else value}
        return {'action':'reply','message':'Tell me a duration, for example rewind twenty seconds.'}
    if text in ('skip ten','skip 10'):
        return {'action':'reply','message':'Do you mean skip ten tracks or skip ten seconds? Please include tracks or seconds.'}
    match=re.fullmatch(r'(?:set |change |turn (?:up |down )?)?(?:the )?(?:volume|vol|sound)(?: (?:to|at))? (.+?)(?: percent|%)?',text)
    if match:
        value=number(match.group(1))
        if value is not None and 0 <= value <= 150:return {'action':'volume','value':value}
    if text in ('volume up','turn it up','turn up the volume','louder','make it louder'):return {'action':'volume_delta','delta':10}
    if text in ('volume down','turn it down','turn down the volume','quieter','make it quieter','softer'):return {'action':'volume_delta','delta':-10}
    if text in ('mute','mute volume','silence'):return {'action':'volume','value':0}
    if text in ('unmute','unmute volume'):return {'action':'unmute'}
    match=re.fullmatch(r'(?:turn |switch )?(repeat|loop)(?: (on|off))?(?: (?:this |the )?(?:song|track))?',text)
    if match:return {'action':'repeat','enabled': None if match.group(2) is None else match.group(2)=='on'}
    if re.fullmatch(r'(?:save|like|favorite|love|star)(?: (?:this|the|current))?(?: song| track)?|add (?:this|the) song to (?:my )?favorites',text):return {'action':'favorite','save':True}
    if re.fullmatch(r'(?:remove|delete|unfavorite|dislike)(?: (?:this|the|current))?(?: song| track)?(?: from (?:my )?favorites)?',text):return {'action':'favorite','save':False}
    library = r'(?:favorites|favourites|favs|(?:favorite|favourite|fav|liked) (?:songs?|tracks?|music))'
    match = re.fullmatch(r'(?:play|put on|listen to) (?:one|a|any|a random|one random)(?: song| track)? (?:of |from )?(?:my )?' + library, text)
    if match:
        return {'action':'favorites','item':'random','shuffle':False}
    match = re.fullmatch(r'(play|shuffle) (?:all )?(?:of )?(?:my )?' + library + r'(?: (.+))?', text)
    if match:
        return {'action':'favorites','item':match.group(2) or ('all' if text.startswith('shuffle ') or 'all ' in text else '1'),'shuffle':match.group(1)=='shuffle'}
    # Recognizable library requests must not become searches for a song called "my favorites".
    if re.match(r'(?:play|shuffle|put on) ', text) and re.search(r'\bmy (?:fav(?:orite|ourite)?s?|liked)\b', text):
        return {'action':'reply','message':'Do you want one of your favorites or all your favorites? Say play one of my favorite songs or play all my favorites.'}
    match = re.fullmatch(r'(?:(?:play|search|find|stream)(?: (?:on|from))? )?youtube(?: for)?(?: (.+))?', text)
    if not match:
        match = re.fullmatch(r'(?:play|search for|find|stream) (.+) (?:on|from) youtube', text)
    if match:
        query = (match.group(1) or '').strip()
        return {'action':'youtube','query':query} if query else {'action':'reply','message':'What would you like me to search for on YouTube? Include the song title.'}
    match=re.fullmatch(r'(?:switch to|change to|use|activate|set) (?:the )?(anime|rude|natural|mommy)(?: voice| persona| mode)?',text)
    if match:return {'action':'persona','persona':match.group(1)}
    match=re.fullmatch(r'(?:set |use |activate )?(?:(?:eq|equalizer) (?:to )?)?(flat|bass boost|8d|nightcore|slowed|sub bass|stereo wide|reverb)(?: eq| effect)?',text)
    if match:return {'action':'eq','effect':{'flat':'none','bass boost':'bass','sub bass':'virtual bass','reverb':'echo','stereo wide':'wide'}.get(match.group(1),match.group(1))}
    if text in ('stop','stop music','stop the music'):return {'action':'stop'}
    match=re.fullmatch(r'(?:play|search for|search|find|put on|listen to|stream)\s+(.+)',text)
    if match:return {'action':'search','query':match.group(1)}
    return None


async def execute_command(cog, guild, intent, *, discord_user_id=None, account_token='', confirmation_session=''):
    def reply(message, ok=True, **extra):return {'ok':ok,'message':message,**extra}
    action=intent['action'];gid=guild.id;voice=guild.voice_client
    current=cog.current.get(gid)
    running=gid in cog.tasks and not cog.tasks[gid].done()
    key = confirmation_key(gid, discord_user_id, account_token, confirmation_session)
    pending = getattr(cog, '_assistant_confirmations', {})
    if action == 'confirm':
        # Pop before any await so a second yes cannot execute the same request twice.
        entry = pending.pop(key, None)
        if not entry or entry['expires'] <= time.monotonic():
            return reply('There is no pending request to confirm. Please ask again.', False)
        intent = dict(entry['intent'])
        action = intent['action']
        if action == 'skip' and entry['playback'] != playback_marker(cog, gid):
            return reply('The song changed while I was waiting. Please ask again before skipping several songs.', False)
        intent['_confirmed'] = True
    else:
        pending.pop(key, None)
    if action=='reply':return reply(intent['message'])
    if action=='cancel':return reply('Cancelled. Playback is unchanged.')
    if action=='status':return reply(f"Now playing {current.get('title','Untitled')} by {current.get('artist','Juice WRLD')}." if current else 'No song is playing. Start the player in Discord first.')
    if action=='persona':
        from .voice_recognition import set_guild_persona
        await set_guild_persona(cog,gid,intent['persona'])
        return reply('Voice persona set to ' + intent['persona'] + '.')
    if action in ('volume','volume_delta','unmute'):
        old=cog.get_guild_volume(gid)*100
        target=intent.get('value', old+intent.get('delta',0))
        saved=getattr(cog,'_assistant_unmute',{})
        if action=='unmute':target=saved.get(gid,50)
        elif target==0 and old>0:
            if not hasattr(cog,'_assistant_unmute'):cog._assistant_unmute={}
            cog._assistant_unmute[gid]=old
        target=max(0,min(150,target));cog.set_guild_volume(gid,target/100)
        return reply(f'Volume set to {int(target)} percent.')
    if not voice or not running:return reply('The player is offline. Join a voice channel and start JuiceVault in Discord first.',False)
    if action=='skip':
        if intent['count'] > 1 and not intent.get('_confirmed'):
            return request_confirmation(cog, key, intent, f"Are you sure you want to skip {intent['count']} tracks?")
        done=await cog._request_skip(gid,intent['count'])
        return reply(("Skip." if intent['count']==1 else f"Skipping {intent['count']} tracks.") if done else 'A track change is already in progress. Try again in a moment.',bool(done))
    if action in ('seek','seek_to','restart'):
        target=await cog._request_seek(gid,**({'delta':intent['delta']} if action=='seek' else {'target_position':intent.get('position',0)}))
        return reply(f'Moved to {int(target)} seconds.' if target is not None else 'I cannot seek during this track change. Try again when playback starts.',target is not None)
    if action in ('pause','resume'):
        if (action=='pause' and voice.is_paused()) or (action=='resume' and voice.is_playing()):return reply('Already paused.' if action=='pause' else 'Already playing.')
        changed=cog.pause_playback(gid) if action=='pause' else cog.resume_playback(gid)
        return reply(('Paused.' if action=='pause' else 'Resumed.') if changed else 'There is no active audio to control yet.',bool(changed))
    if action=='previous':
        history=cog.history.get(gid,[])
        if not history:return reply('There is no previous track in this session.',False)
        cog.manual_queues.setdefault(gid,[]).insert(0,dict(history.pop()))
        done=await cog._request_skip(gid)
        return reply('Returning to the previous song.' if done else 'Previous song queued; a track change is already in progress.')
    if action=='shuffle':
        lists=[cog.queues.get(gid,[]),cog.manual_queues.get(gid,[])]
        if not any(lists):return reply('The queue is empty.',False)
        for queue in lists:random.shuffle(queue)
        cog._cleanup_prefetch(gid);cog._trigger_next_prefetch(gid)
        return reply('Queue shuffled. The current song keeps playing.')
    if action=='repeat':
        ui=cog.bot.get_cog('JuiceVaultUI')
        if not ui or not current:return reply('Start a song before changing repeat.',False)
        enabled=intent['enabled'];old=bool(ui.repeat_enabled.get(gid,False))
        desired=not old if enabled is None else enabled
        if desired!=old:await cog.web_remote._dispatch_ws_action(None,guild,'repeat',{})
        return reply('Repeat is ' + ('on.' if desired else 'off.'))
    if action=='eq':
        await cog.web_remote._dispatch_ws_action(None,guild,'set_eq',{'effect':intent['effect']})
        return reply('Audio effect updated.')
    if action=='stop':
        await cog.config.guild(guild).enabled.set(False)
        await cog._stop(gid,disconnect=False)
        return reply('Music stopped.')
    if action=='resync':return reply('Playback state refreshed.')
    if action in ('favorite','favorites'):
        if discord_user_id is None and not account_token:return reply('Connect your juice.v account to use liked songs.',False,needs_account=True)
        if action=='favorite':
            if not current:return reply('No current song to save.',False)
            song_id=str(current.get('id') or '')
            save=intent['save']
            if discord_user_id is not None:
                changed=await cog._update_discord_favorite(discord_user_id,current,toggle=not save,desired=save)
                return reply(('Saved to your favorites.' if changed['added'] else 'Removed from your favorites.'),library_changed=True)
            else:
                if not re.fullmatch(r'[A-Za-z0-9_-]{1,200}',song_id):return reply('This track cannot be saved on juice.v.',False)
                await account_request('POST' if save else 'DELETE','/user/likes/'+song_id,account_token)
            return reply('Saved to your favorites.' if save else 'Removed from your favorites.',library_changed=True)
        likes=await cog._favorites_for_discord(discord_user_id) if discord_user_id is not None else await account_likes(account_token)
        if not likes:return reply('Your favorites list is empty.',False)
        item=str(intent['item']);selected=[]
        if item=='random':selected=[random.choice(likes)]
        elif item=='all':selected=list(likes)
        elif item.isdigit() and 1<=int(item)<=len(likes):selected=[likes[int(item)-1]]
        else:selected=[song for song in likes if item.casefold() in str(song.get('title','')).casefold()][:1]
        if not selected:return reply('That favorite was not found. Try its number or full title.',False)
        if intent['shuffle']:random.shuffle(selected)
        cog.manual_queues.setdefault(gid,[])[:0]=[dict(song) for song in selected]
        await cog._request_skip(gid)
        return reply(("Queued your favorite: " if len(selected)==1 else f"Queued {len(selected)} favorites, starting with ") + str(selected[0].get("title", "Untitled")) + ".")
    if action=='youtube':
        track = await search_youtube(intent['query'])
        if not track:
            return reply('I could not find that song on YouTube. Try another title.', False)
        cog.manual_queues.setdefault(gid,[]).insert(0,dict(track))
        await cog._request_skip(gid)
        return reply('Queued from YouTube: ' + str(track.get('title') or intent['query']) + '.')
    if action=='search':
        track=await search_archive(cog,intent['query'])
        if not track:
            return request_confirmation(cog,key,{'action':'youtube','query':intent['query']},
                'I could not find that song in the archive. Would you like me to search YouTube for "' + intent['query'] + '"?')
        cog.manual_queues.setdefault(gid,[]).insert(0,dict(track))
        await cog._request_skip(gid)
        return reply('Queued ' + str(track.get('title') or intent['query']) + ' to play next.')
    return reply('I did not understand that request. ' + HELP,False)
