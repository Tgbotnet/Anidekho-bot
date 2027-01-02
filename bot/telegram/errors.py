"""Telegram errors re-exporter from CBGram / Pyrogram."""

try:
    from cbgram.errors import *
except ImportError:
    from pyrogram.errors import *
