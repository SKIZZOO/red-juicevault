from .network_safety import validate_external_url, MAX_MEDIA_BYTES, MEDIA_TIMEOUT_SECONDS
import asyncio
import json
import os
import re
import shutil
import tempfile
import time
import urllib.parse
import urllib.request

import discord

from .juicevault import JuiceVault
from .juicevault_ui import JuiceVaultPanelView, JuiceVaultUI

try:
    import yt_dlp
except ImportError:
    yt_dlp = None


class _SilentYTDLPLogger:
    def debug(self, msg): pass
    def info(self, msg): pass
    def warning(self, msg): pass
    def error(self, msg): pass


def _find_youtube_cookiefile():
    """Look for an available cookies.txt file in common locations."""
    env_path = os.environ.get("YOUTUBE_COOKIES_PATH") or os.environ.get("YTDLP_COOKIES_PATH")
    if env_path and os.path.isfile(env_path) and os.path.getsize(env_path) > 10:
        return env_path

    candidates = (
        "cookies.txt",
        "youtube_cookies.txt",
        "yt_cookies.txt",
        "youtube.com_cookies.txt",
        "cookies.txt.txt",
    )
    dirs = [
        os.path.dirname(__file__),
        os.path.abspath("."),
        os.path.expanduser("~"),
        os.path.join(os.path.dirname(__file__), ".."),
    ]
    try:
        from redbot.core.data_manager import cog_data_path
        data_dir = str(cog_data_path(raw_name="JuiceVault"))
        if data_dir and data_dir not in dirs:
            dirs.insert(0, data_dir)
    except Exception:
        pass

    for d in dirs:
        if not d or not os.path.isdir(d):
            continue
        for fname in candidates:
            p = os.path.join(d, fname)
            if os.path.isfile(p) and os.path.getsize(p) > 10:
                return p
    return None


def _get_available_cookie_browsers():
    """Identify installed browsers that can safely export cookies without DPAPI crashes or missing db logs."""
    available = []
    appdata = os.environ.get("APPDATA", "")
    localappdata = os.environ.get("LOCALAPPDATA", "")

    # Firefox: Plain SQLite without DPAPI App-Bound encryption
    if appdata and os.path.isdir(os.path.join(appdata, "Mozilla", "Firefox", "Profiles")):
        available.append("firefox")
    elif os.path.isdir(os.path.expanduser("~/.mozilla/firefox")):
        available.append("firefox")

    # Brave: If profile directory exists
    if localappdata and os.path.isdir(os.path.join(localappdata, "BraveSoftware", "Brave-Browser", "User Data")):
        available.append("brave")
    elif os.path.isdir(os.path.expanduser("~/.config/BraveSoftware")):
        available.append("brave")

    if os.name != "nt":
        if os.path.isdir(os.path.expanduser("~/.config/google-chrome")):
            available.append("chrome")
        if os.path.isdir(os.path.expanduser("~/.config/chromium")):
            available.append("chromium")

    return available


