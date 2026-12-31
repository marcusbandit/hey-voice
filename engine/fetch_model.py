#!/usr/bin/env -S uv run --quiet --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["websockets>=13", "faster-whisper>=1.1", "numpy>=1.26"]
# ///
"""Download a Whisper model ahead of the first dictation: fetch_model.py <name>"""
import sys

from faster_whisper import download_model

print(download_model(sys.argv[1]))
