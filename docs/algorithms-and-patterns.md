# 🧠 Algorithms & design patterns

> ## The invisible choreography
> Pairing is short-lived. Uploads are offset-aware. Bytes are hashed as they move. Access is decided for each device—not assumed for the whole room.

This document explains the algorithms and patterns visible in the current implementation. It avoids treating prototype controls as cryptographic guarantees.

## 🔐 Pairing and session authentication

### Rotating PIN

- The host creates a random six-digit PIN.
- It rotates every 180 seconds; the previous code remains valid during a 30-second grace period.
- Pairing failures are tracked by client IP; five failures trigger a 60-second lockout within the configured failure window.
- The PIN is returned by `/api/status` only to localhost requests so the host can display it.

### One-time QR ticket

- QR pairing tickets are random, HMAC-SHA256-signed, and expire after the configured TTL (60 seconds by default).
- A successful use consumes the current ticket; replay and expired tickets fail.
- The ticket is carried in the URL fragment (`#...`), which browsers do not send as an HTTP request path/query.
- `qr_code.py` creates an SVG locally via vendored Segno. PIN remains a fallback if QR generation is unavailable.

### Bearer session token

After pairing, the server creates a token containing a device ID, expiry, and HMAC signature. Signature checks use constant-time comparison. The signing secret is fresh per process and is not stored on disk; therefore a server restart requires pairing again.

**Boundary:** HMAC signing authenticates the token to this running server; it does not encrypt the HTTP connection or protect a device from malware.

## 📦 Upload lifecycle and integrity

### Resumable chunk path

1. Client declares file ID, sanitized name, size, and optional recipient scope.
2. Server initializes/returns the saved offset for the authenticated owner.
3. Client sends sequential chunks (maximum 4 MiB per chunk by default) with file ID and byte offset.
4. Server rejects wrong owner, wrong offset, overlarge chunk, or data exceeding the declared length.
5. The client finalizes with a SHA-256 digest; the server verifies content before marking the upload complete.

A resumed upload continues from the saved part-file size. It does not infer completion merely because the client reconnects.

### Large-file streaming path

For large browser files (the UI selects this path at 16 MiB and above when XHR is available), the client sends a single streaming request from the saved offset while hashing bounded slices in parallel. Smaller files use the chunked path. The backend streams data to disk and updates its hash as bytes arrive rather than loading the entire file into memory.

### Download ranges and resume

The download endpoint supports byte ranges. The UI can request successive ranges and preserve its current progress for pause/resume. Save/Receive uses the browser's file picker where supported; ordinary Download follows the browser's standard download behavior.

### Receipt verification

After download, the receiver computes SHA-256 over the bytes it received. The authenticated completion request includes file identity/version details and the digest. The server recomputes/validates the server copy and the uploaded-file version manifest before creating a receipt. Repeated matching completion requests are deduplicated.

A receipt attests that an authenticated receiver submitted a digest matching the server's file/version. It is **not** proof of a completed physical disk write, legal non-repudiation, or a cryptographic signature from the receiver.

## 👥 Recipient-aware access control

Recipient scope can be:

- **All paired devices** — compatibility/default sharing behavior.
- **Explicit fixed list** — only listed paired device IDs (plus the sender's own management access where the implementation permits it).
- **Sender only** — explicit empty recipient list.

The server checks recipient scope when returning file lists, serving downloads, exposing relevant history/receipts, and processing deletion requests. The server—not just a hidden UI row—enforces access. The owner may update recipients during an active upload through the owner-only control endpoint; malformed IDs and unpaired devices are rejected.

Per-device deletion is implemented as a tombstone. It hides the file from that device and denies its direct download, while preserving bytes and access for other authorized devices.

## 📈 Quota and persistence

- Default maximum file size: **20 GiB** (20 × 1024³ bytes).
- Default rolling quota: **20 GiB over two days**.
- Completed transfers and active received bytes count according to server accounting; quota state is persisted so restart does not simply reset completed use.
- Deletion does not refund completed quota.
- Environment overrides exist for isolated testing and controlled local configuration. See [Technology & testing](technology-and-testing.md).

## 🧭 Patterns used

| Pattern | How it appears | Why it helps |
|---|---|---|
| Hub-and-spoke | Laptop is the central HTTP server and file store | Simple local topology; no client mesh discovery required |
| Thread-per-request server | Python `ThreadingHTTPServer` | Independent requests can proceed concurrently |
| Resumable state machine | Start → bytes/offset → pause/resume/cancel → finish | Makes interruptions and controls explicit |
| Streaming pipeline | Read/write/hash in bounded blocks | Avoids buffering an entire large upload in memory |
| Capability-like pairing ticket | Short-lived, signed, single-use QR ticket | Reduces the usefulness of an intercepted old QR ticket |
| Defense in depth | UI scope + server-side ownership/access validation + hash checks | UI state alone does not grant access |
| Tombstone deletion | Per-device deletion metadata rather than deleting shared bytes | One person's cleanup does not unexpectedly erase everyone else's copy |
| Local-first dependency strategy | Standard library, self-contained frontend, vendored QR library | Runtime operation does not require fetching dependencies |

## ⚙️ Performance decisions

- 4 MiB maximum fallback chunks bound each chunk request.
- Large files use one Blob/XHR streaming request when available, avoiding many small HTTP requests.
- Browser hashing runs in a Web Worker with bounded slices; network and hash work can overlap.
- Server hashes while streaming and writes in bounded blocks.
- Device discovery caches local IP/neighbor data and filters multicast/broadcast entries.
- UI reports measured speed and estimates; actual throughput depends on the hardware, signal, and browser scheduling.

## 🧪 Algorithmic trade-offs

- SHA-256 consumes time and CPU in addition to network transfer; it is used for integrity, not confidentiality.
- The standard-library threaded server is approachable and dependency-light, but is not a hardened production server.
- The in-memory device/session registry resets on restart, while selected transfer metadata persists. A restart therefore interrupts active session continuity.
- Concurrent transfers can compete for Wi-Fi bandwidth, disk throughput, CPU, and mobile battery.
