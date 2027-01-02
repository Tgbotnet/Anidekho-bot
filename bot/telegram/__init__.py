"""Telegram MTProto framework provider — powered by CBGram (cbcrypto Rust core) with Pyrogram fallback."""

from __future__ import annotations
import asyncio
import os
import sys

# Apply high-speed CBGram / cbcrypto defaults before importing cbgram
# (cbgram reads CBGRAM_UVLOOP at import time and CBGRAM_* transfer knobs at runtime).
# Operators can override any of these in .env or container environment.
def _apply_cbgram_speed_defaults() -> None:
    if sys.platform != "win32":
        os.environ.setdefault("CBGRAM_UVLOOP", "1")
    os.environ.setdefault("CBGRAM_RUST_CORE", "1")
    # Download: unlock true parallel MTProto downloads (cbgram's _file_share divides
    # CBGRAM_DL_MAX_CONNECTIONS by CBGRAM_DL_FILES=2, so 8 clamped each file to 4).
    os.environ.setdefault("CBGRAM_DL_ADAPTIVE", "1")
    os.environ.setdefault("CBGRAM_DL_MAX_CONNECTIONS", "16")
    os.environ.setdefault("CBGRAM_DL_CONN_BUDGET", "16")
    os.environ.setdefault("CBGRAM_DL_POOL_BOT", "8")
    os.environ.setdefault("CBGRAM_DL_WORKERS_BOT", "4")
    os.environ.setdefault("CBGRAM_DL_TARGET_START", "30")
    os.environ.setdefault("CBGRAM_DL_TARGET_MAX", "60")
    os.environ.setdefault("CBGRAM_DL_SUSTAIN_MIBS", "30")
    # Upload: start at Telegram-safe bot rate with 20 pooled connections for medium/large files.
    os.environ.setdefault("CBGRAM_UPLOAD_POOL_BOT", "20")
    os.environ.setdefault("CBGRAM_UPLOAD_WORKERS_BOT", "8")
    os.environ.setdefault("CBGRAM_UPLOAD_START_MIBS", "32")
    os.environ.setdefault("CBGRAM_UPLOAD_SUSTAIN_MIBS", "32")
    os.environ.setdefault("CBGRAM_TARGET_MAX", "60")
    # Larger TCP socket buffer for high-BDP links (OS clamps safely to rmem_max/wmem_max).
    os.environ.setdefault("CBGRAM_SOCKET_BUFFER", "4194304")


_apply_cbgram_speed_defaults()

# Ensure an event loop exists for pyrogram.sync wrap on Python 3.12+
try:
    asyncio.get_event_loop()
except RuntimeError:
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)

try:
    import cbgram as tg
    from cbgram import Client, filters, enums, errors, idle, StopTransmission
    import cbgram.types as types
    import cbgram.handlers as handlers
    import cbgram.raw as raw
    FRAMEWORK_NAME = "CBGram"
except ImportError:
    import pyrogram as tg
    from pyrogram import Client, filters, enums, errors, idle
    try:
        from pyrogram import StopTransmission
    except ImportError:
        class StopTransmission(Exception):
            """Fallback StopTransmission when running without cbgram/pyrogram."""
    import pyrogram.types as types
    import pyrogram.handlers as handlers
    import pyrogram.raw as raw
    FRAMEWORK_NAME = "Pyrogram"

FRAMEWORK_VERSION = getattr(tg, "__version__", "unknown")


def get_max_concurrent_transmissions(default: int = 16) -> int:
    """Return configured MTProto max_concurrent_transmissions (CBGram default is 3)."""
    try:
        return max(1, int(os.environ.get("MTPROTO_MAX_CONCURRENT_TRANSMISSIONS", str(default))))
    except Exception:
        return default


def get_cbcrypto_status() -> dict[str, str | bool]:
    """Return Rust transfer core availability and CPU acceleration details."""
    rust_core_env = os.environ.get("CBGRAM_RUST_CORE", "1") != "0"
    try:
        import cbcrypto
        backend = cbcrypto.backend() if hasattr(cbcrypto, "backend") else "unknown"
        return {
            "installed": True,
            "enabled": rust_core_env,
            "version": getattr(cbcrypto, "__version__", "unknown"),
            "backend": str(backend),
        }
    except Exception:
        return {
            "installed": False,
            "enabled": False,
            "version": "none",
            "backend": "python-fallback",
        }


# Support modern 64-bit Telegram channel and user IDs
if hasattr(tg, "utils"):
    setattr(tg.utils, "MIN_CHANNEL_ID", -1009999999999999)
    setattr(tg.utils, "MAX_USER_ID", 999999999999999)

# Handlers
MessageHandler = handlers.MessageHandler
CallbackQueryHandler = handlers.CallbackQueryHandler

# Types
Message = types.Message
CallbackQuery = types.CallbackQuery
InlineKeyboardButton = types.InlineKeyboardButton
InlineKeyboardMarkup = types.InlineKeyboardMarkup
BotCommand = types.BotCommand
BotCommandScopeChat = types.BotCommandScopeChat
BotCommandScopeDefault = types.BotCommandScopeDefault
ChatPrivileges = types.ChatPrivileges
User = types.User

# Enums
ChatMemberStatus = enums.ChatMemberStatus

__all__ = [
    "Client",
    "filters",
    "enums",
    "errors",
    "idle",
    "StopTransmission",
    "types",
    "handlers",
    "raw",
    "MessageHandler",
    "CallbackQueryHandler",
    "Message",
    "CallbackQuery",
    "InlineKeyboardButton",
    "InlineKeyboardMarkup",
    "BotCommand",
    "BotCommandScopeChat",
    "BotCommandScopeDefault",
    "ChatPrivileges",
    "User",
    "ChatMemberStatus",
    "FRAMEWORK_NAME",
    "FRAMEWORK_VERSION",
    "get_max_concurrent_transmissions",
    "get_cbcrypto_status",
]
