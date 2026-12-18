# Red JuiceVault

<p align="center">
  <img src="juicevault/assets/icon-512.png" alt="JuiceVault Logo" width="96" height="96" />
</p>

<p align="center">
  <strong>High-Performance 24/7 Music Streaming Engine, Garmin Voice AI Assistant, and Progressive Web Remote for Red-DiscordBot</strong>
</p>

<p align="center">
  <a href="https://github.com/Cog-Creators/Red-DiscordBot"><img src="https://img.shields.io/badge/Red--DiscordBot-V3-crimson.svg?style=flat-square" alt="Red-DiscordBot"></a>
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/Python-3.9+-3776AB.svg?style=flat-square&logo=python&logoColor=white" alt="Python 3.9+"></a>
  <a href="https://discordpy.readthedocs.io/"><img src="https://img.shields.io/badge/discord.py-2.0+-5865F2.svg?style=flat-square&logo=discord&logoColor=white" alt="discord.py"></a>
  <a href="https://www.cloudflare.com/"><img src="https://img.shields.io/badge/Cloudflare-Zero--Trust-F38020.svg?style=flat-square&logo=cloudflare&logoColor=white" alt="Cloudflare Tunnel"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-22c55e.svg?style=flat-square" alt="License: MIT"></a>
  <a href="https://sosocial.lol/ski"><img src="https://img.shields.io/badge/Author-SKIZZOO-a855f7.svg?style=flat-square" alt="Author: SKIZZOO"></a>
  <a href="https://sosocial.lol/spinti"><img src="https://img.shields.io/badge/Domain-Spinti-38bdf8.svg?style=flat-square" alt="Domain: Spinti"></a>
</p>

---

## Overview

Red JuiceVault is an enterprise-grade music streaming cog and ecosystem built for **Red-DiscordBot (V3)**. Designed for lossless 24/7 archive playback, interactive voice channel entertainment, and seamless remote management, JuiceVault integrates continuous speech recognition, real-time digital signal processing (DSP), zero-latency local caching, and an installable Progressive Web App (PWA) remote controller.

Whether streaming from the 3,720+ track unreleased Juice WRLD catalog, queuing YouTube playlists, triggering viral soundboard pads over active playback, or commanding the bot hands-free via Discord voice, JuiceVault delivers studio-grade acoustics and edge-protected network stability.

---

## Web Remote Showcase

These are browser screenshots of the current application, captured with demo queue data and custom placeholder artwork. They show the real interface; they are not concept renders or live Discord sessions.

### Desktop remote
Control playback, browse the queue, and manage requests from the same page.

![Desktop remote](docs/remote-desktop.jpg)

### Pick a song from your playlists
Open Library, choose a playlist, and use **Play** for an individual song or **+ Queue** to keep the current song playing. The open playlist checks juice.v every five seconds while this page is visible, and refreshes when you return to the page. Large lists show 100 songs at a time and can be filtered by song or artist.

![Individual playlist songs](docs/playlist-songs.jpg)

### Optional listening insights
Use **Insights** in the top bar, or Settings → Appearance, to show or hide statistics. The display preference stays on your device; hiding it keeps server history intact. Open **View history** to choose a saved UTC day and see streaming duration, completed songs, visits, controls, queue requests, and hourly playback. Records save to the bot's Config every 15 seconds and at shutdown, and load again after a restart. An abrupt host failure can lose the last unsaved interval. Earlier versions used estimated baselines, so existing historical records are retained with a note rather than presented as newly verified measurements.

![Saved listening history](docs/listening-history.jpg)

### Garmin assistant
Type a command, tap Speak a command, or enable hands-free listening. Garmin reports what happened, asks for clarification when a request is ambiguous, and explains connection failures. Discord and browser controls share the same music command handler.

![Garmin assistant on desktop](docs/garmin-assistant.jpg)

### Help when you need it
Open the question-mark button or a section's Guide button for short instructions. The help panel stays beside the player and never opens automatically.

![On-demand help panel](docs/help-guide.jpg)

### Mobile player and assistant
The player and typed assistant also work on a phone-sized screen.

<p align="center">
  <img src="docs/remote-mobile.jpg" alt="Mobile player" width="340">
  <img src="docs/garmin-mobile.jpg" alt="Mobile Garmin assistant" width="340">
