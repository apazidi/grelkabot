"""Local pre-commit guard. Scans index contents, never echoes matched strings."""
import os
from pathlib import PurePosixPath
import re
import subprocess
import sys

DENY = re.compile(r'(^|/)(archive|private|data|secrets|\.ssh|logs|__pycache__)(/|$)|'
                  r'(^|/)(\.env[^/]*|config[^/]*\.json|id_rsa[^/]*|id_ed25519[^/]*)$|'
                  r'\.(pem|key|pfx|p12|crt|db|env|log|zip|tar|gz|sql|dump|bak|token|sqlite3?)(-.+)?$', re.I)
MATCH = [
    rb'\b\d{6,14}:[a-zA-Z0-9_-]{25,}',
    rb'-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----',
    rb'\b(?:github_pat_|gh[pousr]_|sk-)[a-zA-Z0-9_-]{20,}',
    rb'(?i)\b(?:bot_token|webhook_secret|api_key|password)\b["\x27]?\s*[:=]\s*(?!secrets\.token_urlsafe\()["\x27]?[a-z0-9_:/+.-]{20,}',
    rb'SQLite format 3\x00'
]


def git(*args):
    return subprocess.check_output(["git", *args])


def safe(path, data):
    return not DENY.search(path) and not any(re.search(rule, data) for rule in MATCH)


def main():
    root = os.fsdecode(git("rev-parse","--show-toplevel").strip())
    os.chdir(root)
    failed = []
    files = git("diff","--cached","--name-only","--diff-filter=ACMRT","-z").split(b"\0")
    for raw in filter(None, files):
        name = os.fsdecode(raw)
        if not safe(name, git("show", ":" + name)):
            failed.append(PurePosixPath(name).as_posix())
    if failed:
        print("Commit blocked. Check private data in", *failed, sep="\n",file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
