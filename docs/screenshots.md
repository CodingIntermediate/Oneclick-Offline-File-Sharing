# 🖼️ OneClick screen tour

> ## Three moments. One local handoff.
> The supplied captures show the host pairing screen, the connected device view, and the shared-file workflow.

## 1. Home & pairing — the front door

**What this screen shows:** the laptop's QR pairing code, rotating PIN, and LAN address, alongside the OneClick welcome/pairing instructions.

**What to do:** connect the phone to the same network, then scan the current QR or enter the current PIN on the phone. Use the laptop's LAN address from the page—not `127.0.0.1` on the phone.

⚠️ **Before publishing:** the supplied capture includes a pairing code and local-network details. Redact the PIN and consider masking the local IP before committing the screenshot to a public repository. Pairing codes rotate, but avoid publishing active credentials.

**Suggested asset name:** `01-home-pairing.png`

## 2. Connected view & available devices — the control room

**What this screen shows:** the connected state, host identity, QR/PIN panel, and devices currently visible on the hotspot. A device marked **Not paired** is discovered on the network but has not completed OneClick pairing.

**What to do:** verify the device you intend to send to is paired. Device discovery is best-effort; seeing a device on the local network does not itself grant it paired access.

**Suggested asset name:** `02-connected-devices.png`

## 3. Shared files & transfer history — the handoff desk

**What this screen shows:** recipient scope, the rolling quota indicator, file selection/drop area, Shared/Sent/Received tabs, and file actions.

**What to do:** choose recipients before sending. Use **Shared** for files currently available to this device, **Sent** for your uploads, and **Received** for incoming uploads and your own downloads. Use **Save/Receive** or **Download** as appropriate; deletion from Shared is per-device.

**Suggested asset name:** `03-shared-files-history.png`

## 📥 Add the image assets

The screenshots are visible in the conversation attachment, but their image files are **not present in the project workspace**. To embed them in this guide, save the three sanitized PNG files into a `docs/screenshots/` folder using the suggested names above. Then add these Markdown image references beneath the matching sections:

- `![OneClick home and pairing screen](screenshots/01-home-pairing.png)`
- `![OneClick connected devices screen](screenshots/02-connected-devices.png)`
- `![OneClick shared files and history screen](screenshots/03-shared-files-history.png)`

Do not commit a screenshot that exposes a live PIN, private file names, or network details you do not want public. The captures in the conversation are not altered or copied by this document; the text tour records their visible content until the image assets are added.
