"""Shared constants used across pipeline stages."""

import os
from pathlib import Path
from jobs import require_job

CHANNEL_NAME = "أرض الحكايات"

# Pollinations free tier: 1 image per 45s per IP (402 FREE_LIMIT otherwise); +1s margin.
POLLINATIONS_MIN_INTERVAL = 46

# Standalone stage checks use scratch only. Production paths require an inherited lock.
WORK = require_job() if "PIPELINE_JOB" in os.environ else Path("work")

# Use subscription CLI defaults pending a live model comparison.
SUBSCRIPTIONS = ("claude", "codex")
CLI_TIMEOUT = 600
CLI_BACKOFF = 5
