#!/usr/bin/env bash
set -u
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$PROJECT_DIR/scripts/toolchain.sh" || exit 2
source "$PROJECT_DIR/scripts/command_path.sh"
FAILURES=0
fail() { printf 'FAIL: %s\n' "$1"; FAILURES=$((FAILURES + 1)); }
pass() { printf 'PASS: %s\n' "$1"; }
expected_path="$TOOLCHAIN/bin:/usr/bin:/bin:$HOME/.local/bin:$HOME/.nvm/versions/node/v24.24.0/bin:$HOME/.nvm/versions/node/v20.19.3/bin"
if [ "$PATH" = "$expected_path" ]; then
    pass "project tools first; Mac subscription CLI locations discoverable without Homebrew"
else
    fail "Mac command PATH changed; source scripts/command_path.sh"
fi
if bash -n "$PROJECT_DIR/scripts/stages.sh" && ! grep -Eq 'pmset[[:space:]]+sleepnow|resleep\(' "$PROJECT_DIR/scripts/stages.sh"; then
    pass "stage power cleanup parses and never forces sleep"
else
    fail "stage power cleanup invalid or forced sleep found; inspect scripts/stages.sh"
fi
if [ -d "$PROJECT_DIR/.git" ]; then
    if [ "$SHARED_TOOLCHAIN" != "$PROJECT_DIR/.toolchain" ]; then
        fail "master toolchain escaped project root"
    else
        pass "master toolchain stays inside project root"
    fi
elif [ -f "$PROJECT_DIR/.git" ]; then
    if [ ! -d "$PROJECT_ROOT/.git" ]; then
        fail "worktree shared toolchain root lacks repository .git"
    else
        pass "worktree shares repository toolchain root"
    fi
fi
for tool in python pip ffmpeg ffprobe; do
    if [ ! -x "$TOOLCHAIN/bin/$tool" ]; then
        fail "$tool missing at $TOOLCHAIN/bin/$tool; run scripts/setup.sh"
    else
        pass "$tool path $TOOLCHAIN/bin/$tool"
    fi
done
if [ -x "$TOOLCHAIN/bin/python" ]; then
    "$TOOLCHAIN/bin/python" - "$PROJECT_DIR/requirements.txt" <<'PY' || FAILURES=$((FAILURES + 1))
import importlib
import importlib.metadata as metadata
import sys
from pathlib import Path
from PIL import features

assert sys.version_info[:3] == (3, 12, 16), f"FAIL: Python {sys.version.split()[0]}; run scripts/setup.sh"
print(f"PASS: Python {sys.version.split()[0]}")
mapping = {"Pillow": "PIL", "google-api-python-client": "googleapiclient",
           "google-auth": "google.auth", "google-auth-oauthlib": "google_auth_oauthlib",
           "edge-tts": "edge_tts"}
for raw in Path(sys.argv[1]).read_text().splitlines():
    if not raw or raw.startswith("#"):
        continue
    name, expected = raw.split("==", 1)
    try:
        actual = metadata.version(name)
        importlib.import_module(mapping.get(name, name.replace("-", "_")))
        assert actual == expected, f"expected {expected}, got {actual}"
    except (ImportError, metadata.PackageNotFoundError, AssertionError) as exc:
        print(f"FAIL: {name}=={expected}: {exc}; run scripts/setup.sh")
        sys.exit(1)
    print(f"PASS: {name}=={actual} imports")
if not features.check("raqm"):
    print("FAIL: Pillow lacks libraqm; rerun scripts/setup.sh with conda-forge")
    sys.exit(1)
print("PASS: Pillow libraqm Arabic shaping")
PY
fi
if [ -x "$TOOLCHAIN/bin/python" ]; then
    "$TOOLCHAIN/bin/python" - "$PROJECT_DIR/scripts" <<'PY' || FAILURES=$((FAILURES + 1))
import sys
sys.path.insert(0, sys.argv[1])
from visual_query import validate
from fetch_licensed_visuals import candidate
good = {"subject_en": "earthquake", "place_en": "Lisbon", "event_year": 1755}
assert validate("earthquake in Lisbon 1755 archive photograph", good) == good
multi = {"subject_en": "earthquake", "place_en": "New York", "event_year": 1755}
assert validate("earthquake in New York 1755 archive photograph", multi) == multi
for prompt, evidence in (
    ("Sunset over fortress", {"subject_en": "fortress", "place_en": "Sunset", "event_year": None}),
    ("Lisbon earthquake 1531", good),
    ("skyline in Marrakesh 2023", {"subject_en": "flood", "place_en": "Marrakesh", "event_year": 2023}),
    ("earthquake in Lisbon Falls 1755", good),
    ("earthquake in Lisbon falls 1755", good),
    ("earthquake in Lisbon fAlLs 1755", good),
    ("earthquake in Lisbon 1755 (1531_version)", good),
):
    try:
        validate(prompt, evidence)
    except ValueError:
        continue
    raise AssertionError(f"FAIL: ambiguous visual query accepted: {prompt}")
