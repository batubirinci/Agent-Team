#!/bin/bash
# A local prompt guard, not an authorization service. Never execute or echo hook input.
# Only literal inspections fall through to normal host permissions. Anything else asks.
cd / || exit 2
exec /usr/bin/env -i PATH=/usr/bin:/bin /usr/bin/python3 -I -S -c '
import json
import re
import sys

LIMIT = 1024 * 1024
INSPECTION = re.compile(
    r"pwd|git(?: -C /[A-Za-z0-9_./-]+)? "
    r"(?:status(?: --short| --porcelain(?:=v1)?)?|rev-parse (?:HEAD|--show-toplevel)|branch --show-current)"
)


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def invalid(_):
    raise ValueError


try:
    raw = sys.stdin.buffer.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique, parse_constant=invalid)
    if data["hook_event_name"] != "PreToolUse" or data["tool_name"] != "Bash":
        raise ValueError
    cmd = data["tool_input"]["command"]
    if not isinstance(cmd, str) or not cmd.strip() or "\0" in cmd:
        raise ValueError
    cmd.encode("utf-8")
except (KeyError, TypeError, ValueError, RecursionError):
    print("Agent Team: geçersiz Bash kanca girdisi. İşlem durduruldu.", file=sys.stderr)
    sys.exit(2)

if not INSPECTION.fullmatch(cmd):
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "ask",
        "permissionDecisionReason": "Agent Team: komutu kontrol et. Bu izin yayın onayı değildir."
    }}))
'
