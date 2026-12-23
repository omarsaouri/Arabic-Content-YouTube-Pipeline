"""Require independently signed, export-bound evidence before a new insert.

The reviewer owns the private signing key. This code never creates review evidence.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess

from studio import digest, verify
from export_checks import check_export

TRUSTED_KEY = Path("reviewers/quality_reviewer.pub.pem")
REVIEWER = "quality-reviewer"
CHECKS = (
    "arabic", "sources_facts", "thumbnail_honesty", "visual_rights_safety",
    "disclosure", "similarity", "audio_video", "captions_sync", "duration",
    "volume", "frames", "language", "title", "visual_moments",
)
SHA256 = re.compile(r"[0-9a-f]{64}\Z")


def canonical(value: dict) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def require_review(job: Path, info: dict) -> None:
    """Fail closed if the QA key, detached signature, or any check is missing."""
    bundle = job / "studio"
    verify(bundle, info)
    if (TRUSTED_KEY.parent.is_symlink() or TRUSTED_KEY.is_symlink()
            or not TRUSTED_KEY.is_file()):
        raise RuntimeError("Trusted independent reviewer key not configured")
    review_dir = job / "review"
    if review_dir.is_symlink():
        raise ValueError("Review directory cannot be a symlink")
    evidence = review_dir / "evidence.json"
    signature = review_dir / "signature.bin"
    if any(p.is_symlink() or not p.is_file() for p in (evidence, signature)):
        raise RuntimeError("Independent review evidence or signature missing")
    payload = json.loads(evidence.read_text(encoding="utf-8"))
    if (not isinstance(payload, dict) or set(payload) !=
            {"schema", "reviewer", "job", "manifest_sha256", "checks"}
            or payload["schema"] != 1 or payload["reviewer"] != REVIEWER
            or payload["job"] != job.name
            or payload["manifest_sha256"] != digest(bundle / "manifest.json")
            or not isinstance(payload["checks"], dict)
            or set(payload["checks"]) != set(CHECKS)):
        raise ValueError("Review does not match this exact Studio export")
    for name in CHECKS:
        entry = payload["checks"][name]
        if (not isinstance(entry, dict) or set(entry) != {"status", "method", "sha256"}
                or entry["status"] != "pass" or not isinstance(entry["method"], str)
                or not entry["method"].strip() or not isinstance(entry["sha256"], str)
                or not SHA256.fullmatch(entry["sha256"])):
            raise ValueError(f"Missing, unsupported or failed review check: {name}")
        report = review_dir / (name + ".json")
        if report.is_symlink() or digest(report) != entry["sha256"]:
            raise ValueError(f"Changed review report: {name}")
        data = json.loads(report.read_text(encoding="utf-8"))
        if (not isinstance(data, dict) or data.get("check") != name
                or data.get("status") != "pass" or not data.get("observations")
                or data.get("manifest_sha256") != payload["manifest_sha256"]):
            raise ValueError(f"Incomplete review report: {name}")
        if name == "visual_moments":
            segments = data.get("segments")
            if (not isinstance(segments, dict) or set(segments) !=
                    {f"sub{i}" for i in range(8)} or
                    any(not isinstance(moments, list) or len(moments) < 10 or
                        any(not isinstance(moment, str) or not moment.strip()
                            for moment in moments) or len(set(moments)) != len(moments)
                        for moments in segments.values())):
                raise ValueError("Ten distinct documented moments required for each story segment")
    result = subprocess.run(["openssl", "dgst", "-sha256", "-verify", str(TRUSTED_KEY),
                             "-signature", str(signature)], input=canonical(payload),
                            capture_output=True, check=False)
    if result.returncode != 0:
        raise ValueError("Independent review signature invalid")
    check_export(job, info)


def require_insert_review(job: Path, info: dict) -> None:
    """Allow deterministic checks only for one explicitly named private test resume."""
    mode = os.getenv("PRIVATE_TEST_AUTO_REVIEW", "0")
    if mode == "0":
        require_review(job, info)
        return
    if (mode != "1" or os.getenv("PRIVATE_TEST_JOB") != job.name
            or os.getenv("PRIVACY_STATUS") != "private"
            or os.getenv("SKIP_UPLOAD", "0") != "0"):
        raise ValueError("Private test review requires exact job, private visibility and upload enabled")
    verify(job / "studio", info)
    check_export(job, info)
