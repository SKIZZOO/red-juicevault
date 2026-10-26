import importlib
import sys
import warnings

# Suppress Python 3.11/3.12/3.13 deprecation warnings from legacy audio libraries like speech_recognition/aifc
warnings.filterwarnings("ignore", category=DeprecationWarning, module=r".*speech_recognition.*")
warnings.filterwarnings("ignore", message=r".*aifc.*", category=DeprecationWarning)

_submodules = [
    "network_safety",
    "account_client",
    "account_bridge",
    "member_access",
    "assistant",
    "browser_voice",
    "web_assets",
    "soundboard",
    "juicevault",
    "juicevault_ui",
    "api_sources",
    "ui_patch",
    "eq_ui_patch",
    "voice_patch",
    "voice_recognition",
    "external_search_patch",
    "web_remote",
]
for _mod in _submodules:
    _full = f"{__package__}.{_mod}" if __package__ else _mod
    if _full in sys.modules:
        try:
            importlib.reload(sys.modules[_full])
        except Exception:
            pass

from .juicevault import JuiceVault
from .juicevault_ui import JuiceVaultUI
from .api_sources import patch_juicevault_class
from .ui_patch import patch_ui
from .eq_ui_patch import patch_eq_controls
from .voice_patch import patch_voice_location
from .external_search_patch import patch_external_search
from .web_remote import patch_web_remote


patch_juicevault_class(JuiceVault)
patch_ui(JuiceVaultUI)

# JuiceVault website uses /archive/<id> for archive tracks.
# ui_patch builds the display link, so normalize it after the UI patch is installed.
_original_make_embed = JuiceVaultUI._make_embed


async def _archive_make_embed(self, guild_id):
    embed = await _original_make_embed(self, guild_id)
    if embed.url and embed.url.startswith("https://juicevault.xyz/music/"):
        embed.url = embed.url.replace("https://juicevault.xyz/music/", "https://juicevault.xyz/archive/", 1)
    if embed.description:
        embed.description = embed.description.replace(
            "https://juicevault.xyz/music/",
            "https://juicevault.xyz/archive/",
        )
    return embed


JuiceVaultUI._make_embed = _archive_make_embed
patch_eq_controls()
patch_voice_location()
patch_external_search()
patch_web_remote(JuiceVault, JuiceVaultUI)


async def setup(bot):
    await bot.add_cog(JuiceVault(bot))
    await bot.add_cog(JuiceVaultUI(bot))
