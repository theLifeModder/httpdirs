# Test and release automation

The workflow runs on relevant pushes to `main` and can be run manually
from GitHub Actions. To release a new version, increment `project.version`
in `pyproject.toml` and push to `main`. The workflow runs the sync and CLI
tests in Docker, builds both Python distributions, and tests the wheel on
an Android 15 emulator running inside Docker with KVM. The Android test uses
the official x86-64 Termux debug APK and Termux's Python to exercise downloads,
approved uploads, background updates and stopping.

When both test stages pass on `main`, GitHub Actions publishes the tested
wheel and source distribution to GitHub Releases under `v-<version>`.
It uses the repository's built-in `GITHUB_TOKEN`. An existing release with
the expected attachments is reused. The workflow leaves existing tags in place.

## Email results

In GitHub, open **Settings → Secrets and variables → Actions → Secrets**.
Add these repository secrets:

| Secret | Value |
| --- | --- |
| `SMTP_HOST` | Your email provider's SMTP hostname |
| `SMTP_USER` | SMTP account username |
| `SMTP_PASSWORD` | SMTP password or app password |
| `SMTP_FROM` | The address authorized to send from this account |
| `SMTP_TO` | Your email address |

The default port is 587 with STARTTLS. To use port 465 with implicit TLS,
set the Actions repository variable `SMTP_PORT` to `465`. The notification
job runs after successful, failed, or skipped releases and includes the
available test reports as attachments. It fails with a list of missing
secrets if SMTP is unconfigured. The Actions log and artifacts remain available
independently of email delivery.
