"""Telegram raw functions & types re-exporter from CBGram / Pyrogram."""

try:
    from cbgram.raw import *
    import cbgram.raw as raw_module
except ImportError:
    from pyrogram.raw import *
    import pyrogram.raw as raw_module
