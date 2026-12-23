# OMA-22 cache and resume policy

The cache is local, ignored by Git, and contains no credentials. It does not
change publication or quality gates. Bad entries are rejected and the source
stage runs normally; source failures still surface.

| Artifact | Key inputs and version | Expiry | Current behavior |
|---|---|---|---|
| Advisory trends | Previous-day query date, region list, YouTube source availability, fetcher source hash | 24 hours | Cache complete, nonempty results only. Partial results inform the current job and the next job retries the sources. Cache I/O failures are logged and leave advisory output available. |
| Wikimedia Commons image bytes | Exact thumbnail URL, Commons original file SHA-1 and upload timestamp, and cache schema | 30 days | Use the revision fields returned alongside current license metadata. Download directly when either revision field is unavailable. Check cached bytes, decoding and dimensions on every hit. |
| Voice segment | Exact text, voice, rate, boundary type and installed edge-tts version | None | Reuse audio and word timings after checksum and monotonicity checks. A failed later segment does not require synthesizing earlier successful segments. |

A job can already resume after prepared-input review with `--continue-visual`
and after Studio export with `--resume`; these paths retain their existing job
identity. Do not erase a pending upload receipt to force a retry.

Model-generated research, sourced history facts and script scores are not yet
cached. The wrapper's subscription CLIs do not pin or return a verified model ID
for every call, so a cache key cannot currently include the actual model and
version. Reusing those outputs could hide a changed model or stale quality
score. The next step is to pin and verify model identity at the wrapper boundary,
then add input/model/version hashed entries with 30-day expiry for sourced
history facts and validated score reuse. Keep explicit quality checks on cache
hits. Do not build semantic matching or a routing service.
