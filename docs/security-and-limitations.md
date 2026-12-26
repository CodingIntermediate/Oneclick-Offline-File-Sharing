# 🛡️ Security, privacy & limitations

> ## Trust is a setting, not a slogan
> OneClick keeps transfer traffic on the local network, but local does **not** automatically mean encrypted, private from every network participant, or safe against a compromised device.

## What the implementation does

- Uses rotating six-digit PIN pairing with a short previous-PIN grace period.
- Uses HMAC-SHA256-signed, expiring, one-use QR tickets and HMAC-signed bearer tokens.
- Limits repeated PIN failures with a temporary IP-based lockout.
- Sends session tokens in authorization headers rather than URLs.
- Sanitizes filenames and validates upload ownership, declared size, offsets, chunk length, and recipient scope.
- Verifies sender-provided SHA-256 before accepting a completed upload.
- Checks receiver-computed SHA-256 against the server copy before creating a verified delivery receipt.
- Filters device-specific file lists, downloads, histories, receipts, and live-transfer visibility.
- Includes browser security headers and uses no external scripts, fonts, images, analytics, or CDNs.
- Uses per-device deletion markers rather than destroying files that other authorized devices still use.

These are useful controls for a local prototype—not a security certification.

## ⚠️ Important boundaries

### Local HTTP is not transport encryption

The application uses `http://` for local network access. HMAC protects token authenticity, but it does not encrypt file bytes, credentials, metadata, or traffic in transit. A person able to observe or interfere with the local network may pose a risk. Use a trusted private hotspot/network and do not share sensitive material when the network threat model is unacceptable.

### No end-to-end encryption

The laptop host receives and stores the file in readable form. The host operator and software running on that laptop are inside the trust boundary. Files are not encrypted at rest by OneClick.

### LAN access, not internet access

The server binds to all IPv4 interfaces so nearby devices can reach it. Keep firewall restrictions in place. Do not configure public port forwarding or expose the server to the internet.

### Pairing sessions reset on process restart

The random HMAC secret and active device registry are in memory. Restarting the server invalidates tokens and QR tickets and requires devices to pair again. Explicit fixed recipient lists use paired session identities and can require re-sharing after restart/re-pairing.

### Browser and operating-system constraints

- Background mobile tabs may be throttled; keep the page foregrounded and screen awake for large transfers.
- Save/Receive depends on browser file-picker support and secure-context rules. Use Download if unavailable.
- Some download fallback paths retain partial bytes in browser memory until completion.
- ARP/neighbour-based device discovery varies by OS, network, and cache state; it is best-effort.

### Receipt meaning is deliberately narrow

A receipt means the authenticated receiver submitted a digest matching the server's file/version and the server recorded completion. It is not proof of physical disk persistence, who physically operated the device, a legal signature, or non-repudiation.

### Prototype availability and scale

The built-in threaded HTTP server is designed for local usability and testing, not adversarial internet exposure, high-availability service, or large-scale multi-tenant hosting. Concurrent transfers compete for the same Wi-Fi, CPU, disk, and battery resources.

## Data and privacy inventory

| Data | Location / visibility |
|---|---|
| Completed file bytes | Laptop `shared/` directory; access depends on recipient scope and per-device deletion state |
| Incomplete upload parts | `shared/.tmp/`; cancel/cleanup and restart behavior are documented in the README |
| Transfer history | `shared/.oneclick/transfers.json`; responses are filtered for the authenticated device |
| Quota events | `shared/.oneclick/quota.json` |
| Deletion markers | `shared/.oneclick/deletions.json` |
| Verified receipts | `shared/.oneclick/receipts.json`; visible to sender and receiver with sender-side receiver identity redaction |
| Custom categories/assignments | Browser `localStorage`; private to that browser profile, not uploaded to the server |
| PIN failures, active devices, secret | Process memory; reset on restart |

The host's operating system, backup software, malware protection, and manual file handling remain relevant to privacy.

## Safe-use checklist

- [ ] Use a hotspot or Wi-Fi network you trust and control.
- [ ] Allow the server through the firewall only on a private network/profile.
- [ ] Do not expose the port to the public internet.
- [ ] Pair only devices you recognize; use explicit recipients for private files.
- [ ] Keep the host laptop physically and digitally trusted.
- [ ] Review shared files and metadata retention after the transfer.
- [ ] Treat hashes as integrity checks, not encryption or identity proof.
- [ ] Keep backups separately if the files matter.

## Recovery and data lifecycle notes

- Canceling an upload removes its incomplete part; a process crash can leave temporary data requiring inspection.
- Deleting a file from one device does not reclaim its bytes or completed quota and does not remove access for other devices.
- Completed quota is rolling and persisted; deletion does not reset it.
- A server restart loses session continuity. Persisted file/history/quota/receipt metadata remains on disk, but active transfers and access identities do not all survive transparently.

For usage steps and operational recovery, see [User guide](user-guide.md). For the implementation map, see [System architecture](architecture.md).
