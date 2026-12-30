# Security

## Handling credentials

Never commit API keys, OAuth tokens, passwords, service-account JSON, or other credentials to this repository. This repository is public.

- Keep API keys in environment variables for local use, such as `GEMINI_API_KEY`, `GOOGLE_API_KEY`, `ANTHROPIC_API_KEY`, `HF_TOKEN`, `RENDER_API_KEY`, and `KAGGLE_API_TOKEN`. Store deployed application credentials in GitHub Actions secrets or the hosting provider's secret manager.
- For Vertex AI and other Google Cloud services, prefer Application Default Credentials (`gcloud auth application-default login`) locally and Workload Identity Federation or an attached service identity in hosted environments. Grant only the permissions the application needs.
- If a service-account key is unavoidable, store it outside the repository and point `GOOGLE_APPLICATION_CREDENTIALS` to its local path. Do not commit that file.
- If you use a local `.env` file, leave it untracked. Do not bypass `.gitignore` with `git add -f` to add credential files.
- Do not print credentials or include them in prompts, logs, screenshots, evaluation reports, issues, or pull requests. Review generated evaluation reports and remove sensitive data from the copy you intend to publish. Raw `vertex_eval_report` files are ignored by default.

`.gitignore` does not remove files that Git already tracks. If a sensitive file is tracked, remove it from the index with `git rm --cached <file>`.

## Local checks

Install [Gitleaks](https://github.com/gitleaks/gitleaks/releases) 8.30.1 or a compatible newer version and make sure `gitleaks` is on your PATH. Then enable the repository's hooks once per clone:

```sh
git config core.hooksPath .githooks
```

The pre-commit hook checks staged files and blocked credential filenames. The pre-push hook checks the history being pushed, which is especially important before publishing an existing local branch. These hooks work with Git on Linux, macOS, and Windows.

If you prefer the [pre-commit](https://pre-commit.com/) framework, run the following instead of setting `core.hooksPath`:

```sh
pre-commit install --hook-type pre-commit
```

The pre-commit framework option only installs the commit check; use the repository's native hooks above to enable both commit and push checks.

Run a full scan manually with:

```sh
python scripts/secret_guard.py ci
```

The **secret scanning** GitHub Actions workflow runs the same full scan on pushes and pull requests and redacts any detected secrets from its logs.

## If a credential is exposed

1. Revoke or rotate the credential immediately at the provider. Deleting the file does not invalidate a credential that was already exposed.
2. Review the provider's audit logs for unexpected use.
3. Remove the credential from the current files. If it was committed, coordinate a history rewrite with the repository owner, for example using `git filter-repo`, and have collaborators reclone afterward.
4. Update applications to use the replacement credential.

Do not report a vulnerability by posting secrets in a public issue. Use GitHub's private vulnerability reporting for this repository if it is enabled; otherwise, contact the repository owner privately through the contact information on their GitHub profile.
