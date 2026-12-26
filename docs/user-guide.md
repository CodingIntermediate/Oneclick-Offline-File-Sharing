# 🚀 User guide & operating procedures

> ## Mission: move the file, keep control
> Start the host. Join the same network. Pair the device. Choose the recipient. Watch the handoff.

## ✅ Before you begin

- A laptop running Python 3.
- A phone/computer with a modern browser.
- Both devices connected to the same local hotspot or router.
- A trusted private network. Do not use OneClick on an untrusted public hotspot for sensitive files.
- Enough disk space for the files and incomplete upload parts.

## 1. Start the laptop host

### Windows

1. Install Python 3 and enable **Add Python to PATH** during installation.
2. Turn on **Mobile hotspot** (`Settings → Network & internet → Mobile hotspot`) or connect the laptop to a router/Wi-Fi network.
3. Double-click `start.bat`.
4. Keep the terminal window open. If Windows Firewall prompts, allow Python only on a trusted **Private** network.
5. Note the local URL and pairing details printed/displayed by OneClick.

### Linux / macOS

1. From the project directory, make the launcher executable if needed: `chmod +x start.sh`.
2. Run `./start.sh`, or start directly with `python3 server.py`.
3. Keep the terminal open and note the LAN URL.

If port 8080 is occupied, the server tries another port and reports it. To select a base port, set `ONECLICK_PORT` before starting. When multiple interfaces cause the QR to advertise the wrong address, set `ONECLICK_QR_IP` to the laptop's reachable hotspot IPv4 address.

## 2. Pair a phone or another computer

1. Connect the client to the same hotspot/router as the laptop.
2. On the client, open the exact LAN URL printed by the host, e.g. `http://192.168.137.1:8080`.
3. Enter a recognizable device name.
4. Pair using either:
   - the current six-digit PIN shown on the laptop; or
   - the current QR code shown on the laptop.
5. Confirm the connected state and device appears in the Devices panel.

⚠️ Do **not** enter `127.0.0.1` or `localhost` on a phone. Those addresses refer to the phone itself. QR/PIN rotations are expected; use the currently displayed value.

## 3. Send files from a device

1. Open **Share with** and choose **All paired devices**, explicit recipients, or **Only you**.
2. Choose **Apply to all files** if you want the same recipient scope for the batch.
3. Tap **Choose files** or drag files into the drop zone. Multiple files can be selected.
4. Review per-file recipient settings before or during an eligible active upload.
5. Watch each transfer's progress, speed, and ETA. Completed files appear in first-finished-first order, not file-size order.
6. Pause/resume as needed. Cancel an upload if it should stop and its incomplete part be removed.
7. Find your uploads in **Sent**. Authorized receiving devices find incoming files in **Received** and **Shared** as applicable.

The configured defaults are 20 GiB per file and a rolling 20 GiB over two days. Quota indicators in the UI show remaining allowance.

## 4. Receive and save files

1. Open **Shared** to browse files available to your device, or **Received** to see incoming uploads and your own downloads.
2. Use search and automatic categories. Create/rename/delete custom categories or move a file between categories; these organizational choices are stored only in that browser.
3. Select **Save/Receive** to request permission and write ranges directly to disk where the browser supports the File System Access API.
4. Select **Download** for the browser's ordinary download path.
5. Keep the OneClick tab open during large transfers, especially if the browser cannot save directly to disk.
6. After successful download, check **Verified deliveries** for the completed receipt and SHA-256.

### Files placed on the laptop

A file placed manually in the laptop's `shared/` folder can be available in the Shared list. This does not create a direct device-to-device network path; transfers still go through the laptop host.

## 5. Pause, resume, cancel, delete

| Action | Result |
|---|---|
| Pause upload | Stops current request while keeping the accepted upload offset |
| Resume upload | Continues from the server's saved part-file offset |
| Cancel upload | Stops queued/active upload and removes its incomplete part |
| Pause/resume download | Stops or continues the receiving browser's range requests |
| Cancel download | Stops the download; in-memory partial data is discarded; a browser-selected partial file may need manual cleanup |
| Delete from Shared | Hides access only for the device that requested deletion; it does not erase the shared bytes for everyone |
| Disconnect | Ends this browser session; it does not shut down the host process |

## 👥 Role-based quick cards

### Host operator

**Do:** start on the intended private network, share the printed LAN URL, keep the laptop awake, watch free disk space, stop the server when sharing ends.

**Avoid:** exposing the port through router forwarding, broad firewall rules, or a public interface.

### Sender

**Do:** verify recipient scope, keep the source browser open until completion, wait for integrity validation, communicate the intended filename.

**Avoid:** choosing “All paired devices” automatically when files are meant for one person.

### Receiver

**Do:** use the correct paired browser, choose Save/Receive when supported, verify the delivery receipt, and store important files in a location you control.

**Avoid:** treating a visible row as proof that a file was physically saved; the receipt has a narrower meaning described in [Security & limitations](security-and-limitations.md).

## 6. Stop and clean up

1. Let active transfers finish or cancel them deliberately.
2. Close the host server with `Ctrl+C` in its terminal (or close the launcher window).
3. Decide whether to retain shared files in `shared/`; delete files through the UI or manage the directory after stopping the server.
4. Remember that metadata under `shared/.oneclick/` includes transfer history, quota events, deletion markers, and receipts.

## 🛠️ Troubleshooting

| Symptom | Check |
|---|---|
| Phone page cannot open | Same network? Use laptop LAN URL, not localhost. Check host firewall and that server terminal is still running. |
| QR opens wrong address | Set `ONECLICK_QR_IP` to the hotspot/router-facing laptop IPv4 and restart. |
| PIN rejected | Read the current host PIN; it rotates every three minutes. Check lockout after repeated failures. |
| Device does not appear | Refresh/reconnect, verify same network, and allow a heartbeat. Neighbor-cache discovery is best-effort and OS-dependent. |
| Upload stalls or fails | Keep phone/browser foregrounded, disable battery saver temporarily, check disk/quota/network, then resume or retry. |
| Save/Receive unavailable | Browser/device does not support the file picker in this context. Use Download instead. |
| Sessions fail after restart | Expected: server tokens and paired session registry are process-local. Pair again; explicit-recipient files may need to be shared again. |

For security boundaries and recovery details, see [Security & limitations](security-and-limitations.md).
For the visual walkthrough of pairing, connected devices, and shared files, see the [screenshot tour](screenshots.md).
