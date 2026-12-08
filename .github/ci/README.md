# Test and release automation

The workflow runs on every push to `main` and can be run manually from GitHub
Actions. It only tests and releases when `project.version` in `pyproject.toml`
differs from the version before the push (manual runs always proceed). To
release a new version, increment `project.version` and push to `main`. It runs the sync and CLI
tests in Docker, builds both Python distributions, and tests the wheel on
an Android 15 emulator running inside Docker. It uses the host's KVM when available and falls back to
slower software emulation otherwise. The Android test uses
the official x86-64 Termux debug APK and Termux's Python to exercise downloads,
approved uploads, background updates and stopping, using a private Termux
directory in place of Android shared storage.

When both test stages pass on `main`, GitHub Actions publishes the tested
wheel and source distribution to GitHub Releases under `v-<version>`.
It uses the repository's built-in `GITHUB_TOKEN`. An existing release with
the expected attachments is reused. The workflow leaves existing tags in place.

## Results

The Actions log and the `httpdirs-test-results` artifact hold the test reports.
For emails about each run, use GitHub's own notification settings under
**Settings → Notifications → Actions**.