</p>

### Settings and audio effects
Streaming stability, appearance, account linking, and storage have separate settings sections. Open EQ Presets on the player for a 10-band equalizer (31 Hz–16 kHz, ±12 dB), eight presets, and a saved custom preset. This equalizer changes Listen Together audio only on your device; shared Discord effects are in a separate expandable section. Gain changes fade smoothly and automatic headroom follows the combined filter response. Your curve, bypass state and custom preset stay saved in this browser. Reset preferences also clears them.

![Remote settings](docs/remote-settings.jpg)
![10-band equalizer](docs/ten-band-eq.jpg)

<img src="docs/ten-band-eq-mobile.jpg" alt="10-band equalizer on mobile" width="340">

### Connect your juice.v account
Use the official Google or Discord sign-in handoff, or your juice.v credentials. Account sign-in works from the public homepage without a controller link. Your account credentials authorize only your personal library; Discord playback still requires a private Remote link from the bot. Link your Discord identity to let Garmin read and update your account's liked songs.

![Account connection](docs/account-sync.jpg)

Reproduce the captures with `node audit/capture_showcase.cjs audit/remote-preview.html docs` after emitting `HTML_INDEX` from `juicevault/web_assets.py`. The capture script uses isolated demo API responses and checks desktop/mobile command feedback, failures, and duplicate submission handling.

---

## Key Features

### [VOICE AI] Garmin Hands-Free Voice Control
- **Wake Word Detection ("Garmin" / "Hey Garmin")**: Speak naturally inside any Discord voice channel without touching a keyboard or device.
- **Siri-Style Acoustic Feedback**: Crystalline synthesized harmonic cues confirm assistant state without cutting across spoken audio:
  - *Listening Chime* (D5 -> A5): Confirms wake word detection.
  - *Understood Chime* (G5 -> C6): Confirms successful command parse.
  - *Error Chime* (A4 -> E4): Notifies unrecognized speech or system error.
- **15-Second Wake Window & 1.15s Silence Gate**: Generous natural pauses allow fluid command formulation without premature cutoff.
- **4 Distinct Azure Neural Personas**:
  - `anime`: Energetic, youthful streamer tone (Microsoft Ava Neural, +24Hz pitch, +6% rate).
  - `mommy`: Confident, melodic British cadence (Microsoft Sonia Neural, -6Hz pitch, -2% rate).
  - `rude`: Sarcastic, sharp tsundere assistant (Microsoft Aria Neural, +8Hz pitch, +4% rate).
  - `natural`: Neutral, clean studio voice for professional broadcast (Microsoft Jenny Neural, 0Hz, 0%).
- **Cached Voice Responses**: Over 105 core system phrases, volume levels, and error states are pre-synthesized into raw 48kHz 16-bit stereo PCM in memory at startup, eliminating TTS generation delays.
- **Dynamic 18% Music Ducking & Lossless FIFO Queue**: Background music ducks smoothly to 18% during assistant speech and soundboard triggers, restored automatically via a non-blocking queue.
- **Multi-Tier Speech Recognition**:
  - *Tier 1*: Optional local `faster-whisper` running on CPU/RAM with zero API costs.
  - *Tier 2*: Free Google STT engine for passive chatter filtering.
  - *Tier 3*: Cloud Groq Whisper Large v3 Turbo for ultra-low latency command execution.
- **Accent Adaptation**: Built-in pronunciation alias registry adapts to dialect variations and custom wake triggers.

### [REMOTE] Mobile PWA & Real-Time Web Gateway
- **OriginKit & Kinetics UI Design**: Pure SVG iconography, zero emojis, dark zinc/obsidian surfaces, and physics-based tactile transitions.
- **Listen Together Audio Sync**: Streams active Discord voice audio to the browser with buffering and drift correction. Actual latency depends on the browser, connection, and streaming stability setting.
- **Mobile Lock Screen Integration**: Complete `MediaSession` API support allows track scrubbing, play, pause, and skips directly from the iOS Dynamic Island, Android notification shade, or Bluetooth accessories.
- **Interactive Queue Controller**: Reorder, jump, prioritize, or purge items from active playback and user-submitted requests.
- **Audio-Reactive Visualizer Engine**: Canvas-driven visualizer featuring Aurora Waves, Quantum Starfield, Retro Synthwave Grid, and Analog Dual VU ballistic meters.
- **Telemetry & Round-the-Clock Metrics**: Persistent tracking of total listening hours, daily unique visits, active WebSocket sessions, and song completions.

