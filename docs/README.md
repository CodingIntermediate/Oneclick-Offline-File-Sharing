# ⚡ OneClick Field Guide

> ## **Your files. Your network. Your move.**
> Bring a laptop and a phone onto the same trusted Wi-Fi or hotspot, pair them, and move files without routing them through a cloud account.

OneClick is a laptop-hosted, offline-capable file-sharing prototype. This guide explains what it does, how it is built, how to use it safely, and what it does **not** promise. It uses lively language to make the workflow memorable—never to hide practical limits.

---

## 🧭 Pick your route

| If you need to… | Start here |
|---|---|
| Understand the purpose, people, and product trade-offs | [Purpose, audience & product context](product-context.md) |
| See components, request paths, and storage | [System architecture](architecture.md) |
| Understand pairing, transfer, integrity, quota, and receipt logic | [Algorithms & design patterns](algorithms-and-patterns.md) |
| Start, pair, send, receive, pause, and verify | [User guide & operating procedures](user-guide.md) |
| See the three-screen visual tour | [Screenshots](screenshots.md) |
| Review privacy, security boundaries, and limitations | [Security & limitations](security-and-limitations.md) |
| Review technology choices, tests, and maintenance | [Technology & testing](technology-and-testing.md) |

## 🚦 The 60-second mental model

1. **Host:** Start the Python server on the laptop and keep it running.
2. **Connect:** Put both devices on the same local network; open the laptop's printed LAN address on the phone.
3. **Pair:** Enter the rotating PIN or scan the laptop's rotating QR.
4. **Choose:** Select files and decide which paired devices may receive each upload.
5. **Transfer:** Watch progress; pause, resume, or cancel where needed.
6. **Verify:** The receiver can create a SHA-256-checked delivery receipt after a successful download.

**Reality check:** local-network sharing is not the same as end-to-end encrypted sharing. Read [Security & limitations](security-and-limitations.md) before using OneClick with sensitive information or an untrusted network.

## 📚 Project map

```text
oneclick/
├── server.py                 Python HTTP server, pairing, storage, APIs
├── qr_code.py                Offline QR-to-SVG adapter
├── app/
│   ├── index.html            Responsive browser UI, transfer workflows
│   └── sha-worker.js         Non-blocking browser SHA-256 worker
├── shared/                   Shared files and runtime metadata
│   ├── .tmp/                 Incomplete/resumable upload parts
│   └── .oneclick/            Quota, history, deletion, receipt records
├── vendor/segno/             Vendored pure-Python QR implementation
├── start.bat / start.sh      Windows and Unix-like launchers
├── requirements.txt          Runtime dependency note (no pip packages required)
├── .gitignore                Python caches, environments, and private shared data
├── docs/                     User, design, security, and screenshot guides
│   └── screenshots/          Sanitized documentation images
├── test_oneclick.py          Core end-to-end tests
├── test_improvements.py      QR, quota, receipt, and improvement tests
└── test_recipients.py        Recipient access-control tests
```

## ✨ How to read this guide

- **⚠️ Caution** marks a real operational or security boundary.
- **✅ Check** marks a verification step.
- **🧪 Prototype note** distinguishes implemented behavior from production guarantees.
- Use the table of contents above as the documentation hub; the repository [README](../README.md) remains the fastest quick-start entry point.

---

### One network. One host. A cleaner handoff. ⚡
