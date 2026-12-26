#!/usr/bin/env python3
"""
OneClick — offline hotspot file sharing (paired devices, NO internet).

Run on the laptop with `python3 server.py` (or start.bat/start.sh), enable a
hotspot/router, connect the phone to it, and open the printed local URL.
Pair with the rotating PIN or scan the rotating QR code on the laptop page.

The server uses only Python's standard library plus the vendored, offline QR
module. Files are stored in shared/; resumable parts are in shared/.tmp/.
"""

import hashlib
import hmac
import ipaddress
import json
import math
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, quote, urlencode

VERSION = "1.1.0"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
APP_DIR = os.path.join(BASE_DIR, "app")
SHARED_DIR = os.path.abspath(os.environ.get(
    "ONECLICK_SHARED_DIR", os.path.join(BASE_DIR, "shared")
))
TMP_DIR = os.path.join(SHARED_DIR, ".tmp")
META_DIR = os.path.join(SHARED_DIR, ".oneclick")
QUOTA_FILE = os.path.join(META_DIR, "quota.json")
TRANSFER_FILE = os.path.join(META_DIR, "transfers.json")
DELETION_FILE = os.path.join(META_DIR, "deletions.json")
RECEIPT_FILE = os.path.join(META_DIR, "receipts.json")
HOST = "0.0.0.0"


def _env_int(name, default):
    try:
        return max(1, int(os.environ.get(name, str(default))))
    except (TypeError, ValueError):
        return default


BASE_PORT = _env_int("ONECLICK_PORT", 8080)
SERVER_PORT = BASE_PORT
QR_IP = os.environ.get("ONECLICK_QR_IP", "").strip()
TOKEN_TTL = 12 * 3600
PIN_TTL = 180
PIN_GRACE = 30
QR_TTL = _env_int("ONECLICK_QR_TTL", 60)
MAX_FAILS = 5
FAIL_WINDOW = 120
BLOCK_TIME = 60
DEVICE_TIMEOUT = 20
MAX_JSON_BYTES = 64 * 1024
MAX_CHUNK_BYTES = 4 * 1024 * 1024

# The requested limits. Environment overrides make isolated tests inexpensive.
MAX_FILE_BYTES = _env_int("ONECLICK_MAX_FILE_BYTES", 20 * 1024 ** 3)
QUOTA_BYTES = _env_int("ONECLICK_QUOTA_BYTES", MAX_FILE_BYTES)
QUOTA_WINDOW = _env_int("ONECLICK_QUOTA_WINDOW", 2 * 24 * 3600)

# Fresh random secret on every launch; it is never written to disk.
SECRET = secrets.token_bytes(32)
SERVER_NAME = "OneClick-" + secrets.token_hex(2).upper()

lock = threading.RLock()
devices = {}   # device_id -> device registry entry
device_transfer_status = {}  # device_id -> latest client-reported live transfers
uploads = {}   # file_id -> active upload state
quota_events = []  # completed transfer events for the rolling quota
transfer_events = []  # completed upload/download history for the Received tab
delivery_receipts = []  # checksum-verified receiver completion receipts
device_deletions = {}  # device_id -> file versions hidden only from that device
fails = {}     # IP -> PIN failure state
pin_state = {"pin": None, "issued": 0.0, "prev": None, "prev_until": 0.0}
qr_state = {"ticket": None, "issued": 0.0, "expires": 0.0, "used": False, "id": 0}
_arp_cache = {"at": -1e9, "items": []}
_ip_cache = {"at": -1e9, "items": []}
_preferred_ip_cache = {"at": -1e9, "ip": None}

# Imported only after BASE_DIR is known. The vendor directory is local to the project.
import qr_code


# --------------------------------------------------------------------------
# PIN pairing
# --------------------------------------------------------------------------
def current_pin():
    now = time.time()
    with lock:
        if pin_state["pin"] is None or now - pin_state["issued"] > PIN_TTL:
            pin_state["prev"] = pin_state["pin"]
            pin_state["prev_until"] = now + PIN_GRACE
            pin_state["pin"] = str(secrets.randbelow(900000) + 100000)
            pin_state["issued"] = now
        return pin_state["pin"]


def pin_valid(pin):
    now = time.time()
    with lock:
        cur, prev, prev_until = pin_state["pin"], pin_state["prev"], pin_state["prev_until"]
    if cur and hmac.compare_digest(str(pin), cur):
        return True
    if prev and now < prev_until and hmac.compare_digest(str(pin), prev):
        return True
    return False


def rate_limited(ip):
    with lock:
        rec = fails.get(ip)
        return bool(rec and rec["blocked_until"] > time.time())


def record_fail(ip):
    now = time.time()
    with lock:
        rec = fails.get(ip, {"count": 0, "first": now, "blocked_until": 0})
        if now - rec["first"] > FAIL_WINDOW or (
            rec["blocked_until"] and now >= rec["blocked_until"]
        ):
            rec = {"count": 0, "first": now, "blocked_until": 0}
        rec["count"] += 1
        if rec["count"] >= MAX_FAILS:
            rec["blocked_until"] = now + BLOCK_TIME
        fails[ip] = rec


# --------------------------------------------------------------------------
# Rotating, signed, single-use QR pairing tickets
# --------------------------------------------------------------------------
def _rotate_qr_locked(now=None):
    now = time.time() if now is None else now
    raw = secrets.token_hex(16)
    exp = int(now + QR_TTL)
    sig = hmac.new(SECRET, f"qr:{raw}:{exp}".encode(), hashlib.sha256).hexdigest()
    qr_state.update({
        "ticket": f"{raw}.{exp}.{sig}",
        "issued": now,
        "expires": float(exp),
        "used": False,
        "id": qr_state["id"] + 1,
    })
    return qr_state["ticket"]


def current_qr_ticket():
    """Return (ticket, seconds_left, generation), rotating expired/used tickets."""
    with lock:
        now = time.time()
        if (
            qr_state["ticket"] is None
            or now >= qr_state["expires"]
            or qr_state["used"]
        ):
            _rotate_qr_locked(now)
        return qr_state["ticket"], max(0, qr_state["expires"] - now), qr_state["id"]


def consume_qr_ticket(ticket):
    """Consume a current QR ticket once; replay and expired tickets fail."""
    with lock:
        current_qr_ticket()  # Also rotates an expired ticket when the UI is idle.
        now = time.time()
        if qr_state["used"] or now >= qr_state["expires"] or not ticket:
            return False
        if not hmac.compare_digest(str(ticket), qr_state["ticket"]):
            return False
        try:
            raw, exp, sig = str(ticket).split(".")
            if int(exp) < now:
                return False
            expected = hmac.new(
                SECRET, f"qr:{raw}:{exp}".encode(), hashlib.sha256
            ).hexdigest()
            if not hmac.compare_digest(sig, expected):
                return False
        except (ValueError, TypeError):
            return False
        qr_state["used"] = True
        return True


def qr_payload(ticket):
    # The ticket is in the URL fragment, so it is not sent in the HTTP request.
    host = preferred_ip()
    if not host:
        ips = local_ips()
        host = ips[0] if ips else "127.0.0.1"
    return f"http://{host}:{SERVER_PORT}/#" + urlencode({"qr": ticket})


# --------------------------------------------------------------------------
# HMAC-SHA256 session tokens
# --------------------------------------------------------------------------
def make_token(device_id):
    exp = int(time.time()) + TOKEN_TTL
    sig = hmac.new(SECRET, f"{device_id}:{exp}".encode(), hashlib.sha256).hexdigest()
    return f"{device_id}.{exp}.{sig}"


def check_token(token):
    try:
        device_id, exp, sig = token.split(".")
        exp = int(exp)
        if exp < time.time():
            return None
        expect = hmac.new(SECRET, f"{device_id}:{exp}".encode(), hashlib.sha256).hexdigest()
        if hmac.compare_digest(sig, expect):
            return device_id
    except (ValueError, TypeError, AttributeError):
        pass
    return None


# --------------------------------------------------------------------------
# Local network helpers. No internet host is contacted.
# --------------------------------------------------------------------------
def _add_private_ip(ips, value):
    try:
        addr = ipaddress.ip_address(value)
        if addr.version == 4 and not addr.is_loopback and (addr.is_private or addr.is_link_local):
            ips.add(str(addr))
    except (ValueError, TypeError):
        pass