print("PASS: visual query evidence regression checks")
assert validate("earthquake in Lisbon during 1755 archive photograph", good) == good
page = {"title": "File:Earthquake in Lisbon 1755.jpg", "imageinfo": [{
    "mime": "image/jpeg",
    "descriptionurl": "https://commons.wikimedia.org/wiki/File:Earthquake_in_Lisbon_1755.jpg",
    "thumburl": "https://upload.wikimedia.org/wikipedia/commons/a/b/test.jpg",
    "extmetadata": {key: {"value": value} for key, value in {
        "LicenseShortName": "CC BY 4.0",
        "LicenseUrl": "https://creativecommons.org/licenses/by/4.0/",
        "Artist": "Archive Photographer",
        "Credit": "Archive Photographer / Commons",
        "ImageDescription": "Earthquake in Lisbon during 1755"}.items()}}]}
assert candidate(page, good)[1]["credit"] == "Archive Photographer / Commons"
del page["imageinfo"][0]["extmetadata"]["Credit"]
assert candidate(page, good) is None
print("PASS: Commons credit required and preserved")
PY
fi
if [ -x "$TOOLCHAIN/bin/pip" ]; then
    pip_version="$($TOOLCHAIN/bin/pip --version 2>&1)"
    case "$pip_version" in
        *"pip 25.3 "*|*"pip 26.3.1 "*) pass "$pip_version";;
        *) fail "tested pip 25.3 or shared 26.3.1 required ($pip_version); run scripts/setup.sh";;
    esac
fi
if [ -x "$TOOLCHAIN/bin/ffmpeg" ]; then
    version="$($TOOLCHAIN/bin/ffmpeg -version 2>&1 | head -1)"
    case "$version" in *"ffmpeg version 7.1.1"*) pass "$version";; *) fail "ffmpeg 7.1.1 required ($version); run scripts/setup.sh";; esac
    for feature in libx264 aac; do
        if "$TOOLCHAIN/bin/ffmpeg" -hide_banner -encoders 2>/dev/null | grep -q "$feature"; then
            pass "ffmpeg $feature encoder available"
        else
            fail "ffmpeg $feature encoder missing; rerun scripts/setup.sh with conda-forge"
        fi
    done
    if "$TOOLCHAIN/bin/ffmpeg" -hide_banner -filters 2>/dev/null | grep -Eq '(^|[[:space:]])ass[[:space:]]'; then
        pass "ffmpeg ass subtitle filter available"
    else
        fail "ffmpeg ass subtitle filter missing; rerun scripts/setup.sh with conda-forge"
    fi
fi
if [ -x "$TOOLCHAIN/bin/ffprobe" ]; then
    probe_version="$($TOOLCHAIN/bin/ffprobe -version 2>&1 | head -1)"
    case "$probe_version" in *"ffprobe version 7.1.1"*) pass "$probe_version";; *) fail "ffprobe 7.1.1 required ($probe_version); run scripts/setup.sh";; esac
fi
if [ -x "$TOOLCHAIN/bin/python" ]; then
    if (cd "$PROJECT_DIR" && PYTHONPATH="$PROJECT_DIR/scripts" "$TOOLCHAIN/bin/python" \
            -m unittest tests.test_jobs.Jobs.test_private_recovery_protects_receipts); then
        pass "private trial recovery protects upload and export receipts"
    else
        fail "private trial receipt guard failed; inspect scripts/jobs.py and state/uploads.json handling"
    fi
    if (cd "$PROJECT_DIR" && PYTHONPATH="$PROJECT_DIR/scripts" "$TOOLCHAIN/bin/python" \
            -m unittest tests.test_fetch_licensed_visuals.LicensedVisuals.test_script_retry_reports_exact_error_and_reuses_it_in_next_prompt); then
        pass "script validation diagnostics reach the next attempt"
    else
        fail "script validation retry regression; inspect scripts/generate_script.py"
    fi
    if (cd "$PROJECT_DIR" && PYTHONPATH="$PROJECT_DIR/scripts" "$TOOLCHAIN/bin/python" \
            -m unittest tests.test_openai_metered); then
        pass "metered text routing, credential isolation and spend guard verified offline"
    else
        fail "metered fallback regression; inspect scripts/models.py, scripts/openai_metered.py and scripts/accounts.py"
    fi
fi
if [ "${1:-}" != --offline ]; then
    if curl --fail --silent --show-error --head --max-time 8 https://pypi.org/simple/ >/dev/null; then
        pass "package network reachable"
    else
        fail "package network unavailable; check runner network before online job"
    fi
    if [ -x "$TOOLCHAIN/bin/python" ]; then
        "$TOOLCHAIN/bin/python" "$PROJECT_DIR/scripts/openai_metered.py" || FAILURES=$((FAILURES + 1))
    fi
fi
if [ "$FAILURES" -ne 0 ]; then
    printf 'FAIL: doctor found %s issue(s)\n' "$FAILURES"
    exit 1
fi
echo 'PASS: doctor complete'
