#!/data/data/com.termux/files/usr/bin/bash
set -euo pipefail

# Execute using Termux's own Python and app UID on the virtual device.
export TERM=dumb
# Use the signed official repository directly. The app's bundled pkg mirror
# discovery can fail on defunct mirrors before it reaches apt.
printf '%s\n' 'deb https://packages-cf.termux.dev/apt/termux-main stable main' > "$PREFIX/etc/apt/sources.list"
apt-get -o Acquire::Retries=3 update
apt-get -o Acquire::Retries=3 -o Dpkg::Options::=--force-confnew install -y python python-pip
cd "$HOME/httpdirs-test"
python -m venv --system-site-packages --without-pip venv
export PATH="$PWD/venv/bin:$PATH"
python -m pip install --no-index --find-links wheels httpdirs
httpdirs --help
httpdirs-server --help

export XDG_STATE_HOME="$PWD/state"
# Termux private storage stands in for Android shared storage, which needs a user-granted permission.
shared="$PWD/shared"
mkdir -p "$shared"/{MyStuff,Documents,Download} local/documents
printf 'from shared storage' >"$shared/MyStuff/down.txt"
printf 'from inside Termux' >local/documents/up.txt
httpdirs-server "$shared" >server.log 2>&1 &
server=$!
trap 'httpdirs stop "$PWD" || true; kill "$server" 2>/dev/null || true' EXIT
python - <<'PY'
import time
from urllib.request import urlopen
for attempt in range(60):
    try:
        with urlopen("http://127.0.0.1:8085/", timeout=1):
            break
    except OSError:
        time.sleep(0.25)
else:
    raise SystemExit("Termux HTTP server did not start")
PY
cd local
printf 'y\n' | httpdirs serve . --master server --interval 1
test "$(cat mystuff/down.txt)" = 'from shared storage'
test "$(cat "$shared/Documents/up.txt")" = 'from inside Termux'
printf 'updated on Android' >"$shared/MyStuff/down.txt"
for ((attempt=0; attempt<40; attempt++)); do
    if [[ $(cat mystuff/down.txt) == 'updated on Android' ]]; then break; fi
    sleep 0.25
done
test "$(cat mystuff/down.txt)" = 'updated on Android'
httpdirs stop | grep 'Stopped 1 sync job'
printf 'PASS: Android Termux installed the wheel, downloaded, uploaded, synced and stopped.\n'
