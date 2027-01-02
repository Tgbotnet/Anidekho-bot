"""Telegram filters re-exporter from CBGram / Pyrogram."""

try:
    from cbgram.filters import *
except ImportError:
    from pyrogram.filters import *
