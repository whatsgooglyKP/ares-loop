"""Prevent credential files and secrets from being committed or pushed."""

from __future__ import annotations

import argparse
import fnmatch
import shutil
import subprocess
import sys
from pathlib import PurePosixPath

FILE_PATTERNS = [
    ".env*",
    "*.env",
    "*.env.local",
    "*credentials*.json",
    "application_default_credentials*.json",
    "adc.json",
    "*service-account*.json",
    "*service_account*.json",
    "*serviceaccount*.json",
    "gcp-key*.json",
    "gcp_key*.json",
    "gcloud-key*.json",
    "GCP_SA_KEY_JSON*",
    "client_secret*.json",
    "client_secrets*.json",
    "token.json",
    "tokens.json",
    "*access_token*.json",
    "kaggle.json",
    "kaggle_secrets*",
    "secrets.json",
    "secret.json",
    "*secrets*.yaml",
    "*secrets*.yml",
    "*.pem",
    "*.key",
    "*.p8",
    "*.p12",
    "*.pfx",
    "*.jks",
    "id_rsa",
    "id_dsa",
    "id_ecdsa",
    "id_ed25519",
    ".netrc",
    "_netrc",
    ".pgpass",
    ".git-credentials",
    ".npmrc",
    ".pypirc",
    "storage_state*.json",
    "storageState*.json",
    "vertex_eval_report*.json",
    "vertex_eval_report*.jsonl",
]
DIRECTORIES = {".gcloud", ".aws", ".azure", ".kaggle", ".secrets", "secrets", "credentials"}


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args])


def sensitive(path: str) -> bool:
    p = PurePosixPath(path.lower().replace("\\", "/"))
    name = p.name
    if any(fnmatch.fnmatchcase(name, pattern.lower()) for pattern in FILE_PATTERNS):
        return True
    parents = p.parts[:-1]
    if any(part in DIRECTORIES for part in parents):
        return True
    return any(a == ".config" and b == "gcloud" for a, b in zip(parents, parents[1:], strict=False))


def paths(data: bytes) -> list[str]:
    return [p for p in data.decode("utf-8", errors="surrogateescape").split("\0") if p]


def check_paths(files: list[str]) -> bool:
    blocked = sorted({p for p in files if sensitive(p)})
    for p in blocked:
        print(
            f"Blocked sensitive file: {p}. Remove it from Git and keep credentials outside the repository.",
            file=sys.stderr,
        )
    return not blocked


def history_paths(revision: str) -> list[str]:
    """Return paths introduced or modified by any commit reachable from revision."""
    data = git(
        "log",
        "--format=",
        "--name-only",
        "-z",
        "-m",
        "--root",
        "--diff-filter=ACMR",
        revision,
        "--",
    )
    result = []
    for p in paths(data):
        p = p.lstrip("\n")
        if p:
            result.append(p)
    return result


def scan(args: list[str]) -> bool:
    exe = shutil.which("gitleaks")
    if not exe:
        print(
            "Gitleaks is not installed or not on PATH. See SECURITY.md for setup instructions.",
            file=sys.stderr,
        )
        return False
    command = [exe, *args, "--redact=100", "--no-banner", "--max-archive-depth=3"]
    return subprocess.run(command, check=False).returncode == 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["pre-commit", "pre-push", "ci"])
    parser.add_argument("remote", nargs="*")
    args = parser.parse_args()
    ok = True

    if args.mode == "pre-commit":
        staged = paths(git("diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"))
        ok = check_paths(staged)
        ok = scan(["git", ".", "--pre-commit", "--staged"]) and ok
    elif args.mode == "pre-push":
        for line in sys.stdin:
            parts = line.split()
            if len(parts) != 4:
                continue
            local_sha = parts[1]
            if set(local_sha) == {"0"}:
                continue
            commit = git("rev-parse", f"{local_sha}^{{commit}}").decode().strip()
            ok = check_paths(history_paths(commit)) and ok
            ok = scan(["git", ".", f"--log-opts=--diff-merges=first-parent {commit}"]) and ok
    else:
        ok = check_paths(paths(git("ls-files", "-z")))
        ok = check_paths(history_paths("--all")) and ok
        ok = scan(["git", ".", "--log-opts=--all --diff-merges=first-parent"]) and ok
        ok = scan(["dir", "."]) and ok
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
