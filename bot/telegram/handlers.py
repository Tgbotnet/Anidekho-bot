"""Telegram handlers re-exporter from CBGram / Pyrogram."""

try:
    from cbgram.handlers import *
except ImportError:
    from pyrogram.handlers import *
