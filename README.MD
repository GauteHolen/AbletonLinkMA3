# Ableton Link to MA3 OSC

A desktop application that listens to Ableton Link beats and sends MA3 speedmaster commands over OSC.

![Ableton Link to MA3 OSC screenshot](assets/screenshot.png)

## Run from source

Install the packages in `requirements.txt` in a Python environment, then run:

```sh
python src/app.py
```

Ableton Link and the MA3 OSC receiver must be enabled and reachable on the network. The application starts Link synchronization on launch; Link uses 120 BPM until a peer supplies a tempo. UDP does not confirm delivery, so a running indicator does not guarantee that the console received the messages.

## Usage

- Click **Help** to open the setup notes from `src/help.txt`. The file is included in packaged builds.
- Set the MA3 IP address or host, OSC port, and optional OSC prefix. The default destination is `127.0.0.1:8000`. An empty prefix sends to `/cmd`; `/gma3` sends to `/gma3/cmd`. Prefixes must begin with `/` and must not end in `/`.
- Select a **Local OSC interface** and IP address to bind the OSC sender's source address, or use **Automatic** for system routing. The operating system still chooses the network route; this does not change Ableton Link networking. Use Refresh after network changes. If a saved or selected interface is unavailable when loading or refreshing, the app warns and uses automatic routing; save the patch to keep that change. A selected address must match the MA3 destination's IP family and be able to route to it. Later socket errors are shown in the sync status.
- Add up to 16 speedmasters, each with a unique, positive MA3 speedmaster number. Remove a row with its Remove button. Committed valid edits are applied on the next Link beat; invalid settings are shown and the previous valid settings remain active.
- The resync dropdown uses `FastSync`. The adjustment dropdown supports `LearnSpeed`, `Learn`, `ReSync`, and `FastSync`.
- OSC output starts automatically. Use **Stop OSC** to stop sending while keeping Ableton Link and its indicators running; **Start OSC** resumes on the next beat and resynchronizes all active speedmasters. The output state is retained if the Link worker is restarted.
- The interval is measured in Link beats. The adjustment command is sent every beat, and the resync command is also sent on the first beat and periodically afterwards. With the current implementation, an interval of 1 resyncs every two beats.
- Click **Reset speedmasters** to reset all active speedmaster beat counts together on the next Link beat. That beat sends their resync commands; their individual intervals continue from the new shared starting point. Reset is unavailable while OSC output is stopped; a pending reset is applied when output resumes.
- **Multiplier is saved but does not currently change timing.** It accepts values from 0.01 to 1000 with up to four decimal places.
- The beat light flashes for Link beats. The displayed BPM and the number of other Link peers are refreshed on each beat; both are unavailable while synchronization is stopped. The Link API does not provide peer names or identities. Synchronization errors are displayed next to the indicators; use Restart sync after correcting the problem.
- Use File > Save or Save As to save a JSON patch, and File > Open or Open Recent to load one. Changes are not saved automatically; the application prompts before discarding them. The last successfully saved or opened patch is restored on startup. If it is unavailable or invalid, an error is shown and the default patch is used.

## Build a desktop bundle

Install build dependencies with `python -m pip install -r requirements-build.txt`, then run:

```sh
python -m PyInstaller --noconfirm AbletonLinkOSCSync.spec
```

Build on the operating system and architecture you intend to run on. The generated application is in `dist/`; macOS produces `dist/AbletonLinkOSCSync.app`, using `assets/logo.png` as its icon. Distribution to other macOS machines may require signing and notarization. Patch files and recent-file settings are stored outside the application bundle.

On macOS, if a file-provider or synchronized folder adds Finder metadata that prevents bundle signing, build to a local non-synchronized directory using `--distpath` and `--workpath`, then sign or notarize as appropriate for distribution.

Pushing a tag beginning with `v` runs the GitHub Actions release workflow. It builds, Developer ID signs, and notarizes the macOS bundle, then uploads `AbletonLinkMA3-macOS.zip` to a GitHub release. This distributes the app through GitHub, not the Mac App Store.

The workflow requires the repository secrets `APPLE_CERTIFICATE_BASE64` (a base64-encoded Developer ID Application `.p12` including its private key), `APPLE_CERTIFICATE_PASSWORD`, `APPLE_API_KEY_BASE64` (a base64-encoded App Store Connect team API `.p8` key), `APPLE_KEY_ID`, and `APPLE_ISSUER_ID`. Keep the private keys and passwords secret. Local builds remain ad-hoc signed unless `MACOS_CODESIGN_IDENTITY` is set to a valid signing identity.

## Tests

Run `QT_QPA_PLATFORM=offscreen python -m unittest discover -s tests` for the focused tests. Real Link peers and an MA3 console are needed to verify network interoperability.