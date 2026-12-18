# -*- coding: utf-8 -*-
"""JuiceVault Mobile Web Remote & REST API server.

Provides a mobile-first Web Remote PWA with real-time WebSocket syncing,
phone lock screen / MediaSession controls, QR code pairing, and REST API
endpoints designed for iOS Shortcuts, Siri, and mobile widgets.
"""

import asyncio
import base64
import datetime
import copy
import json
import os
import platform
import re
import secrets
import shutil
import socket
import ssl
import stat
import time
from urllib.parse import quote, unquote, urlsplit

import aiohttp
from aiohttp import web
import discord
from redbot.core import Config, commands
from redbot.core.data_manager import cog_data_path

from .network_safety import public_session, validate_media_url, validate_external_url

from .member_access import MemberControllers, member_target_allowed
from .browser_voice import MAX_AUDIO_BYTES, transcribe_audio
from .assistant import HELP, parse_command, execute_command
from .account_bridge import AccountBridge
from .account_client import (AccountError, account_headers, account_request, account_user,
                             account_login, account_refresh, account_likes, account_playlist, verified_tokens)

from .web_assets import (
    HTML_INDEX,
    MANIFEST_JSON,
    SERVICE_WORKER_JS,
    FAVICON_SVG,
    FAVICON_ICO_BYTES,
    ICON_192_PNG_BYTES,
    ICON_512_PNG_BYTES,
)
from .juicevault_ui import category_label, JuiceVaultPanelView
from .eq_ui_patch import EQ_OPTIONS

_CRAWLER_PROBE_REGEX = re.compile(
    r'(?:\.(?:env|git|aws|ssh|docker|kube|azure|config|conf|key|pem|crt|sql|db|bak|old|save|toml|ya?ml|php|asp|jsp)|'
    r'/(?:wp-|admin|graphql|swagger|icecoder|flowise|langflow|terminal-xhr|file-control|userfiles|portal|console|dashboard/|backoffice|onboarding|checkout|billing|api/v1)|'
    r'proc/self|var/run|\.\.)',
    re.IGNORECASE
)