### [SECURITY] Cloudflare Edge Protection & Network Isolation
- **Cloudflare Zero-Trust Named Tunnels**: Map custom domains (such as `remote.juicevault.space`) to the local Web Remote without exposing public IP addresses or port forwarding.
- **Automated 1-Click Quick Tunnels**: Spin up ephemeral `*.trycloudflare.com` endpoints instantly for remote testing.
- **Anti-Scanner Middleware**: Proactively identifies and drops unauthorized scanners (`.env`, `phpinfo`, `wp-admin`, `service_account.json`, `robots.txt`) with zero socket allocation or log spam.
- **Local Fallback HTTPS**: Integrated 2048-bit self-signed SSL certificate generator for direct port deployments.

### [AUDIO CORE] DSP Equalizer & Soundboard
- **8 Hardware Equalizer Presets**: Web Audio API BiquadFilter graph processing Flat, Bass Boost (+11dB), 8D Audio orbital spatializer, Nightcore (+22% rate/pitch), Slowed & Reverb (-14% lo-fi), Sub-Bass (+16dB below 80Hz), Stereo Wide, and Echo/Reverb.
- **50 Curated Viral Soundboard Pads**: Rapid-fire execution of viral audio memes directly into Discord voice with private local earphone auditioning.
- **Personal Favorites**: Instant bookmarking of archive tracks and YouTube sources (`[p]jv favorite`, `[p]jv playfav`).
- **VIP Entrance Audio Themes**: Automated greeting audio with ducked music when designated server VIPs connect to voice.

---

## Voice Commands Reference

Activate Garmin by speaking **"Hey Garmin"** or **"Garmin"**, followed immediately or within 15 seconds by any command:

| Functional Category | Spoken Voice Commands |
| :--- | :--- |
| **Playback Control** | *"skip"*, *"next song"*, *"skip ten songs"*, *"previous"*, *"restart"*, *"pause"*, *"resume"*, *"stop"* |
| **Seeking & Scrubbing** | *"skip ten seconds"*, *"go back twenty seconds"*, *"jump to 1:30"* |
| **Volume Adjustment** | *"volume 80"*, *"set volume to fifty percent"*, *"louder"*, *"quieter"*, *"mute"*, *"unmute"* |
| **Queue & Mode** | *"shuffle"*, *"loop"*, *"repeat on"*, *"repeat off"* |
| **Track Information** | *"what is playing?"*, *"what is this song?"*, *"status"* |
| **Personal Favorites** | *"save this song"*, *"play my favorites"*, *"play all my favorites"*, *"remove this song from favorites"* |
| **Catalog & Search** | *"play robbery"*, *"play Yeat"*, *"search for Righteous"* |
| **Persona Selection** | *"switch to anime voice"*, *"switch to mommy voice"*, *"switch to rude voice"*, *"switch to natural voice"* |
| **Help** | *"help"*, *"what can you do?"*, *"cancel"* |

---

## Discord Command Reference

Default command prefix: `[p]` (e.g. `!jv` or `4jv`)

### Playback & Queue Management
```text
[p]jv start                       Start 24/7 archive playback in your voice channel
[p]jv stop                        Stop playback, clear queue, and leave voice
[p]jv play <query | URL>          Stream specific vault track, YouTube video, or full playlist
[p]jv skip                        Skip the currently playing track (alias: next)
[p]jv skip10                      Advance queue by 10 tracks
[p]jv previous                    Return to the previously played track
[p]jv rewind10                    Jump backward 10 seconds in current track
[p]jv shuffle                     Randomize remaining tracks in active queue
[p]jv volume <0-150>              Set music output volume (alias: vol)
[p]jv status                      Check volume, mute, audio frames and packet attempts
[p]jv reconnect                   Rejoin voice at the same song position and keep the queue
[p]jv lyrics                      Retrieve and display synchronized lyrics
```