def local_ips():
    now = time.monotonic()
    with lock:
        if now - _ip_cache["at"] < 3:
            return list(_ip_cache["items"])

    ips = set()
    commands = [["ipconfig", "/all"]] if os.name == "nt" else [
        ["ip", "-4", "addr", "show"], ["ifconfig"], ["hostname", "-I"]
    ]
    for cmd in commands:
        try:
            txt = subprocess.run(cmd, capture_output=True, text=True, timeout=3).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        if cmd[0] == "ipconfig":
            for line in txt.splitlines():
                if re.search(r"IPv4 Address|IP Address", line, re.I):
                    for value in re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", line):
                        _add_private_ip(ips, value)
        elif cmd[0] in ("ip", "ifconfig"):
            for line in txt.splitlines():
                match = re.search(r"\binet\s+(?:addr:)?((?:\d{1,3}\.){3}\d{1,3})", line)
                if match:
                    _add_private_ip(ips, match.group(1))
        else:
            for value in txt.split():
                _add_private_ip(ips, value)

    if not ips:
        try:
            for info in socket.getaddrinfo(socket.gethostname(), None):
                _add_private_ip(ips, info[4][0])
        except (OSError, socket.gaierror):
            pass
    result = sorted(ips, key=lambda ip: tuple(int(part) for part in ip.split(".")))
    with lock:
        _ip_cache.update({"at": time.monotonic(), "items": result})
    return result


def _ipv4_from_config_line(line):
    if not re.search(r"IPv4 Address|IP Address", line, re.I):
        return None
    for value in re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", line):
        found = set()
        _add_private_ip(found, value)
        if found:
            return sorted(found)[0]
    return None


def preferred_ip():
    """Choose the hotspot address for QR payloads when multiple interfaces exist."""
    if QR_IP:
        try:
            addr = ipaddress.ip_address(QR_IP)
            if addr.version == 4 and not addr.is_loopback:
                return QR_IP
        except ValueError:
            pass
    now = time.monotonic()
    with lock:
        if now - _preferred_ip_cache["at"] < 5:
            return _preferred_ip_cache["ip"]

    result = None
    if os.name == "nt":
        try:
            txt = subprocess.run(
                ["ipconfig", "/all"], capture_output=True, text=True, timeout=3
            ).stdout
        except (OSError, subprocess.SubprocessError):
            txt = ""
        # Hosted-network adapters are separate blocks in ipconfig /all output.
        for block in re.split(r"\r?\n\s*\r?\n", txt):
            if not re.search(r"Hosted Network|Mobile hotspot|Local Area Connection\*", block, re.I):
                continue
            for line in block.splitlines():
                result = _ipv4_from_config_line(line)
                if result:
                    break
            if result:
                break
    if not result:
        ips = local_ips()
        # Windows' usual hosted-network subnet is a safe preference; otherwise
        # use the first local address and allow ONECLICK_QR_IP to override it.
        result = next((ip for ip in ips if ip.startswith("192.168.137.")), None)
        if not result and ips:
            result = ips[0]
    with lock:
        _preferred_ip_cache.update({"at": time.monotonic(), "ip": result})
    return result


IP_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
MAC_RE = re.compile(r"\b[0-9a-fA-F]{2}(?:[:-][0-9a-fA-F]{2}){5}\b")


