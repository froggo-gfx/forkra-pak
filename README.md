# Forkra

Forkra is an open, non-commercial fork of the type design application
[Fontra](https://github.com/fontra/fontra) and its desktop host
[Fontra Pak](https://github.com/fontra/fontra-pak).

Forkra standalone runs on Windows only for now.

The editor code lives in the [Forkra repository](https://github.com/froggo-gfx/forkra).
This repository holds the desktop host and the packaging.

## Build the Windows app

You need Python 3.11 or higher, Git and Node.js. In a virtual environment, install the requirements. This downloads the Fontra fork and bundles its client:

```
pip install -r requirements.txt -r requirements-dev.txt
```

> [!NOTE]
> The standalone app needs the Microsoft Edge WebView2 runtime. It comes with Windows 11, and the app installs it at launch if it's missing.

To build the standalone app, run:

```
pyinstaller FontraPak.spec -y
```

To build the standard browser-based version, run:

```
pyinstaller FontraPak.spec -y -- --type browser
```

The result is a folder, not a single file. Copy the whole folder to the destination.


## Run from source

Set up a Python 3.11 (or higher) virtual environment, install the requirements
from `requirements.txt`, then run:

    python scripts/fetch_webview2_sdk.py
    python FontraPakMain.py

To run the browser-based version instead, skip the WebView2 download and run:

    python ForkraBrowser.py


## Crash reports

Forkra keeps its logs in `%LOCALAPPDATA%\Forkra\logs` and sends nothing.

| File | What it holds |
| --- | --- |
| `forkra.log` | The window: session summary, failures, page errors |
| `server.log` | The font server |
| `forkra-fault.log`, `server-fault.log` | Native faults |