### Personal Favorites System
```text
[p]jv favorite                    Toggle a favorite in your connected juice.v account, or local profile
[p]jv favorites                   List all saved personal favorites (alias: favs, likes)
[p]jv playfav [number|title|all]  Queue songs from your connected account or local favorites
[p]jv linkaccount <code>          Link Discord using the code from Web Remote > Account > Garmin favorites
[p]jv unlinkaccount               Disconnect your Discord identity from juice.v
```

Sign in on the Web Remote with Google, Discord, or your juice.v password. In **Account > Garmin favorites**, choose **Link Discord for Garmin**, then run the displayed command from your own Discord account within five minutes. The account panel provides a selectable command and a Copy command button, using the current server's bot prefix when available. The link uses your Discord ID, not a display-name match. Garmin's play/save/remove commands and the Discord favorites commands then use your current juice.v likes. Website voice commands use the account signed into that browser directly.

Changes made through Garmin are saved on juice.v; website changes are read on the next Garmin command. The remote refreshes its account library every 30 seconds while visible. An unavailable or expired linked account reports a sync error instead of using a different library. Local favorites remain separate. Disconnect through the account panel or `[p]jv unlinkaccount`.

Discord-to-account links persist in Red Config. Account credentials stay in bot memory and survive cog reloads; after a full bot restart, refresh the signed-in Web Remote to restore the session. Signing out ends the account session used by Garmin.

The Discord player includes a **❤️** button to favorite the current song. It saves privately for the person who clicks it, using their linked juice.v account or their local favorites. Clicking an already-saved song confirms it is saved; the shared button does not remove it. The text `jv favorite` command continues to toggle a favorite.

### Talking to Garmin

Open **Garmin** on the web player. Choose **Speak a command**, allow microphone access, say your request, then press **Stop & send**. The recording stops after 12 seconds and its transcript appears before the command result. A wake word is optional in this mode. For **Enable hands-free**, say “Garmin” first; this separate mode uses your browser’s speech service. In Discord, enable voice commands with `jv vc on` while the bot is connected to your voice channel.

| Request | Result |
| --- | --- |
| “Can you pause the music please?” | Pauses the current player and confirms the result |
| “Skip ten seconds” / “go back twenty seconds” | Seeks within the current song |
| “Skip ten songs” | Asks for confirmation, then advances the queue by ten tracks after your yes |
| “Jump to one minute and thirty seconds” | Seeks to 1:30 |
| “Set volume to fifty percent” | Sets the server's playback volume |
| “What is playing?” | Reads the current song |
| “Play Righteous” | Searches the archive; asks before searching YouTube if no match is found |
| “Save this song” / “remove this song from favorites” | Sets the favorite state for your account |
| “Play one of my favorite songs” | Chooses one song from your connected account or local favorites |
| “Shuffle my favorite music” | Shuffles and queues your liked songs |
| “Play all my favorites” | Queues your liked songs |
| “Search YouTube for Righteous” | Explicitly requests a YouTube search |
| “Help” | Lists supported requests |

Single-song skips reply “Skip.” Only requests to skip several songs require confirmation. Say **yes** or **no** within 60 seconds; website users can also use the confirmation buttons. The confirmation belongs to the same Discord speaker or browser/account session, is used once, and a multi-song skip is cancelled if the current song changes while Garmin waits. A new command replaces your pending request.

YouTube searches run only when explicitly requested or after you agree to the archive-miss prompt. Favorite requests never fall back to YouTube, including when your favorites are empty or your account is unavailable.

Ambiguous requests such as “skip ten” ask you to include **tracks** or **seconds**. Unsupported or combined commands receive guidance instead of triggering a partial substring match. Garmin is a music assistant, not a general chat model. Microphones need HTTPS or localhost and permission for this site. Speak a command works without the browser speech service, but the bot must have a working transcription provider. Permission and provider failures appear beside the microphone controls; typed commands remain available. Typed commands do not require a speech provider or a new paid AI service. See [assistant reliability notes](audit/ASSISTANT_FIX.md) for implementation and test limits.

