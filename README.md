# httpdirs

## About

httpdirs synchronizes the contents of `MyStuff`, `Documents`, and `Downloads`
from Android shared storage into `mystuff`, `documents`, and `downloads` in the
current terminal directory. If the source has Android's standard `Download`
folder instead of `Downloads`, it uses that folder. It was created so that
Termux can provide access to shared files over localhost while the terminal
inside Acode works with ordinary local paths.

The first pass copies server-only files and asks before uploading local-only
files. When both copies exist and differ, the default uses the newer file
modification time when it can order the two timestamps. Serving a file does
not change its modification time. Standard HTTP dates have one-second
precision, so differences within the same reported second require a choice.
Restored or copied files can have misleading timestamps. Use `--master ask`
if you want to choose in those cases yourself. Files with identical contents
require no action.

When a choice is needed, enter `l` for local, `s` for server, `la` to use local
for all remaining conflicts, or `sa` to use server for all remaining conflicts.
Uppercase `Q` stops the pass without starting a background worker. Copies
already made are kept. Neither side treats missing files as deletion requests.

After the first pass, the background worker applies the same rules for decisions
it can make without a prompt. It logs and skips newly encountered files that
still need a decision because it has no terminal input. Run `httpdirs stop`
and then `httpdirs serve` again to resolve them. The startup message gives the
log path. Keep Termux and the Acode terminal session alive while syncing.
Avoid editing the same file on both sides at the same time.

Python's stock `http.server` supports downloads. The included
`httpdirs-server` uses the same module and adds the conditional POST uploads.
It listens on the phone's loopback interface. Other local apps can reach
loopback, so serve only the files you intend to make accessible.

## Requirements

### Traditional Android setup

- Termux with Python 3.9 or later and pip. Grant Termux shared-storage access
  so it can read the source files and write approved uploads.
- Acode's built-in terminal with Python 3.9 or later, pip, and a writable
  destination such as `/public`. Pip installs Click as a dependency.
- An HTTP server in Termux serving the folder that contains `MyStuff`,
  `Documents`, and `Downloads` (or Android's `Download`). The default
  address is `http://127.0.0.1:8085/`. Use the included `httpdirs-server`
  for two-way sync.

### With an existing HTTP server

The client can run in a POSIX terminal with Python 3.9 or later and pip.
Termux is optional when you already have a compatible server reachable on the
same device via localhost. The server must provide Python `http.server`-style
directory listings and serve the relevant files over HTTP. A read-only server
can handle downloads. Uploads require the conditional POST protocol implemented
by `httpdirs-server`. The client uses the HTTP `Last-Modified` header for
automatic conflict resolution and asks when it lacks a usable timestamp.

## CLI

| Command | Arguments and options |
| --- | --- |
| `httpdirs serve FOLDERPATH` | Start from a path relative to the server's root, such as `.` or `"Project Files"`. A localhost HTTP URL also works. The destination is the current directory. By default, relative paths use port 8085. |
| `--master server\|local\|ask` | Option for `serve`. For conflicting copies, `server` downloads over the local version, `local` uploads over the server version, and `ask` prompts during reconciliation. Omitting it uses modification times where reliable. These options don't approve uploads of local-only files. |
| `--interval SECONDS` | Option for `serve`. Seconds between background passes. Default is 15. |
| `httpdirs stop [FOLDERPATH]` | Stop jobs rooted at the given local folder and its descendants. Defaults to the current directory. |
| `httpdirs-server FOLDERPATH [--port PORT]` | Serve a local folder with download and upload support. Default port is 8085. |
| `--help` | Show help for the command or subcommand. |

## Install

Requires Python 3.9 or later. Install the project with pip in both Termux and
Acode's terminal. If transfer is needed, copy the source folder to a readable
location in Termux and to **Terminal Public** in Acode, which is `/public`
inside Acode's terminal.

```sh
python -m pip install /path/to/httpdirs
```

If your Python installation requires a virtual environment, activate one before
installing and before running the commands:

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install /path/to/httpdirs
```

In Termux, run `termux-setup-storage` once if needed, then keep the server running:

```sh
httpdirs-server "$HOME/storage/shared"
```

In Acode's terminal:

```sh
mkdir -p /public/shared-copy
cd /public/shared-copy
httpdirs serve . --master ask
```

## Contribute

Fork [thelifemodder/httpdirs](https://github.com/thelifemodder/httpdirs), create
a branch for your change, and open a pull request against `main`. Describe the
behavior you changed and how you tested it. For sync changes, use disposable
local and server directories with both matching and conflicting files.
