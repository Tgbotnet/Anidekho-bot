"""Telegram types re-exporter from CBGram / Pyrogram."""

try:
    from cbgram.types import *
except ImportError:
    from pyrogram.types import *
