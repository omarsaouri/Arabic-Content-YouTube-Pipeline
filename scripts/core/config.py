"""Shared constants used across pipeline stages."""

import os
from decimal import Decimal
from pathlib import Path
from jobs import require_job

CHANNEL_NAME = "أرض الحكايات"

# Pollinations free tier: 1 image per 45s per IP (402 FREE_LIMIT otherwise); +1s margin.
POLLINATIONS_MIN_INTERVAL = 46

# Standalone stage checks use scratch only. Production paths require an inherited lock.
WORK = require_job() if "PIPELINE_JOB" in os.environ else Path("work")

# Off since 2026-12-26 by owner decision: Wikimedia search was unreliable and supplied 1 of
# the last 80 pictures. True brings back up to two licensed archive photos per segment.
ARCHIVE_PHOTOS = False

# Use subscription CLI defaults pending a live model comparison.
SUBSCRIPTIONS = ("claude", "codex")
CLI_TIMEOUT = 600
CLI_BACKOFF = 5

# Standard text rates per million tokens below the long-context threshold.
# https://developers.openai.com/api/docs/models/gpt-5.4
OPENAI_MODEL = "gpt-5.4-2026-03-05"
OPENAI_MAX_OUTPUT_TOKENS = 8192
OPENAI_INPUT_PRICE = Decimal("2.50")
OPENAI_CACHED_PRICE = Decimal("0.25")
OPENAI_OUTPUT_PRICE = Decimal("15.00")
