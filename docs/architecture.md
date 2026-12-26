# 🏗️ System architecture

> ## Follow the file
> **Browser → local HTTP server → laptop disk → authorized browser.** No cloud relay sits in this path.

## 1. Architecture at a glance

```text
┌──────────────────────┐       Same local Wi-Fi / hotspot       ┌──────────────────────┐
│ Phone browser        │  ────────────────────────────────────▶ │ Laptop browser       │
│ app/index.html       │                                        │ app/index.html       │
│ uploads/downloads    │                                        │ host / operator UI   │
└──────────┬───────────┘                                        └──────────┬───────────┘
           │ Local HTTP API and file bytes                                  │
           └──────────────────────────┬─────────────────────────────────────┘
                                      ▼
                         ┌────────────────────────┐
                         │ Python server.py       │
                         │ pairing, auth, routing │
                         │ access, quota, hashes  │
                         └───────────┬────────────┘
                                     │
                         ┌───────────▼────────────┐
                         │ Laptop filesystem      │
                         │ shared/ + metadata     │
                         └────────────────────────┘
```

This is a **hub-and-spoke** system. Every client talks to the laptop host; the clients are not directly connected to one another for file bytes.

## 2. Components and responsibilities

| Component | Responsibility |
|---|---|
| `server.py` | Python `ThreadingHTTPServer`; static app delivery; pairing/authentication; device heartbeats; upload/download APIs; access control; quota/history/receipt metadata; filesystem operations |
| `app/index.html` | Self-contained responsive UI and client logic: pair, choose recipients, queue uploads, track progress, resume/cancel, browse files, download, manage categories, export receipts |
| `app/sha-worker.js` | Browser Web Worker for incremental SHA-256 hashing without monopolizing the UI thread |
| `qr_code.py` | Adds the local vendor path and wraps Segno for self-contained SVG QR generation |
| `vendor/segno/` | Vendored pure-Python QR implementation and included BSD 3-Clause license |
| `start.bat`, `start.sh` | Convenience launchers for Windows and Linux/macOS |
| `test_*.py` | End-to-end tests using local servers, isolated folders, and environment overrides |

The backend uses Python's standard library for HTTP, sockets, hashing, HMAC, JSON, threading, and filesystem work. The browser UI has no framework or remote runtime dependency.

## 3. Runtime data layout

```text
shared/
├── <shared files>                 Completed files available to authorized devices
├── .tmp/                          Incomplete upload parts and resumable offsets
└── .oneclick/
    ├── quota.json                 Rolling quota events
    ├── transfers.json             Transfer history
    ├── deletions.json             Per-device deletion markers
    └── receipts.json              Verified delivery receipt records
```

- The `shared/` location can be changed with `ONECLICK_SHARED_DIR`.
- Category labels/assignments are browser-local `localStorage` data, not server-side shared metadata.
- The session signing secret is generated at server startup and is intentionally not persisted. Restarting the process invalidates existing tokens.

## 4. Main interaction flows

### Pairing

```text
Laptop starts → displays local URL + PIN/QR → browser submits PIN or QR ticket
→ server validates and creates device session → browser sends heartbeats
```

### Upload

```text
Choose files + recipient scope → start upload → stream or send chunks with offsets
→ server writes .tmp part and hashes incoming bytes → client supplies final digest
→ server verifies digest → completed file moves into shared/ → history/quota updated
```

### Receive and verify

```text
Authorized browser requests file → server checks recipient/deletion scope
→ browser downloads bytes (optionally by ranges/direct-to-disk picker)
→ browser computes SHA-256 → completion endpoint verifies server copy + version
→ server stores a receipt visible to sender and receiver
```

### Visibility and control

Heartbeats refresh device state and publish sanitized transfer status. File-list and transfer-history responses are filtered for the authenticated device. Controls such as upload pause, resume, cancel, and recipient edits are authenticated and ownership-checked. Download activity is kept private from other devices.

## 5. API map (high-level)

The browser and server communicate over the host's local HTTP address. Requests that expose or mutate paired-device data require an authenticated bearer token.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/` or `/index.html` | Offline web interface |
| `GET` | `/api/status` | Server status; localhost-only pairing display data |
| `GET` | `/api/qr` | Current QR rendered as SVG |
| `POST` | `/api/pair` | PIN pairing |
| `POST` | `/api/pair/qr` | QR-ticket pairing |
| `POST` | `/api/heartbeat` | Refresh device presence and report transfer status |
| `GET` | `/api/files`, `/api/devices`, `/api/receipts` | Authorized file/device/history/receipt views |
| `POST` | `/api/upload/start`, `/api/upload/chunk`, `/api/upload/stream`, `/api/upload/finish` | Resumable or streaming upload lifecycle |
| `POST` | `/api/upload/pause`, `/api/upload/resume`, `/api/upload/cancel`, `/api/upload/recipients` | Owner-controlled upload operations |
| `GET` | `/api/upload/status` | Owner's active upload offset and state |
| `GET` | `/api/download` | Authorized file download; supports byte ranges |
| `POST` | `/api/download/complete` | Validate a receiver's completion hash and record receipt |
| `DELETE` | `/api/files` | Hide/delete access for this device (per-device tombstone) |

**Prototype note:** This is an implementation overview, not a promise of a stable public API contract.

## 6. Deployment boundary

The server listens on all IPv4 interfaces to support local-network clients. Keep the OS firewall enabled, allow access only on a trusted private network, and stop the process when finished. Do not expose the port to the public internet.