### First voice-channel meeting
When someone first shares a voice channel with the bot, Garmin sends a private welcome with voice-command examples, the Remote/account options, and a link to this GitHub guide. This also applies when the bot joins people already waiting in a channel. The welcome is attempted only once per Discord user across this bot's servers, including after cog reloads and full restarts. Mute/deafen changes, bots and unrelated voice channels do not trigger it. If DMs are closed or delivery times out, there is no repeated attempt or public fallback. The bot stores the user's Discord ID and the welcome-attempt timestamp in Red Config to prevent repeats.

### Garmin Voice AI Configuration
```text
[p]jv vc <on|off>                 Toggle live in-Discord voice recognition
[p]jv persona <anime|mommy|rude|natural>  Set active voice persona
[p]jv vclearn <phrase>            Map an accent or custom pronunciation to wake word
[p]jv vclearned                   List all learned accent mappings
[p]jv groq <api_key>              (Owner) Configure Groq Whisper API key for low-latency STT
[p]jv installvc                   (Owner) Install optional voice recognition dependencies
[p]jv cookies [clear]             (Owner) Upload or manage YouTube cookies.txt to bypass bot verification
```

### Web Remote & Network Tunneling

Server members can click **Remote** on the Discord player for a private, server-only controller link, or run `[p]jv remote` to receive it by DM. Members can control playback, queue songs, change audio effects and use Listen Together in that server. If DMs are blocked, use the Remote button instead.

Member links expire after **12 hours**, on a full bot restart, when replaced by a new link for that member/server, or when the owner rotates the controller credential. Membership is rechecked on requests and WebSocket traffic; leaving the server invalidates access. Links are bearer credentials, so keep them private. They cannot select or control another bot server. Personal favorites still use the member's own connected juice.v account.

Bot owners keep the global controller. All `jv remote` configuration subcommands (tokens, URL, port, tunnel, HTTPS and restart) remain owner-only. The owner's controller token grants access to every guild served by this bot; keep it private. Owner pairing links and token displays are delivered by direct message. The first load after
the security update rotates the old token once and requires pairing again. QR generation
through third-party services has been removed.

Account login uses a separate credential from remote pairing. Personal web favorites
require a verified JuiceVault account; anonymous favorites are shared. Previously mirrored
shared favorites remain stored. Media downloads accept public HTTP(S) destinations only,
use a 128 MiB limit, and direct audio downloads have a three-minute deadline.

The refreshed remote supports desktop, tablet and phone layouts. Listen Together uses
round-trip clock calibration and gradual drift correction, including correct pause and
speed-effect timing. Live Discord/device latency still needs verification on your setup.
Skip transitions wait for the new playback session to become ready. Resync reconnects
the browser audio as well as refreshing state; see [the transition fix notes](audit/SKIP_SYNC_FIX.md).
See [the refresh and security notes](audit/REMOTE_REFRESH.md) for validation and the
remaining aiohttp runtime advisories; this cog does not override Red's pinned packages.

```text
[p]jv remote                             Privately receive a server controller (members) or global controller (owner)
[p]jv remote url <https://domain>        Bind custom domain address (e.g. https://remote.juicevault.space)
[p]jv remote tunnel token <token>        Start persistent Cloudflare Named Tunnel via token
[p]jv remote tunnel                      Spin up free 1-click Cloudflare Quick Tunnel (*.trycloudflare.com)
[p]jv remote tunnel stop                 Terminate active Cloudflare tunnel process
[p]jv remote tunnel clear                Purge saved tunnel token and stop service
[p]jv remote https [on|off]              Toggle self-signed SSL encryption on direct port
[p]jv remote port <port>                 Configure web server listening port (default: 8088 / 2556)
[p]jv remote token [new_token]           Inspect or regenerate secret remote authentication token
[p]jv remote restart                     Restart internal aiohttp server and WebSocket gateway
```

### Catalog & Archives
```text
[p]jv categories                  List available catalog categories
[p]jv category <name>             Switch active collection (Released, Instrumentals, Remasters, etc.)
[p]jv search <query>              Search JuiceVault archive and append match to queue
[p]jv refresh                     Purge local cache and sync catalog from upstream API
```

---

## Privacy and external services

