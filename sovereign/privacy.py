"""One text boundary for model input, persistent transcripts and exports."""

import os
import re
from urllib.parse import quote

MASK = "[redacted]"
# Model registries can reference custom names without a KEY or TOKEN suffix.
credential_names: set[str] = set()

HEADERS = re.compile(
    r"""(?im)\b((?:set-)?cookie|authorization)\s*["']?\s*[:=]\s*[^\r\n]*"""
)
LABELED = re.compile(
    r"""(?ix)\b((?:[a-z0-9]+[-_]){0,6}(?:api[-_ ]?key|token|password|passwd|secret|session(?:id)?|signature|cookie))"""
    r"""(["']?\s*[:=]\s*["']?)(?:bearer\s+)?[^\s,;&#"']+"""
)
INLINE = re.compile(
    r"(?i)\b(?:bearer\s+\S+|(?:sk-|gh[pousr]_|github_pat_|xox[baprs]-)[\w-]{8,}|"
    r"eyJ[\w-]+\.[\w-]+\.[\w-]+|(?:approve|reject)\s+[a-f0-9]{12}\b)"
)
ENV_SECRET = re.compile(r"(?:KEY|TOKEN|PASSWORD|PASSWD|SECRET|COOKIE)$", re.I)


def redact(text, extra=()):
    secrets = set(extra)
    for name, value in os.environ.copy().items():
        if (
            name in credential_names
            or ENV_SECRET.search(name)
            or (name.startswith("SO_PRIVATE_") and not name.endswith("_BASE_URL"))
        ):
            secrets.add(value)
    for value in sorted(filter(None, secrets), key=len, reverse=True):
        text = text.replace(value, MASK).replace(quote(value, safe=""), MASK)
    text = re.sub(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)",
        MASK,
        text,
    )
    text = HEADERS.sub(r"\1: " + MASK, text)
    text = LABELED.sub(r"\1\2" + MASK, text)
    text = re.sub(r"(https?://)[^/\s]+@", r"\1" + MASK + "@", text, flags=re.I)
    return INLINE.sub(MASK, text)


def clean_data(value):
    if isinstance(value, dict):
        return {k: clean_data(v) for k, v in value.items()}
    if isinstance(value, list):
        return [clean_data(v) for v in value]
    return redact(value) if isinstance(value, str) else value