def _resolve_youtube_title_oembed(url):
    """Resolve video title and artist via YouTube oEmbed API without bot checks or cookies."""
    try:
        req = urllib.request.Request(
            f"https://www.youtube.com/oembed?url={urllib.parse.quote(url, safe=':/?=')}&format=json",
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/140.0 Safari/537.36"}
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            title = data.get("title", "")
            author = data.get("author_name", "")
            if author and author.lower() not in title.lower():
                return f"{author} - {title}"
            return title or ""
    except Exception:
        return ""


SOURCE_SEARCHES = (
    ("YouTube", "ytsearch5:{query}"),
    ("SoundCloud", "scsearch5:{query}"),
    ("Bandcamp", "bcsearch5:{query}"),
)


def _source_name(info, fallback="Web"):
    key = str(info.get("extractor_key") or info.get("extractor") or "").casefold()
    if "youtube" in key:
        return "YouTube"
    if "soundcloud" in key:
        return "SoundCloud"
    if "bandcamp" in key:
        return "Bandcamp"
    return str(info.get("extractor") or fallback)


def _format_seconds(seconds):
    if not seconds or not isinstance(seconds, (int, float)):
        return "—"
    s = int(seconds)
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _parse_entry(entry, default_source="Web", info_context=None):
    if not isinstance(entry, dict):
        return None
    info_context = info_context or {}
    source = _source_name(entry, default_source)
    entry_id = str(entry.get("id") or "")

    url = (
        entry.get("webpage_url")
        or entry.get("original_url")
        or entry.get("permalink_url")
    )
    if not url:
        raw_url = entry.get("url")
        if raw_url and str(raw_url).startswith("http"):
            url = str(raw_url)

    if not url and entry_id:
        if "youtube" in source.casefold() or "youtu" in str(info_context.get("webpage_url", "")).casefold():
            url = f"https://www.youtube.com/watch?v={entry_id}"
        elif "soundcloud" in source.casefold():
            url = str(entry.get("url") or entry_id)
        else:
            url = f"https://www.youtube.com/watch?v={entry_id}"
    elif not url and entry.get("url"):
        val = str(entry.get("url"))
        if not val.startswith("http"):
            url = f"https://www.youtube.com/watch?v={val}"
        else:
            url = val

    if not entry_id and url:
        m = re.search(r"[?&]v=([a-zA-Z0-9_-]{11})", url) or re.search(r"youtu\.be/([a-zA-Z0-9_-]{11})", url)
        if m:
            entry_id = m.group(1)

    title = str(entry.get("title") or entry.get("fulltitle") or "Unknown Track").strip()
    artist = str(
        entry.get("artist")
        or entry.get("uploader")
        or entry.get("channel")
        or info_context.get("uploader")
        or info_context.get("channel")
        or "Unknown artist"
    ).strip()

    dur = entry.get("duration_string") or _format_seconds(entry.get("duration"))
    thumb = entry.get("thumbnail")
    if not thumb and isinstance(entry.get("thumbnails"), list) and entry["thumbnails"]:
        last_t = entry["thumbnails"][-1]
        if isinstance(last_t, dict):
            thumb = last_t.get("url")
    if not thumb and entry_id and ("youtube" in source.casefold() or "web" in source.casefold()):
        thumb = f"https://i.ytimg.com/vi/{entry_id}/hqdefault.jpg"

    track_id = f"external:{entry_id or abs(hash(url or title))}"
    return {
        "id": track_id,
        "title": title,
        "artist": artist,
        "length": dur or "—",
        "file_name": f"external-{entry_id or 'track'}.webm",
        "url": url,
        "cover_url": thumb,
        "_external": True,
        "_source": source,
        "_webpage_url": url,
        "_query": info_context.get("_original_query") or title,
        "_search_title": title,
        "_search_artist": artist,
    }


def _extract_search(query, skip_sources=(), max_playlist_items=250):
    if yt_dlp is None:
        raise RuntimeError("yt-dlp is not installed")

    query = str(query or "").strip()
    if not query.startswith(("http://", "https://")):
        if re.match(r"^(?:www\.|[a-zA-Z0-9-]+\.(?:com|org|net|be|app|fm|io|co|xyz)/)", query):
            query = f"https://{query}"

    is_url = query.startswith(("http://", "https://"))
    if is_url:
        validate_external_url(query)

    # Canonicalize YouTube playlist URLs so yt-dlp uses YoutubeTab extractor
    target_query = query
    is_youtube = ("youtube.com" in query.lower() or "youtu.be" in query.lower())
    if is_url and is_youtube and "list=" in query:
        try:
            parsed_u = urllib.parse.urlparse(query)
            qs = urllib.parse.parse_qs(parsed_u.query)
            list_ids = qs.get("list")
            if list_ids and list_ids[0]:
                list_id = list_ids[0]
                target_query = f"https://www.youtube.com/playlist?list={list_id}"
        except Exception:
            pass

    is_playlist_candidate = is_url and any(
        token in target_query.lower()
        for token in ("list=", "/playlist", "/sets/", "/album/", "/albums/")
    )

    cookiefile = _find_youtube_cookiefile()
    opts = {
        "allowed_extractors": ["youtube.*", "soundcloud.*", "bandcamp.*"],
        "socket_timeout": 15,
        "retries": 2,
        "extractor_retries": 2,
        "quiet": True,
        "no_warnings": True,
        "logger": _SilentYTDLPLogger(),
        "skip_download": True,
        "noplaylist": not is_playlist_candidate,
        "extract_flat": True,
        "ignoreerrors": True,
        "default_search": "auto",
        "extractor_args": {
            "youtube": {
                "player_client": ["web", "mweb", "ios", "android_music"],
            } if cookiefile else {
                "player_client": ["android_music", "android", "ios", "mweb"],
            }
        },
        "http_headers": {
            "Accept-Language": "en-US,en;q=0.9",
        },
    }
    if cookiefile:
        opts["cookiefile"] = cookiefile
    skipped = {str(item).casefold() for item in skip_sources}

    if is_url:
        targets = [("Web", target_query)]
        if target_query != query:
            targets.append(("Web (Direct)", query))
    else:
        targets = [
            ("YouTube", "ytsearch5:{query}"),
            ("SoundCloud", "scsearch5:{query}"),
            ("Bandcamp", "bcsearch5:{query}"),
        ]

    for source, target in targets:
        if source.casefold() in skipped:
            continue
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(target.format(query=query), download=False)
            if not info or not isinstance(info, dict):
                continue

            raw_entries = info.get("entries")
            if raw_entries is not None:
                if not isinstance(raw_entries, list):
                    try:
                        raw_entries = list(raw_entries)
                    except Exception:
                        raw_entries = []
                raw_entries = [e for e in raw_entries if e and isinstance(e, dict)]

            # Check if this should be treated as an external playlist
            is_playlist = (
                is_playlist_candidate
                or info.get("_type") == "playlist"
                or (raw_entries and len(raw_entries) > 1 and is_url)
            )

            if is_playlist and raw_entries:
                parsed_entries = []
                pl_source = _source_name(info, source)
                for entry in raw_entries:
                    parsed = _parse_entry(entry, default_source=pl_source, info_context=info)
                    if parsed:
                        parsed_entries.append(parsed)
                        if len(parsed_entries) >= max_playlist_items:
                            break

                if parsed_entries:
                    pl_title = str(info.get("title") or "Online Playlist").strip()
                    pl_uploader = str(
                        info.get("uploader")
                        or info.get("channel")
                        or info.get("artist")
                        or pl_source
                    ).strip()
                    return {
                        "_is_playlist": True,
                        "title": pl_title,
                        "artist": pl_uploader,
                        "uploader": pl_uploader,
                        "_source": pl_source,
                        "entries": parsed_entries,
                        "count": len(parsed_entries),
                        "webpage_url": info.get("webpage_url") or query,
                    }

            # Single track from URL or search query with multiple results
            if raw_entries:
                parsed_list = []
                for entry in raw_entries:
                    p = _parse_entry(entry, default_source=source, info_context=info)
                    if p:
                        parsed_list.append(p)
                if parsed_list:
                    first = parsed_list[0]
                    first["_search_results"] = parsed_list
                    return first

            # Direct single info without entries
            single = _parse_entry(info, default_source=source, info_context=info)
            if single:
                single["_search_results"] = [single]
                return single

        except Exception:
            continue

    raise RuntimeError("No result found on YouTube, SoundCloud, Bandcamp, or the supplied URL.")


def _clean_track_query(info):
    title = str(info.get("title") or info.get("fulltitle") or "").strip()
    artist = str(info.get("artist") or info.get("uploader") or info.get("channel") or "").strip()
    if artist.lower() in ("unknown artist", "unknown", "none", "", "web", "youtube", "soundcloud"):
        artist = ""

    # Remove brackets / parentheses with official video, music video, etc.
    clean_title = re.sub(
        r"\s*[\(\[](?:official\s*(?:video|music\s*video|audio|visualizer|lyric\s*video|track)|video\s*clip|lyrics?|4k|hd|hq|explicit|prod\.?[^\)\]]*)[\)\]]",
        "",
        title,
        flags=re.IGNORECASE,
    ).strip()
    if not clean_title:
        clean_title = title

    if artist and artist.lower() not in clean_title.lower():
        return f"{artist} - {clean_title}"
    return clean_title


def _download_with_ytdlp(url, tempdir):
    validate_external_url(url)
    deadline = time.monotonic() + MEDIA_TIMEOUT_SECONDS

    def check_budget(progress=None):
        if time.monotonic() >= deadline:
            raise RuntimeError("External audio download timed out")
        downloaded = (progress or {}).get("downloaded_bytes") or 0
        disk_bytes = sum(os.path.getsize(os.path.join(tempdir, name))
                         for name in os.listdir(tempdir)
                         if os.path.isfile(os.path.join(tempdir, name)))
        if max(downloaded, disk_bytes) > MAX_MEDIA_BYTES:
            raise RuntimeError("External audio exceeds the 128 MiB limit")

    outtmpl = os.path.join(tempdir, "%(id)s.%(ext)s")
    base = {
        "allowed_extractors": ["youtube.*", "soundcloud.*", "bandcamp.*"],
        "quiet": True,
        "no_warnings": True,
        "logger": _SilentYTDLPLogger(),
        "noplaylist": True,
        "format": "bestaudio/best",
        "outtmpl": outtmpl,
        "restrictfilenames": True,
        "max_filesize": MAX_MEDIA_BYTES,
        "progress_hooks": [check_budget],
        "socket_timeout": 15,
        "retries": 2,
        "fragment_retries": 2,
        "hls_prefer_native": True,
        "enable_file_urls": False,
        "overwrites": True,
        "http_headers": {
            "Accept-Language": "en-US,en;q=0.9",
        },
    }

    attempts = []
    cookiefile = _find_youtube_cookiefile()

    # 1. Cookie file has highest priority (official Netscape cookies format)
    if cookiefile:
        attempts.append({
            **base,
            "cookiefile": cookiefile,
            "extractor_args": {
                "youtube": {
                    "player_client": ["web", "mweb"],
                }
            },
        })
        attempts.append({
            **base,
            "cookiefile": cookiefile,
            "extractor_args": {
                "youtube": {
                    "player_client": ["android_music", "web"],
                }
            },
        })
        attempts.append({
            **base,
            "cookiefile": cookiefile,
        })

    # 2. Modern mobile streaming clients that bypass YouTube desktop bot checks without sign-in
    attempts.extend([
        {
            **base,
            "extractor_args": {
                "youtube": {
                    "player_client": ["android_music", "android", "ios", "mweb"],
                }
            },
        },
        {
            **base,
            "extractor_args": {
                "youtube": {
                    "player_client": ["ios", "android_music"],
                }
            },
        },
        {
            **base,
            "extractor_args": {
                "youtube": {
                    "player_client": ["mweb", "web_safari"],
                }
            },
        },
        {
            **base,
            "extractor_args": {
                "youtube": {
                    "player_client": ["android", "ios"],
                }
            },
        },
    ])

    # 3. Available browser cookies with silent logger to prevent missing db and DPAPI error spam
    for browser in _get_available_cookie_browsers():
        attempts.append({
            **base,
            "logger": _SilentYTDLPLogger(),
            "cookiesfrombrowser": (browser, None, None, None),
            "extractor_args": {
                "youtube": {
                    "player_client": ["web", "mweb", "ios"],
                }
            },
        })

    attempts.append(base)

    last_error = None
    for opts in attempts:
        check_budget()
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                downloaded = ydl.extract_info(url, download=True)
                prepared = ydl.prepare_filename(downloaded)
            check_budget()
            if os.path.isfile(prepared):
                return prepared
            files = [os.path.join(tempdir, name) for name in os.listdir(tempdir)]
            files = [path for path in files if os.path.isfile(path) and not path.endswith(".part")]
            if files:
                return files[0]
            last_error = RuntimeError("yt-dlp finished without producing an audio file")
        except Exception as exc:
            last_error = exc

    raise last_error or RuntimeError("External download failed")


def _download_external(info):
    if yt_dlp is None:
        raise RuntimeError("yt-dlp is not installed")
    url = info.get("webpage_url") or info.get("original_url") or info.get("url")
    if not url:
        raise RuntimeError("The selected source did not provide a playable URL")

    tempdir = tempfile.mkdtemp(prefix="juicevault-external-")
    try:
        try:
            return _download_with_ytdlp(url, tempdir)
        except Exception as first_error:
            # Check if this came from YouTube or an age-gated URL
            source = str(info.get("_source") or "").casefold()
            clean_query = _clean_track_query(info)
            is_youtube = ("youtube" in source or "youtu.be" in url or "youtube.com" in url)

            if is_youtube:
                if not clean_query or clean_query.startswith("http"):
                    clean_query = _resolve_youtube_title_oembed(url) or clean_query

                # 1. Try YouTube official audio/topic track (never age-restricted or bot-checked)
                if clean_query:
                    try:
                        topic_query = f"{clean_query} audio"
                        topic_info = _extract_search(topic_query)
                        topic_url = topic_info.get("webpage_url") or topic_info.get("original_url") or topic_info.get("url")
                        if topic_url and topic_url != url:
                            path = _download_with_ytdlp(topic_url, tempdir)
                            info["_source"] = "YouTube (Audio)"
                            info["_webpage_url"] = topic_url
                            info["url"] = topic_url
                            return path
                    except Exception as topic_err:
                        pass

                # 2. Try SoundCloud / Bandcamp fallback with clean search terms (never pass YouTube URL!)
                if clean_query:
                    try:
                        fallback = _extract_search(clean_query, skip_sources=("YouTube",))
                        fallback_url = fallback.get("webpage_url") or fallback.get("original_url") or fallback.get("url")
                        if fallback_url:
                            path = _download_with_ytdlp(fallback_url, tempdir)
                            info["_source"] = _source_name(fallback, "Web")
                            info["_webpage_url"] = fallback_url
                            info["url"] = fallback_url
                            return path
                    except Exception as sc_err:
                        pass

            raise first_error
    except Exception:
        shutil.rmtree(tempdir, ignore_errors=True)
        raise


async def _open_search(self, interaction):
    await interaction.response.send_message(
        "Choose where you want to search:",
        view=JuiceVaultSearchModeView(self.panel, self.guild_id),
        ephemeral=True,
    )


class JuiceVaultSearchModeView(discord.ui.View):
    def __init__(self, panel, guild_id):
        super().__init__(timeout=120)
        self.panel = panel
        self.guild_id = guild_id

        vault = discord.ui.Button(
            label="JuiceVault Search",
            emoji="🎵",
            style=discord.ButtonStyle.primary,
            custom_id=f"juicevault:search_mode_vault:{guild_id}",
        )
        external = discord.ui.Button(
            label="External Search",
            emoji="🌐",
            style=discord.ButtonStyle.secondary,
            custom_id=f"juicevault:search_mode_external:{guild_id}",
        )
        vault.callback = self._vault
        external.callback = self._external
        self.add_item(vault)
        self.add_item(external)

    async def _vault(self, interaction):
        from .ui_patch import JuiceVaultSearchModal
        await interaction.response.send_modal(JuiceVaultSearchModal(self.panel, self.guild_id))

    async def _external(self, interaction):
        if yt_dlp is None:
            await interaction.response.send_message(
                "External Search is unavailable because **yt-dlp** is not installed.",
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(JuiceVaultOtherSearchModal(self.panel, self.guild_id))


class JuiceVaultOtherSearchModal(discord.ui.Modal, title="Search Music Online"):
    query = discord.ui.TextInput(
        label="Song name or Playlist URL",
        placeholder="Artist + song title, or YouTube/SoundCloud playlist URL…",
        min_length=1,
        max_length=400,
        required=True,
    )

    def __init__(self, panel, guild_id):
        super().__init__(timeout=120)
        self.panel = panel
        self.guild_id = guild_id

    async def on_submit(self, interaction):
        cog = self.panel.bot.get_cog("JuiceVault")
        if cog is None:
            await interaction.response.send_message("JuiceVault is not loaded.", ephemeral=True)
            return
        if self.guild_id not in cog.tasks:
            await interaction.response.send_message("The player is not running. Use `4jv start` first.", ephemeral=True)
            return
        query = str(self.query.value).strip()
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            info = await asyncio.to_thread(_extract_search, query)
            if info.get("_is_playlist"):
                entries = info.get("entries") or []
                if not entries:
                    await interaction.followup.send("No playable tracks found in this playlist.", ephemeral=True)
                    return
                queue = cog.manual_queues.setdefault(self.guild_id, [])
                queue.extend(entries)

                pl_title = str(info.get("title") or "Playlist").strip()
                pl_uploader = str(info.get("uploader") or info.get("artist") or "Online").strip()
                source = str(info.get("_source") or "Online").strip()
                count = len(entries)

                embed = discord.Embed(
                    title="External Playlist • Queued",
                    description=(
                        f"**{pl_title}**\n*{pl_uploader}*\n\n"
                        f"**Source:** `{source}`\n"
                        f"**Tracks Added:** `{count}`\n"
                        "**Position:** `Requested Queue`\n\n"
                        "Each track will be streamed/downloaded when it reaches playback."
                    ),
                    color=self.panel.PANEL_COLOR,
                )
                if entries[0].get("cover_url"):
                    embed.set_thumbnail(url=entries[0]["cover_url"])

                await interaction.followup.send(embed=embed, ephemeral=True)
                await self.panel.update_panel(self.guild_id)
                return

            title = str(info.get("title") or info.get("fulltitle") or query).strip()
            artist = str(info.get("artist") or info.get("uploader") or info.get("channel") or "Unknown artist").strip()
            source = str(info.get("_source") or _source_name(info)).strip()
            url = info.get("webpage_url") or info.get("original_url") or info.get("url")
            dur = info.get("length") or info.get("duration_string") or _format_seconds(info.get("duration")) or "—"
            track = {
                "id": f"external:{info.get('id') or abs(hash(query))}",
                "title": title,
                "artist": artist,
                "length": dur,
                "file_name": f"external-{info.get('id') or 'track'}.webm",
                "url": url,
                "_external": True,
                "_source": source,
                "_webpage_url": url,
                "_query": query,
            }
            if info.get("cover_url"):
                track["cover_url"] = info["cover_url"]
            cog.manual_queues.setdefault(self.guild_id, []).append(track)
            embed = discord.Embed(
                title="External Search • Queued",
                description=(
                    f"**{title}**\n*{artist}*\n\n"
                    f"**Source:** `{source}`\n"
                    "**Position:** `Requested Queue`\n\n"
                    "The track will be downloaded when it reaches playback."
                ),
                color=self.panel.PANEL_COLOR,
            )
            if info.get("cover_url"):
                embed.set_thumbnail(url=info["cover_url"])
            await interaction.followup.send(embed=embed, ephemeral=True)
            await self.panel.update_panel(self.guild_id)
        except Exception as exc:
            await interaction.followup.send(
                f"Online search failed: `{type(exc).__name__}: {exc}`",
                ephemeral=True,
            )


def patch_external_search():
    JuiceVaultPanelView._search = _open_search

    original_download = JuiceVault._download_track
    original_remove = JuiceVault._remove_file

    async def download_track(self, track):
        cached = track.get("_cached_file")
        if cached and os.path.isfile(cached) and os.path.getsize(cached) > 1024:
            return cached
        if track.get("_external"):
            return await asyncio.to_thread(_download_external, track)
        return await original_download(self, track)

    @staticmethod
    def remove_file(path):
        if not path:
            return
        if "juicevault_soundboard" in path or "juicevault_vip" in path or "juicevault_skizzoo" in path:
            return
        parent = os.path.dirname(path)
        try:
            original_remove(path)
        finally:
            if os.path.basename(parent).startswith("juicevault-external-"):
                shutil.rmtree(parent, ignore_errors=True)

    JuiceVault._download_track = download_track
    JuiceVault._remove_file = remove_file

    # Keep VOICE directly under the Now Playing / PLAYING section.
    original_make_embed = JuiceVaultUI._make_embed

    async def make_embed_with_voice_under_playing(self, guild_id):
        embed = await original_make_embed(self, guild_id)
        for index, field in enumerate(list(embed.fields)):
            if field.name == "🔊 VOICE":
                name, value, inline = field.name, field.value, field.inline
                embed.remove_field(index)
                embed.insert_field_at(0, name=name, value=value, inline=inline)
                break
        return embed

    JuiceVaultUI._make_embed = make_embed_with_voice_under_playing
