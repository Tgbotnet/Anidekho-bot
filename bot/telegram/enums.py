"""Telegram enums re-exporter from CBGram / Pyrogram."""

try:
    from cbgram.enums import *
except ImportError:
    from pyrogram.enums import *