def _valid_arp_entry(ip, mac):
    """Reject multicast/broadcast neighbour entries, not just loopback IPs."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if (
        addr.is_loopback or addr.is_multicast or addr.is_unspecified
        or addr.is_reserved or str(addr) == "255.255.255.255"
    ):
        return False
    try:
        # A set least-significant bit in the first octet means a multicast MAC.
        if int(mac.split(":", 1)[0], 16) & 1:
            return False
    except (ValueError, IndexError):
        return False
    return True


def _arp_scan_uncached():
    found = {}
    commands = [["arp", "-a"]]
    if os.name != "nt":
        commands.append(["ip", "neigh", "show"])
    for cmd in commands:
        try:
            txt = subprocess.run(cmd, capture_output=True, text=True, timeout=3).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        for line in txt.splitlines():
            ips, macs = IP_RE.findall(line), MAC_RE.findall(line)
            if not ips or not macs:
                continue
            ip, mac = ips[0], macs[0].replace("-", ":").lower()
            if not _valid_arp_entry(ip, mac) or mac in ("ff:ff:ff:ff:ff:ff", "00:00:00:00:00:00"):
                continue
            found[ip] = mac
    return [{"ip": ip, "mac": mac} for ip, mac in sorted(found.items())]


def arp_scan():
    # Heartbeats happen every few seconds; avoid running subprocesses each time.
    now = time.monotonic()
    with lock:
        if now - _arp_cache["at"] < 2:
            return [dict(item) for item in _arp_cache["items"]]
    result = _arp_scan_uncached()
    with lock:
        _arp_cache.update({"at": time.monotonic(), "items": result})
    return [dict(item) for item in result]


# --------------------------------------------------------------------------
# Device registry and file store
# --------------------------------------------------------------------------
def register_device(device_id, name, kind, ip):
    mac = next((e["mac"] for e in arp_scan() if e["ip"] == ip), None)
    with lock:
        devices[device_id] = {
            "id": device_id, "name": name, "kind": kind,
            "ip": ip, "mac": mac, "last_seen": time.time(),
        }


def device_list():
    now = time.time()
    with lock:
        online = [dict(d) for d in devices.values() if now - d["last_seen"] < DEVICE_TIMEOUT]
    seen_ips = {d["ip"] for d in online}
    out = [{
        "id": d["id"], "name": d["name"], "kind": d["kind"], "ip": d["ip"],
        "mac": d["mac"], "paired": True, "online": True,
    } for d in online]
    for entry in arp_scan():
        if entry["ip"] not in seen_ips:
            out.append({
                "id": None, "name": "Unknown device", "kind": "unknown",
                "ip": entry["ip"], "mac": entry["mac"], "paired": False, "online": True,
            })
    return out


def paired_device_list():
    """Return recipient choices, including paired devices that are offline."""
    now = time.time()
    with lock:
        entries = sorted(
            devices.values(), key=lambda item: (item.get("name", "").lower(), item["id"])
        )
        return [{
            "id": entry["id"],
            "name": str(entry.get("name") or "Paired device")[:40],
            "kind": entry.get("kind") if entry.get("kind") in ("phone", "computer") else "computer",
            "online": now - entry.get("last_seen", 0) < DEVICE_TIMEOUT,
        } for entry in entries]


def parse_recipients(value):
    """Validate an owner-supplied recipient list against paired devices.

    None (or the string "all") means the legacy all-paired scope. A list is an
    explicit recipient scope; an empty list intentionally means sender-only.
    Unknown device IDs are rejected rather than silently granting access.
    """
    if value is None or value == "all":
        return None
    if not isinstance(value, (list, tuple)):
        raise ValueError("recipients must be a list of paired device IDs")
    if len(value) > 100:
        raise ValueError("too many recipients")
    cleaned = []
    with lock:
        for item in value:
            if not isinstance(item, str):
                raise ValueError("recipient IDs must be strings")
            recipient_id = item.strip()
            if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", recipient_id):
                raise ValueError("invalid recipient device ID")
            if recipient_id not in devices:
                raise ValueError("recipient is not a paired device")
            if recipient_id not in cleaned:
                cleaned.append(recipient_id)
    return cleaned


def _stored_recipients(value):
    """Clean persisted recipient metadata without trusting corrupt input."""
    if value is None or value == "all":
        return None
    if not isinstance(value, list):
        return []
    cleaned = []
    for item in value:
        if not isinstance(item, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", item):
            return []
        if item not in cleaned:
            cleaned.append(item)
    return cleaned


def _metadata_allows(metadata, device_id):
    """Return whether a device may see/use an upload manifest or history row."""
    if not device_id:
        return True
    if metadata.get("device_id") == device_id:
        return True  # the sender always retains their own Sent/Shared view
    if "recipients" not in metadata or metadata.get("recipients") is None:
        return True  # legacy/manual files retain all-paired behavior
    recipients = metadata.get("recipients")
    return isinstance(recipients, list) and device_id in recipients


def _clean_transfer_status(value):
    """Accept only small, display-safe status fields from paired clients."""
    if not isinstance(value, list):
        return []
    allowed = {"queued", "uploading", "paused", "finishing", "failed"}
    cleaned = []
    for item in value:
        if not isinstance(item, dict):
            continue
        direction = item.get("direction")
        status = item.get("status")
        if direction not in ("upload", "download") or status not in allowed:
            continue
        try:
            size = min(MAX_FILE_BYTES, max(0, int(item.get("size") or 0)))
            offset = max(0, int(item.get("offset") or 0))
        except (TypeError, ValueError, OverflowError):
            continue
        offset = min(offset, size)
        try:
            speed = float(item.get("speed") or 0)
            if not math.isfinite(speed):
                speed = 0
        except (TypeError, ValueError, OverflowError):
            speed = 0
        name = re.sub(r"[\x00-\x1f]", "", str(item.get("name") or "file"))[:180]
        entry = {
            "direction": direction, "status": status, "name": name or "file",
            "size": size, "offset": offset, "speed": min(max(0, speed), 1e12),
            "file_id": re.sub(r"[^a-zA-Z0-9_-]", "", str(item.get("file_id") or ""))[:64],
        }
        if direction == "upload" and "recipients" in item:
            try:
                entry["recipients"] = parse_recipients(item.get("recipients"))
            except ValueError:
                # A malformed scope must fail closed for other devices.
                entry["recipients"] = []
        cleaned.append(entry)
    return cleaned


def report_transfer_status(device_id, value):
    with lock:
        device_transfer_status[device_id] = {
            "updated": time.time(), "items": _clean_transfer_status(value),
        }


def transfer_status_list(device_id=None):
    """Return live statuses, optionally hiding other devices' downloads.

    The no-argument form is retained for internal diagnostics and older tests.
    HTTP responses pass the authenticated device ID so a sender never receives
    another receiver's in-progress download status over the wire.
    """
    now = time.time()
    with lock:
        for did in [did for did, rec in device_transfer_status.items()
                    if now - rec["updated"] > 60]:
            device_transfer_status.pop(did, None)
        device_snapshot = {did: dict(device) for did, device in devices.items()}
        result = []
        for did, rec in device_transfer_status.items():
            device = device_snapshot.get(did, {})
            online = now - device.get("last_seen", 0) < DEVICE_TIMEOUT
            for item in rec["items"]:
                if device_id is not None and did != device_id:
                    if item.get("direction") == "download":
                        continue
                    if item.get("direction") == "upload":
                        # Active uploads carry authoritative recipient metadata.
                        # Legacy manually reported statuses without a file ID
                        # remain visible for compatibility with older clients.
                        allowed = True
                        info = uploads.get(item.get("file_id") or "")
                        if info and info.get("owner") == did:
                            allowed = _metadata_allows({
                                "device_id": did,
                                "recipients": info.get("recipients"),
                            }, device_id)
                        else:
                            metadata = _upload_metadata(
                                item.get("name"), int(item.get("size") or 0)
                            )
                            if metadata and metadata.get("device_id") == did:
                                allowed = _metadata_allows(metadata, device_id)
                            elif metadata and item.get("file_id"):
                                allowed = False
                            elif item.get("file_id") and "recipients" in item:
                                allowed = _metadata_allows({
                                    "device_id": did, "recipients": item["recipients"],
                                }, device_id)
                        if not allowed:
                            continue
                entry = dict(item)
                if (
                    device_id is not None and item.get("direction") == "upload"
                    and did != device_id
                ):
                    entry.pop("recipients", None)
                entry.update({
                    "device_id": did,
                    "device_name": str(device.get("name") or "Paired device")[:40],
                    "device_online": online,
                })
                if not online:
                    entry["status"] = "disconnected"
                result.append(entry)
        return result


def _shared_entries():
    try:
        names = sorted(os.listdir(SHARED_DIR))
    except FileNotFoundError:
        return
    for name in names:
        if name.startswith("."):
            continue
        path = os.path.join(SHARED_DIR, name)
        if os.path.isfile(path):
            yield name, path


def _deletion_record(name, st):
    """Identify one file version without hashing a potentially large file."""
    return {
        "name": str(name), "size": int(st.st_size),
        "mtime_ns": int(st.st_mtime_ns),
    }


def _deletion_matches(record, name, st):
    try:
        return (
            record.get("name") == name
            and int(record.get("size", -1)) == st.st_size
            and int(record.get("mtime_ns", -1)) == st.st_mtime_ns
        )
    except (TypeError, ValueError, OverflowError):
        return False


def is_file_deleted(device_id, name, st):
    """Return whether this file version is hidden from one paired device."""
    if not device_id:
        return False
    with lock:
        return any(
            _deletion_matches(record, name, st)
            for record in device_deletions.get(device_id, [])
        )


def load_deletions():
    """Load per-device tombstones; a missing/corrupt file is not fatal."""
    global device_deletions
    loaded = {}
    try:
        with open(DELETION_FILE, encoding="utf-8") as f:
            saved = json.load(f)
        if isinstance(saved, dict):
            for device_id, records in saved.items():
                if not isinstance(records, list):
                    continue
                clean = []
                for item in records:
                    if not isinstance(item, dict):
                        continue
                    try:
                        name = str(item["name"])
                        size = int(item["size"])
                        mtime_ns = int(item["mtime_ns"])
                    except (KeyError, TypeError, ValueError, OverflowError):
                        continue
                    if not name or size < 0 or mtime_ns < 0:
                        continue
                    clean.append({"name": name, "size": size, "mtime_ns": mtime_ns})
                if clean:
                    loaded[str(device_id)[:128]] = clean[-500:]
    except (OSError, ValueError, TypeError):
        pass
    device_deletions = loaded


def save_deletions():
    """Atomically persist local deletion markers inside hidden metadata."""
    with lock:
        try:
            os.makedirs(META_DIR, exist_ok=True)
            temporary = DELETION_FILE + ".tmp"
            with open(temporary, "w", encoding="utf-8") as f:
                json.dump(device_deletions, f)
            os.replace(temporary, DELETION_FILE)
            return True
        except OSError:
            return False


def mark_file_deleted(device_id, name, st):
    """Hide one file version from a device without deleting the shared file."""
    record = _deletion_record(name, st)
    with lock:
        records = [
            item for item in device_deletions.get(device_id, [])
            if not _deletion_matches(item, name, st)
        ]
        records.append(record)
        device_deletions[device_id] = records[-500:]
        save_deletions()


def list_files(device_id=None):
    """List shared files, optionally hiding versions deleted by this device.

    The no-argument form retains the original internal/API-compatible behavior
    and is used by tests and quota reconciliation. HTTP callers pass their
    authenticated device ID so deletion remains local to that device.
    """
    out = []
    for name, path in _shared_entries():
        try:
            st = os.stat(path)
        except OSError:
            continue
        if is_file_deleted(device_id, name, st):
            continue
        entry = {"name": name, "size": st.st_size, "mtime": st.st_mtime}
        metadata = _upload_metadata(name, st.st_size, st.st_mtime_ns)
        if device_id is not None and not _metadata_allows(metadata, device_id):
            continue
        if metadata.get("sha256") and metadata.get("transfer_id"):
            entry.update({
                "sha256": metadata["sha256"],
                "transfer_id": metadata["transfer_id"],
                "sender_id": metadata.get("device_id", ""),
                "sender_name": metadata.get("device_name", ""),
            })
            if (
                device_id is not None and metadata.get("device_id") == device_id
                and "recipients" in metadata
            ):
                entry["recipients"] = metadata["recipients"]
        out.append(entry)
    return out


def safe_name(name):
    name = os.path.basename(str(name or "file").replace("\x00", ""))
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip()
    name = name.rstrip(" .")
    if name in ("", ".", ".."):
        name = "file"
    return name[:180]


def unique_name(name):
    base, ext = os.path.splitext(name)
    cand, i = name, 1
    while os.path.exists(os.path.join(SHARED_DIR, cand)):
        cand = f"{base} ({i}){ext}"
        i += 1
    return cand


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def hash_prefix(path, length):
    h = hashlib.sha256()
    remaining = length
    with open(path, "rb") as f:
        while remaining > 0:
            block = f.read(min(1 << 20, remaining))
            if not block:
                break
            h.update(block)
            remaining -= len(block)
    return h


# --------------------------------------------------------------------------
# Rolling two-day sharing quota. Completed transfer events are persisted in a
# hidden metadata file, so deleting a file does not refund its transferred
# bytes. Active uploads contribute the bytes already received. Failed uploads
# release their partial bytes because they never become completed transfers.
# --------------------------------------------------------------------------
def save_quota():
    """Atomically persist recent quota events; never expose this metadata."""
    with lock:
        cutoff = time.time() - QUOTA_WINDOW
        quota_events[:] = [event for event in quota_events if event["time"] >= cutoff]
        try:
            os.makedirs(META_DIR, exist_ok=True)
            temporary = QUOTA_FILE + ".tmp"
            with open(temporary, "w", encoding="utf-8") as f:
                json.dump(quota_events, f)
            os.replace(temporary, QUOTA_FILE)
            return True
        except OSError:
            return False


def load_quota():
    """Load persisted events and reconcile recent files from older prototypes."""
    global quota_events
    events = []
    try:
        with open(QUOTA_FILE, encoding="utf-8") as f:
            saved = json.load(f)
        if isinstance(saved, list):
            for item in saved:
                if not isinstance(item, dict):
                    continue
                try:
                    size = int(item["size"])
                    timestamp = float(item["time"])
                    name = str(item["name"])
                except (KeyError, TypeError, ValueError):
                    continue
                if size < 0 or timestamp <= 0:
                    continue
                events.append({
                    "id": str(item.get("id") or secrets.token_hex(8)),
                    "name": name, "size": size, "time": timestamp,
                })
    except (OSError, ValueError, TypeError):
        pass
    quota_events = events

    # Files created before persistent quota tracking gets an initial event.
    now = time.time()
    for name, path in _shared_entries():
        try:
            st = os.stat(path)
        except OSError:
            continue
        if st.st_mtime < now - QUOTA_WINDOW:
            continue
        if any(
            event["name"] == name and event["size"] == st.st_size
            and abs(event["time"] - st.st_mtime) < 5
            for event in quota_events
        ):
            continue
        quota_events.append({
            "id": "existing-" + secrets.token_hex(8), "name": name,
            "size": st.st_size, "time": st.st_mtime,
        })

    # Active upload state is in memory. At startup, account for any orphaned
    # part files and remove them; a restarted client must start that transfer
    # again, but the bytes already received still count toward the quota.
    try:
        part_names = os.listdir(TMP_DIR)
    except OSError:
        part_names = []
    for filename in part_names:
        if not filename.endswith(".part"):
            continue
        path = os.path.join(TMP_DIR, filename)
        try:
            st = os.stat(path)
            os.remove(path)
        except OSError:
            continue
        if st.st_size > 0 and st.st_mtime >= now - QUOTA_WINDOW:
            quota_events.append({
                "id": "partial-" + secrets.token_hex(8), "name": filename,
                "size": st.st_size, "time": st.st_mtime,
            })
    save_quota()


def record_quota_event(name, size):
    with lock:
        quota_events.append({
            "id": secrets.token_hex(8), "name": name,
            "size": size, "time": time.time(),
        })
        save_quota()


def quota_used(now=None):
    now = time.time() if now is None else now
    cutoff = now - QUOTA_WINDOW
    total = sum(
        event["size"] for event in quota_events if event["time"] >= cutoff
    )
    for info in list(uploads.values()):
        if info.get("cancelled"):
            continue
        try:
            total += os.path.getsize(info["path"])
        except OSError:
            pass
    return total


def quota_info():
    used = quota_used()
    return {
        "used": used,
        "limit": QUOTA_BYTES,
        "remaining": max(0, QUOTA_BYTES - used),
        "window_seconds": QUOTA_WINDOW,
        "max_file_bytes": MAX_FILE_BYTES,
    }


# --------------------------------------------------------------------------
# Completed transfer history. This is separate from quota accounting: deleting
# a file never removes its history, and a cancelled incomplete upload is not an
# event. The metadata stays inside the hidden .oneclick directory.
# --------------------------------------------------------------------------
def save_transfers():
    with lock:
        try:
            os.makedirs(META_DIR, exist_ok=True)
            temporary = TRANSFER_FILE + ".tmp"
            with open(temporary, "w", encoding="utf-8") as f:
                json.dump(transfer_events, f)
            os.replace(temporary, TRANSFER_FILE)
            return True
        except OSError:
            return False


def load_transfers():
    global transfer_events
    events = []
    try:
        with open(TRANSFER_FILE, encoding="utf-8") as f:
            saved = json.load(f)
        if isinstance(saved, list):
            for item in saved:
                if not isinstance(item, dict) or item.get("direction") not in ("upload", "download"):
                    continue
                try:
                    size = int(item["size"])
                    timestamp = float(item["time"])
                    name = str(item["name"])
                except (KeyError, TypeError, ValueError):
                    continue
                if size < 0 or timestamp <= 0:
                    continue
                event = {
                    "direction": item["direction"], "name": name, "size": size,
                    "time": timestamp, "device_id": str(item.get("device_id") or ""),
                    "device_name": str(item.get("device_name") or "Paired device"),
                }
                sha = item.get("sha256")
                if isinstance(sha, str) and re.fullmatch(r"[0-9a-fA-F]{64}", sha):
                    event["sha256"] = sha.lower()
                transfer_id = re.sub(
                    r"[^a-zA-Z0-9_-]", "", str(item.get("transfer_id") or "")
                )[:64]
                if transfer_id:
                    event["transfer_id"] = transfer_id
                mtime_ns = item.get("mtime_ns")
                if isinstance(mtime_ns, int) and mtime_ns >= 0:
                    event["mtime_ns"] = mtime_ns
                if event["direction"] == "upload" and "recipients" in item:
                    event["recipients"] = _stored_recipients(item.get("recipients"))
                events.append(event)
    except (OSError, ValueError, TypeError):
        pass
    transfer_events = events[-500:]


def record_transfer(
    direction, name, size, device_id, sha256=None, transfer_id=None, mtime_ns=None,
    recipients=None,
):
    if direction not in ("upload", "download"):
        return
    with lock:
        device = devices.get(device_id, {})
        event = {
            "direction": direction, "name": str(name), "size": int(size),
            "time": time.time(), "device_id": str(device_id),
            "device_name": str(device.get("name") or "Paired device")[:40],
        }
        if isinstance(sha256, str) and re.fullmatch(r"[0-9a-fA-F]{64}", sha256):
            event["sha256"] = sha256.lower()
        if transfer_id:
            event["transfer_id"] = re.sub(
                r"[^a-zA-Z0-9_-]", "", str(transfer_id)
            )[:64]
        if isinstance(mtime_ns, int) and mtime_ns >= 0:
            event["mtime_ns"] = mtime_ns
        if direction == "upload":
            event["recipients"] = _stored_recipients(recipients)
        transfer_events.append(event)
        transfer_events[:] = transfer_events[-500:]
        save_transfers()


def transfer_history(device_id=None):
    """Return history visible to a device, or the full internal history.

    Uploads are visible to their sender and selected recipients so Sent/Received
    can be rendered on each device. Unselected devices receive neither the file
    nor its upload history. A download event is visible only to the receiver;
    in particular, sender A does not receive B's download history through the
    API. Completed receipts are exposed separately to their sender and receiver.
    """
    with lock:
        visible = []
        for event in transfer_events:
            if device_id is not None:
                if event.get("direction") == "download":
                    if event.get("device_id") != device_id:
                        continue
                elif not _metadata_allows(event, device_id):
                    continue
            view = dict(event)
            # Recipient IDs are sender-selected sharing metadata, not live
            # receiver identity. Keep them in the sender's Sent view only.
            if (
                device_id is not None and view.get("direction") == "upload"
                and view.get("device_id") != device_id
            ):
                view.pop("recipients", None)
            visible.append(view)
        return visible


def _upload_metadata(name, size, mtime_ns=None, transfer_id=None):
    """Find the upload manifest for a file version, if one was recorded."""
    with lock:
        for event in reversed(transfer_events):
            if event.get("direction") != "upload":
                continue
            if event.get("name") != name or int(event.get("size", -1)) != int(size):
                continue
            if transfer_id and event.get("transfer_id") != transfer_id:
                continue
            if mtime_ns is not None and event.get("mtime_ns") != mtime_ns:
                continue
            return dict(event)
    return {}


def save_receipts():
    with lock:
        try:
            os.makedirs(META_DIR, exist_ok=True)
            temporary = RECEIPT_FILE + ".tmp"
            with open(temporary, "w", encoding="utf-8") as f:
                json.dump(delivery_receipts, f)
            os.replace(temporary, RECEIPT_FILE)
            return True
        except OSError:
            return False


def load_receipts():
    global delivery_receipts
    receipts = []
    try:
        with open(RECEIPT_FILE, encoding="utf-8") as f:
            saved = json.load(f)
        if isinstance(saved, list):
            for item in saved:
                if not isinstance(item, dict):
                    continue
                try:
                    size = int(item["size"])
                    timestamp = float(item["time"])
                    sha = str(item["sha256"]).lower()
                except (KeyError, TypeError, ValueError, OverflowError):
                    continue
                if size < 0 or timestamp <= 0 or not re.fullmatch(r"[0-9a-f]{64}", sha):
                    continue
                receipts.append({
                    "receipt_id": re.sub(r"[^a-zA-Z0-9_-]", "", str(item.get("receipt_id") or ""))[:64],
                    "transfer_id": re.sub(r"[^a-zA-Z0-9_-]", "", str(item.get("transfer_id") or ""))[:64],
                    "name": str(item.get("name") or "file")[:180],
                    "size": size, "sha256": sha, "time": timestamp,
                    "sender_id": str(item.get("sender_id") or "")[:128],
                    "sender_name": str(item.get("sender_name") or "Unknown sender")[:40],
                    "receiver_id": str(item.get("receiver_id") or "")[:128],
                    "receiver_name": str(item.get("receiver_name") or "Paired device")[:40],
                    "method": item.get("method") if item.get("method") in ("direct", "browser") else "browser",
                    "verified": True,
                })
                mtime_ns = item.get("mtime_ns")
                if isinstance(mtime_ns, int) and mtime_ns >= 0:
                    receipts[-1]["mtime_ns"] = mtime_ns
    except (OSError, ValueError, TypeError):
        pass
    delivery_receipts = receipts[-500:]


def record_delivery_receipt(
    name, size, sha256, sender_id, sender_name, receiver_id, receiver_name,
    transfer_id="", method="browser", mtime_ns=None,
):
    """Persist an authenticated, server-verified receiver completion receipt.

    The caller has already checked the receiver's SHA-256 against the shared
    bytes. Repeating a completion request returns the existing receipt instead
    of creating duplicates, which makes response-loss retries safe.
    """
    with lock:
        clean_transfer_id = re.sub(
            r"[^a-zA-Z0-9_-]", "", str(transfer_id or "")
        )[:64]
        clean_mtime_ns = int(mtime_ns) if isinstance(mtime_ns, int) and mtime_ns >= 0 else None
        for existing in reversed(delivery_receipts):
            if (
                existing.get("transfer_id") == clean_transfer_id
                and existing.get("receiver_id") == str(receiver_id or "")[:128]
                and existing.get("sha256") == sha256.lower()
                and existing.get("name") == str(name)[:180]
                and int(existing.get("size", -1)) == int(size)
                and existing.get("mtime_ns") == clean_mtime_ns
            ):
                return dict(existing)
        receipt = {
            "receipt_id": secrets.token_hex(8),
            "transfer_id": clean_transfer_id,
            "name": str(name)[:180], "size": int(size), "sha256": sha256.lower(),
            "time": time.time(), "sender_id": str(sender_id or "")[:128],
            "sender_name": str(sender_name or "Unknown sender")[:40],
            "receiver_id": str(receiver_id or "")[:128],
            "receiver_name": str(receiver_name or "Paired device")[:40],
            "method": method if method in ("direct", "browser") else "browser",
            "verified": True,
        }
        if clean_mtime_ns is not None:
            receipt["mtime_ns"] = clean_mtime_ns
        delivery_receipts.append(receipt)
        delivery_receipts[:] = delivery_receipts[-500:]
        save_receipts()
        return dict(receipt)


def delivery_receipt_list(device_id=None):
    """Return completed receipts relevant to the authenticated device only.

    A sender gets completion and checksum evidence, but not the other receiver's
    identity. The receiver gets the full receipt, including the sender's name.
    The unfiltered form is reserved for internal diagnostics and tests.
    """
    with lock:
        visible = []
        for receipt in delivery_receipts:
            if device_id is not None and not (
                receipt.get("sender_id") == device_id
                or receipt.get("receiver_id") == device_id
            ):
                continue
            view = dict(receipt)
            if (
                device_id is not None
                and receipt.get("sender_id") == device_id
                and receipt.get("receiver_id") != device_id
            ):
                view["receiver_id"] = ""
                view["receiver_name"] = "Paired device"
                view["receiver_identity_hidden"] = True
            visible.append(view)
        return visible


# --------------------------------------------------------------------------
# HTTP handler
# --------------------------------------------------------------------------
class OneClickServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128


class Handler(BaseHTTPRequestHandler):
    server_version = "OneClick/" + VERSION
    protocol_version = "HTTP/1.1"  # persistent connections reduce chunk overhead
    disable_nagle_algorithm = True  # avoid small-response delayed-ACK stalls

    def log_message(self, fmt, *args):
        pass

    def write_body(self, body):
        """Write a response without logging expected phone/browser disconnects."""
        try:
            self.wfile.write(body)
            return True
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
            return False

    def flush_headers(self):
        try:
            super().flush_headers()
        except (BrokenPipeError, ConnectionResetError):
            # Pause/cancel deliberately closes the active transfer socket.
            self.close_connection = True

    def send_json(self, obj, status=200):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.write_body(body)

    def send_bytes(self, body, content_type, status=200):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.write_body(body)

    def read_body(self):
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        return self.rfile.read(max(n, 0)) if n > 0 else b""

    def read_json(self):
        try:
            if int(self.headers.get("Content-Length") or 0) > MAX_JSON_BYTES:
                self.close_connection = True
                return {}
            value = json.loads(self.read_body() or b"{}")
            return value if isinstance(value, dict) else {}
        except Exception:
            return {}

    def auth(self):
        # Session tokens are never accepted in URLs.
        header = self.headers.get("Authorization", "")
        if header.startswith("Bearer "):
            return check_token(header[7:].strip())
        return None

    def client_ip(self):
        return self.client_address[0]

    def is_localhost(self):
        return self.client_ip() in ("127.0.0.1", "::1")

    def serve_index(self):
        try:
            with open(os.path.join(APP_DIR, "index.html"), "rb") as f:
                body = f.read()
        except FileNotFoundError:
            return self.send_json({"error": "app not found"}, 404)
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
            "img-src 'self' data:; connect-src 'self'; worker-src 'self'; "
            "object-src 'none'; base-uri 'none'",
        )
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.write_body(body)

    def serve_worker(self):
        try:
            with open(os.path.join(APP_DIR, "sha-worker.js"), "rb") as f:
                body = f.read()
        except FileNotFoundError:
            return self.send_json({"error": "hash worker not found"}, 404)
        self.send_response(200)
        self.send_header("Content-Type", "application/javascript; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.write_body(body)

    def serve_qr(self):
        if not self.is_localhost():
            return self.send_json({"error": "not found"}, 404)
        if not qr_code.available():
            return self.send_json({"error": "QR generator unavailable"}, 503)
        try:
            ticket, _, _ = current_qr_ticket()
            body = qr_code.make_svg(qr_payload(ticket)).encode("utf-8")
        except Exception:
            return self.send_json({"error": "could not generate QR code"}, 503)
        self.send_response(200)
        self.send_header("Content-Type", "image/svg+xml; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store, max-age=0")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.write_body(body)

    def send_file(self, path, name):
        size = os.path.getsize(path)
        start, end, status = 0, size - 1, 200
        rng = self.headers.get("Range")
        if rng and rng.startswith("bytes="):
            try:
                a, b = rng[6:].split("-", 1)
                start = int(a) if a else 0
                end = int(b) if b else size - 1
                end = min(end, size - 1)
                if start < 0 or start >= size or start > end:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                status = 206
            except (ValueError, TypeError):
                start, end, status = 0, size - 1, 200
        length = max(end - start + 1, 0)
        fallback = name.encode("ascii", "replace").decode("ascii")
        fallback = fallback.replace("\\", "_").replace('"', "_").replace("\r", "_").replace("\n", "_")
        disposition = f'attachment; filename="{fallback}"; filename*=UTF-8\'\'{quote(name, safe="")}'
        self.send_response(status)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Disposition", disposition)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "private, no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Length", str(length))
        self.end_headers()
        with open(path, "rb") as f:
            f.seek(start)
            remaining = length
            while remaining > 0:
                block = f.read(min(1 << 20, remaining))
                if not block:
                    break
                if not self.write_body(block):
                    return
                remaining -= len(block)

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path == "/api/qr":
            return self.serve_qr()
        if u.path == "/sha-worker.js":
            return self.serve_worker()
        if u.path in ("/", "/index.html"): 
            return self.serve_index()
        if u.path == "/api/status":
            data = {"ok": True, "server": SERVER_NAME, "version": VERSION, "time": time.time()}
            if self.is_localhost():
                pin = current_pin()
                _, qr_left, qr_id = current_qr_ticket()
                data.update({
                    "pin": pin,
                    "pin_expires_in": max(0, int(PIN_TTL - (time.time() - pin_state["issued"]))),
                    "ips": local_ips(),
                    "qr": qr_code.available(),
                    "qr_expires_in": max(0, int(qr_left)),
                    "qr_id": qr_id,
                })
            return self.send_json(data)
        if u.path == "/api/files":
            did = self.auth()
            if not did:
                return self.send_json({"error": "unauthorized"}, 401)
            return self.send_json({
                "files": list_files(did), "received": transfer_history(did),
                "paired_devices": paired_device_list(),
                "receipts": delivery_receipt_list(did),
                "transfers": transfer_status_list(did), "quota": quota_info(),
            })
        if u.path == "/api/receipts":
            did = self.auth()
            if not did:
                return self.send_json({"error": "unauthorized"}, 401)
            return self.send_json({
                "receipts": delivery_receipt_list(did),
                "export": "browser-side JSON; no network upload",
            })
        if u.path == "/api/devices":
            if not self.auth():
                return self.send_json({"error": "unauthorized"}, 401)
            return self.send_json({
                "devices": device_list(), "paired_devices": paired_device_list(),
            })
        if u.path == "/api/download":
            did = self.auth()
            if not did:
                return self.send_json({"error": "unauthorized"}, 401)
            name = safe_name((q.get("name") or [""])[0])
            path = os.path.join(SHARED_DIR, name)
            if not os.path.isfile(path):
                return self.send_json({"error": "not found"}, 404)
            try:
                st = os.stat(path)
            except OSError:
                return self.send_json({"error": "not found"}, 404)
            if is_file_deleted(did, name, st):
                return self.send_json({"error": "not found"}, 404)
            metadata = _upload_metadata(name, st.st_size, st.st_mtime_ns)
            if not _metadata_allows(metadata, did):
                return self.send_json({"error": "not found"}, 404)
            return self.send_file(path, name)
        if u.path == "/api/upload/status":
            did = self.auth()
            if not did:
                return self.send_json({"error": "unauthorized"}, 401)
            fid = (q.get("file_id") or [""])[0]
            with lock:
                info = uploads.get(fid)
                if not info or info["owner"] != did:
                    return self.send_json({"error": "unknown upload"}, 404)
                received = os.path.getsize(info["path"]) if os.path.exists(info["path"]) else 0
                return self.send_json({
                    "received": received, "size": info["size"],
                    "remaining": max(0, info["size"] - received),
                    "paused": bool(info.get("paused")), "quota": quota_info(),
                })
        return self.send_json({"error": "not found"}, 404)

    def do_POST(self):
        u = urlparse(self.path)
        if u.path == "/api/pair":
            return self.api_pair()
        if u.path == "/api/pair/qr":
            return self.api_pair_qr()
        if u.path == "/api/heartbeat":
            did = self.auth()
            if not did:
                return self.send_json({"error": "unauthorized"}, 401)
            body = self.read_json()
            kind = body.get("kind") if body.get("kind") in ("phone", "computer") else "computer"
            register_device(did, str(body.get("name") or "Device")[:40], kind, self.client_ip())
            if "transfers" in body:
                report_transfer_status(did, body["transfers"])
            return self.send_json({
                "devices": device_list(), "paired_devices": paired_device_list(),
                "files": list_files(did), "server": SERVER_NAME,
                "received": transfer_history(did), "receipts": delivery_receipt_list(did),
                "transfers": transfer_status_list(did), "quota": quota_info(),
            })
        if u.path == "/api/download/complete":
            return self.api_download_complete()
        if u.path in (
            "/api/upload/pause", "/api/upload/resume", "/api/upload/cancel",
            "/api/upload/recipients",
        ):
            return self.api_upload_control(u.path.rsplit("/", 1)[-1])
        if u.path == "/api/upload/start":
            return self.api_upload_start()
        if u.path == "/api/upload/chunk":
            return self.api_upload_chunk()
        if u.path == "/api/upload/stream":
            return self.api_upload_stream()
        if u.path == "/api/upload/finish":
            return self.api_upload_finish()
        return self.send_json({"error": "not found"}, 404)

    def do_DELETE(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path == "/api/files":
            did = self.auth()
            if not did:
                return self.send_json({"error": "unauthorized"}, 401)
            name = safe_name((q.get("name") or [""])[0])
            path = os.path.join(SHARED_DIR, name)
            if not os.path.isfile(path):
                return self.send_json({"error": "not found"}, 404)
            try:
                st = os.stat(path)
            except OSError:
                return self.send_json({"error": "not found"}, 404)
            metadata = _upload_metadata(name, st.st_size, st.st_mtime_ns)
            if not _metadata_allows(metadata, did):
                return self.send_json({"error": "not found"}, 404)
            # Deletion is a per-device tombstone. The bytes remain available to
            # other paired devices and to their Received/download flows.
            mark_file_deleted(did, name, st)
            return self.send_json({
                "ok": True, "deleted_for": "device", "quota": quota_info(),
            })
        return self.send_json({"error": "not found"}, 404)

    def session_response(self, name, kind, ip):
        device_id = secrets.token_hex(8)
        register_device(device_id, name, kind, ip)
        return {
            "ok": True, "token": make_token(device_id),
            "device_id": device_id, "server": SERVER_NAME,
        }

    def api_pair(self):
        ip = self.client_ip()
        if rate_limited(ip):
            return self.send_json({"error": "Too many wrong PINs — wait 1 minute and try again."}, 429)
        body = self.read_json()
        current_pin()
        pin = str(body.get("pin", "")).strip()
        if not pin_valid(pin):
            record_fail(ip)
            return self.send_json({"error": "Wrong PIN. Check the laptop screen and try again."}, 401)
        with lock:
            fails.pop(ip, None)
        name = str(body.get("name") or "Device")[:40]
        kind = body.get("kind") if body.get("kind") in ("phone", "computer") else "computer"
        return self.send_json(self.session_response(name, kind, ip))

    def api_pair_qr(self):
        ip = self.client_ip()
        if rate_limited(ip):
            return self.send_json({"error": "Too many attempts — wait 1 minute and try again."}, 429)
        body = self.read_json()
        if not consume_qr_ticket(str(body.get("ticket") or "")):
            record_fail(ip)
            return self.send_json({"error": "QR code expired or already used. Scan the latest code."}, 401)
        with lock:
            fails.pop(ip, None)
        name = str(body.get("name") or "Device")[:40]
        kind = body.get("kind") if body.get("kind") in ("phone", "computer") else "computer"
        return self.send_json(self.session_response(name, kind, ip))

    def api_download_complete(self):
        did = self.auth()
        if not did:
            self.close_connection = True
            return self.send_json({"error": "unauthorized"}, 401)
        body = self.read_json()
        name = safe_name(body.get("name", ""))
        try:
            size = int(body.get("size"))
        except (TypeError, ValueError):
            return self.send_json({"error": "invalid downloaded size"}, 400)
        if size < 0:
            return self.send_json({"error": "invalid downloaded size"}, 400)
        provided_hash = str(body.get("sha256") or "").lower()
        if provided_hash and not re.fullmatch(r"[0-9a-f]{64}", provided_hash):
            return self.send_json({"error": "invalid downloaded checksum"}, 400)
        transfer_id = re.sub(
            r"[^a-zA-Z0-9_-]", "", str(body.get("transfer_id") or "")
        )[:64]
        method = "direct" if body.get("method") == "direct" else "browser"
        path = os.path.join(SHARED_DIR, name)
        try:
            st = os.stat(path)
        except OSError:
            return self.send_json({"error": "shared file not found"}, 404)
        if not os.path.isfile(path):
            return self.send_json({"error": "shared file not found"}, 404)
        if st.st_size != size:
            return self.send_json({"error": "downloaded size does not match the shared file"}, 409)
        with lock:
            if is_file_deleted(did, name, st):
                return self.send_json({"error": "shared file not found"}, 404)

        # A supplied transfer ID pins the receipt to one uploaded file version.
        # Without it, the latest matching upload manifest is used when present;
        # manually placed laptop files can still receive a local-file receipt.
        metadata = _upload_metadata(
            name, size, st.st_mtime_ns, transfer_id or None
        )
        if transfer_id and not metadata:
            return self.send_json({
                "error": "transfer ID does not match this file version",
            }, 409)
        if not _metadata_allows(metadata, did):
            return self.send_json({"error": "shared file not found"}, 404)
        expected_hash = metadata.get("sha256")
        actual_hash = None
        if provided_hash:
            # Hash the actual shared bytes, rather than trusting a client-supplied
            # hash or a stale manifest. This also detects same-name file changes.
            try:
                actual_hash = sha256_file(path)
            except OSError:
                return self.send_json({"error": "shared file not found"}, 404)
            if not hmac.compare_digest(provided_hash, actual_hash):
                return self.send_json({
                    "error": "downloaded checksum does not match shared file",
                }, 422)
            if expected_hash and not hmac.compare_digest(expected_hash, actual_hash):
                return self.send_json({
                    "error": "shared file changed; download the current version again",
                }, 409)
        receipt = None
        with lock:
            # Upload finalization uses this same lock. Re-check the file version
            # here so it cannot be replaced between hash verification and receipt.
            try:
                current = os.stat(path)
            except OSError:
                return self.send_json({"error": "shared file not found"}, 404)
            if current.st_size != size or current.st_mtime_ns != st.st_mtime_ns:
                return self.send_json({"error": "shared file changed during verification"}, 409)
            if is_file_deleted(did, name, current):
                return self.send_json({"error": "shared file not found"}, 404)
            record_transfer(
                "download", name, size, did,
                sha256=actual_hash if provided_hash else None,
                transfer_id=metadata.get("transfer_id") or transfer_id or None,
                mtime_ns=current.st_mtime_ns,
            )
            if provided_hash:
                device = devices.get(did, {})
                receipt = record_delivery_receipt(
                    name, size, actual_hash,
                    metadata.get("device_id", ""),
                    metadata.get("device_name") or "Laptop shared file",
                    did, device.get("name") or "Paired device",
                    metadata.get("transfer_id") or transfer_id,
                    method, mtime_ns=current.st_mtime_ns,
                )
        return self.send_json({
            "ok": True, "received": transfer_history(did),
            "receipts": delivery_receipt_list(did), "receipt": receipt,
        })

    @staticmethod
    def interrupt_handler(handler):
        if handler is None:
            return
        handler.close_connection = True
        try:
            handler.connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def api_upload_control(self, action):
        did = self.auth()
        if not did:
            self.close_connection = True
            return self.send_json({"error": "unauthorized"}, 401)
        body = self.read_json()
        fid = re.sub(r"[^a-zA-Z0-9_-]", "", str(body.get("file_id", "")))[:64]
        with lock:
            info = uploads.get(fid)
            if not info or info["owner"] != did:
                return self.send_json({"error": "unknown upload"}, 404)
            handler = info.get("handler")
            if action == "cancel":
                info["cancelled"] = True
                info["paused"] = False
                # An active stream removes its part in finally. Without an
                # active handler there is no writer left to clean up for us.
                if handler is None:
                    try:
                        os.remove(info["path"])
                    except OSError:
                        pass
                    if uploads.get(fid) is info:
                        uploads.pop(fid, None)
                self.interrupt_handler(handler)
                return self.send_json({"ok": True, "cancelled": True})
            if info.get("cancelled"):
                return self.send_json({"error": "upload was cancelled"}, 409)
            if action == "recipients":
                if "recipients" not in body:
                    return self.send_json({"error": "recipients are required"}, 400)
                try:
                    recipients = parse_recipients(body.get("recipients"))
                except ValueError as error:
                    return self.send_json({"error": str(error)}, 400)
                info["recipients"] = recipients
                return self.send_json({"ok": True, "recipients": recipients})
            if action == "pause":
                info["paused"] = True
                try:
                    received = os.path.getsize(info["path"])
                except OSError:
                    received = info.get("received", 0)
                self.interrupt_handler(handler)
                return self.send_json({
                    "ok": True, "paused": True, "received": received,
                })
            if action == "resume":
                info["paused"] = False
                try:
                    received = os.path.getsize(info["path"])
                except OSError:
                    received = info.get("received", 0)
                return self.send_json({
                    "ok": True, "paused": False, "received": received,
                    "size": info["size"],
                })
        return self.send_json({"error": "unknown action"}, 400)

    def api_upload_start(self):
        did = self.auth()
        if not did:
            return self.send_json({"error": "unauthorized"}, 401)
        body = self.read_json()
        fid = re.sub(r"[^a-zA-Z0-9_-]", "", str(body.get("file_id", "")))[:64]
        if not fid:
            return self.send_json({"error": "bad file_id"}, 400)
        name = safe_name(body.get("name", "file"))
        try:
            size = int(body.get("size"))
        except (TypeError, ValueError):
            return self.send_json({"error": "invalid file size"}, 400)
        if size < 0:
            return self.send_json({"error": "invalid file size"}, 400)
        if size > MAX_FILE_BYTES:
            return self.send_json({
                "error": "File exceeds the 20 GB per-file limit", "limit": MAX_FILE_BYTES,
            }, 413)
        recipient_update = None
        if "recipients" in body:
            try:
                recipient_update = parse_recipients(body.get("recipients"))
            except ValueError as error:
                return self.send_json({"error": str(error)}, 400)
        path = os.path.join(TMP_DIR, fid + ".part")
        with lock:
            existing = uploads.get(fid)
            if existing and existing["owner"] != did:
                return self.send_json({"error": "file_id belongs to another device"}, 409)
            if existing and existing.get("cancelled"):
                if existing.get("handler") is not None or existing.get("streaming"):
                    return self.send_json({"error": "cancellation is still finishing"}, 409)
                uploads.pop(fid, None)
                try:
                    os.remove(path)
                except OSError:
                    pass
                existing = None
            if existing and existing.get("streaming"):
                return self.send_json({"error": "upload is already receiving data"}, 409)
            if existing and (existing["name"] != name or existing["size"] != size):
                uploads.pop(fid, None)
                existing = None
            if existing is None:
                # A part file without a live upload belongs to an old server run.
                with open(path, "wb"):
                    pass
                received = 0
                info = {
                    "owner": did, "name": name, "size": size, "path": path,
                    "received": 0, "hash": hashlib.sha256(), "started": time.time(),
                }
                uploads[fid] = info
            else:
                info = existing
                with open(path, "ab"):
                    pass
                received = os.path.getsize(path)
                if received > size:
                    with open(path, "wb"):
                        pass
                    received = 0
                if received != info.get("received", received) or info.get("hash") is None:
                    info["hash"] = hash_prefix(path, received) if received else hashlib.sha256()
                info.update({"owner": did, "name": name, "size": size, "path": path, "received": received})
            if "recipients" in body:
                info["recipients"] = recipient_update
            else:
                info.setdefault("recipients", None)
            # The active part already counts toward quota, so only new bytes need room.
            additional = max(0, size - received)
            if quota_used() + additional > QUOTA_BYTES:
                if received == 0 and uploads.get(fid) is info:
                    uploads.pop(fid, None)
                    with open(path, "wb"):
                        pass
                return self.send_json({
                    "error": "20 GB rolling two-day sharing quota exceeded",
                    "quota": quota_info(),
                }, 413)
            return self.send_json({
                "file_id": fid, "received": received, "size": size,
                "paused": bool(info.get("paused")), "recipients": info.get("recipients"),
                "quota": quota_info(),
            })

    def api_upload_chunk(self):
        did = self.auth()
        if not did:
            self.close_connection = True
            return self.send_json({"error": "unauthorized"}, 401)
        fid = self.headers.get("X-File-Id", "")
        try:
            off = int(self.headers.get("X-Offset", "0"))
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self.close_connection = True
            return self.send_json({"error": "invalid offset"}, 400)
        if off < 0 or length <= 0:
            self.close_connection = True
            return self.send_json({"error": "invalid chunk offset or length"}, 400)
        if length > MAX_CHUNK_BYTES:
            self.close_connection = True
            return self.send_json({"error": "chunk too large"}, 413)

        # Remember the exact upload generation before reading the body. A
        # cancelled request must never write into a newer request with the same
        # file ID after a restart.
        with lock:
            info = uploads.get(fid)
            if not info or info["owner"] != did:
                self.close_connection = True
                return self.send_json({"error": "unknown upload"}, 404)
            if info.get("cancelled"):
                self.close_connection = True
                return self.send_json({"error": "upload was cancelled"}, 409)
            if info.get("paused"):
                self.close_connection = True
                return self.send_json({"error": "upload paused", "paused": True}, 423)
            if info.get("streaming"):
                self.close_connection = True
                return self.send_json({"error": "stream upload in progress"}, 409)
            info["handler"] = self
        try:
            data = self.read_body()
            if len(data) != length:
                self.close_connection = True
                return self.send_json({"error": "incomplete chunk"}, 400)
            with lock:
                if uploads.get(fid) is not info or info.get("cancelled"):
                    return self.send_json({"error": "upload was restarted or cancelled"}, 409)
                if info.get("paused"):
                    self.close_connection = True
                    return self.send_json({"error": "upload paused", "paused": True}, 423)
                if info.get("streaming"):
                    return self.send_json({"error": "stream upload in progress"}, 409)
                try:
                    actual = os.path.getsize(info["path"])
                except OSError:
                    return self.send_json({"error": "upload part missing"}, 404)
                if actual != info.get("received", actual):
                    info["received"] = actual
                    info["hash"] = hash_prefix(info["path"], actual) if actual else hashlib.sha256()
                received = info["received"]
                if off != received:
                    return self.send_json({"error": "offset mismatch", "received": received}, 409)
                if off + len(data) > info["size"]:
                    return self.send_json({"error": "chunk exceeds declared file size"}, 413)
                if quota_used() + len(data) > QUOTA_BYTES:
                    return self.send_json({
                        "error": "20 GB rolling two-day sharing quota exceeded",
                        "received": received, "quota": quota_info(),
                    }, 413)
                with open(info["path"], "r+b") as f:
                    f.seek(off)
                    f.write(data)
                info["hash"].update(data)
                info["received"] = off + len(data)
                return self.send_json({"received": info["received"]})
        except OSError:
            self.close_connection = True
            return
        finally:
            with lock:
                if uploads.get(fid) is info and info.get("handler") is self:
                    info["handler"] = None
                if info.get("cancelled"):
                    try:
                        os.remove(info["path"])
                    except OSError:
                        pass
                    if uploads.get(fid) is info:
                        uploads.pop(fid, None)

    def api_upload_stream(self):
        """Receive one file remainder without buffering it in memory.

        The browser sends a File/Blob in a single XHR.  The server still hashes
        every block and the client must supply the same SHA-256 at finish.
        """
        did = self.auth()
        if not did:
            self.close_connection = True  # the request body has not been consumed
            return self.send_json({"error": "unauthorized"}, 401)

        def reject(status, message):
            # Do not leave an unread request body on a persistent connection.
            self.close_connection = True
            return self.send_json({"error": message}, status)

        if self.headers.get("Transfer-Encoding"):
            return reject(400, "chunked streaming is not supported")
        fid = self.headers.get("X-File-Id", "")
        try:
            offset = int(self.headers.get("X-Offset", "0"))
            length = int(self.headers.get("Content-Length") or -1)
        except ValueError:
            return reject(400, "invalid stream offset or length")
        if offset < 0 or length < 0:
            return reject(400, "invalid stream offset or length")

        with lock:
            info = uploads.get(fid)
            if not info or info["owner"] != did:
                return reject(404, "unknown upload")
            if info.get("cancelled"):
                return reject(409, "upload was cancelled")
            if info.get("paused"):
                return reject(423, "upload paused")
            if info.get("streaming"):
                return reject(409, "stream upload already in progress")
            try:
                actual = os.path.getsize(info["path"])
            except OSError:
                return reject(404, "upload part missing")
            if actual != info.get("received", actual):
                info["received"] = actual
                info["hash"] = hash_prefix(info["path"], actual) if actual else hashlib.sha256()
            received = info["received"]
            if offset != received:
                return reject(409, "stream offset mismatch; restart this file")
            # A stream request always carries the complete remaining file.  This
            # makes a lost response recoverable by starting the same file again.
            if offset + length != info["size"]:
                return reject(409, "stream must contain the complete file remainder")
            if quota_used() + length > QUOTA_BYTES:
                return reject(413, "20 GB rolling two-day sharing quota exceeded")
            info["streaming"] = True
            info["handler"] = self

        response = None
        try:
            # Unbuffered writes keep quota_used() and crash recovery accurate
            # after every block, including when another upload is active.
            with open(info["path"], "r+b" if offset else "wb", buffering=0) as out:
                out.seek(offset)
                remaining = length
                while remaining:
                    block = self.rfile.read(min(1 << 20, remaining))
                    if not block:
                        self.close_connection = True
                        if info.get("cancelled"):
                            response = (409, {"error": "upload was cancelled"})
                        elif info.get("paused"):
                            response = (423, {"error": "upload paused", "paused": True})
                        else:
                            response = (400, {
                                "error": "connection ended before the file was complete",
                                "received": info.get("received", offset),
                            })
                        break
                    with lock:
                        if uploads.get(fid) is not info or info.get("cancelled"):
                            self.close_connection = True
                            response = (409, {"error": "upload was restarted or cancelled"})
                            break
                        if info.get("paused"):
                            self.close_connection = True
                            response = (423, {"error": "upload paused", "paused": True})
                            break
                        if quota_used() + len(block) > QUOTA_BYTES:
                            self.close_connection = True
                            response = (413, {
                                "error": "20 GB rolling two-day sharing quota exceeded",
                                "received": info.get("received", offset),
                                "quota": quota_info(),
                            })
                            break
                        view = memoryview(block)
                        while view:
                            written = out.write(view)
                            if not written:
                                raise OSError("could not write upload part")
                            view = view[written:]
                        info["hash"].update(block)
                        info["received"] = info.get("received", offset) + len(block)
                        remaining -= len(block)
            if response is None:
                with lock:
                    info["received"] = offset + length
                response = (200, {"ok": True, "received": info["received"]})
        except OSError:
            # A disconnected phone can leave a partial part for a later resume.
            self.close_connection = True
        finally:
            # Clear this before writing the response: the phone may immediately
            # send /finish or retry /start as soon as it receives that response.
            with lock:
                if uploads.get(fid) is info:
                    info["streaming"] = False
                    if info.get("handler") is self:
                        info["handler"] = None
                if info.get("cancelled"):
                    try:
                        os.remove(info["path"])
                    except OSError:
                        pass
                    if uploads.get(fid) is info:
                        uploads.pop(fid, None)
        if response is not None:
            status, payload = response
            return self.send_json(payload, status)

    def api_upload_finish(self):
        did = self.auth()
        if not did:
            return self.send_json({"error": "unauthorized"}, 401)
        body = self.read_json()
        fid = str(body.get("file_id", ""))
        sha = str(body.get("sha256") or "").lower()
        if not re.fullmatch(r"[0-9a-f]{64}", sha):
            return self.send_json({"error": "a valid SHA-256 checksum is required"}, 400)
        recipient_update = None
        if "recipients" in body:
            try:
                recipient_update = parse_recipients(body.get("recipients"))
            except ValueError as error:
                return self.send_json({"error": str(error)}, 400)
        with lock:
            info = uploads.get(fid)
            if not info or info["owner"] != did or not os.path.exists(info["path"]):
                return self.send_json({"error": "unknown upload"}, 404)
            if info.get("cancelled"):
                return self.send_json({"error": "upload was cancelled"}, 409)
            if info.get("paused"):
                return self.send_json({"error": "upload paused", "paused": True}, 423)
            if info.get("streaming"):
                return self.send_json({"error": "stream upload in progress"}, 409)
            if "recipients" in body:
                info["recipients"] = recipient_update
            else:
                info.setdefault("recipients", None)
            recipients = info.get("recipients")
            received = os.path.getsize(info["path"])
            if received != info.get("received", received):
                info["received"] = received
                info["hash"] = hash_prefix(info["path"], received) if received else hashlib.sha256()
            if received != info["size"]:
                return self.send_json({
                    "error": "upload incomplete", "received": received,
                    "size": info["size"], "remaining": info["size"] - received,
                }, 409)
            # Hashing happens while chunks arrive, avoiding a second full-file read.
            digest = info["hash"].hexdigest()
            if not hmac.compare_digest(digest, sha):
                os.remove(info["path"])
                uploads.pop(fid, None)
                return self.send_json({"error": "checksum mismatch — file corrupted, try again"}, 422)
            final = unique_name(info["name"])
            final_path = os.path.join(SHARED_DIR, final)
            try:
                os.replace(info["path"], final_path)
                os.utime(final_path, None)
            except OSError:
                return self.send_json({"error": "could not save file"}, 500)
            record_quota_event(final, received)
            try:
                final_stat = os.stat(final_path)
                final_mtime_ns = final_stat.st_mtime_ns
            except OSError:
                final_mtime_ns = None
            transfer_id = secrets.token_hex(8)
            record_transfer(
                "upload", final, received, did, sha256=digest,
                transfer_id=transfer_id, mtime_ns=final_mtime_ns,
                recipients=recipients,
            )
            uploads.pop(fid, None)
            return self.send_json({
                "ok": True, "name": final, "sha256": digest,
                "size": received, "transfer_id": transfer_id,
                "recipients": recipients, "quota": quota_info(),
            })


def main():
    global SERVER_PORT
    os.makedirs(SHARED_DIR, exist_ok=True)
    os.makedirs(TMP_DIR, exist_ok=True)
    load_quota()
    load_transfers()
    load_deletions()
    load_receipts()

    port = BASE_PORT
    while True:
        try:
            server = OneClickServer((HOST, port), Handler)
            break
        except OSError:
            port += 1
    SERVER_PORT = port

    pin = current_pin()
    current_qr_ticket()
    ips = local_ips()
    print("=" * 66)
    print("  ⚡ OneClick — offline file sharing (no internet needed)")
    print("=" * 66)
    print("  1) Turn ON this laptop's hotspot (or use the same router/Wi-Fi).")
    print("  2) Connect your phone to that hotspot (Wi-Fi).")
    print("  3) On the phone, open one of these local addresses:")
    for ip in ips:
        print(f"       http://{ip}:{port}")
    print("  4) Pair with the PIN below, or scan the QR code on the laptop page.")
    print(f"\n       PIN : {pin}   (rotates every 3 minutes)")
    print(f"       QR  : rotates every {QR_TTL} seconds; each code is single-use")
    print(f"  Limits: 20 GB per file; 20 GB total in a rolling 2-day window")
    print(f"  Files are stored in : {SHARED_DIR}")
    print("  Press Ctrl+C to stop.")
    print("=" * 66)
    sys.stdout.flush()

    if "--no-browser" not in sys.argv:
        try:
            import webbrowser
            threading.Timer(0.8, lambda: webbrowser.open(f"http://127.0.0.1:{port}")).start()
        except Exception:
            pass

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nOneClick stopped. Bye!")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