JuiceVault stores server/channel IDs, player settings and resume state, aggregate usage statistics, learned wake words/song queries, and local favorites. New Discord favorites use the speaker's or clicker's Discord ID. Older username/shared favorites remain until removed. Linking an account stores the Discord ID and its verified juice.v account ID/username in Red Config; account access/refresh tokens and short-lived link codes stay in bot memory. Remote viewers' IP addresses are kept in memory for view counting and throttling.

The browser stores pairing/account access tokens, device preferences and playback state locally. Refresh tokens use an HttpOnly cookie. Use account sign-out and Garmin disconnect/unlink controls to end access. A full bot restart clears in-memory account sessions; signing into the remote restores them. Local favorites remain separate from juice.v liked songs.

Discord voice recognition is enabled by default for connected playback when its optional dependencies are available; the bot owner or a member with Manage Server can disable it with `[p]jv vc off`. Music controls remain available to members. Buffered speech may go to Google or Groq when local transcription is unavailable. JuiceVault no longer prints passive transcripts or spoken commands to the console. Learned queries and wake words can persist. Speak a command sends a short browser recording to the bot. The bot decodes it in memory with FFmpeg and tries local Whisper, an existing configured Groq key, then Google if SpeechRecognition is installed. Audio is not written to a recording file. Hands-free recognition uses the browser's speech service. Spoken replies use Microsoft Edge TTS; music, artwork, account and search requests contact the relevant providers. The local Whisper model may download model files on its first run.

Owner-configured API keys, media cookies, tunnel credentials and pairing secrets persist in cog data. Uninstalling the cog does not automatically erase that data, browser storage or operator-managed logs. Bot operators must handle any remaining data removal themselves. The MIT license covers this repository's software; third-party services and media have their own terms and rights.

## Red Index submission

