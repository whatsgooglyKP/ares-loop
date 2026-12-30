import importlib.util
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("secret_guard", ROOT / "scripts" / "secret_guard.py")
assert SPEC and SPEC.loader
secret_guard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(secret_guard)


def test_sensitive_files_are_ignored_and_blocked() -> None:
    candidates = [
        ".env",
        ".env.production",
        "config/.env.local",
        "credentials.json",
        "my-credentials.json",
        "application_default_credentials.json",
        "service-account.json",
        "gcp_service_account_key.json",
        "kaggle.json",
        "token.json",
        "private.pem",
        "secrets/value.txt",
        "evals/vertex_eval_report.json",
    ]
    for path in candidates:
        result = subprocess.run(["git", "check-ignore", "--no-index", "-q", path], cwd=ROOT, check=False)
        assert result.returncode == 0, path
        assert secret_guard.sensitive(path), path


def test_existing_tracked_files_are_not_blocked() -> None:
    tracked = secret_guard.paths(subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT))
    assert [path for path in tracked if secret_guard.sensitive(path)] == []
