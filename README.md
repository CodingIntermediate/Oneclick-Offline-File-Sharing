# OneClick ⚡

OneClick is an offline **phone ↔ laptop ↔ paired-devices** file-sharing prototype. It uses a local hotspot or an existing router/Wi-Fi network — no internet connection, social-media app, login, registration, or cloud service is needed for sharing.

> **Want the full field guide?** Start at [docs/README.md](docs/README.md) for the project purpose, architecture, algorithms, user procedures, technology, security boundaries, and limitations.

## Features

- Laptop-hosted Python server and an offline mobile/laptop web interface.
- Pair with a rotating 6-digit PIN **or scan a rotating QR code**.
- QR codes rotate every **60 seconds** and contain a signed, single-use pairing ticket.
- Device detection through heartbeats and the local ARP/neighbour cache (IP/MAC when available).
- Resumable uploads with streaming large-file transfer and SHA-256 integrity verification.
- **20 GB maximum per file** and a **20 GB rolling two-day sharing quota**.
- Unlimited concurrent uploads with first-finished-first completion ordering, persistent HTTP connections, cached device discovery, and server-side hashing while data arrives.
- Large files use one direct Blob/XHR streaming request instead of many small requests; smaller files retain the resumable chunked path.
- Worker-based, bounded-chunk hashing for large files so hashing overlaps network transfer without blocking the phone interface.
- Multicast/broadcast neighbour entries are filtered out of device discovery.
- Live per-file speed, percentage, remaining-time estimate, and a batch remaining estimate.
- **Multiple-file batches:** select several large and small files at once. There is **no limit on the number of files or concurrent uploads**; eligible uploads start immediately, and completed files are shown in **first-finished-first** order. File size is not used as a priority. Each file keeps its own Pause/Resume/Cancel controls.
- **Recipient-aware multi-user sharing:** A can choose **All paired devices**, an explicit fixed recipient list, or **Only you** for a batch and override recipients for each file. Unselected devices cannot list, download, delete, receive receipts for, or see live status for recipient-only files. Multiple paired users can send and receive through the same offline laptop server.
- **Pause/Resume and Cancel** for both uploads and downloads; pause keeps the saved offset.
- **Live sharing status for your own transfers and other devices' uploads**, including progress, speed, ETA, pause state, and disconnect state. Uploads are visible only to their sender and selected recipients; receiver download activity is hidden from other devices, including the sender, in both the API and the interface.
- **Verified delivery receipts**: the receiver's browser hashes the downloaded bytes, and the authenticated server verifies that SHA-256 against the shared file before recording sender-visible completion.
- **Offline JSON export** from the **Verified deliveries** panel; export is generated locally in the browser and does not upload receipt data.
- **Save/Receive** requests permission and writes download ranges directly to disk where supported; **Download** remains available.
- **Shared**, **Sent**, and **Received** tabs keep the file lists clear: your own uploads appear in **Sent**, while incoming uploads and your downloads appear in **Received**.
- Sent and Received files are automatically grouped into **Images, Videos, Audio, Documents, Spreadsheets, Presentations, Archives, and Other files**, with search and category filters in both tabs.
- Create, rename, and delete custom categories, and move files between them from either Sent or Received. Categories and assignments are private to each browser and persist in `localStorage`.
- Received history rows include **Save/Receive** and **Download** actions while the file is still available in Shared. Download progress stays visible to the receiving device; remote download rows are hidden from the sender's Live sharing panel.
- File listing, ranged downloads, and **per-device deletion** that preserves access for other paired devices.

## Quick start — Windows laptop