This repository follows [Red's cog publishing format](https://docs.discord.red/en/stable/guide_publish_cogs.html): repository metadata in `info.json`, an installable `juicevault` package with its own metadata and asynchronous `setup`, plus this README and an MIT license. The intended index category is **unapproved**. Inclusion requires the Red-Index maintainers to accept a pull request; it is not a claim of approved Cog Creator status.

## Installation & Setup

The Web Remote also has a public **Add JuiceVault to your Discord server** setup section above the player. It includes copyable installation commands, prefix instructions and links to this guide; no controller login is needed to read it.

![Website bot installation guide](docs/add-bot-setup.jpg)

### 1. Prerequisites
- Python 3.11 recommended for Red 3.5.26 on Windows
- [Red-DiscordBot V3](https://github.com/Cog-Creators/Red-DiscordBot) instance
- [FFmpeg](https://ffmpeg.org/) from the voice setup below or already on `PATH`
- Cloudflared binary (optional, managed automatically for Cloudflare tunnels)

### 2. Cog Installation
Run the following commands in your Discord server:

```text
[p]repo add juicevault https://github.com/SKIZZOO/red-juicevault
[p]cog install juicevault juicevault
[p]load juicevault
```

### 3. Voice dependencies

The bot owner can run `[p]jv installvc playback` for music or `[p]jv installvc` for music and Garmin. Fully restart Red after installation. Check `[p]jv status` for playback and `[p]jv vc status` for recognition.

Red loads discord.py before Downloader loads cog libraries. JuiceVault therefore installs the voice extras in Red's own Python environment through the owner command above. Updating the cog leaves those packages alone. Playback still needs PyNaCl, DAVE and FFmpeg. Both installer modes include `imageio-ffmpeg` so Downloader does not try to replace an active FFmpeg executable on Windows.

Local transcription is optional. To add it separately, stop Red and run `python -m pip install "faster-whisper>=1.0.0"` in the activated Red environment, then run `python -m pip check` before restarting. The first use may download a model. Without local transcription, speech can go to Google or configured Groq. Use `[p]jv vc off` to disable Discord listening.

### Voice repair

If everyone sees a green speaking ring but hears silence, check `[p]jv status`. Red 3.5.26 uses discord.py 2.7.1, which cannot complete the [davey 0.2 key transitions](https://github.com/Rapptz/discord.py/issues/10557). For discord.py 2.7.0 or 2.7.1, stop Red and run `python -m pip install --only-binary=:all: "davey==0.1.7"` in the activated bot environment. Restart the whole process and check the loaded versions. The helper below applies this pin automatically.

[Red's updater](https://docs.discord.red/en/stable/update_red.html) replaces the virtual environment during upgrades. Lavalink can connect even when discord.py cannot load PyNaCl or DAVE. JuiceVault now defers restore until a restart with working voice libraries. A cog reload alone cannot refresh Discord's startup imports.

Stop Red and back up your instance first. For Red 3.5.25 or newer, run the following in PowerShell on the **bot host**. Adjust the environment path if needed. Skip the updater line if already current. Omit the line adding speech recognition packages for playback only.

```powershell
$red = "$env:USERPROFILE\redenv\Scripts"
& "$red\redbot-update.exe"
$py = "$red\python.exe"
$version = & $py -c "import importlib.metadata as m; print(m.version('discord.py'))"
$packages = @("discord.py[voice]==$version", "imageio-ffmpeg>=0.5")
if ($version -in @('2.7.0', '2.7.1')) { $packages += 'davey==0.1.7' }
$packages += @('discord-ext-voice-recv', 'SpeechRecognition')
& $py -m pip install --only-binary=:all: @packages
& $py -m pip check
& $py -c "import redbot, discord; print(redbot.__version__, discord.voice_client.has_nacl, discord.voice_client.has_dave)"
```

Expect two `True` values. If an earlier step fails, resolve it before continuing. Alternatively, from this checkout in PowerShell 7 run [the helper](scripts/Update-JuiceVault.ps1) with `.\scripts\Update-JuiceVault.ps1 -UpdateRed -Garmin`. Omit `-UpdateRed` for repair only. Use `-Venv` for a custom environment.

Start Red normally, run `[p]cog update`, follow the reload prompt, then check `[p]jv status` in each server. If no session was saved, join voice and run `[p]jv start`.

### 4. Activating Garmin Voice Assistant
Connect to a voice channel and execute:
```text
[p]jv start
[p]jv vc on
```

Say **"Hey Garmin"** to hear the listening chime, then speak your desired command.

---

## Updating

### Via Discord
```text
[p]repo update juicevault
[p]cog update juicevault
[p]reload juicevault
```

### Via Terminal
Navigate to your Red-DiscordBot cog directory:
```bash
git pull origin main
```
Then reload within Discord:
```text
[p]reload juicevault
```

---

## Technical Stack

| Component | Technology | Role |
| :--- | :--- | :--- |
| **Bot Core** | Red-DiscordBot V3 | Asynchronous modular Discord bot architecture |
| **Discord API** | discord.py 2.0+ | Voice channel management, client gateway, and component views |
| **Voice Ingestion** | discord-ext-voice-recv | Raw RTP packet capture and voice stream assembly |
| **Speech-To-Text** | faster-whisper / Groq Cloud | Offline CPU inference and accelerated cloud Whisper Large v3 |
| **Voice Synthesis** | edge-tts | Microsoft Azure Neural text-to-speech engine |
| **Audio Processing** | FFmpeg | Audio transcoding, volume normalization, and real-time ducking |
| **Web Server** | aiohttp | Asynchronous HTTP server and WebSocket state broadcasting |
| **Audio Sync** | Web Audio API | Phase-Locked Loop (PLL) micro-steering for browser streaming |
| **Network Security** | Cloudflare Tunnel / WAF | Hidden-origin HTTPS tunneling and anti-scanner edge filtering |
| **Media Resolution** | yt-dlp | YouTube playlist extraction and remote audio stream resolution |

---

## Contributors & Credits

- **Core Engineering & Architecture**: **SKIZZOO**
  - Website: [sosocial.lol/ski](https://sosocial.lol/ski)
  - GitHub: [@SKIZZOO](https://github.com/SKIZZOO)
- **Domain & Infrastructure Sponsor**: **Spinti**
  - Website: [sosocial.lol/spinti](https://sosocial.lol/spinti)
  - Infrastructure: Provision of `juicevault.space` domain and edge routing

Special acknowledgment to the **JuiceVault** archive curation team, the **Red-DiscordBot** development community, and the **discord.py** maintainers.

---

## License

This project is licensed under the [MIT License](LICENSE).
