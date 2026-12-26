# 🌍 Purpose, audience & product context

> ## The moment OneClick is for
> A phone has the photo. A laptop needs the file. The internet is unavailable, inconvenient, or simply not part of the plan. OneClick turns the local network already between the devices into a direct handoff path—without asking either person to create a cloud account.

## 🎯 System purpose

OneClick is an **offline-capable, laptop-hosted file-sharing prototype** for transferring files among paired phones and computers on the same local hotspot or Wi-Fi network. It provides a browser interface, resumable transfer controls, recipient selection, file organization, and checksum-verified delivery records.

The server is the center of the system: devices do not create a direct phone-to-phone mesh. Uploads and downloads pass through the host laptop, which stores shared files in `shared/`.

## 👥 Intended end users

### 📱 Phone sender or receiver

- Wants to move photos, videos, documents, or other files to/from a nearby laptop.
- Can use the phone's browser and connect it to the same network as the host.
- May not have a native app or reliable internet access.

### 💻 Laptop host / operator

- Starts and supervises the local server.
- Shares the laptop's hotspot or uses a local router/Wi-Fi.
- Chooses whether to keep files in the shared folder and when to stop the service.

### 👥 Small trusted group

- Pairs multiple devices to the same host.
- Selects **all paired devices**, a fixed recipient list, or **Only you** for a transfer.
- Uses Sent/Received history and receipts to understand who shared what.

### 🧰 Developer, tester, or evaluator

- Runs the end-to-end suites, inspects the standard-library server, and evaluates prototype boundaries before considering any deployment.

**Not intended as:** anonymous public file hosting, remote internet access, a regulated records system, a secure enterprise transfer platform, or a substitute for encrypted end-to-end file-sharing services.

## 💡 Why this system?

| Friction with common approaches | OneClick's response |
|---|---|
| Cloud services often require connectivity, accounts, or upload to a provider | Transfers stay on the local network; no cloud service is used by the application |
| Messaging apps can add compression, size limits, account dependencies, or extra steps | Upload files directly through the browser workflow |
| A cable or removable drive is not always available | Pair nearby devices over a hotspot/router |
| “Sent” does not always mean “received intact” | SHA-256 checks upload integrity and can back a receiver-verified completion receipt |
| Shared devices may not all be intended recipients | Sender can scope access to selected paired devices or just the sender |
| Large transfers can fail mid-way | Upload offsets, resumable chunks, progress, pause/resume/cancel help manage interruptions |

These are product motivations, not a claim that every alternative has these drawbacks or that OneClick is uniquely capable of these features.

## 🧩 Existing-application limitations this prototype targets

OneClick focuses on gaps that can appear in everyday handoffs: dependence on internet/cloud workflows, unclear recipient scope, interrupted large transfers, limited sender/receiver visibility, and lack of a simple integrity-checked delivery record. Its design targets those pain points with local hosting, explicit recipient scopes, resumable transfer paths, transfer history, and verified receipts.

## ⚡ Product principles

1. **Local first:** no external API, CDN, font, analytics, or cloud account is required for normal use.
2. **Visible control:** transfer status, recipients, pause/resume/cancel, and per-device deletion are surfaced in the UI.
3. **Integrity over assumption:** compare hashes instead of trusting that a completed request implies identical bytes.
4. **Convenient, not magical:** the host must run, devices must share a network, and browser behavior varies.
5. **Least surprise:** scope files intentionally and explain where data is stored.

## 🧠 Memorable, honest storytelling

The intended emotional payoff is **confidence through clarity**: “I know which device is hosting, who can access this file, whether bytes arrived, and what to do next.” The lightning/mission-control language is a visual cue—not pressure, fear, fake urgency, or a promise of unbreakable privacy.