1. Install [Python 3](https://www.python.org/downloads/) and enable **Add Python to PATH**.
2. Turn on **Mobile hotspot**:
   `Settings → Network & internet → Mobile hotspot`.
   An existing hotspot/router also works; both devices must be on the same local network.
3. Double-click **`start.bat`**. Keep the console open. If Windows Firewall asks, allow Python on **Private networks**.
4. Connect the phone to that hotspot.
5. On the laptop, find the local URL printed by OneClick, for example:
   `http://192.168.137.1:8080`.
   **Do not use `127.0.0.1` or `localhost` on the phone**; those refer to the phone itself.
6. Open that URL in the phone's browser. Either:
   - enter the 6-digit PIN shown on the laptop, or
   - open `http://127.0.0.1:<port>` **on the laptop**, scan the displayed QR code with the phone's camera, and let the phone open OneClick automatically.
7. Use **Share with** to choose all paired devices, a fixed recipient list, or sender-only access; each file can override that batch choice. Tap **Choose files** on the phone. You can select multiple large and small files with no limit on the number of files or concurrent uploads. Completed files are shown first-finished-first; they appear under **Shared** and are stored in `shared/`. The sender sees them under **Sent**, and the receiving device sees them under **Received**. Live sharing shows your activity and other devices' uploads, while receiver downloads remain private to the receiver.

If port `8080` is busy, OneClick tries the next port and prints the correct URL.

## Quick start — Linux / macOS laptop

```bash
cd oneclick
chmod +x start.sh
./start.sh
```

Or run:

```bash
python3 server.py
```

Use the printed laptop LAN/hotspot URL on the phone, not `127.0.0.1`.

To choose a port explicitly:

```bash
ONECLICK_PORT=9000 python3 server.py
```

If the laptop has several network interfaces and the QR code chooses the wrong one, set the hotspot address explicitly:

```bash
ONECLICK_QR_IP=192.168.137.1 python3 server.py
```

## Sharing in the other direction

Files placed in the laptop's `shared/` folder appear in the phone's **Shared** list and can be downloaded. This is a laptop-hosted phone ↔ laptop flow, not a direct phone-to-phone mesh network.

## Transfer controls and file categories

- **Shared** lists files currently stored on the laptop and available for download.
- **Sent** lists files uploaded by the current device. **Received** is device-specific: it includes uploads made by other paired devices and downloads performed by the current device, with direction labels, device name, and time. Thus, when A sends a file to B, it appears in A's **Sent** tab and B's **Received** tab—not in A's Received tab. The server filters other devices' download events out of the API response as well as hiding them from your Received list and Live sharing panel. History is stored in `shared/.oneclick/transfers.json` and is not a public file listing.
- Sent and Received rows have automatic type badges and category filters. Use **📂** to choose a category or create a custom one with **New category**. Use **Manage** to rename or delete custom categories; deleting one returns its files to automatic categories. These organizational preferences are stored only in that browser's `localStorage` under a browser-specific key; they survive re-pairing in the same browser and are not uploaded or shared with other devices.
- While a received file is still present in Shared, its Received row provides **Save/Receive** and **Download** actions. The receiving device sees its own download progress; other devices, including the sender, do not see that receiver's download row in Live sharing.
- **Pause/Resume** stops the current request without discarding completed bytes. The next attempt starts from the server's saved upload offset or the next download range.
- **Cancel** removes an active or queued upload and deletes its incomplete part file. Canceling a download stops the request and clears its in-memory partial data; a file-picker partial file may remain for you to delete manually.
- **Delete** removes a file only from the deleting device's **Shared** list and blocks that device's direct download. It does **not** delete the shared bytes or remove the file from other paired devices' Shared/Received lists. Deletion markers are stored in `shared/.oneclick/deletions.json`.
- Pause and cancel controls require the same authenticated session and upload ownership as the transfer itself; delete requires an authenticated paired session.
- Heartbeats broadcast sanitized active-transfer status to paired devices. The interface shows your own activity and other devices' uploads in a view-only Live sharing panel; controls stay with the initiating device. Other devices' download statuses are filtered out of the panel so a sender does not see the receiver's download message.
- Completed phone uploads are saved to the laptop automatically, including when the sender disconnects after completion. Interrupted incomplete uploads remain resumable rather than being marked complete.
- **Save/Receive** asks for browser save permission and writes ranges directly to the receiver's disk during the transfer. **Download** keeps the ordinary browser-download path.
- A phone browser cannot silently write to arbitrary phone storage. If it does not support the save picker, Save/Receive explains that limitation; use Download or a native app for that device.

## Verified delivery receipts and offline export

1. After a receiver saves or downloads a file, OneClick's offline SHA-256 implementation hashes the bytes in download-range order.
2. The browser sends the filename, size, receiver-computed SHA-256, transfer ID, and save method to the authenticated `/api/download/complete` endpoint.
3. The server checks the actual shared file bytes and, for uploaded files, the file-version manifest. A mismatch or stale transfer ID is rejected; it does not create a receipt.
4. A server-generated receipt records the sender (or local shared-file origin), receiver, file version (transfer ID and mtime), SHA-256, completion time, and save method. It is visible to that sender and receiver as a **completed delivery**, not as live download activity. Other devices do not receive it. The sender's view redacts the receiver's ID and name; the receiver's own view retains the full details.
5. The **Verified deliveries** panel shows the full checksum and an **Export JSON** button. The JSON is created with a local Blob download, so it works without internet and does not contact a cloud service.

Receipts are persisted in `shared/.oneclick/receipts.json` and survive server restarts. Repeating the same completion request returns the existing receipt rather than creating duplicates. The receipt is an authenticated receiver assertion checked against the server copy; it is not cryptographic proof that a physical disk write completed or a legal non-repudiation signature. Similar verification features exist in other file-sharing products, so this combination is a workflow differentiator, not a claim of guaranteed market uniqueness.

## Quota behavior

- Each individual file is limited to **20 GB**.
- Completed transfers count toward a **20 GB rolling two-day quota**.
- Active uploads count the bytes already received.
- The quota is persisted in `shared/.oneclick/quota.json` so it survives server restarts.
- Deleting a shared file, including a per-device delete, does **not** refund its completed transfer quota; the bytes remain available to other devices and this prevents delete/re-upload bypasses.
- Failed checksum transfers and explicitly canceled incomplete uploads release their partial part-file bytes.
- If the server restarts during a transfer, orphaned partial bytes are counted before the part file is removed.

## Security behind the scenes

- PIN pairing is returned only to localhost/laptop requests.
- PIN rotation every 3 minutes, with a 30-second grace period.
- Five failed pairing attempts trigger a 60-second lockout.
- QR tickets are HMAC-SHA256 signed, expire after 60 seconds, and can be consumed only once.
- QR tickets are placed in the URL fragment, not sent as an HTTP query parameter; the app removes the ticket from the address bar after pairing.
- Session tokens are HMAC-SHA256 signed with a fresh random server secret on every launch.
- Constant-time signature and checksum comparisons.
- Upload ownership, declared-size checks, sequential-offset checks, streaming remainder checks, and chunk-size limits.
- Pause, resume, cancel, download-completion, file deletion, and live-status heartbeats require authenticated paired sessions; upload controls also enforce ownership. Status fields are size- and type-checked before display.
- Mandatory sender SHA-256 verification before a file is moved into `shared/`; receiver SHA-256 verification is required for a delivery receipt.
- Receipt creation requires an authenticated paired session, binds the transfer ID to the file version, and exposes completed receipts only to their sender and receiver.
- Sanitized filenames; session tokens are sent in authorization headers, not URLs.
- Browser security headers and no external scripts, fonts, images, or CDNs.

These are prototype security measures, not a claim that the system is unbreakable. Use a trusted hotspot and keep the laptop server running while sharing.

## Performance notes

A 1 GB file in 30 seconds requires roughly **34 MB/s of sustained throughput**. That cannot be guaranteed on every hotspot because it depends on the laptop/phone Wi-Fi hardware, signal, battery saving, and other network activity.

OneClick optimizes the transfer path with 4 MB fallback chunks, one-request Blob streaming for large files, HTTP keep-alive, unlimited concurrent uploads with first-finished-first completion ordering, cached ARP lookups, reusable typed-array hashing in the browser, bounded worker-based hashing, and server-side SHA-256 while receiving. Hashing and networking can overlap without buffering the whole upload in memory. The interface reports actual speed and estimated remaining time instead of promising a fixed completion time.

On a phone, keep Chrome and the OneClick page in the foreground with the screen on. Mobile browsers can throttle background JavaScript, and battery saver can reduce hotspot throughput. A 5 GHz hotspot and keeping the devices close can also help when the hardware supports it.

## Device discovery note

Paired devices are refreshed through heartbeats. Additional devices are discovered from the laptop's local ARP/neighbour cache, so an unpaired device appears when its IP/MAC entry is visible there. Multicast, broadcast, reserved, and multicast-MAC neighbour entries are ignored because they are not physical devices. OneClick does not contact the internet to discover devices or addresses.

## Tests

```bash
python3 test_oneclick.py
python3 test_improvements.py
python3 test_recipients.py
```

The first suite checks pairing, token tampering, chunked and streaming upload resume, five concurrent interleaved uploads without a three-file cap, pause/resume offsets, cancellation cleanup, upload ownership, mandatory checksums, Unicode downloads, Received history, per-device deletion, and PIN lockout. Browser tests additionally cover two-device live status and receiver-download privacy, permission-based Save/Receive, automatic/custom categories in Sent and Received, category assignment, rename/delete and persistence, and the device-specific Sent/Received split (A's upload is in A's Sent and B's Received, not A's Received). The improvement suite also verifies that A's delete preserves B's list and download access.

The second suite checks offline QR generation, QR HTTP pairing, single-use replay protection, QR rotation/expiration, live-status broadcasting, per-file limits, rolling-quota enforcement, Received-history persistence, quota expiry, authenticated checksum receipts, replay deduplication, receipt persistence, and sender/receiver privacy. Browser validation also covers mixed large/small batches with more than three simultaneous uploads, first-finished-first completion ordering, byte-identical downloads, receiver-computed hashes, sender-visible completion, and local JSON export. Tests use temporary shared folders and small environment-overridden limits.

The recipient suite checks three-user send/receive flows, legacy all-paired uploads, per-file and sender-only recipient scopes, denied list/download/delete/receipt access for unselected devices, owner-only mid-upload recipient updates, live-status filtering, malformed recipient rejection, and recipient persistence across history reloads. Browser validation covers the batch picker, per-file overrides during active transfers, recipient labels in Sent, and byte-identical delivery to the selected users.

## Project layout

```text
oneclick/
├── server.py              # Python backend
├── qr_code.py             # offline QR/SVG wrapper
├── vendor/segno/          # vendored pure-Python QR generator + license
├── app/index.html         # offline mobile/laptop web interface
├── app/sha-worker.js      # offline large-file SHA-256 worker
├── start.bat              # Windows launcher
├── start.sh               # Linux/macOS launcher
├── test_oneclick.py       # core end-to-end tests
├── test_improvements.py   # QR/quota/limit tests
├── test_recipients.py     # selective recipients + multi-user tests
├── shared/                # accepted/shared files
├── shared/.tmp/           # temporary resumable upload parts
└── shared/.oneclick/      # quota, history, deletion markers, and verified delivery receipts
```

Segno 1.6.6 is included under the BSD 3-Clause license; see `vendor/segno/LICENSE` and `vendor/README.txt`. No QR package installation or internet access is required.

## Limitations

- All participating devices must be on the same local hotspot/network.
- The laptop must keep OneClick running.
- Restarting the server invalidates existing sessions and QR tickets; pair again. Partial uploads may need to be restarted. Explicit recipient lists are tied to paired session IDs, so recipient-only files may need to be shared again after re-pairing; legacy all-paired files remain compatible.
- Manual Download in browsers without the save-file picker retains download ranges in memory until completion; keep the tab open, especially for large downloads. Save/Receive requires a secure-context browser with the picker for direct-to-disk writing.
- Files are integrity-checked, not encrypted at rest.
