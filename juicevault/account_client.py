"""Account integration matching juice.v's published desktop client API."""
import base64
import json
from urllib.parse import quote

import aiohttp

from .network_safety import public_session

API_BASE = "https://api.juicevault.xyz"


class AccountError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def account_headers(token=""):
    headers = {"Accept": "application/json", "User-Agent": "JuiceVault-Red/1.0"}
    if token:
        if not isinstance(token, str) or len(token) > 16384 or any(ord(c) <= 32 or ord(c) >= 127 for c in token):
            raise AccountError(401, "Invalid account session")
        headers["Authorization"] = f"Bearer {token}"
        try:
            part = token.split(".")[1]
            payload = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
            grant = payload.get("ca") if isinstance(payload, dict) else None
            if isinstance(grant, str) and grant and len(grant) < 4096 and all(32 < ord(c) < 127 for c in grant):
                headers["X-CA"] = grant
        except (ValueError, IndexError, TypeError, UnicodeError):
            pass
    return headers


async def account_request(method, path, token="", body=None):
    if not path.startswith("/user/"):
        raise ValueError("Unsupported account API path")
    try:
        async with public_session(timeout=aiohttp.ClientTimeout(total=15)) as session:
            async with session.request(method, API_BASE + path, headers=account_headers(token),
                                       **({"json": body} if body is not None else {}), allow_redirects=False) as response:
                raw = bytearray()
                async for chunk in response.content.iter_chunked(65536):
                    raw.extend(chunk)
                    if len(raw) > 4 * 1024 * 1024:
                        raise AccountError(502, "juice.v returned too much account data")
                if response.status == 204 and not raw:
                    return {"success": True}
                try:
                    payload = json.loads(raw)
                except (ValueError, UnicodeError):
                    raise AccountError(502, "juice.v returned an invalid response")
                if not isinstance(payload, dict):
                    raise AccountError(502, "juice.v returned an invalid response")
                if response.status >= 400 or payload.get("success") is False:
                    message = payload.get("error")
                    if not isinstance(message, str):
                        message = "juice.v account request failed"
                    raise AccountError(response.status if response.status >= 400 else 502, message[:300])
                return payload
    except AccountError:
        raise
    except (aiohttp.ClientError, TimeoutError):
        raise AccountError(503, "Cannot reach juice.v. Try again shortly.")


def normalize_user(user):
    if not isinstance(user, dict) or not user.get("username"):
        raise AccountError(502, "juice.v did not return a valid account")
    if user.get("isVerified") is False:
        raise AccountError(403, "Verify your account on juice.v before connecting.")
    avatar = user.get("avatar_url") or user.get("avatar") or ""
    if isinstance(avatar, str) and avatar.startswith("/"):
        avatar = API_BASE + avatar
    return {**user, "avatar_url": avatar or API_BASE + "/favicon.ico",
            "display_name": user.get("display_name") or user.get("displayName") or user["username"]}


def normalize_tracks(entries):
    tracks = []
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict):
            continue
        song = entry.get("song") or entry
        if not isinstance(song, dict) or song.get("local"):
            continue
        song_id = str(song.get("id") or entry.get("songId") or song.get("_id") or "")
        if not song_id or song_id.startswith("local:"):
            continue
        tracks.append({"id": song_id, "title": song.get("title") or song.get("name") or "Untitled",
                       "artist": song.get("artist") or "Juice WRLD", "length": song.get("length") or "â€”",
                       "cover_url": song.get("cover_url") or f"{API_BASE}/cdn/music/covers/{quote(song_id, safe='')}"})
    return tracks


async def account_user(token):
    if not token:
        raise AccountError(401, "Sign in to juice.v first")
    return normalize_user((await account_request("GET", "/user/auth/me", token)).get("data"))


async def account_login(login, password):
    challenge = (await account_request("POST", "/user/auth/token")).get("data") or {}
    login_token = challenge.get("token")
    if not isinstance(login_token, str) or not login_token:
        raise AccountError(502, "juice.v did not return a sign-in challenge")
    # The published desktop API carries its signed grant in the token's ca claim.
    grant_headers = account_headers(login_token)
    if "X-CA" not in grant_headers:
        raise AccountError(403, "Sign-in requires verification on juice.v. Try signing in there first.")
    payload = await account_request("POST", "/user/auth/login", login_token,
                                    {"login": login, "password": password, "loginToken": login_token})
    return await verified_tokens(payload.get("data") or {})


async def verified_tokens(tokens):
    if not isinstance(tokens, dict):
        raise AccountError(502, "juice.v returned an invalid account session")
    token = tokens.get("accessToken")
    if not isinstance(token, str) or not token:
        raise AccountError(502, "juice.v did not return an account session")
    user = await account_user(token)
    return {"accessToken": token, "refreshToken": tokens.get("refreshToken"), "user": user}


async def account_refresh(refresh_token):
    if not refresh_token:
        raise AccountError(401, "Your session expired. Sign in again.")
    payload = await account_request("POST", "/user/auth/refresh", body={"refreshToken": refresh_token})
    tokens = payload.get("data") or {}
    tokens.setdefault("refreshToken", refresh_token)
    return await verified_tokens(tokens)


async def account_likes(token):
    if not token:
        raise AccountError(401, "Sign in to juice.v first")
    tracks = []
    for offset in range(0, 10000, 100):
        payload = await account_request("GET", f"/user/likes?limit=100&offset={offset}", token)
        entries = payload.get("data") or []
        if not isinstance(entries, list):
            raise AccountError(502, "juice.v returned an invalid likes list")
        tracks.extend(normalize_tracks(entries))
        total = payload.get("total")
        if len(entries) < 100 or (isinstance(total, (int, float)) and offset + len(entries) >= total):
            return tracks
    raise AccountError(502, "Your library exceeds the remote's 10,000-song sync limit")


async def account_playlist(token, playlist_id):
    if not token:
        raise AccountError(401, "Sign in to juice.v first")
    if not playlist_id or len(playlist_id) > 200 or not all(c.isascii() and (c.isalnum() or c in "-_") for c in playlist_id):
        raise AccountError(400, "Choose a valid playlist")
    payload = await account_request("GET", "/user/playlists/" + quote(playlist_id, safe=""), token)
    data = payload.get("data") or {}
    return normalize_tracks(data.get("songs"))
