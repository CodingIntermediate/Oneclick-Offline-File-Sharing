# 🔧 Technology, configuration & testing

> ## Small stack. Clear boundaries.
> OneClick deliberately uses a small runtime footprint: Python's standard library, browser-native APIs, and one vendored QR generator.

## Technology inventory

| Area | Technology | Role |
|---|---|---|
| Backend | Python 3 standard library | `http.server`, threading, sockets, filesystem, JSON, `hashlib`, `hmac`, IP parsing, subprocess-based local network discovery |
| HTTP server | `ThreadingHTTPServer` | Serves the UI/API and handles concurrent requests |
| Frontend | HTML, CSS, vanilla JavaScript | Responsive single-page local interface; no framework build step |
| Browser transfer | Fetch, XHR, Blob/File, File System Access API where available | Pairing, streaming/chunked uploads, range downloads, optional direct-to-disk receive |
| Browser integrity | Custom incremental SHA-256 + Web Worker | Incremental checksums while avoiding UI-thread stalls |
| QR generation | Vendored Segno 1.6.6 | Offline SVG QR output; BSD 3-Clause license is included |
| Persistence | Local filesystem JSON + browser `localStorage` | Server transfer metadata and browser-only categories |
| Tests | Python test scripts; browser validation described in README | End-to-end API, access-control, persistence, transfer, and UI behavior checks |

No package manager or internet dependency installation is required to run the application as currently implemented. Review `vendor/segno/LICENSE` and `vendor/README.txt` for the vendored dependency details.

## Runtime configuration

The server reads these environment variables at startup:

| Variable | Default | Purpose |
|---|---:|---|
| `ONECLICK_PORT` | `8080` | Preferred starting port; if occupied, server chooses an available port |
| `ONECLICK_QR_IP` | auto-detect | Optional laptop IPv4 address to advertise in the QR URL |
| `ONECLICK_QR_TTL` | `60` seconds | QR ticket expiration time |
| `ONECLICK_SHARED_DIR` | project `shared/` | File and metadata storage root |
| `ONECLICK_MAX_FILE_BYTES` | `20 GiB` | Maximum file size |
| `ONECLICK_QUOTA_BYTES` | `20 GiB` | Rolling quota budget |
| `ONECLICK_QUOTA_WINDOW` | `172800` seconds | Rolling quota window (two days) |

The test suites use smaller limits and temporary directories by overriding environment variables. Do not set a reduced test data directory to a real shared location unintentionally.

## Run the test suites

From the repository root, with Python 3 available:

```text
python3 test_oneclick.py
python3 test_improvements.py
python3 test_recipients.py
```

On Windows, `python` may be the available launcher instead of `python3`.

### What the suites cover

- **Core:** PIN pairing, token tampering, upload and resume offsets, streaming/chunk behavior, concurrent transfers, pause/resume/cancel, upload ownership, checksums, downloads, transfer history, per-device deletion, and PIN lockout.
- **Improvements:** offline QR output, QR pairing/expiry/replay, quota and file limits, persistence, verified receipts, sender/receiver privacy, and export-related browser behavior.
- **Recipients:** multi-user sends, explicit recipient and sender-only scopes, unauthorized list/download/delete/receipt attempts, owner-only edits, and recipient persistence.

See [README](../README.md) for the fuller test coverage notes and current quick start.

## Maintenance guidelines

1. **Preserve offline operation.** Do not add runtime CDN, analytics, or remote API requirements without explicitly revising privacy and deployment documentation.
2. **Keep server checks authoritative.** Any new UI control that changes access or transfer state must be enforced by the backend too.
3. **Keep upload validation in sync.** If chunk sizes, limits, endpoint behavior, or hashing change, update implementation, tests, and this guide together.
4. **Avoid secrets in URLs or logs.** Keep tokens in authorization headers and avoid logging pairing credentials or sensitive filenames.
5. **Treat JSON persistence as local sensitive data.** Document new metadata and retention behavior before adding it.
6. **Test restart and malformed-input paths.** Include ownership boundaries, bad offsets, replay attempts, and recipient privacy when changing APIs.
7. **State limits precisely.** Distinguish successful checksum matching from encryption, user identity proof, and physical save confirmation.

## Development map

For request routing and storage interactions, see [System architecture](architecture.md). For transfer and security logic, see [Algorithms & design patterns](algorithms-and-patterns.md) and [Security & limitations](security-and-limitations.md).