def get_local_ip():
    """Detect the host machine's primary local LAN IP address."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        # Route lookup without sending actual network packets
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


class JuiceVaultWebRemote:
    """Embedded aiohttp web server handling the Mobile Web Remote and REST API."""

    CONFIG_ID = 918273648

    def __init__(self, bot):
        self.bot = bot
        self.config = Config.get_conf(None, identifier=self.CONFIG_ID, cog_name="JuiceVaultWebRemote", force_registration=True)
        self.config.register_global(
            enabled=True,
            host="0.0.0.0",
            port=8088,
            token=None,
            custom_url=None,
            tunnel_token=None,
            ssl_cert=None,
            ssl_key=None,
            require_auth=True,
            security_version=0,
            total_views=0,
            all_time_stats={"tracks_played": 0, "listening_seconds": 0, "remote_actions": 0},
            daily_history={},
            guild_stats={},
            favorites={},
            garmin_account_links={},
            sessions={},
        )
        self.runner = None
        self.site = None
        self.ws_clients = set()
        self._server_lock = asyncio.Lock()
        self._last_state_cache = {}
        self._tunnel_proc = None
        self._tunnel_url = None

        # Persistent bot-level state bridge (survives cog update and reload without resetting)
        if not hasattr(self.bot, "_jv_data"):
            self.bot._jv_data = {
                "boot_time": time.time(),
                "reload_count": 0,
                "total_views": 0,
                "all_time_stats": {"tracks_played": 0, "listening_seconds": 0, "remote_actions": 0},
                "daily_history": {},
                "guild_stats": {},
                "vc_session_start": {},
                "favorites": {},
                "saved_sessions": {},
                "today_ips": set(),
            }
        else:
            self.bot._jv_data["reload_count"] = self.bot._jv_data.get("reload_count", 0) + 1

        self._total_views = self.bot._jv_data.get("total_views", 0)
        self._all_time_stats = self.bot._jv_data.setdefault("all_time_stats", {"tracks_played": 0, "listening_seconds": 0, "remote_actions": 0})
        self._daily_history = self.bot._jv_data.setdefault("daily_history", {})
        self._guild_stats = self.bot._jv_data.setdefault("guild_stats", {})
        self._user_favorites = self.bot._jv_data.setdefault("favorites", {})
        self._vc_session_start = self.bot._jv_data.setdefault("vc_session_start", {})
        self._today_ips = self.bot._jv_data.setdefault("today_ips", set())
        self._recent_view_ips = {}
        self._account_auth_attempts = {}
        self.member_controllers = MemberControllers(self.bot)
        self.account_bridge = AccountBridge(self.config, self.bot._jv_data.setdefault("account_bridge_runtime", {}))
        self._current_day = None
        self._stats_dirty = False
        self._stats_save_lock = asyncio.Lock()
        self._saver_task = None
        self._tracker_task = None

    def _get_main_cog(self):
        return self.bot.get_cog("JuiceVault")

    def _get_ui_cog(self):
        return self.bot.get_cog("JuiceVaultUI")

    async def initialize(self):
        """Ensure persistent auth token is set, then start the web server if enabled.
        Also clears any stale Cloudflare tunnel URL left over from a previous run."""
        token = await self.config.token()
        if not token or await self.config.security_version() < 1:
            token = secrets.token_urlsafe(32)
            await self.config.token.set(token)
            await self.config.security_version.set(1)

        await self.config.require_auth.set(True)

        # Load and synchronize persistent telemetry, favorites and runtime stats
        today = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
        self._current_day = today
        try:
            cfg_views = await self.config.total_views()
            cfg_all = await self.config.all_time_stats()
            cfg_daily = await self.config.daily_history()
            cfg_guilds = await self.config.guild_stats()
            cfg_favs = await self.config.favorites()

            # 1. Merge Favorites
            if cfg_favs and isinstance(cfg_favs, dict):
                for uname, flist in cfg_favs.items():
                    if uname not in self._user_favorites or len(flist) > len(self._user_favorites.get(uname, [])):
                        self._user_favorites[uname] = flist
            self.bot._jv_data["favorites"] = self._user_favorites

            # 2. Merge Total Views
            self._total_views = max(self._total_views, int(cfg_views or 0), 0)
            self.bot._jv_data["total_views"] = self._total_views

            # 3. Merge All-time stats (never lose accumulated listening seconds or played tracks)
            if cfg_all and isinstance(cfg_all, dict):
                self._all_time_stats["tracks_played"] = max(self._all_time_stats.get("tracks_played", 0), cfg_all.get("tracks_played", 0), 0)
                self._all_time_stats["listening_seconds"] = max(self._all_time_stats.get("listening_seconds", 0), cfg_all.get("listening_seconds", 0), 0)
                self._all_time_stats["remote_actions"] = max(self._all_time_stats.get("remote_actions", 0), cfg_all.get("remote_actions", 0), 0)
            else:
                self._all_time_stats.setdefault("tracks_played", 0)
                self._all_time_stats.setdefault("listening_seconds", 0)
                self._all_time_stats.setdefault("remote_actions", 0)
            self.bot._jv_data["all_time_stats"] = self._all_time_stats

            # 4. Merge Daily History
            if cfg_daily and isinstance(cfg_daily, dict):
                for d, dinfo in cfg_daily.items():
                    if d not in self._daily_history:
                        self._daily_history[d] = dinfo
                    else:
                        cur = self._daily_history[d]
                        cur["views"] = max(cur.get("views", 0), dinfo.get("views", 0))
                        cur["tracks"] = max(cur.get("tracks", 0), dinfo.get("tracks", 0))
                        cur["seconds"] = max(cur.get("seconds", 0), dinfo.get("seconds", 0))
                        cur["actions"] = max(cur.get("actions", 0), dinfo.get("actions", 0))
                        cur["requests"] = max(cur.get("requests", 0), dinfo.get("requests", 0))
            self.bot._jv_data["daily_history"] = self._daily_history

            # 5. Merge Guild Stats
            if cfg_guilds and isinstance(cfg_guilds, dict):
                for gid_k, gdata in cfg_guilds.items():
                    if gid_k not in self._guild_stats:
                        self._guild_stats[gid_k] = gdata
            self.bot._jv_data["guild_stats"] = self._guild_stats

            self._daily_history.setdefault(today, {"views": 0, "tracks": 0, "seconds": 0,
                                                     "actions": 0, "requests": 0, "hourly_activity": [0] * 24})

            await self._save_stats()
        except Exception as exc:
            print(f"[JuiceVault Web Remote] Warning loading stats: {exc}")
            self._total_views = max(self._total_views, 0)
            self._all_time_stats.setdefault("tracks_played", 0)
            self._all_time_stats.setdefault("listening_seconds", 0)
            self._all_time_stats.setdefault("remote_actions", 0)
            self._daily_history.setdefault(today, {"views": 0, "tracks": 0, "seconds": 0, "actions": 0, "requests": 0})

        if self._saver_task is None or self._saver_task.done():
            self._saver_task = asyncio.create_task(self._stats_saver_loop())
        if self._tracker_task is None or self._tracker_task.done():
            self._tracker_task = asyncio.create_task(self._playback_tracker_loop())

        # If the saved custom_url is a trycloudflare.com URL, it's stale —
        # the tunnel process died when the cog was last unloaded/reloaded.
        # Clear it so we don't hand out a dead link.
        custom = await self.config.custom_url()
        if custom and "trycloudflare.com" in custom:
            print("[JuiceVault Web Remote] Clearing stale Cloudflare tunnel URL from config.")
            await self.config.custom_url.set(None)

        enabled = await self.config.enabled()
        if enabled:
            await self.start_server()

        tunnel_token = await self.config.tunnel_token()
        if tunnel_token:
            print("[JuiceVault Web Remote] Restoring persistent Cloudflare Tunnel for custom domain...")
            asyncio.create_task(self.start_cloudflare_tunnel(token=tunnel_token))

    async def get_public_ip(self):
        """Fetch the public WAN IP of the bot host to allow remote mobile connections."""
        if getattr(self, "_cached_public_ip", None):
            return self._cached_public_ip
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=3)) as sess:
                for endpoint in ("https://api.ipify.org", "https://icanhazip.com", "https://ifconfig.me/ip"):
                    try:
                        async with sess.get(endpoint) as r:
                            if r.status == 200:
                                text = (await r.text()).strip()
                                if text and "." in text and not text.startswith(("10.", "192.168.", "172.16.", "172.17.", "172.18.", "172.19.", "172.2", "172.3", "127.")):
                                    self._cached_public_ip = text
                                    return text
                    except Exception:
                        continue
        except Exception:
            pass
        return None

    async def get_remote_url(self, with_token=True, prefer_public=True):
        """Return the URL used to access the web remote on mobile."""
        custom = await self.config.custom_url()
        token = await self.config.token() if with_token else ""
        token_param = f"?token={quote(token)}" if token else ""

        if custom:
            # If it's a trycloudflare.com URL and the tunnel process is dead,
            # don't serve a stale link — fall through to public/local IP.
            tunnel_alive = (
                self._tunnel_proc is not None
                and self._tunnel_proc.returncode is None
            )
            if "trycloudflare.com" not in custom or tunnel_alive:
                base = custom.rstrip("/")
                return f"{base}/{token_param}"
            # Tunnel is dead — clean up config so it's not served again
            await self.config.custom_url.set(None)
            self._tunnel_url = None
            self._tunnel_proc = None

        host = await self.config.host()
        port = await self.config.port()
        cert_path = await self.config.ssl_cert()
        proto = "https" if cert_path else "http"
        local_ip = get_local_ip() if host in ("0.0.0.0", "") else host

        if prefer_public:
            public_ip = await self.get_public_ip()
            if public_ip:
                return f"{proto}://{public_ip}:{port}/{token_param}"

        return f"{proto}://{local_ip}:{port}/{token_param}"

    async def start_server(self):
        """Start or restart the aiohttp web runner and TCP site."""
        async with self._server_lock:
            await self._stop_server_internal()

            # Quiet logging: suppress aiohttp.access INFO logs from flooding console
            import logging
            logging.getLogger("aiohttp.access").setLevel(logging.WARNING)

            app = web.Application()
            # Security & CORS middlewares
            app.middlewares.append(self._security_middleware)
            app.middlewares.append(self._cors_middleware)

            # Web App & PWA routes
            app.router.add_get("/", self._handle_index)
            app.router.add_post("/", self._handle_index)
            app.router.add_get("/robots.txt", self._handle_robots)
            app.router.add_get("/manifest.json", self._handle_manifest)
            app.router.add_get("/sw.js", self._handle_service_worker)
            app.router.add_get("/ws", self._handle_ws)

            # Favicon & App Icons
            app.router.add_get("/favicon.ico", self._handle_favicon)
            app.router.add_get("/favicon.svg", self._handle_favicon_svg)
            app.router.add_get("/icon-192.png", self._handle_icon_192)
            app.router.add_get("/icon-512.png", self._handle_icon_512)

            # REST API routes (supports both GET and POST for iOS Shortcuts ease of use)
            app.router.add_get("/api/status", self._api_status)
            app.router.add_get("/api/stats", self._api_stats)
            app.router.add_get("/api/guilds", self._api_guilds)

            # Playback controls
            for method in ("get", "post"):
                add_route = getattr(app.router, f"add_{method}")
                add_route("/api/playback/play", self._api_play)
                add_route("/api/playback/pause", self._api_pause)
                add_route("/api/playback/toggle", self._api_toggle)
                add_route("/api/playback/skip", self._api_skip)
                add_route("/api/playback/previous", self._api_previous)
                add_route("/api/playback/seek", self._api_seek)
                add_route("/api/playback/stop", self._api_stop)
                add_route("/api/playback/shuffle", self._api_shuffle)
                add_route("/api/playback/repeat", self._api_repeat)
                add_route("/api/playback/eq", self._api_eq)
                add_route("/api/playback/set_eq", self._api_eq)
                add_route("/api/playback/resync", self._api_resync)
                add_route("/api/playback/sync", self._api_resync)
                add_route("/api/playback/volume", self._api_volume)
                add_route("/api/playback/playfav", self._api_playfav)
                add_route("/api/playback/persona", self._api_persona)

            app.router.add_post("/api/voice/command", self._api_voice_command)
            app.router.add_post("/api/voice/transcribe", self._api_voice_transcribe)
            app.router.add_post("/api/category", self._api_category)
            app.router.add_get("/api/category/tracks", self._api_category_tracks)
            app.router.add_get("/api/queue", self._api_queue)
            app.router.add_post("/api/queue/remove", self._api_queue_remove)
            app.router.add_post("/api/queue/play_now", self._api_queue_play_now)
            app.router.add_post("/api/queue/replay_history", self._api_queue_replay_history)
            app.router.add_post("/api/queue/move_next", self._api_queue_move_next)
            app.router.add_get("/api/search", self._api_search)
            app.router.add_post("/api/queue/add", self._api_queue_add)
            app.router.add_get("/api/user/profile", self._api_user_profile)
            app.router.add_get("/api/user/likes", self._api_user_likes)
            app.router.add_get("/api/user/favorite", self._api_user_get_favorites)
            app.router.add_get("/api/user/favorites", self._api_user_get_favorites)
            app.router.add_post("/api/user/favorite", self._api_user_favorite)
            app.router.add_post("/api/user/auth", self._api_user_auth)
            app.router.add_get("/api/user/playlists", self._api_user_playlists)
            app.router.add_get("/api/user/playlist", self._api_user_playlist)
            app.router.add_post("/api/user/logout", self._api_user_logout)
            app.router.add_get("/api/user/garmin-link", self._api_garmin_link)
            app.router.add_post("/api/user/garmin-link", self._api_garmin_link)
            app.router.add_get("/api/shortcuts", self._api_shortcuts)
            app.router.add_get("/api/stream", self._api_stream)
            app.router.add_get("/api/channels", self._api_channels)
            app.router.add_get("/api/lyrics", self._api_lyrics)
            app.router.add_post("/api/lyrics/send", self._api_lyrics_send)
            app.router.add_get("/api/soundboard", self._api_soundboard)
            app.router.add_post("/api/soundboard/play", self._api_soundboard_play)
            app.router.add_post("/api/soundboard/stop", self._api_soundboard_stop)

            host = await self.config.host()
            port = await self.config.port()
            cert_path = await self.config.ssl_cert()
            key_path = await self.config.ssl_key()

            ssl_ctx = None
            proto = "http"
            if cert_path and key_path:
                if os.path.isfile(cert_path) and os.path.isfile(key_path):
                    try:
                        import ssl
                        ssl_ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
                        ssl_ctx.load_cert_chain(certfile=cert_path, keyfile=key_path)
                        proto = "https"
                        print(f"[JuiceVault Web Remote] Loaded SSL certificate from {cert_path}")
                    except Exception as exc:
                        print(f"[JuiceVault Web Remote] Failed to load SSL context: {exc}")
                else:
                    print(f"[JuiceVault Web Remote] Warning: SSL cert/key file path not found ({cert_path}, {key_path})")

            self.runner = web.AppRunner(app, access_log=None)
            await self.runner.setup()
            self.site = web.TCPSite(self.runner, host, port, ssl_context=ssl_ctx)
            try:
                await self.site.start()
                print(f"[JuiceVault Web Remote] Server running on {proto}://{host}:{port}")
            except Exception as exc:
                print(f"[JuiceVault Web Remote] Failed to bind to {host}:{port}: {exc}")

    async def _stop_server_internal(self):
        if hasattr(self, "_saver_task") and self._saver_task and not self._saver_task.done():
            self._saver_task.cancel()
        if hasattr(self, "_tracker_task") and self._tracker_task and not self._tracker_task.done():
            self._tracker_task.cancel()
        await self._save_stats()

        for ws in list(self.ws_clients):
            try:
                await ws.close(code=1000, message=b"Server shutting down")
            except Exception:
                pass
        self.ws_clients.clear()

        if self.site:
            try:
                await self.site.stop()
            except Exception:
                pass
            self.site = None

        if self.runner:
            try:
                await self.runner.cleanup()
            except Exception:
                pass
            self.runner = None

    async def stop_server(self):
        async with self._server_lock:
            await self._stop_server_internal()

    # Telemetry, Views & Daily Usage Tracking
    def _get_client_ip(self, request):
        """Extract real client IP address respecting Cloudflare and reverse proxy headers."""
        cf_ip = request.headers.get("CF-Connecting-IP")
        if cf_ip:
            return cf_ip.strip()
        xff = request.headers.get("X-Forwarded-For")
        if xff:
            return xff.split(",")[0].strip()
        if request.remote:
            return str(request.remote).strip()
        return "127.0.0.1"

    def _ensure_today(self):
        today = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
        if self._current_day != today:
            self._current_day = today
            self._today_ips.clear()
            self._recent_view_ips.clear()
            if today not in self._daily_history:
                self._daily_history[today] = {
                    "views": 0,
                    "tracks": 0,
                    "seconds": 0,
                    "actions": 0,
                    "requests": 0,
                }
            self._stats_dirty = True
        elif today not in self._daily_history:
            self._daily_history[today] = {
                "views": 0,
                "tracks": 0,
                "seconds": 0,
                "actions": 0,
                "requests": 0,
            }
        return today

    def record_view(self, ip_address=None, guild_id=None):
        """Record a website view with IP throttling (5 seconds) to avoid refresh spam."""
        today = self._ensure_today()
        now = time.monotonic()
        if ip_address:
            last_seen = self._recent_view_ips.get(ip_address, 0)
            if now - last_seen < 5.0:
                return
            self._recent_view_ips[ip_address] = now
            self._today_ips.add(ip_address)

        self._total_views += 1
        day_stats = self._daily_history.setdefault(today, {"views": 0, "tracks": 0, "seconds": 0, "actions": 0, "requests": 0})
        day_stats["views"] = day_stats.get("views", 0) + 1

        if guild_id:
            gid_str = str(guild_id)
            g_entry = self._guild_stats.setdefault(gid_str, {
                "total_views": 0,
                "all_time": {"tracks_played": 0, "listening_seconds": 0, "remote_actions": 0},
                "daily_history": {},
            })
            g_entry["total_views"] = g_entry.get("total_views", 0) + 1
            g_daily = g_entry.setdefault("daily_history", {}).setdefault(today, {"views": 0, "tracks": 0, "seconds": 0, "actions": 0, "requests": 0})
            g_daily["views"] = g_daily.get("views", 0) + 1

        self._stats_dirty = True

    def record_action(self, action_name, guild_id=None):
        """Record a remote control interaction or command."""
        today = self._ensure_today()
        day_stats = self._daily_history.setdefault(today, {"views": 0, "tracks": 0, "seconds": 0, "actions": 0, "requests": 0})
        day_stats["actions"] = day_stats.get("actions", 0) + 1
        if action_name in ("queue_add", "play_category"):
            day_stats["requests"] = day_stats.get("requests", 0) + 1
        self._all_time_stats["remote_actions"] = self._all_time_stats.get("remote_actions", 0) + 1

        if guild_id:
            gid_str = str(guild_id)
            g_entry = self._guild_stats.setdefault(gid_str, {
                "total_views": 0,
                "all_time": {"tracks_played": 0, "listening_seconds": 0, "remote_actions": 0},
                "daily_history": {},
            })
            g_daily = g_entry.setdefault("daily_history", {}).setdefault(today, {"views": 0, "tracks": 0, "seconds": 0, "actions": 0, "requests": 0})
            g_daily["actions"] = g_daily.get("actions", 0) + 1
            if action_name in ("queue_add", "play_category"):
                g_daily["requests"] = g_daily.get("requests", 0) + 1
            g_all = g_entry.setdefault("all_time", {"tracks_played": 0, "listening_seconds": 0, "remote_actions": 0})
            g_all["remote_actions"] = g_all.get("remote_actions", 0) + 1

        self._stats_dirty = True

    def _record_stream_seconds(self, elapsed_seconds=0.0, guild_id=None):
        """Called only by the playback clock; each active server contributes once."""
        today = self._ensure_today()
        sec = max(0.0, float(elapsed_seconds))
        day_stats = self._daily_history.setdefault(today, {"views": 0, "tracks": 0, "seconds": 0, "actions": 0, "requests": 0})
        day_stats["seconds"] = day_stats.get("seconds", 0) + int(sec)
        self._all_time_stats["listening_seconds"] = self._all_time_stats.get("listening_seconds", 0) + int(sec)

        if guild_id:
            gid_str = str(guild_id)
            g_entry = self._guild_stats.setdefault(gid_str, {
                "total_views": 0,
                "all_time": {"tracks_played": 0, "listening_seconds": 0, "remote_actions": 0},
                "daily_history": {},
            })
            g_daily = g_entry.setdefault("daily_history", {}).setdefault(today, {"views": 0, "tracks": 0, "seconds": 0, "actions": 0, "requests": 0})
            g_daily["seconds"] = g_daily.get("seconds", 0) + int(sec)
            g_all = g_entry.setdefault("all_time", {"tracks_played": 0, "listening_seconds": 0, "remote_actions": 0})
            g_all["listening_seconds"] = g_all.get("listening_seconds", 0) + int(sec)

        self._stats_dirty = True

    def record_playback(self, elapsed_seconds=0.0, completed=False, guild_id=None):
        """Completion notifications never add duration already counted by the clock."""
        if not completed:
            return
        today = self._ensure_today()
        day = self._daily_history.setdefault(today, {})
        day["tracks"] = day.get("tracks", 0) + 1
        self._all_time_stats["tracks_played"] = self._all_time_stats.get("tracks_played", 0) + 1
        if guild_id:
            entry = self._guild_stats.setdefault(str(guild_id), {})
            daily = entry.setdefault("daily_history", {}).setdefault(today, {})
            daily["tracks"] = daily.get("tracks", 0) + 1
            totals = entry.setdefault("all_time", {})
            totals["tracks_played"] = totals.get("tracks_played", 0) + 1
        self._stats_dirty = True

    def set_custom_stream_time(self, total_seconds):
        """Allow manually calibrating stream time baseline (e.g. via 4jv streamtime)."""
        today = self._ensure_today()
        sec = max(0, int(total_seconds))
        if sec <= 86400:
            self._daily_history.setdefault(today, {})["seconds"] = sec
            if self._all_time_stats.get("listening_seconds", 0) < sec:
                self._all_time_stats["listening_seconds"] = sec
        else:
            self._all_time_stats["listening_seconds"] = sec
            self._daily_history.setdefault(today, {})["seconds"] = sec
        self._stats_dirty = True
        asyncio.create_task(self._save_stats())

    def get_telemetry_stats(self, guild_id=None, include_history=False):
        """Read measured UTC counters without changing saved daily totals."""
        today = self._ensure_today()
        entry = self._guild_stats.get(str(guild_id), {}) if guild_id else {}
        history = entry.get("daily_history", {}) if guild_id else self._daily_history
        totals = entry.get("all_time", {}) if guild_id else self._all_time_stats
        day = history.get(today, {})
        def fmt(seconds):
            seconds = max(0, int(seconds))
            return f"{seconds // 3600}h {(seconds % 3600) // 60:02d}m" if seconds >= 3600 else f"{seconds // 60}m {seconds % 60:02d}s"
        session_seconds = 0
        for vc in getattr(self.bot, "voice_clients", []):
            if vc and vc.is_connected() and (not guild_id or vc.guild.id == guild_id):
                start = self._vc_session_start.get(vc.guild.id, getattr(vc, "_jv_connected_at", None))
                if start:
                    session_seconds = max(session_seconds, max(0, int(time.time() - start)))
        uptime = max(0, int(time.time() - getattr(self.bot, "_jv_data", {}).get("boot_time", time.time())))
        seconds = totals.get("listening_seconds", 0)
        sessions = sum(1 for ws in self.ws_clients if not guild_id or
                       str(getattr(ws, "_guild_id", "")) == str(guild_id))
        stats = {
            "scope": "server" if guild_id else "global", "timezone": "UTC",
            "views": {"total": entry.get("total_views", 0) if guild_id else self._total_views,
                      "today": day.get("views", 0), "unique_today": None if guild_id else len(self._today_ips),
                      "active_sessions": sessions},
            "session": {"active": session_seconds > 0, "seconds": session_seconds, "formatted": fmt(session_seconds)},
            "runtime": {"bot_uptime_seconds": uptime, "bot_uptime_formatted": fmt(uptime),
                        "total_listening_seconds": seconds, "total_listening_formatted": fmt(seconds)},
            "daily_usage": {"date": today, "listening_seconds": day.get("seconds", 0),
                            "listening_formatted": fmt(day.get("seconds", 0)), "tracks_played": day.get("tracks", 0),
                            "requests_queued": day.get("requests", 0), "remote_actions": day.get("actions", 0)},
            "all_time": {**totals, "listening_formatted": fmt(seconds)},
            "hourly_activity": day.get("hourly_activity", [0] * 24),
        }
        result = {**stats, "global": stats}
        if include_history:
            result["history"] = [{"date": date, **copy.deepcopy(values)}
                                 for date, values in sorted(history.items(), reverse=True)]
            result["history_note"] = "Saved UTC days. Earlier versions used estimated baselines; those records are preserved."
        return result

    async def _playback_tracker_loop(self):
        """Count real active playback once; paused/disconnected time is excluded."""
        last_tick = time.monotonic()
        fractions = {}
        try:
            while True:
                await asyncio.sleep(1.0)
                now = time.monotonic()
                delta = max(0.0, min(5.0, now - last_tick))
                last_tick = now
                active = set()
                for vc in getattr(self.bot, "voice_clients", []):
                    if not vc or not vc.is_connected():
                        if vc: self._vc_session_start.pop(vc.guild.id, None)
                        continue
                    gid = vc.guild.id
                    self._vc_session_start.setdefault(gid, getattr(vc, "_jv_connected_at", time.time()))
                    if not vc.is_playing() or vc.is_paused():
                        continue
                    active.add(gid)
                    elapsed = fractions.get(gid, 0.0) + delta
                    seconds = int(elapsed)
                    fractions[gid] = elapsed - seconds
                    if not seconds: continue
                    self._record_stream_seconds(seconds, guild_id=gid)
                    today = self._ensure_today()
                    hour = datetime.datetime.now(datetime.timezone.utc).hour
                    for day in [self._daily_history[today], self._guild_stats[str(gid)]["daily_history"][today]]:
                        hourly = day.setdefault("hourly_activity", [0] * 24)
                        if isinstance(hourly, list) and len(hourly) == 24:
                            hourly[hour] += seconds
                fractions = {gid: value for gid, value in fractions.items() if gid in active}
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            print(f"[JuiceVault Web Remote] Playback tracker error: {exc}")

    async def _stats_saver_loop(self):
        """Background loop saving dirty telemetry data every 15s."""
        try:
            while True:
                await asyncio.sleep(15.0)
                if self._stats_dirty:
                    try:
                        await self._save_stats()
                    except Exception as exc:
                        print(f"[JuiceVault] Telemetry save will retry: {exc}")
        except asyncio.CancelledError:
            await self._save_stats()
        except Exception as e:
            print(f"[JuiceVault Web Remote] Telemetry saver error: {e}")

    async def _save_stats(self):
        """Serialize consistent snapshots; updates during writes remain dirty."""
        async with self._stats_save_lock:
            snapshot = copy.deepcopy({"total_views": self._total_views, "all_time_stats": self._all_time_stats,
                "daily_history": self._daily_history, "guild_stats": self._guild_stats,
                "favorites": self._user_favorites, "sessions": self.bot._jv_data.get("saved_sessions", {})})
            self._stats_dirty = False
            try:
                self.bot._jv_data.update({"total_views": self._total_views, "all_time_stats": self._all_time_stats,
                    "daily_history": self._daily_history, "guild_stats": self._guild_stats,
                    "favorites": self._user_favorites, "vc_session_start": self._vc_session_start})
                for key, value in snapshot.items():
                    await getattr(self.config, key).set(value)
            except (Exception, asyncio.CancelledError):
                self._stats_dirty = True
                raise

    def generate_self_signed_cert(self, cert_path, key_path):
        """Generate a self-signed SSL certificate and private key."""
        os.makedirs(os.path.dirname(os.path.abspath(cert_path)), exist_ok=True)
        try:
            from cryptography import x509
            from cryptography.x509.oid import NameOID
            from cryptography.hazmat.primitives import hashes
            from cryptography.hazmat.primitives.asymmetric import rsa
            from cryptography.hazmat.primitives import serialization
            import datetime, ipaddress

            key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            subject = issuer = x509.Name([
                x509.NameAttribute(NameOID.COMMON_NAME, u"JuiceVault Remote"),
                x509.NameAttribute(NameOID.ORGANIZATION_NAME, u"JuiceVault"),
            ])
            cert = (
                x509.CertificateBuilder()
                .subject_name(subject)
                .issuer_name(issuer)
                .public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(datetime.datetime.utcnow() - datetime.timedelta(days=1))
                .not_valid_after(datetime.datetime.utcnow() + datetime.timedelta(days=3650))
                .add_extension(
                    x509.SubjectAlternativeName([
                        x509.DNSName(u"localhost"),
                        x509.IPAddress(ipaddress.IPv4Address("127.0.0.1")),
                    ]),
                    critical=False,
                )
                .sign(key, hashes.SHA256())
            )
            with open(key_path, "wb") as f:
                f.write(
                    key.private_bytes(
                        encoding=serialization.Encoding.PEM,
                        format=serialization.PrivateFormat.TraditionalOpenSSL,
                        encryption_algorithm=serialization.NoEncryption(),
                    )
                )
            with open(cert_path, "wb") as f:
                f.write(cert.public_bytes(serialization.Encoding.PEM))
            return True
        except Exception as exc:
            openssl = shutil.which("openssl")
            if openssl:
                import subprocess
                cmd = [
                    openssl, "req", "-x509", "-newkey", "rsa:2048",
                    "-keyout", key_path, "-out", cert_path,
                    "-days", "3650", "-nodes", "-subj", "/CN=JuiceVault Remote"
                ]
                res = subprocess.run(cmd, capture_output=True)
                return res.returncode == 0
            print(f"[JuiceVault Web Remote] Self-signed SSL generation failed: {exc}")
            return False

    async def get_or_download_cloudflared(self):
        """Locate cloudflared executable in PATH or download standalone binary."""
        bin_in_path = shutil.which("cloudflared")
        if bin_in_path:
            return bin_in_path

        data_dir = cog_data_path(raw_name="JuiceVault")
        bin_dir = data_dir / "bin"
        bin_dir.mkdir(parents=True, exist_ok=True)

        is_win = platform.system() == "Windows"
        is_arm = "arm" in platform.machine().lower() or "aarch" in platform.machine().lower()

        if is_win:
            exe_name = "cloudflared.exe"
            url = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"
        elif is_arm:
            exe_name = "cloudflared"
            url = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-arm64"
        else:
            exe_name = "cloudflared"
            url = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64"

        target_file = bin_dir / exe_name
        if target_file.exists():
            return str(target_file)

        print(f"[JuiceVault Web Remote] Downloading Cloudflare Quick Tunnel from {url}...")
        try:
            async with aiohttp.ClientSession() as sess:
                async with sess.get(url, timeout=aiohttp.ClientTimeout(total=60)) as resp:
                    if resp.status == 200:
                        content = await resp.read()
                        with open(target_file, "wb") as f:
                            f.write(content)
                        if not is_win:
                            os.chmod(target_file, os.stat(target_file).st_mode | stat.S_IEXEC)
                        print("[JuiceVault Web Remote] cloudflared downloaded successfully.")
                        return str(target_file)
        except Exception as exc:
            print(f"[JuiceVault Web Remote] Failed downloading cloudflared: {exc}")
        return None

    async def start_cloudflare_tunnel(self, token=None):
        """Launch Cloudflare Tunnel (Quick Tunnel or Named Tunnel with persistent token)."""
        if self._tunnel_proc:
            try:
                self._tunnel_proc.terminate()
            except Exception:
                pass
            self._tunnel_proc = None

        if not token:
            token = await self.config.tunnel_token()

        bin_path = await self.get_or_download_cloudflared()
        if not bin_path:
            raise RuntimeError("Could not find or download cloudflared executable.")

        port = await self.config.port()

        if token:
            cmd = [bin_path, "tunnel", "run", "--token", token]
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            self._tunnel_proc = proc
            await self.config.tunnel_token.set(token)

            await asyncio.sleep(2.0)
            if proc.returncode is not None:
                err = await proc.stderr.read()
                self._tunnel_proc = None
                raise RuntimeError(f"Cloudflare Tunnel exited ({proc.returncode}): {err.decode(errors='ignore')[:250]}")

            custom = await self.config.custom_url()
            url = custom or "https://juicevault.space"
            self._tunnel_url = url
            await self.config.custom_url.set(url)

            async def drain_token_monitor():
                while proc.returncode is None:
                    line = await proc.stderr.readline()
                    if not line:
                        break
                if self._tunnel_proc is proc:
                    print("[JuiceVault Web Remote] Token tunnel exited. Restarting in 5s...")
                    self._tunnel_proc = None
                    await asyncio.sleep(5)
                    try:
                        await self.start_cloudflare_tunnel(token=token)
                    except Exception as exc:
                        print(f"[JuiceVault Web Remote] Token tunnel restart failed: {exc}")

            asyncio.create_task(drain_token_monitor())
            return url

        cmd = [bin_path, "tunnel", "--url", f"http://127.0.0.1:{port}"]
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        self._tunnel_proc = proc

        tunnel_url = None
        for _ in range(40):
            await asyncio.sleep(0.4)
            line = await proc.stderr.readline()
            if not line:
                break
            text = line.decode("utf-8", errors="ignore")
            match = re.search(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com", text)
            if match:
                tunnel_url = match.group(0)
                break

        if tunnel_url:
            self._tunnel_url = tunnel_url
            await self.config.custom_url.set(tunnel_url)
            async def drain_and_monitor():
                while proc.returncode is None:
                    line = await proc.stderr.readline()
                    if not line:
                        break
                if self._tunnel_proc is proc:
                    print("[JuiceVault Web Remote] Cloudflare tunnel process exited. Clearing URL and attempting restart...")
                    self._tunnel_proc = None
                    self._tunnel_url = None
                    await self.config.custom_url.set(None)
                    try:
                        await asyncio.sleep(2)
                        new_url = await self.start_cloudflare_tunnel()
                        print(f"[JuiceVault Web Remote] Tunnel restarted: {new_url}")
                        msg = json.dumps({"type": "tunnel_url", "url": new_url})
                        for ws in list(self.ws_clients):
                            try:
                                await ws.send_str(msg)
                            except Exception:
                                pass
                    except Exception as exc:
                        print(f"[JuiceVault Web Remote] Tunnel auto-restart failed: {exc}")
            asyncio.create_task(drain_and_monitor())
            return tunnel_url
        raise RuntimeError("Cloudflare Quick Tunnel timed out generating public URL.")

    async def stop_cloudflare_tunnel(self, clear_token=False):
        """Terminate active Cloudflare Quick or Named Tunnel."""
        if self._tunnel_proc:
            try:
                self._tunnel_proc.terminate()
            except Exception:
                pass
            self._tunnel_proc = None
        self._tunnel_url = None
        if clear_token:
            await self.config.tunnel_token.set(None)
            await self.config.custom_url.set(None)
        else:
            custom = await self.config.custom_url()
            if custom and "trycloudflare.com" in custom:
                await self.config.custom_url.set(None)

    @web.middleware
    async def _security_middleware(self, request, handler):
        """Silently block automated vulnerability scanners, path traversal probes, and bot crawlers."""
        path = request.path
        if not path or path in ("/", "/robots.txt", "/manifest.json", "/sw.js", "/ws", "/favicon.ico", "/favicon.svg", "/icon-192.png", "/icon-512.png"):
            return await handler(request)

        norm_path = unquote(path).lower()
        if ".." in norm_path or "/proc/" in norm_path or "/var/run" in norm_path:
            return web.Response(status=403, text="Forbidden")

        if norm_path.startswith(("/.", ".env", "/@fs")) or "/." in norm_path:
            return web.Response(status=404, text="Not Found")

        if _CRAWLER_PROBE_REGEX.search(norm_path):
            return web.Response(status=404, text="Not Found")

        return await handler(request)

    @web.middleware
    async def _cors_middleware(self, request, handler):
        # Account sign-in is public; cookie-bearing account requests stay same-origin.
        account_path = request.path.startswith("/api/user/")
        origin = request.headers.get("Origin")
        if account_path and request.headers.get("Sec-Fetch-Site") == "cross-site":
            return web.json_response({"error": "Open account sign-in on this website."}, status=403)
        if account_path and origin:
            try:
                parsed = urlsplit(origin)
                scheme = request.headers.get("X-Forwarded-Proto", getattr(request, "scheme", "https")).split(",")[0].strip()
                same_origin = parsed.scheme in ("http", "https") and parsed.scheme == scheme and parsed.netloc.lower() == request.host.lower()
            except ValueError:
                same_origin = False
            if not same_origin:
                return web.json_response({"error": "Open account sign-in on this website."}, status=403)
        if request.method == "OPTIONS":
            response = web.Response(status=204)
        else:
            response = await handler(request)
        if not account_path:
            response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS, PUT, DELETE"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization, X-JuiceVault-Token, X-JuiceVault-Account-Token, X-JuiceVault-Assistant-Session, X-Guild-ID, Range, Cache-Control, Pragma, Accept"
        response.headers["Access-Control-Expose-Headers"] = "Content-Range, Content-Length, Accept-Ranges, Content-Type, X-Guild-ID"
        response.headers["Access-Control-Max-Age"] = "86400"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = "frame-ancestors 'none'; object-src 'none'; base-uri 'self'"
        response.headers["Server"] = "JuiceVault-Edge"
        if request.path.startswith("/api/user/") or request.headers.get("X-JuiceVault-Account-Token"):
            response.headers["Cache-Control"] = "private, no-store"
        return response

    async def revoke_clients(self):
        controllers = getattr(self, "member_controllers", None)
        if controllers:
            controllers.tokens.clear()
        for ws in list(self.ws_clients):
            await ws.close(code=1008, message=b"Credentials changed; reconnect")
        self.ws_clients.clear()

    async def _favorite_owner(self, request):
        account_token = request.headers.get("X-JuiceVault-Account-Token", "").strip()
        if not account_token:
            scope = getattr(request, "_jv_member_controller", None)
            return str(scope["user_id"]) if scope else "default"
        try:
            async with public_session() as session:
                async with session.get(
                    "https://api.juicevault.xyz/user/auth/me",
                    headers=account_headers(account_token),
                    timeout=aiohttp.ClientTimeout(total=10), allow_redirects=False,
                ) as response:
                    if response.status != 200:
                        raise web.HTTPUnauthorized(text="Account authentication required")
                    raw = await response.json()
                    user = raw.get("data") or raw
                    username = str(user.get("username") or "").strip().lower()
                    if not username or username == "default":
                        raise web.HTTPUnauthorized(text="Invalid account identity")
                    return username
        except web.HTTPException:
            raise
        except Exception:
            raise web.HTTPServiceUnavailable(text="Account verification unavailable")

    async def _authenticate(self, request):
        """Check if the request has a valid token."""
        # These handlers only access the caller's account through juice.v, which
        # verifies the account bearer token. This never grants playback access.
        if getattr(request, "path", "") in {
            "/api/user/likes", "/api/user/playlists", "/api/user/playlist",
            "/api/user/favorite", "/api/user/favorites", "/api/user/garmin-link",
        } and request.headers.get("X-JuiceVault-Account-Token"):
            try:
                account_headers(request.headers["X-JuiceVault-Account-Token"])
            except AccountError:
                return False
            request._jv_member_controller = None
            return True
        require_auth = await self.config.require_auth()
        if not require_auth:
            return False

        expected_token = await self.config.token()
        if not expected_token or not str(expected_token).strip():
            return False

        # Check query param
        token = request.query.get("token")
        # Check header
        if not token:
            auth_header = request.headers.get("Authorization", "")
            if auth_header.startswith("Bearer "):
                token = auth_header[7:].strip()
            elif auth_header:
                token = auth_header.strip()
        if not token:
            token = request.headers.get("X-JuiceVault-Token", "").strip()

        if token and secrets.compare_digest(str(token).encode("utf-8"), str(expected_token).encode("utf-8")):
            request._jv_member_controller = None
            request._jv_controller_token = token
            return True
        controllers = getattr(self, 'member_controllers', None)
        scope = await controllers.authorize(token, expected_token) if controllers else None
        if scope and member_target_allowed(request, scope):
            request._jv_member_controller = scope
            request._jv_controller_token = token
            return True
        return False

    def _resolve_guild(self, request=None, target_id=None):
        """Find the target Discord guild for player operations, prioritizing active playback."""
        main = self._get_main_cog()
        if not main:
            return None

        scope = getattr(request, '_jv_member_controller', None) if request is not None else None
        if scope:
            if not member_target_allowed(request, scope, target_id):
                return None
            return self.bot.get_guild(scope['guild_id'])

        # 1. Explicit target_id argument (e.g. user selected specific server in UI)
        if target_id is not None:
            try:
                guild = self.bot.get_guild(int(target_id))
                if guild:
                    return guild
            except (ValueError, TypeError):
                pass
            return None

        # Check for actively playing guild across voice clients or running player tasks
        active_playing_guild = None
        for vc in getattr(self.bot, "voice_clients", []):
            if vc.guild and (vc.is_playing() or vc.is_paused() or (main and vc.guild.id in getattr(main, "tasks", {}))):
                active_playing_guild = vc.guild
                break
        if not active_playing_guild and main and getattr(main, "tasks", None):
            for gid, task in main.tasks.items():
                if task and not task.done():
                    g = self.bot.get_guild(gid)
                    if g:
                        active_playing_guild = g
                        break

        if request is not None:
            # 2. Check query string or headers
            req_gid = None
            try:
                req_gid = request.query.get("guild_id") or request.headers.get("X-Guild-ID")
            except (ValueError, TypeError, AttributeError):
                pass

            if req_gid:
                try:
                    guild = self.bot.get_guild(int(req_gid))
                    if guild:
                        return guild
                    return None
                except (ValueError, TypeError):
                    pass
                return None

        # 3. Fallback: Return actively playing guild if available
        if active_playing_guild:
            return active_playing_guild

        # 4. Return first guild currently running playback task
        for gid in getattr(main, "tasks", {}):
            g = self.bot.get_guild(gid)
            if g:
                return g

        # 5. Fallback to any guild the bot is in
        if self.bot.guilds:
            return self.bot.guilds[0]
        return None

    async def _get_player_state(self, guild):
        """Build dictionary with comprehensive live status of the player."""
        main = self._get_main_cog()
        ui = self._get_ui_cog()
        if not main or not guild:
            return {"is_running": False, "is_playing": False, "is_paused": False}

        # Complete asynchronous configuration reads before taking one playback snapshot.
        category = await main.config.guild(guild).category()
        gid = guild.id
        is_running = bool(gid in main.tasks and not main.tasks[gid].done())
        voice = guild.voice_client
        is_playing = bool(voice and voice.is_playing())
        is_paused = bool(voice and voice.is_paused())
        is_seeking = bool(gid in getattr(main, "seek_targets", {}))
        if is_seeking and is_running and not is_paused:
            is_playing = True
        track = main.current.get(gid)

        # Parse duration & elapsed position
        duration_sec = 0.0
        position_sec = 0.0
        eff = str(main.effects.get(gid, "none")).lower()
        effect_speed = 1.22 if "night" in eff else (0.86 if "slow" in eff else 1.0)
        sampled_at = time.time()
        is_skipping = bool(gid in getattr(main, "skip_events", {}) and main.skip_events[gid].is_set())
        playback_id = getattr(main, "playback_ids", {}).get(gid, "")
        ready = getattr(main, "playback_ready", {}).get(gid, is_playing or is_paused)
        is_buffering = bool(is_running and (is_skipping or is_seeking or (track and not ready)))
        if is_buffering:
            is_playing = False
        if track:
            duration_sec = main._parse_duration(track.get("length")) or 0.0
        if is_skipping:
            position_sec = 0.0
        elif track:
            duration_sec = main._parse_duration(track.get("length")) or 0.0
            if is_seeking:
                base = float(main.seek_targets[gid])
            elif hasattr(main, "get_position"):
                base = float(main.get_position(gid))
            else:
                base = float(main.play_positions.get(gid, 0.0))
                started = getattr(voice, "_jv_started_at", None)
                if started is not None and is_playing and not is_paused:
                    base += max(0.0, (time.monotonic() - started) * effect_speed)
            position_sec = min(base, duration_sec) if duration_sec > 0 else base

        cover_url = None
        if ui and track:
            cover_url = ui._cover_url(track)
        if not cover_url and track and track.get("cover"):
            cover_url = track.get("cover")

        track_dict = None
        if track:
            track_dict = {
                "id": str(track.get("id") or ""),
                "title": str(track.get("title") or track.get("name") or track.get("file_name") or "Untitled Track"),
                "artist": str(track.get("artist") or "Juice WRLD"),
                "category": str(track.get("category") or category),
                "length": str(track.get("length") or "—"),
                "duration_seconds": round(duration_sec, 2),
                "position_seconds": round(position_sec, 3),
                "effect_speed": effect_speed,
                "cover_url": cover_url,
                "is_external": bool(track.get("_external")),
                "is_soundboard": bool(track.get("_is_soundboard")),
                "sound_color": track.get("_sound_color", "#eb2f96"),
                "source": "Soundboard" if track.get("_is_soundboard") else str(track.get("_source") or "JuiceVault Archive"),
            }

        # Categories list - non-blocking instant access
        categories_dict = getattr(main, "_categories_cache", None) or {}
        if not categories_dict:
            asyncio.create_task(main.get_categories())

        return {
            "guild": {"id": str(guild.id), "name": guild.name},
            "voice_channel": voice.channel.name if voice and voice.channel else None,
            "is_running": is_running,
            "is_playing": is_playing,
            "is_paused": is_paused,
            "is_buffering": is_buffering,
            "stream_ready": bool(ready and not is_buffering),
            "playback_id": playback_id,
            "server_timestamp": sampled_at,
            "track": track_dict,
            "category": category,
            "category_label": category_label(category),
            "categories": categories_dict,
            "queue_size": len(main.queues.get(gid, [])),
            "requested_size": len(main.manual_queues.get(gid, [])),
            "effect": main.effects.get(gid, "none"),
            "effect_speed": effect_speed,
            "effects": [
                {"id": val, "label": label, "desc": desc}
                for val, label, desc in EQ_OPTIONS
            ],
            "repeat": bool(ui and ui.repeat_enabled.get(gid, False)),
            "has_history": bool(ui and ui.history.get(gid)),
            "volume": int(main.get_guild_volume(gid) * 100) if hasattr(main, "get_guild_volume") else 100,
            "stats": self.get_telemetry_stats(guild_id=guild.id),
        }

    async def broadcast_state(self, guild_id=None):
        """Push real-time state to WebSocket clients scoped by guild."""
        if not self.ws_clients:
            return

        if guild_id is not None:
            try:
                target_gid = int(guild_id)
            except (ValueError, TypeError):
                target_gid = guild_id
            guild = self.bot.get_guild(target_gid) if isinstance(target_gid, int) else None
            if not guild:
                return
            state = await self._get_player_state(guild)
            message = json.dumps({"type": "state_update", "data": state})
            for ws in list(self.ws_clients):
                member_request = getattr(ws, '_member_request', None)
                if member_request is not None and not await self._authenticate(member_request):
                    await ws.close(code=1008, message=b'Member access expired; reopen Remote in Discord')
                    self.ws_clients.discard(ws)
                    continue
                client_gid = getattr(ws, "_guild_id", None)
                if client_gid is None or str(client_gid) == str(target_gid) or len(self.bot.guilds) <= 1:
                    try:
                        await ws.send_str(message)
                    except Exception:
                        self.ws_clients.discard(ws)
        else:
            for ws in list(self.ws_clients):
                member_request = getattr(ws, '_member_request', None)
                if member_request is not None and not await self._authenticate(member_request):
                    await ws.close(code=1008, message=b'Member access expired; reopen Remote in Discord')
                    self.ws_clients.discard(ws)
                    continue
                client_gid = getattr(ws, "_guild_id", None)
                target_g = None
                if client_gid:
                    try:
                        target_g = self.bot.get_guild(int(client_gid))
                    except (ValueError, TypeError):
                        pass
                if not target_g:
                    target_g = self._resolve_guild()
                if target_g:
                    try:
                        st = await self._get_player_state(target_g)
                        await ws.send_str(json.dumps({"type": "state_update", "data": st}))
                    except Exception:
                        self.ws_clients.discard(ws)

    # Web App Route Handlers
    async def _handle_robots(self, request):
        """Serve robots.txt instructing all web crawlers and AI bots not to index the web remote."""
        return web.Response(
            text="User-agent: *\nDisallow: /\n",
            content_type="text/plain",
            headers={"Cache-Control": "public, max-age=86400"}
        )

    async def _handle_index(self, request):
        ip = self._get_client_ip(request)
        guild = self._resolve_guild(request)
        ua = (request.headers.get("User-Agent") or "").lower()
        is_bot = any(b in ua for b in ("bot", "spider", "crawl", "slurp", "fetch", "headless", "mediapartners", "preview"))
        if not is_bot:
            self.record_view(ip, guild_id=guild.id if guild else None)
        return web.Response(text=HTML_INDEX, content_type="text/html", charset="utf-8")

    async def _handle_manifest(self, request):
        return web.Response(text=MANIFEST_JSON, content_type="application/manifest+json")

    async def _handle_service_worker(self, request):
        return web.Response(text=SERVICE_WORKER_JS, content_type="application/javascript")

    async def _handle_favicon(self, request):
        path = os.path.join(os.path.dirname(__file__), "assets", "favicon.ico")
        if os.path.isfile(path):
            return web.FileResponse(path, headers={"Content-Type": "image/x-icon", "Cache-Control": "public, max-age=86400"})
        return web.Response(body=FAVICON_ICO_BYTES, content_type="image/x-icon", headers={"Cache-Control": "public, max-age=86400"})

    async def _handle_favicon_svg(self, request):
        path = os.path.join(os.path.dirname(__file__), "assets", "favicon.svg")
        if os.path.isfile(path):
            return web.FileResponse(path, headers={"Content-Type": "image/svg+xml", "Cache-Control": "public, max-age=86400"})
        return web.Response(text=FAVICON_SVG, content_type="image/svg+xml", headers={"Cache-Control": "public, max-age=86400"})

    async def _handle_icon_192(self, request):
        path = os.path.join(os.path.dirname(__file__), "assets", "icon-192.png")
        if os.path.isfile(path):
            return web.FileResponse(path, headers={"Content-Type": "image/png", "Cache-Control": "public, max-age=86400"})
        return web.Response(body=ICON_192_PNG_BYTES, content_type="image/png", headers={"Cache-Control": "public, max-age=86400"})

    async def _handle_icon_512(self, request):
        path = os.path.join(os.path.dirname(__file__), "assets", "icon-512.png")
        if os.path.isfile(path):
            return web.FileResponse(path, headers={"Content-Type": "image/png", "Cache-Control": "public, max-age=86400"})
        return web.Response(body=ICON_512_PNG_BYTES, content_type="image/png", headers={"Cache-Control": "public, max-age=86400"})

    async def _handle_ws(self, request):
        if not await self._authenticate(request):
            return web.Response(status=401, text="Unauthorized")

        ws = web.WebSocketResponse(heartbeat=15.0, max_msg_size=64 * 1024, compress=False)
        await ws.prepare(request)

        guild = self._resolve_guild(request)
        ws._guild_id = guild.id if guild else None
        ws._member_request = request if getattr(request, "_jv_member_controller", None) else None
        self.ws_clients.add(ws)

        if guild:
            state = await self._get_player_state(guild)
            await ws.send_str(json.dumps({"type": "state_update", "data": state}))

        try:
            async for msg in ws:
                if not await self._authenticate(request):
                    await ws.close(code=1008, message=b"Credentials changed; reconnect")
                    break
                if msg.type == web.WSMsgType.TEXT:
                    try:
                        data = json.loads(msg.data)
                        action_name = data.get("action") or data.get("type")
                        if action_name == "ping":
                            await ws.send_str(json.dumps({"type": "pong", "time": time.time(), "client_time": data.get("client_time")}))
                            continue

                        if getattr(request, '_jv_member_controller', None) and action_name == 'playfav':
                            await ws.send_str(json.dumps({'type': 'toast', 'message': 'Use your account favorites panel for personal liked songs.'}))
                            continue

                        # Multi-server switcher dynamic action
                        if action_name in ("set_guild", "select_guild"):
                            req_gid = data.get("guild_id")
                            target_guild = self._resolve_guild(request, target_id=req_gid)
                            if target_guild:
                                guild = target_guild
                                ws._guild_id = target_guild.id
                                self.record_view(self._get_client_ip(request), guild_id=target_guild.id)
                                state = await self._get_player_state(target_guild)
                                await ws.send_str(json.dumps({"type": "state_update", "data": state}))
                            continue

                        # Determine target guild for this action
                        action_guild = guild
                        if data.get("guild_id"):
                            override_guild = self._resolve_guild(request, target_id=data.get("guild_id"))
                            if not override_guild:
                                await ws.send_str(json.dumps({"type": "toast", "message": "Unknown guild"}))
                                continue
                            action_guild = override_guild
                            ws._guild_id = override_guild.id

                        await self._dispatch_ws_action(ws, action_guild, action_name, data)
                    except Exception as err:
                        await ws.send_str(json.dumps({"type": "toast", "message": f"Error: {err}"}))
                elif msg.type == web.WSMsgType.ERROR:
                    break
        finally:
            self.ws_clients.discard(ws)

        return ws

    async def _dispatch_ws_action(self, ws, guild, action_name, payload):
        main = self._get_main_cog()
        ui = self._get_ui_cog()
        if not main or not guild:
            return

        gid = guild.id
        self.record_action(action_name, guild_id=gid)
        voice = guild.voice_client

        if action_name in ("resync", "sync"):
            state = await self._get_player_state(guild)
            if ws:
                try:
                    await ws.send_str(json.dumps({"type": "state_update", "data": state}))
                    await ws.send_str(json.dumps({"type": "toast", "message": "Synced live player state"}))
                except Exception:
                    pass
            await self.broadcast_state(gid)
            return
        elif action_name == "toggle":
            if voice and voice.is_playing():
                if hasattr(main, "pause_playback"):
                    main.pause_playback(gid)
                else:
                    voice.pause()
            elif voice and voice.is_paused():
                if hasattr(main, "resume_playback"):
                    main.resume_playback(gid)
                else:
                    voice.resume()
            elif gid not in main.tasks:
                problem = main.voice_problem()
                if problem:
                    if ws:
                        await ws.send_str(json.dumps({"type": "toast", "message": problem}))
                    return
                # Start if not running
                channel_id = await main.config.guild(guild).channel_id()
                channel = guild.get_channel(channel_id) if channel_id else None
                if not channel and guild.voice_channels:
                    channel = guild.voice_channels[0]
                if channel:
                    category = await main.config.guild(guild).category()
                    tracks = await main.fetch_tracks(category)
                    main.queues[gid] = tracks
                    main.manual_queues[gid] = []
                    main.stop_events[gid] = asyncio.Event()
                    main.skip_events[gid] = asyncio.Event()
                    main.seek_events[gid] = asyncio.Event()
                    main.skip_counts[gid] = 0
                    main.effects[gid] = "none"
                    await main.config.guild(guild).enabled.set(True)
                    await main.config.guild(guild).channel_id.set(channel.id)
                    main.tasks[gid] = asyncio.create_task(main._player(guild, channel))
        elif action_name == "play":
            if voice and voice.is_paused():
                if hasattr(main, "resume_playback"):
                    main.resume_playback(gid)
                else:
                    voice.resume()
        elif action_name == "pause":
            if voice and voice.is_playing():
                if hasattr(main, "pause_playback"):
                    main.pause_playback(gid)
                else:
                    voice.pause()
        elif action_name == "skip":
            count = int(payload.get("count", 1))
            await main._request_skip(gid, count)
        elif action_name == "previous":
            hist = list(getattr(main, "history", {}).get(gid, []))
            if not hist and ui:
                hist = list(ui.history.get(gid, []))
            if hist:
                cur_pos = getattr(main, "history_pos", {}).get(gid)
                if cur_pos is None:
                    pos = len(hist) - 1
                else:
                    pos = max(0, cur_pos - 1)
                main.history_pos[gid] = pos
                prev = dict(hist[pos])
                prev["_from_history"] = True
                main.manual_queues.setdefault(gid, []).insert(0, prev)
                if gid in main.skip_events:
                    main.skip_events[gid].set()
                if ui:
                    ui.repeat_queued[gid] = False
                if voice and (voice.is_playing() or voice.is_paused()):
                    getattr(voice, "stop_playing", voice.stop)()
        elif action_name == "replay_history":
            idx = int(payload.get("index", 0))
            hist = list(reversed(getattr(main, "history", {}).get(gid, [])))
            if not hist and ui:
                hist = list(reversed(ui.history.get(gid, [])))
            if 0 <= idx < len(hist):
                target = dict(hist[idx])
                target["_from_history"] = True
                main.manual_queues.setdefault(gid, []).insert(0, target)
                if gid in main.skip_events:
                    main.skip_events[gid].set()
                if ui:
                    ui.repeat_queued[gid] = False
                if voice and (voice.is_playing() or voice.is_paused()):
                    getattr(voice, "stop_playing", voice.stop)()
        elif action_name == "seek":
            delta = float(payload.get("delta", 10))
            await main._request_seek(gid, delta=delta)
        elif action_name == "seek_to":
            pos = float(payload.get("position", 0))
            await main._request_seek(gid, target_position=pos)
        elif action_name == "shuffle":
            queue = main.queues.get(gid)
            if queue:
                import random
                random.shuffle(queue)
                if hasattr(main, "_cleanup_prefetch"):
                    main._cleanup_prefetch(gid)
                if hasattr(main, "_trigger_next_prefetch"):
                    main._trigger_next_prefetch(gid)
        elif action_name == "repeat":
            if ui:
                new_state = not ui.repeat_enabled.get(gid, False)
                ui.repeat_enabled[gid] = new_state
                ui.repeat_queued[gid] = False
                current = main.current.get(gid)
                if new_state and current and not current.get("_is_vip") and not current.get("_is_soundboard"):
                    manual = main.manual_queues.setdefault(gid, [])
                    if not any(t.get("_jv_repeat_copy") for t in manual):
                        rep = dict(current)
                        rep.pop("_jv_seek_copy", None)
                        rep.pop("_resume_position", None)
                        rep.pop("_resume_was_playing", None)
                        rep["_jv_repeat_copy"] = True
                        manual.insert(0, rep)
                    ui.repeat_queued[gid] = True
                elif not new_state:
                    main.manual_queues[gid] = [t for t in main.manual_queues.get(gid, []) if not t.get("_jv_repeat_copy")]
        elif action_name == "stop":
            await main.config.guild(guild).enabled.set(False)
            try:
                await main.config.guild(guild).saved_session.set(None)
                getattr(self.bot, "_jv_data", {}).get("saved_sessions", {}).pop(gid, None)
            except Exception:
                pass
            await main._stop(gid, disconnect=True)
            if ui:
                ui.history[gid] = []
                ui.repeat_enabled[gid] = False
                ui.repeat_queued[gid] = False
        elif action_name == "set_eq":
            effect = payload.get("effect", "none")
            main.effects[gid] = effect
            if main.current.get(gid):
                await main._request_seek(gid, 0.0)
        elif action_name == "set_category":
            cat = main._category_name(payload.get("category", "all"))
            await main.config.guild(guild).category.set(cat)
            tracks = await main.fetch_tracks(cat)
            if hasattr(main, "CATEGORY_URLS") and cat not in main.CATEGORY_URLS and cat not in ("all", "session edits", "session"):
                tracks = main._filter_tracks(tracks, cat)
            if gid in main.tasks:
                main.queues[gid] = tracks
                main.failure_counts[gid] = 0
        elif action_name == "play_category":
            cat = main._category_name(payload.get("category", "all"))
            shuffle = bool(payload.get("shuffle", True))
            await main.config.guild(guild).category.set(cat)
            tracks = await main.fetch_tracks(cat)
            if hasattr(main, "CATEGORY_URLS") and cat not in main.CATEGORY_URLS and cat not in ("all", "session edits", "session"):
                tracks = main._filter_tracks(tracks, cat)
            if shuffle:
                import random
                random.shuffle(tracks)
            if gid in main.tasks:
                main.queues[gid] = tracks
                main.failure_counts[gid] = 0
                await main._request_skip(gid, 1)
        elif action_name == "play_soundboard":
            sound_id = payload.get("sound_id")
            if sound_id:
                from .soundboard import play_soundboard_in_guild
                await play_soundboard_in_guild(main, gid, sound_id)
        elif action_name == "stop_soundboard":
            from .soundboard import stop_soundboard_in_guild
            await stop_soundboard_in_guild(main, gid)
        elif action_name == "volume":
            vol = max(0, min(150, int(payload.get("volume", 100))))
            if hasattr(main, "set_guild_volume"):
                main.set_guild_volume(gid, vol / 100.0)
        elif action_name == "skip10":
            await main._request_seek(gid, delta=10.0)
        elif action_name == "rewind10":
            await main._request_seek(gid, delta=-10.0)
        elif action_name in ("persona", "set_persona"):
            p_val = str(payload.get("persona") or payload.get("value") or "").strip().lower()
            if p_val in ("anime", "mommy", "rude", "natural"):
                if not hasattr(main, "garmin_voice_persona"):
                    main.garmin_voice_persona = {}
                main.garmin_voice_persona[gid] = p_val
                if ws:
                    try:
                        await ws.send_str(json.dumps({"type": "toast", "message": f"Garmin persona set to {p_val}"}))
                    except Exception:
                        pass
        elif action_name == "playfav":
            target = payload.get("item") or payload.get("track")
            # WebSocket commands have no verified account identity. Private favorites use REST.
            username = "default"
            bot_favs = getattr(self.bot, "_jv_data", {}).get("favorites", {})
            user_list = bot_favs.get(username, [])
            if user_list:
                selected = None
                if target and str(target).isdigit():
                    idx = int(target) - 1
                    if 0 <= idx < len(user_list):
                        selected = user_list[idx]
                elif target:
                    q = str(target).lower()
                    for t in user_list:
                        if q in str(t.get("title", "")).lower():
                            selected = t
                            break
                else:
                    selected = user_list[0]
                if selected:
                    main.manual_queues.setdefault(gid, []).insert(0, dict(selected))
                    if payload.get("play_now", True):
                        await main._request_skip(gid, 1)
                    if ws:
                        try:
                            await ws.send_str(json.dumps({"type": "toast", "message": f"Playing favorite: {selected.get('title')}"}))
                        except Exception:
                            pass

        await self.broadcast_state(gid)
        if ui:
            asyncio.create_task(ui.update_panel(gid))

        if action_name in ("skip", "previous", "play_category", "set_eq", "toggle", "playfav", "skip10", "rewind10"):
            async def delayed_broadcast():
                await asyncio.sleep(0.35)
                await self.broadcast_state(gid)
            asyncio.create_task(delayed_broadcast())

    # REST API Handlers
    async def _api_status(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        guild = self._resolve_guild(request)
        if not guild:
            return web.json_response({"error": "No guild found"}, status=404)
        state = await self._get_player_state(guild)
        return web.json_response({"success": True, "state": state})

    async def _api_stats(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        guild = self._resolve_guild(request)
        stats = self.get_telemetry_stats(guild_id=guild.id if guild else None, include_history=True)
        return web.json_response({"success": True, "stats": stats})

    async def _api_guilds(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        main = self._get_main_cog()
        guilds = []
        scope = getattr(request, "_jv_member_controller", None)
        for g in self.bot.guilds:
            if scope and g.id != scope["guild_id"]:
                continue
            guilds.append({
                "id": str(g.id),
                "name": g.name,
                "is_active": bool(main and g.id in main.tasks),
            })
        return web.json_response({"success": True, "guilds": guilds})

    async def _api_play(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        guild = self._resolve_guild(request)
        if not guild:
            return web.json_response({"error": "No guild found"}, status=404)
        main = self._get_main_cog()
        voice = guild.voice_client
        if voice and voice.is_paused():
            if main and hasattr(main, "resume_playback"):
                main.resume_playback(guild.id)
            else:
                voice.resume()
            await self.broadcast_state(guild.id)
            return web.json_response({"success": True, "message": "Playback resumed"})
        return web.json_response({"success": True, "message": "Already playing or player idle"})

    async def _api_pause(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        guild = self._resolve_guild(request)
        if not guild:
            return web.json_response({"error": "No guild found"}, status=404)
        main = self._get_main_cog()
        voice = guild.voice_client
        if voice and voice.is_playing():
            if main and hasattr(main, "pause_playback"):
                main.pause_playback(guild.id)
            else:
                voice.pause()
            await self.broadcast_state(guild.id)
            return web.json_response({"success": True, "message": "Playback paused"})
        return web.json_response({"success": True, "message": "Already paused or not playing"})

    async def _api_toggle(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        guild = self._resolve_guild(request)
        if not guild:
            return web.json_response({"error": "No guild found"}, status=404)
        await self._dispatch_ws_action(None, guild, "toggle", {})
        return web.json_response({"success": True, "message": "Toggled playback"})

    async def _api_skip(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        guild = self._resolve_guild(request)
        if not guild:
            return web.json_response({"error": "No guild found"}, status=404)
        count = 1
        if request.query.get("count"):
            try:
                count = int(request.query.get("count"))
            except ValueError:
                pass
        elif request.can_read_body:
            try:
                data = await request.json()
                count = int(data.get("count", 1))
            except Exception:
                pass
        main = self._get_main_cog()
        skipped = await main._request_skip(guild.id, count)
        await self.broadcast_state(guild.id)
        return web.json_response({"success": skipped, "message": f"Skipped {count} track(s)" if skipped else "Unable to skip"})

    async def _api_previous(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        guild = self._resolve_guild(request)
        if not guild:
            return web.json_response({"error": "No guild found"}, status=404)
        await self._dispatch_ws_action(None, guild, "previous", {})
        return web.json_response({"success": True, "message": "Going back to previous track"})

    async def _api_seek(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        guild = self._resolve_guild(request)
        if not guild:
            return web.json_response({"error": "No guild found"}, status=404)
        delta = 10.0
        position = None
        if request.query.get("position") is not None:
            try:
                position = float(request.query.get("position"))
            except ValueError:
                pass
        if request.query.get("delta"):
            try:
                delta = float(request.query.get("delta"))
            except ValueError:
                pass
        elif request.can_read_body:
            try:
                data = await request.json()
                if "position" in data:
                    position = float(data.get("position"))
                if "delta" in data:
                    delta = float(data.get("delta"))
            except Exception:
                pass
        main = self._get_main_cog()
        res = await main._request_seek(guild.id, delta=delta, target_position=position)
        await self.broadcast_state(guild.id)
        return web.json_response({"success": res is not None, "target": res})

    async def _api_stop(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        guild = self._resolve_guild(request)
        if not guild:
            return web.json_response({"error": "No guild found"}, status=404)
        await self._dispatch_ws_action(None, guild, "stop", {})
        return web.json_response({"success": True, "message": "Playback stopped"})

    async def _api_shuffle(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        guild = self._resolve_guild(request)
        if not guild:
            return web.json_response({"error": "No guild found"}, status=404)
        await self._dispatch_ws_action(None, guild, "shuffle", {})
        return web.json_response({"success": True, "message": "Queue shuffled"})

    async def _api_repeat(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        guild = self._resolve_guild(request)
        if not guild:
            return web.json_response({"error": "No guild found"}, status=404)
        await self._dispatch_ws_action(None, guild, "repeat", {})
        return web.json_response({"success": True, "message": "Repeat toggled"})

    async def _api_eq(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        guild = self._resolve_guild(request)
        if not guild:
            return web.json_response({"error": "No guild found"}, status=404)
        effect = request.query.get("effect")
        if not effect and request.can_read_body:
            try:
                data = await request.json()
                effect = data.get("effect")
            except Exception:
                pass
        effect = effect or "none"
        await self._dispatch_ws_action(None, guild, "set_eq", {"effect": effect})
        return web.json_response({"success": True, "effect": effect})

    async def _api_resync(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        guild = self._resolve_guild(request)
        if not guild:
            return web.json_response({"error": "No guild found"}, status=404)
        state = await self._get_player_state(guild)
        await self.broadcast_state(guild.id)
        return web.json_response({"success": True, "state": state, "guild_id": str(guild.id), "guild_name": guild.name})

    async def _api_volume(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        guild = self._resolve_guild(request)
        if not guild:
            return web.json_response({"error": "No guild found"}, status=404)
        main = self._get_main_cog()
        vol_str = request.query.get("volume")
        if not vol_str and request.can_read_body:
            try:
                data = await request.json()
                vol_str = data.get("volume") or data.get("level")
            except Exception:
                pass
        try:
            vol = max(0, min(150, int(float(vol_str or 100))))
        except (ValueError, TypeError):
            vol = 100
        if main and hasattr(main, "set_guild_volume"):
            main.set_guild_volume(guild.id, vol / 100.0)
        await self.broadcast_state(guild.id)
        return web.json_response({"success": True, "volume": vol})

    async def _api_voice_transcribe(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        main = self._get_main_cog()
        if not main:
            return web.json_response({"error": "JuiceVault is not loaded."}, status=503)
        if request.content_type not in ("audio/webm", "audio/ogg", "audio/mp4", "audio/wav", "audio/x-wav"):
            return web.json_response({"error": "Unsupported recording format."}, status=415)
        if request.content_length and request.content_length > MAX_AUDIO_BYTES:
            return web.json_response({"error": "Recording too large. Limit recordings to 12 seconds."}, status=413)
        lock = getattr(main, "_browser_voice_lock", None)
        if lock is None:
            lock = main._browser_voice_lock = asyncio.Lock()
        if lock.locked():
            return web.json_response({"error": "Garmin is transcribing another recording. Try again in a moment."}, status=429)
        async with lock:
            async def read_recording():
                audio = bytearray()
                async for chunk in request.content.iter_chunked(32768):
                    audio.extend(chunk)
                    if len(audio) > MAX_AUDIO_BYTES:
                        raise ValueError('Recording too large. Limit recordings to 12 seconds.')
                return audio
            try:
                audio = await asyncio.wait_for(read_recording(), timeout=15)
            except ValueError as error:
                return web.json_response({"error": str(error)}, status=413)
            except asyncio.TimeoutError:
                return web.json_response({"error": "Recording upload timed out. Please try again."}, status=408)
            if not audio:
                return web.json_response({"error": "The recording was empty. Please record again."}, status=400)
            try:
                text = await asyncio.wait_for(transcribe_audio(main, bytes(audio)), timeout=30)
                if not text or len(text) > 500:
                    return web.json_response({"error": "Please record a shorter command, such as pause music."}, status=422)
                return web.json_response({"ok": True, "text": text}, headers={"Cache-Control": "private, no-store"})
            except ValueError as error:
                return web.json_response({"error": str(error)}, status=422)
            except asyncio.TimeoutError:
                return web.json_response({"error": "Transcription timed out. Try a shorter command."}, status=504)
            except Exception:
                return web.json_response({"error": "The bot could not process that recording. Check FFmpeg and the voice dependencies."}, status=503)

    async def _api_voice_command(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        guild = self._resolve_guild(request)
        main = self._get_main_cog()
        if not guild or not main:
            return web.json_response({"error": "Select an available Discord server first."}, status=404)
        try:
            data = await request.json()
        except Exception:
            return web.json_response({"error": "Invalid JSON"}, status=400)
        text = data.get("text") if isinstance(data, dict) else None
        if not isinstance(text, str) or not text.strip() or len(text) > 500:
            return web.json_response({"error": "Enter a command of 1 to 500 characters."}, status=400)
        intent = parse_command(text) or {"action": "reply", "message": "I did not understand that request. " + HELP}
        try:
            # Identity comes exclusively from the verified account token, never a body user ID.
            result = await asyncio.wait_for(execute_command(main, guild, intent,
                account_token=request.headers.get("X-JuiceVault-Account-Token", ""),
                confirmation_session=request.headers.get("X-JuiceVault-Assistant-Session", "")), timeout=20)
        except AccountError as error:
            return self._account_error(error)
        except asyncio.TimeoutError:
            return web.json_response({"ok": False, "message": "That request took too long. Check playback before retrying."})
        except Exception:
            return web.json_response({"ok": False, "message": "I could not finish that command. Check the bot connection and try again."})
        try:
            await asyncio.wait_for(self.broadcast_state(guild.id), timeout=3)
        except Exception:
            pass
        return web.json_response(result)

    async def _api_playfav(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        guild = self._resolve_guild(request)
        if not guild:
            return web.json_response({"error": "No guild found"}, status=404)
        main = self._get_main_cog()
        if not main or guild.id not in main.tasks:
            return web.json_response({"error": "JuiceVault is not running in this guild"}, status=400)

        target = request.query.get("item") or request.query.get("track")
        username = await self._favorite_owner(request)
        play_now = request.query.get("play_now") == "1"
        if request.can_read_body:
            try:
                data = await request.json()
                target = data.get("item") or data.get("track") or target
                if "play_now" in data:
                    play_now = bool(data.get("play_now"))
            except Exception:
                pass

        account_token = request.headers.get("X-JuiceVault-Account-Token", "")
        if account_token:
            try:
                user_list = await account_likes(account_token)
            except AccountError as error:
                return self._account_error(error)
        else:
            bot_favs = getattr(self.bot, "_jv_data", {}).get("favorites", {})
            user_list = bot_favs.get(username, [])
        if not user_list:
            return web.json_response({"error": "No favorites found"}, status=404)

        selected = None
        if target and str(target).isdigit():
            idx = int(target) - 1
            if 0 <= idx < len(user_list):
                selected = user_list[idx]
        elif target and str(target).lower() == "all":
            queue = main.manual_queues.setdefault(guild.id, [])
            if play_now:
                queue[:0] = list(user_list)
                await main._request_skip(guild.id, 1)
            else:
                queue.extend(user_list)
            await self.broadcast_state(guild.id)
            return web.json_response({"success": True, "message": f"Queued {len(user_list)} favorites"})
        elif target:
            q = str(target).lower()
            for t in user_list:
                if q in str(t.get("title", "")).lower():
                    selected = t
                    break
        else:
            selected = user_list[0]

        if not selected:
            return web.json_response({"error": "Favorite track not found"}, status=404)

        main.manual_queues.setdefault(guild.id, []).insert(0, dict(selected))
        if play_now:
            await main._request_skip(guild.id, 1)
        await self.broadcast_state(guild.id)
        return web.json_response({"success": True, "track": selected})

    async def _api_persona(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        guild = self._resolve_guild(request)
        if not guild:
            return web.json_response({"error": "No guild found"}, status=404)
        main = self._get_main_cog()
        persona = request.query.get("persona") or request.query.get("mode")
        if not persona and request.can_read_body:
            try:
                data = await request.json()
                persona = data.get("persona") or data.get("mode")
            except Exception:
                pass
        persona = str(persona or "").strip().lower()
        if persona in ("anime", "mommy", "rude", "natural"):
            if not hasattr(main, "garmin_voice_persona"):
                main.garmin_voice_persona = {}
            main.garmin_voice_persona[guild.id] = persona
            await self.broadcast_state(guild.id)
            return web.json_response({"success": True, "persona": persona})
        return web.json_response({"error": "Invalid persona. Valid: anime, mommy, rude, natural"}, status=400)

    async def _api_category(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        data = await request.json()
        guild = self._resolve_guild(request, target_id=data.get("guild_id"))
        if not guild:
            return web.json_response({"error": "No guild found"}, status=404)
        cat = data.get("category", "all")
        await self._dispatch_ws_action(None, guild, "set_category", {"category": cat})
        return web.json_response({"success": True, "category": cat})

    async def _api_category_tracks(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        category = request.query.get("category", "all")
        query = request.query.get("q", "").strip().casefold()
        limit = min(100, max(1, int(request.query.get("limit", 60))))
        main = self._get_main_cog()
        try:
            tracks = await main.fetch_tracks(category)
            if hasattr(main, "CATEGORY_URLS") and category not in main.CATEGORY_URLS and category not in ("all", "session edits", "session"):
                tracks = main._filter_tracks(tracks, category)
            if query:
                tracks = [t for t in tracks if query in main._search_text(t)]
            sample = tracks[:limit]
            results = [{
                "id": str(t.get("id")),
                "file_name": str(t.get("file_name") or ""),
                "title": str(t.get("title") or t.get("name") or t.get("file_name")),
                "artist": str(t.get("artist") or "Juice WRLD"),
                "length": str(t.get("length") or "—"),
                "category": str(t.get("category") or category),
                "cover_url": f"https://api.juicevault.xyz/cdn/music/covers/{t.get('id')}",
            } for t in sample]
            return web.json_response({"category": category, "total": len(tracks), "tracks": results})
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def _api_queue(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        guild = self._resolve_guild(request)
        if not guild:
            return web.json_response({"error": "No guild found"}, status=404)
        main = self._get_main_cog()
        ui = self._get_ui_cog()
        gid = guild.id
        raw_hist = list(getattr(main, "history", {}).get(gid, []))
        if not raw_hist and ui:
            raw_hist = list(ui.history.get(gid, []))
        last_5 = list(reversed(raw_hist[-5:]))
        return web.json_response({
            "success": True,
            "current": main.current.get(gid),
            "requested": main.manual_queues.get(gid, []),
            "upcoming": main.queues.get(gid, [])[:30],
            "history": last_5,
        })

    async def _api_queue_remove(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        data = await request.json()
        guild = self._resolve_guild(request, target_id=data.get("guild_id"))
        if not guild:
            return web.json_response({"error": "No guild found"}, status=404)
        target_type = str(data.get("type", "requested")).lower()
        idx = int(data.get("index", 0))
        main = self._get_main_cog()
        gid = guild.id

        if target_type == "upcoming":
            q = main.queues.get(gid, [])
            if 0 <= idx < len(q):
                removed = q.pop(idx)
                await self.broadcast_state(gid)
                return web.json_response({"success": True, "removed": removed})
        else:
            manual = main.manual_queues.get(gid, [])
            if 0 <= idx < len(manual):
                removed = manual.pop(idx)
                await self.broadcast_state(gid)
                return web.json_response({"success": True, "removed": removed})
        return web.json_response({"error": "Index out of range"}, status=400)

    async def _api_queue_play_now(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        data = await request.json()
        guild = self._resolve_guild(request, target_id=data.get("guild_id"))
        if not guild:
            return web.json_response({"error": "No guild found"}, status=404)
        target_type = str(data.get("type", "upcoming")).lower()
        idx = int(data.get("index", 0))
        main = self._get_main_cog()
        gid = guild.id

        track = None
        if target_type == "requested":
            manual = main.manual_queues.get(gid, [])
            if 0 <= idx < len(manual):
                track = manual.pop(idx)
        else:
            q = main.queues.get(gid, [])
            if 0 <= idx < len(q):
                track = q.pop(idx)

        if not track:
            return web.json_response({"error": "Track not found"}, status=400)

        main.manual_queues.setdefault(gid, []).insert(0, track)
        if gid in main.skip_events:
            main.skip_events[gid].set()
        voice = guild.voice_client
        if voice and (voice.is_playing() or voice.is_paused()):
            getattr(voice, "stop_playing", voice.stop)()

        await self.broadcast_state(gid)
        title = track.get("title") or track.get("name") or "Track"
        return web.json_response({"success": True, "message": f"Playing now: {title}"})

    async def _api_queue_move_next(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        data = await request.json()
        guild = self._resolve_guild(request, target_id=data.get("guild_id"))
        if not guild:
            return web.json_response({"error": "No guild found"}, status=404)
        target_type = str(data.get("type", "upcoming")).lower()
        idx = int(data.get("index", 0))
        main = self._get_main_cog()
        gid = guild.id

        track = None
        if target_type == "requested":
            manual = main.manual_queues.get(gid, [])
            if 0 <= idx < len(manual):
                track = manual.pop(idx)
        else:
            q = main.queues.get(gid, [])
            if 0 <= idx < len(q):
                track = q.pop(idx)

        if not track:
            return web.json_response({"error": "Track not found"}, status=400)

        main.manual_queues.setdefault(gid, []).insert(0, track)
        await self.broadcast_state(gid)
        title = track.get("title") or track.get("name") or "Track"
        return web.json_response({"success": True, "message": f"Moved to play next: {title}"})

    async def _api_search(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        query = request.query.get("q", "").strip()[:500]
        source = request.query.get("source", "vault").lower()
        if not query:
            return web.json_response({"results": []})

        is_direct_url = (
            query.startswith(("http://", "https://", "www."))
            or "youtube.com" in query.lower()
            or "youtu.be" in query.lower()
            or "soundcloud.com" in query.lower()
            or "bandcamp.com" in query.lower()
        )
        if is_direct_url:
            source = "external"

        main = self._get_main_cog()
        results = []

        if source == "vault":
            tracks = await main.fetch_tracks("all")
            matches = [t for t in tracks if query.casefold() in main._search_text(t)][:20]
            for t in matches:
                results.append({
                    "id": str(t.get("id")),
                    "file_name": str(t.get("file_name") or ""),
                    "title": str(t.get("title") or t.get("name") or t.get("file_name")),
                    "artist": str(t.get("artist") or "Juice WRLD"),
                    "length": str(t.get("length") or "—"),
                    "category": str(t.get("category") or "archive"),
                    "cover_url": f"https://api.juicevault.xyz/cdn/music/covers/{t.get('id')}",
                    "_external": False,
                })
        else:
            from .external_search_patch import _extract_search, _source_name, _format_seconds
            try:
                info = await asyncio.to_thread(_extract_search, query)
                if info.get("_is_playlist"):
                    entries = info.get("entries") or []
                    for t in entries:
                        results.append({
                            "id": t.get("id"),
                            "title": t.get("title"),
                            "artist": t.get("artist"),
                            "length": t.get("length") or "—",
                            "cover_url": t.get("cover_url"),
                            "url": t.get("url"),
                            "_external": True,
                            "_source": t.get("_source"),
                            "_webpage_url": t.get("_webpage_url"),
                            "_query": t.get("_query"),
                        })
                    return web.json_response({
                        "success": True,
                        "is_playlist": True,
                        "playlist_title": str(info.get("title") or "Online Playlist").strip(),
                        "playlist_uploader": str(info.get("uploader") or info.get("artist") or "Online").strip(),
                        "playlist_count": len(results),
                        "results": results,
                    })

                search_list = info.get("_search_results") or [info]
                for item in search_list:
                    if not item:
                        continue
                    item_id = str(item.get("id") or abs(hash(query)))
                    if not item_id.startswith("external:"):
                        item_id = f"external:{item_id}"
                    item_title = str(item.get("title") or item.get("fulltitle") or query).strip()
                    item_artist = str(item.get("artist") or item.get("uploader") or item.get("channel") or "Unknown artist").strip()
                    source_name = str(item.get("_source") or _source_name(item)).strip()
                    item_url = item.get("webpage_url") or item.get("original_url") or item.get("url")
                    if not item_url and "youtube" in source_name.casefold():
                        raw_id = item.get("id") or ""
                        if raw_id:
                            item_url = f"https://www.youtube.com/watch?v={raw_id}"
                    dur = item.get("length") or item.get("duration_string") or _format_seconds(item.get("duration"))
                    thumb = item.get("cover_url") or item.get("thumbnail")
                    if not thumb and isinstance(item.get("thumbnails"), list) and item["thumbnails"]:
                        thumb = item["thumbnails"][-1].get("url")

                    results.append({
                        "id": item_id,
                        "title": item_title,
                        "artist": item_artist,
                        "length": dur or "—",
                        "cover_url": thumb,
                        "url": item_url,
                        "_external": True,
                        "_source": source_name,
                        "_webpage_url": item_url,
                        "_query": query,
                    })
            except Exception as exc:
                return web.json_response({"results": [], "error": str(exc)})

        return web.json_response({"success": True, "is_playlist": False, "results": results})

    async def _api_queue_add(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        data = await request.json()
        guild = self._resolve_guild(request, target_id=data.get("guild_id"))
        if not guild:
            return web.json_response({"error": "No guild found"}, status=404)
        tracks = data.get("tracks")
        track = data.get("track")
        if not tracks and not track:
            return web.json_response({"error": "Missing track data"}, status=400)

        main = self._get_main_cog()
        gid = guild.id
        if gid not in main.tasks:
            return web.json_response({"error": "Player is offline. Start the player first."}, status=400)

        play_now = bool(data.get("play_now", False))

        def _clean_track(raw):
            if not isinstance(raw, dict):
                return None
            clean = {
                "id": str(raw.get("id") or "")[:100],
                "file_name": str(raw.get("file_name") or "")[:250],
                "title": str(raw.get("title") or "Untitled Track")[:200],
                "artist": str(raw.get("artist") or "Juice WRLD")[:200],
                "length": str(raw.get("length") or "—")[:30],
                "category": str(raw.get("category") or "archive")[:50],
            }
            if raw.get("cover_url"):
                clean["cover_url"] = str(raw["cover_url"])[:500]
            elif clean["id"] and not raw.get("_external"):
                clean["cover_url"] = f"https://api.juicevault.xyz/cdn/music/covers/{quote(str(clean['id']), safe='')}"

            if raw.get("url"):
                u = str(raw["url"])
                try:
                    validate_media_url(u)
                    if raw.get("_external"):
                        validate_external_url(u)
                except ValueError:
                    return None
                clean["url"] = u[:1000]

            if not clean.get("url") and clean["id"] and not raw.get("_external"):
                clean["url"] = f"https://api.juicevault.xyz/music/stream/{quote(str(clean['id']), safe='')}"

            if raw.get("_external"):
                clean["_external"] = True
                if raw.get("_source"):
                    clean["_source"] = str(raw["_source"])[:50]
                if raw.get("_webpage_url") and str(raw["_webpage_url"]).startswith(("http://", "https://")):
                    clean["_webpage_url"] = str(raw["_webpage_url"])[:1000]
            # Strip _cached_file and internal filesystem paths to prevent arbitrary file reading
            return clean

        if tracks and isinstance(tracks, list):
            valid_tracks = [t for t in (_clean_track(x) for x in tracks[:250]) if t]
            if not valid_tracks:
                return web.json_response({"error": "No valid tracks provided"}, status=400)

            queue = main.manual_queues.setdefault(gid, [])
            if play_now:
                for i, t in enumerate(valid_tracks):
                    queue.insert(i, t)
                if gid in main.skip_events:
                    main.skip_events[gid].set()
                voice = guild.voice_client
                if voice and (voice.is_playing() or voice.is_paused()):
                    getattr(voice, "stop_playing", voice.stop)()
                msg = f"Playing playlist now ({len(valid_tracks)} tracks)"
            else:
                queue.extend(valid_tracks)
                msg = f"Added {len(valid_tracks)} tracks to Requested queue!"
        else:
            clean_t = _clean_track(track)
            if not clean_t:
                return web.json_response({"error": "Invalid track data"}, status=400)
            if play_now:
                main.manual_queues.setdefault(gid, []).insert(0, clean_t)
                if gid in main.skip_events:
                    main.skip_events[gid].set()
                voice = guild.voice_client
                if voice and (voice.is_playing() or voice.is_paused()):
                    getattr(voice, "stop_playing", voice.stop)()
                msg = f"Playing now: '{clean_t.get('title')}'"
            else:
                main.manual_queues.setdefault(gid, []).append(clean_t)
                msg = f"Added '{clean_t.get('title')}' to Requested queue!"

        self.record_action("queue_add", guild_id=gid)
        ui = self._get_ui_cog()
        if ui:
            await ui.update_panel(gid)
        await self.broadcast_state(gid)
        return web.json_response({"success": True, "message": msg,
                                  "added": len(valid_tracks) if tracks and isinstance(tracks, list) else 1})

    async def _api_shortcuts(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        base = (await self.get_remote_url(with_token=False)).rstrip("/")
        token = getattr(request, '_jv_controller_token', '')
        scope = getattr(request, '_jv_member_controller', None)
        t = f"?token={quote(token)}"
        if scope:
            t += f"&guild_id={scope['guild_id']}"
        return web.json_response({
            "shortcuts": [
                {"name": "Toggle Play/Pause", "url": f"{base}/api/playback/toggle{t}"},
                {"name": "Next Track", "url": f"{base}/api/playback/skip{t}"},
                {"name": "Previous Track", "url": f"{base}/api/playback/previous{t}"},
                {"name": "Skip 10s Forward", "url": f"{base}/api/playback/seek{t}&delta=10"},
                {"name": "Rewind 10s", "url": f"{base}/api/playback/seek{t}&delta=-10"},
                {"name": "Stop Playback", "url": f"{base}/api/playback/stop{t}"},
                {"name": "Shuffle Queue", "url": f"{base}/api/playback/shuffle{t}"},
            ]
        })

    async def _api_channels(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        guild = self._resolve_guild(request)
        if not guild:
            return web.json_response({"channels": []})
        channels = [
            {"id": str(c.id), "name": c.name}
            for c in guild.text_channels
            if c.permissions_for(guild.me).send_messages and c.permissions_for(guild.me).embed_links
        ]
        return web.json_response({"channels": channels})

    async def _api_lyrics(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        guild = self._resolve_guild(request)
        main = self._get_main_cog()
        track = main.current.get(guild.id) if guild else None
        if not track:
            return web.json_response({"error": "No track currently playing"}, status=404)

        from .lyrics import fetch_lyrics
        title = str(track.get("title") or track.get("name") or track.get("file_name") or "Unknown Track").strip()
        artist = str(track.get("artist") or "Juice WRLD").strip()
        data = await fetch_lyrics(title, artist, main.session)
        return web.json_response({
            "title": data.get("title"),
            "artist": data.get("artist"),
            "lyrics": data.get("lyrics"),
            "url": data.get("url"),
            "found": bool(data.get("found")),
        })

    async def _api_lyrics_send(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        data = await request.json()
        guild = self._resolve_guild(request, target_id=data.get("guild_id"))
        if not guild:
            return web.json_response({"error": "No active voice guild found"}, status=404)
        channel_id = data.get("channel_id")
        channel = None
        if channel_id is not None:
            try:
                channel = guild.get_channel(int(channel_id))
            except (ValueError, TypeError):
                pass
        if not channel:
            return web.json_response({"error": "Channel not found"}, status=404)

        main = self._get_main_cog()
        track = main.current.get(guild.id)
        if not track:
            return web.json_response({"error": "No track currently playing"}, status=400)

        from .lyrics import fetch_lyrics, build_lyrics_embeds, clean_song_title
        title = str(track.get("title") or track.get("name") or track.get("file_name") or "Unknown Track").strip()
        artist = str(track.get("artist") or "Juice WRLD").strip()
        cover_url = f"https://api.juicevault.xyz/cdn/music/covers/{track.get('id')}"

        lyrics_data = await fetch_lyrics(title, artist, main.session)
        ui = self._get_ui_cog()
        color = getattr(ui, "PANEL_COLOR", 0xFF2D55) if ui else 0xFF2D55

        embeds = build_lyrics_embeds(
            title=title,
            artist=artist,
            lyrics=lyrics_data.get("lyrics"),
            genius_url=lyrics_data.get("url"),
            cover_url=cover_url,
            color=color,
        )
        try:
            for emb in embeds:
                await channel.send(embed=emb)
            return web.json_response({"success": True, "message": f"Lyrics for '{clean_song_title(title)}' sent to #{channel.name}!"})
        except Exception as e:
            return web.json_response({"error": str(e)}, status=500)

    async def _api_soundboard(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        from .soundboard import get_soundboard_sounds
        return web.json_response({"success": True, "sounds": get_soundboard_sounds()})

    async def _api_soundboard_play(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        sound_id = request.query.get("sound_id")
        target_id = request.query.get("guild_id")
        if request.can_read_body:
            try:
                data = await request.json()
                if not sound_id:
                    sound_id = data.get("sound_id")
                if not target_id:
                    target_id = data.get("guild_id")
            except Exception:
                pass
        guild = self._resolve_guild(request, target_id=target_id)
        if not guild:
            return web.json_response({"error": "No guild found"}, status=404)
        if not sound_id:
            return web.json_response({"error": "Missing sound_id parameter"}, status=400)

        main = self._get_main_cog()
        from .soundboard import play_soundboard_in_guild
        success, msg = await play_soundboard_in_guild(main, guild.id, sound_id)
        if not success:
            return web.json_response({"error": msg}, status=400)

        self.record_action("soundboard_play", guild_id=guild.id)
        await self.broadcast_state(guild.id)
        return web.json_response({"success": True, "message": msg})

    async def _api_soundboard_stop(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        target_id = request.query.get("guild_id")
        if request.can_read_body:
            try:
                data = await request.json()
                if not target_id:
                    target_id = data.get("guild_id")
            except Exception:
                pass
        guild = self._resolve_guild(request, target_id=target_id)
        if not guild:
            return web.json_response({"error": "No guild found"}, status=404)

        main = self._get_main_cog()
        from .soundboard import stop_soundboard_in_guild
        success, msg = await stop_soundboard_in_guild(main, guild.id)
        if not success:
            return web.json_response({"error": msg}, status=400)

        self.record_action("soundboard_stop", guild_id=guild.id)
        await self.broadcast_state(guild.id)
        return web.json_response({"success": True, "message": msg})

    async def _api_stream(self, request):
        """Stream current playing audio track live to the browser with Range request support."""
        cors_headers = {
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Headers": "Range, Authorization, Content-Type",
            "Access-Control-Expose-Headers": "Content-Range, Content-Length, Accept-Ranges",
        }
        if not await self._authenticate(request):
            return web.Response(status=401, text="Unauthorized", headers=cors_headers)
        guild = self._resolve_guild(request)
        if not guild:
            return web.Response(status=404, text="No active guild", headers=cors_headers)
        main = self._get_main_cog()
        if not main:
            return web.Response(status=503, text="JuiceVault cog unavailable", headers=cors_headers)
        gid = guild.id
        current_file = None
        requested_t = str(request.query.get("t", "")).strip()
        requested_playback = str(request.query.get("p", "")).strip()

        # Check immediately and wait for the audio file to become ready
        cur_initial = getattr(main, "current", {}).get(gid)
        is_ext = cur_initial and (cur_initial.get("_external") or any(d in str(cur_initial.get("url", "")).lower() for d in ("youtube.com", "youtu.be", "soundcloud.com", "bandcamp.com")))
        max_attempts = 18 if is_ext else 12

        for attempt in range(max_attempts):
            cur = getattr(main, "current", {}).get(gid)
            cur_key = ""
            if cur:
                cur_key = str(cur.get("id") or cur.get("title") or "").strip()
            playback_id = getattr(main, "playback_ids", {}).get(gid, "")
            ready = getattr(main, "playback_ready", {}).get(gid, True)
            if not ready or (requested_playback and requested_playback != playback_id):
                await asyncio.sleep(0.2)
                continue

            # If client requested a specific track and track is currently transitioning, wait
            if requested_t and cur_key and requested_t != cur_key:
                await asyncio.sleep(0.2)
                continue

            cf = getattr(main, "current_files", {}).get(gid)
            file_key = getattr(main, "current_file_keys", {}).get(gid)
            file_session = getattr(main, "current_file_sessions", {}).get(gid, "")
            if cf and file_key == cur_key and file_session == playback_id and os.path.isfile(cf) and os.path.getsize(cf) > 1024:
                current_file = cf
                break
            if cur and cur.get("_cached_file") and os.path.isfile(cur["_cached_file"]) and os.path.getsize(cur["_cached_file"]) > 1024:
                current_file = cur["_cached_file"]
                break
            # Only use _last_played_files if NO specific track was requested and it's a late attempt
            if not requested_t and attempt >= 6:
                lf = getattr(main, "_last_played_files", {}).get(gid)
                if lf and os.path.isfile(lf) and os.path.getsize(lf) > 1024:
                    current_file = lf
                    break
            await asyncio.sleep(0.2)

        if not current_file or not os.path.isfile(current_file):
            return web.Response(status=503, text="Audio not ready", headers={**cors_headers, "Retry-After": "1"})

        ext = os.path.splitext(current_file)[1].lower()
        content_type = {
            ".mp3": "audio/mpeg",
            ".m4a": "audio/mp4",
            ".aac": "audio/aac",
            ".ogg": "audio/ogg",
            ".flac": "audio/flac",
            ".wav": "audio/wav",
            ".webm": "audio/webm",
            ".opus": "audio/opus",
        }.get(ext, "audio/mpeg")

        resp_headers = {
            "Accept-Ranges": "bytes",
            "Cache-Control": "private, no-cache",
            "Content-Type": content_type,
            **cors_headers,
        }

        return web.FileResponse(
            current_file,
            headers=resp_headers,
        )


    async def controller_url(self, guild, user):
        if await self.bot.is_owner(user):
            url = await self.get_remote_url(with_token=True)
            if guild:
                url += ('&' if '?' in url else '?') + 'guild_id=' + str(guild.id)
            return url, True
        if guild is None:
            raise ValueError('Open Remote from the player panel in your server.')
        token = await self.member_controllers.issue(guild.id, user.id, await self.config.token())
        base = (await self.get_remote_url(with_token=False)).rstrip('/')
        return f"{base}/?token={quote(token)}&guild_id={guild.id}", False

    async def send_remote_embed(self, ctx):
        if not await self.bot.is_owner(ctx.author):
            try:
                url, _ = await self.controller_url(ctx.guild, ctx.author)
                embed = discord.Embed(title='Your server music controller',
                    description=f'[Open JuiceVault Remote]({url})\n\nControls only this server. This personal link expires in 12 hours; keep it private.')
                await ctx.author.send(embed=embed)
                await ctx.send('Sent your server music controller in a DM.')
            except ValueError as error:
                await ctx.send(str(error))
            except discord.Forbidden:
                await ctx.send('I could not DM you. Use the Remote button on the music panel for a private link.')
            return
        token = await self.config.token()
        port = await self.config.port()
        host = await self.config.host()
        custom = await self.config.custom_url()
        cert_path = await self.config.ssl_cert()
        proto = "https" if cert_path else "http"
        local_ip = get_local_ip() if host in ("0.0.0.0", "") else host
        public_ip = await self.get_public_ip()

        guild_id_str = str(ctx.guild.id) if ctx.guild else ""
        guild_name_str = ctx.guild.name if ctx.guild else "Discord Server"

        query_parts = []
        if token:
            query_parts.append(f"token={quote(token)}")
        if guild_id_str:
            query_parts.append(f"guild_id={quote(guild_id_str)}")
        auth_query = f"?{'&'.join(query_parts)}" if query_parts else ""

        if custom:
            base = custom.rstrip("/")
            primary_url = f"{base}/{auth_query}" if auth_query else base
        elif public_ip:
            base = f"{proto}://{public_ip}:{port}"
            primary_url = f"{base}/{auth_query}" if auth_query else base
        else:
            base = f"{proto}://{local_ip}:{port}"
            primary_url = f"{base}/{auth_query}" if auth_query else base


        vc = ctx.guild.voice_client if ctx.guild else None
        vc_name = vc.channel.name if vc and vc.channel else "Not connected"

        lines = [
            "Control playback, queues, EQ, search, and lock screen media directly from your phone!\n",
            f"🔗 **Primary Phone Link:**\n[**Open JuiceVault Remote**]({primary_url})\n",
        ]

        embed = discord.Embed(
            title="📱 JuiceVault Mobile Web Remote",
            description="\n".join(lines),
            color=discord.Color.from_rgb(155, 89, 182),
        )
        embed.add_field(name="🏰 Server", value=f"**{guild_name_str}**", inline=True)
        embed.add_field(name="🔑 Auth Token", value=f"`{token}`", inline=True)
        embed.add_field(name="🌐 Port", value=f"`{port}`", inline=True)
        embed.add_field(name="🔊 Voice Channel", value=f"`{vc_name}`", inline=True)
        embed.add_field(
            name="🔒 Free HTTPS Options (No Cert Needed)",
            value=(
                "• **1-Click Cloudflare HTTPS (Recommended):** `4jv remote tunnel` (Instant trusted SSL, 0 config!)\n"
                "• **Direct HTTPS on Open Port:** `4jv remote https on` (Auto-generates self-signed SSL cert)\n"
                "• **Custom Domain:** `4jv remote url <url>` | **Stop Tunnel:** `4jv remote tunnel stop`"
            ),
            inline=False,
        )
        embed.set_footer(text="JuiceVault 24/7 • made by SKIZZOO (sosocial.lol/ski) • domain by Spinti (sosocial.lol/spinti)", icon_url="https://api.juicevault.xyz/favicon.ico")

        await ctx.author.send(embed=embed)

    async def _api_queue_replay_history(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        data = await request.json()
        guild = self._resolve_guild(request, target_id=data.get("guild_id"))
        if not guild:
            return web.json_response({"error": "No guild found"}, status=404)
        idx = int(data.get("index", 0))
        main = self._get_main_cog()
        ui = self._get_ui_cog()
        gid = guild.id
        raw_hist = list(reversed(getattr(main, "history", {}).get(gid, [])))
        if not raw_hist and ui:
            raw_hist = list(reversed(ui.history.get(gid, [])))
        if not (0 <= idx < len(raw_hist)):
            return web.json_response({"error": "History track not found"}, status=400)
        track = dict(raw_hist[idx])
        track["_from_history"] = True
        main.manual_queues.setdefault(gid, []).insert(0, track)
        if gid in main.skip_events:
            main.skip_events[gid].set()
        voice = guild.voice_client
        if voice and (voice.is_playing() or voice.is_paused()):
            getattr(voice, "stop_playing", voice.stop)()
        await self.broadcast_state(gid)
        return web.json_response({"success": True, "message": f"Replaying: {track.get('title', 'Track')}"})

    async def _api_user_profile(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        username = request.query.get("username", "").strip()
        if not username:
            return web.json_response({"error": "Missing username"}, status=400)
        safe_user = quote(username, safe="")
        url = f"https://api.juicevault.xyz/user/profile/{safe_user}"
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    if resp.status == 200:
                        raw = await resp.json()
                        user_obj = raw.get("data") if isinstance(raw, dict) and "data" in raw else raw
                        if not isinstance(user_obj, dict):
                            return web.json_response({"error": "Invalid profile format"}, status=502)
                        
                        avatar = user_obj.get("avatar") or ""
                        if avatar and avatar.startswith("/"):
                            avatar = f"https://api.juicevault.xyz{avatar}"
                        elif not avatar:
                            avatar = "https://api.juicevault.xyz/favicon.ico"

                        badges_raw = user_obj.get("badges", [])
                        badges = []
                        if isinstance(badges_raw, list):
                            for b in badges_raw:
                                if isinstance(b, dict):
                                    badges.append({
                                        "id": b.get("id"),
                                        "label": b.get("label") or b.get("id"),
                                        "tone": b.get("tone") or "purple",
                                        "icon": b.get("icon") or "badge"
                                    })
                                elif isinstance(b, str):
                                    badges.append({"id": b, "label": b, "tone": "purple", "icon": "badge"})

                        listening = user_obj.get("listening", {}) if isinstance(user_obj.get("listening"), dict) else {}
                        archive = listening.get("archive", {}) if isinstance(listening.get("archive"), dict) else {}
                        stats = user_obj.get("stats", {}) if isinstance(user_obj.get("stats"), dict) else {}
                        streak_data = listening.get("streak", {}) if isinstance(listening.get("streak"), dict) else {}

                        normalized = {
                            "id": user_obj.get("id"),
                            "username": user_obj.get("username", username),
                            "display_name": user_obj.get("displayName") or user_obj.get("username", username),
                            "avatar_url": avatar,
                            "bio": user_obj.get("bio", ""),
                            "is_owner": bool(user_obj.get("isOwner")),
                            "badges": badges,
                            "likes_count": stats.get("likedCount", 0),
                            "playlist_count": stats.get("playlistCount", 0),
                            "play_count": listening.get("totalListens", 0),
                            "total_seconds": listening.get("totalDuration", 0),
                            "unique_songs": listening.get("uniqueSongs", 0),
                            "completed_songs": archive.get("completedSongs", 0),
                            "total_songs": archive.get("totalSongs", 0),
                            "completion_rate": archive.get("completionRate", 0),
                            "streak": streak_data.get("current", 0),
                            "longest_streak": streak_data.get("longest", 0),
                            "created_at": user_obj.get("createdAt")
                        }
                        return web.json_response({
                            "success": True,
                            "user": normalized,
                            "data": normalized
                        })
                    return web.json_response({"error": f"User profile '{username}' not found on JuiceVault (HTTP {resp.status})"}, status=resp.status)
        except Exception as e:
            return web.json_response({"error": f"Failed fetching profile: {e}"}, status=500)

    @staticmethod
    def _account_error(error):
        status = error.status if error.status in (400, 401, 403, 404, 410, 429, 503) else 502
        return web.json_response({"ok": False, "code": "account_error", "error": str(error)}, status=status)

    @staticmethod
    def _account_response(request, session):
        response = web.json_response({"ok": True, "success": True, "user": session["user"],
                                      "token": session["accessToken"], "accessToken": session["accessToken"]})
        if session.get("refreshToken"):
            response.set_cookie("jv_refresh", session["refreshToken"], httponly=True,
                                secure=request.secure or request.headers.get("X-Forwarded-Proto") == "https",
                                samesite="Strict", path="/api/user", max_age=30 * 86400)
        response.headers["Cache-Control"] = "no-store"
        return response

    async def _api_user_likes(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        try:
            likes = await account_likes(request.headers.get("X-JuiceVault-Account-Token", ""))
            return web.json_response({"ok": True, "success": True, "likes": likes, "data": likes})
        except AccountError as error:
            return self._account_error(error)

    async def _api_user_favorite(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        try:
            data = await request.json()
        except Exception:
            return web.json_response({"error": "Invalid JSON"}, status=400)
        account_token = request.headers.get("X-JuiceVault-Account-Token", "")
        if account_token:
            track = data.get("track") if isinstance(data, dict) else None
            song_id = str((track or {}).get("id") or "") if isinstance(track, dict) else ""
            if not song_id or len(song_id) > 200 or not re.fullmatch(r"[A-Za-z0-9_-]+", song_id):
                return web.json_response({"error": "This track cannot be saved on juice.v"}, status=400)
            action_type = data.get("action")
            if action_type not in ("add", "remove"):
                return web.json_response({"error": "Choose add or remove"}, status=400)
            try:
                await account_request("DELETE" if action_type == "remove" else "POST",
                                      "/user/likes/" + quote(song_id, safe=""), account_token)
                return web.json_response({"success": True, "is_favorite": action_type == "add"})
            except AccountError as error:
                return self._account_error(error)
        username = await self._favorite_owner(request)
        if not username or username in ("null", "undefined"):
            username = "default"
        track = data.get("track")
        action_type = data.get("action", "toggle")
        if not track or not isinstance(track, dict):
            return web.json_response({"error": "Missing or invalid track"}, status=400)

        if not hasattr(self.bot, "_jv_data"):
            self.bot._jv_data = {}
        bot_favs = self.bot._jv_data.setdefault("favorites", {})
        self._user_favorites = bot_favs

        fav_list = bot_favs.setdefault(username, [])
        track_id = str(track.get("id") or track.get("songId") or "").strip()
        track_title = str(track.get("title") or track.get("name") or "").strip().lower()

        def _is_match(item):
            iid = str(item.get("id") or item.get("songId") or "").strip()
            ititle = str(item.get("title") or item.get("name") or "").strip().lower()
            if track_id and iid and iid == track_id:
                return True
            if track_title and ititle and ititle == track_title:
                return True
            return False

        existing = next((i for i, t in enumerate(fav_list) if _is_match(t)), None)
        is_fav = False
        if action_type == "remove" or (action_type == "toggle" and existing is not None):
            if existing is not None:
                fav_list.pop(existing)
            is_fav = False
        else:
            clean_track = {
                "id": track.get("id") or track.get("songId") or track_id or track_title,
                "title": track.get("title") or track.get("name") or "Untitled Track",
                "artist": track.get("artist") or "Juice WRLD",
                "length": track.get("length") or "—",
                "cover_url": track.get("cover_url") or (f"https://api.juicevault.xyz/cdn/music/covers/{track.get('id')}" if track.get("id") else "https://api.juicevault.xyz/favicon.ico"),
                "added_at": int(time.time()),
            }
            if existing is not None:
                fav_list[existing] = clean_track
            else:
                fav_list.insert(0, clean_track)
            is_fav = True

        del fav_list[500:]

        self._stats_dirty = True
        try:
            await self.config.favorites.set(bot_favs)
        except Exception as err:
            print(f"[JuiceVault Web Remote] Error persisting favorites: {err}")

        return web.json_response({
            "success": True,
            "is_favorite": is_fav,
            "total_favorites": len(fav_list),
            "favorites": fav_list[:150]
        })

    async def _api_user_get_favorites(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        if request.headers.get("X-JuiceVault-Account-Token"):
            return await self._api_user_likes(request)
        username = await self._favorite_owner(request)
        if not username or username in ("null", "undefined"):
            username = "default"

        if not hasattr(self.bot, "_jv_data"):
            self.bot._jv_data = {}
        bot_favs = self.bot._jv_data.setdefault("favorites", {})
        if not bot_favs and hasattr(self, "config"):
            try:
                cfg_favs = await self.config.favorites()
                if cfg_favs:
                    bot_favs.update(cfg_favs)
            except Exception:
                pass

        fav_list = bot_favs.get(username, [])

        return web.json_response({
            "success": True,
            "username": username,
            "total_favorites": len(fav_list),
            "favorites": fav_list[:200],
            "likes": fav_list[:200],
            "data": fav_list[:200]
        })

    async def _garmin_link_command(self, request, code):
        prefix = None
        getter = getattr(self.bot, "get_valid_prefixes", None)
        if getter:
            try:
                prefixes = await getter(self._resolve_guild(request))
                valid = [value for value in prefixes if isinstance(value, str) and len(value) <= 64
                         and "\n" not in value and "\r" not in value]
                prefix = next((value for value in valid if not value.startswith("<@")), valid[0] if valid else None)
            except Exception:
                pass
        return {"command": f"{prefix if prefix is not None else '[p]'}jv linkaccount {code}",
                "prefix_required": prefix is None}

    async def _api_garmin_link(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        token = request.headers.get("X-JuiceVault-Account-Token", "")
        try:
            if request.method == "GET":
                ids = await self.account_bridge.status(token)
                members = []
                for uid in ids:
                    member = self.bot.get_user(int(uid)) if uid.isdigit() else None
                    members.append({"id": uid, "name": str(member) if member else uid})
                return web.json_response({"ok": True, "members": members})
            data = await request.json()
            if not isinstance(data, dict):
                raise ValueError()
            if data.get("disconnect"):
                await self.account_bridge.unlink_account(token)
                return web.json_response({"ok": True})
            code = await self.account_bridge.begin(token, request.cookies.get("jv_refresh", ""))
            return web.json_response({"ok": True, "code": code, "expires_in": 300,
                                      **await self._garmin_link_command(request, code)})
        except AccountError as error:
            return self._account_error(error)
        except (ValueError, TypeError):
            return web.json_response({"error": "Invalid link request"}, status=400)

    async def _api_user_auth(self, request):
        try:
            data = await request.json()
            if not isinstance(data, dict):
                raise ValueError()
        except (ValueError, TypeError):
            return web.json_response({"error": "Invalid JSON"}, status=400)
        # Bound public sign-in attempts without using attacker-supplied forwarding
        # headers as rate-limit identities. Handoff polling has a separate budget.
        for field, limit in (("login", 320), ("username", 320), ("password", 4096),
                             ("verifier", 43), ("token", 16384)):
            if field in data and (not isinstance(data[field], str) or len(data[field]) > limit):
                return web.json_response({"error": "Invalid sign-in request"}, status=400)
        now = time.monotonic()
        attempts = self._account_auth_attempts
        for key, entry in list(attempts.items()):
            if now - entry[0] >= 60:
                attempts.pop(key, None)
        password_login = not any(data.get(key) for key in ("refresh", "verifier", "token"))
        key = (request.remote or "local", "password" if password_login else "session")
        started, count = attempts.get(key, (now, 0))
        if count >= (10 if password_login else 90) or (key not in attempts and len(attempts) >= 4096):
            return web.json_response({"error": "Too many sign-in attempts. Try again in a minute."},
                                     status=429, headers={"Retry-After": "60"})
        attempts[key] = (started, count + 1)
        try:
            if data.get("refresh"):
                session = await self.account_bridge.refresh(request.cookies.get("jv_refresh", ""))
            elif data.get("verifier"):
                verifier = data["verifier"]
                if not isinstance(verifier, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", verifier):
                    return web.json_response({"error": "Invalid sign-in request"}, status=400)
                payload = await account_request("POST", "/user/auth/handoff", body={"verifier": verifier})
                tokens = payload.get("data") or {}
                if not tokens.get("accessToken"):
                    return web.json_response({"ok": True, "pending": True}, status=202)
                session = await verified_tokens(tokens)
            elif data.get("token"):
                token = str(data["token"])
                session = {"accessToken": token, "user": await account_user(token),
                           "refreshToken": request.cookies.get("jv_refresh", "")}
            else:
                login = str(data.get("login") or data.get("username") or "").strip()
                password = data.get("password")
                if not login or not isinstance(password, str) or not password:
                    return web.json_response({"error": "Login and password required"}, status=400)
                session = await account_login(login, password)
            self.account_bridge.remember(session, new_session=not data.get("refresh") and not data.get("token"))
            return self._account_response(request, session)
        except AccountError as error:
            return self._account_error(error)

    async def _api_user_logout(self, request):
        try:
            await self.account_bridge.revoke(request.headers.get("X-JuiceVault-Account-Token", ""),
                                             request.cookies.get("jv_refresh", ""))
        except AccountError:
            pass
        response = web.json_response({"ok": True})
        response.del_cookie("jv_refresh", path="/api/user")
        return response

    async def _api_user_playlists(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        token = request.headers.get("X-JuiceVault-Account-Token", "")
        if not token:
            return web.json_response({"error": "Sign in to juice.v first"}, status=401)
        try:
            payload = await account_request("GET", "/user/playlists", token)
            playlists, seen = [], set()
            for item in (payload.get("data") or []) + (payload.get("collaborated") or []):
                playlist_id = str(item.get("_id") or item.get("id") or "")
                if not playlist_id or playlist_id in seen:
                    continue
                seen.add(playlist_id)
                playlists.append({"id": playlist_id, "name": item.get("name") or "Playlist",
                                  "songCount": item.get("songCount", len(item.get("songs") or []))})
            result = {"ok": True, "playlists": playlists}
            if request.query.get("include_likes") != "false":
                result["likes"] = await account_likes(token)
            return web.json_response(result, headers={"Cache-Control": "no-store"})
        except AccountError as error:
            return self._account_error(error)

    async def _api_user_playlist(self, request):
        if not await self._authenticate(request):
            return web.json_response({"error": "Unauthorized"}, status=401)
        try:
            songs = await account_playlist(request.headers.get("X-JuiceVault-Account-Token", ""),
                                           request.query.get("id", ""))
            return web.json_response({"ok": True, "songs": songs})
        except AccountError as error:
            return self._account_error(error)



def patch_web_remote(JuiceVault, JuiceVaultUI):
    """Integrate Web Remote lifecycle, Discord panel button, and state broadcasting."""

    original_init = JuiceVault.__init__
    original_cog_load = JuiceVault.cog_load
    original_cog_unload = JuiceVault.cog_unload

    def jv_init(self, bot):
        original_init(self, bot)
        self.web_remote = JuiceVaultWebRemote(bot)

    async def jv_cog_load(self):
        await original_cog_load(self)
        await self.web_remote.initialize()

    async def jv_cog_unload(self):
        if hasattr(self, "web_remote") and self.web_remote:
            # Kill tunnel process and wipe URL from config so a stale link
            # is never shown after a reload/restart.
            await self.web_remote.stop_cloudflare_tunnel()
            await self.web_remote.stop_server()
        await original_cog_unload(self)

    JuiceVault.__init__ = jv_init
    JuiceVault.cog_load = jv_load = jv_cog_load
    JuiceVault.cog_unload = jv_cog_unload

    # 3. Add ephemeral '📱 Remote' button callback to JuiceVaultPanelView
    async def _remote_button_callback(self, interaction: discord.Interaction):
        guild = getattr(interaction, 'guild', None)
        if not guild or guild.id != self.guild_id:
            await interaction.response.send_message('Open Remote from the player panel in your server.', ephemeral=True)
            return
        cog = self.panel.bot.get_cog("JuiceVault")
        if not cog or not getattr(cog, 'web_remote', None):
            await interaction.response.send_message('Web Remote is not available.', ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            url, owner = await cog.web_remote.controller_url(guild, interaction.user)
        except ValueError as error:
            await interaction.followup.send(str(error), ephemeral=True)
            return
        embed = discord.Embed(title='JuiceVault music controller',
            description=f'[Open JuiceVault Remote]({url})', color=self.panel.PANEL_COLOR)
        embed.add_field(name='Access', value='All bot servers (owner)' if owner else f'{guild.name} only · expires in 12 hours', inline=False)
        embed.set_footer(text='This link is private. Reopen Remote in Discord if it expires.')
        await interaction.followup.send(embed=embed, ephemeral=True)

    JuiceVaultPanelView._remote = _remote_button_callback

    # Hook button into eq_ui_patch's final_init
    original_panel_init = JuiceVaultPanelView.__init__

    def patched_panel_init(self, panel, guild_id):
        original_panel_init(self, panel, guild_id)
        # Check if remote button already added
        has_remote = any(getattr(item, "custom_id", "") == f"juicevault:remote:{guild_id}" for item in self.children)
        if not has_remote:
            remote_btn = discord.ui.Button(
                label="📱 Remote",
                style=discord.ButtonStyle.secondary,
                custom_id=f"juicevault:remote:{guild_id}",
                row=3,
            )
            remote_btn.callback = self._remote
            self.add_item(remote_btn)

    JuiceVaultPanelView.__init__ = patched_panel_init

    # 4. Broadcast state updates whenever the Discord UI panel updates
    original_update_panel = JuiceVaultUI.update_panel

    async def broadcast_on_panel_update(self, guild_id):
        await original_update_panel(self, guild_id)
        main = self.bot.get_cog("JuiceVault")
        if main and hasattr(main, "web_remote"):
            asyncio.create_task(main.web_remote.broadcast_state(guild_id))

    JuiceVaultUI.update_panel = broadcast_on_panel_update
