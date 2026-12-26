#!/usr/bin/env python3
"""Tests for OneClick 1.1: QR pairing, rotation, file limit and rolling quota.

Run standalone: python3 test_improvements.py
The test uses a temporary shared folder and small environment-overridden limits.
"""

import hashlib
import json
import os
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request


def main():
    with tempfile.TemporaryDirectory() as shared_dir:
        # These overrides make the tests fast; production defaults remain 20 GB / 2 days.
        os.environ.update({
            "ONECLICK_SHARED_DIR": shared_dir,
            "ONECLICK_QR_TTL": "2",
            "ONECLICK_QUOTA_BYTES": "1000000",
            "ONECLICK_MAX_FILE_BYTES": "1000000",
            "ONECLICK_QUOTA_WINDOW": "1",
        })
        import server as oc

        os.makedirs(oc.TMP_DIR, exist_ok=True)
        oc.load_quota()
        oc.load_transfers()
        oc.load_deletions()
        oc.load_receipts()
        httpd = oc.OneClickServer(("127.0.0.1", 0), oc.Handler)
        port = httpd.server_address[1]
        oc.SERVER_PORT = port
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{port}"

        def req(method, path, body=None, token=None, raw=None, headers=None):
            data = raw if raw is not None else (
                json.dumps(body).encode() if body is not None else None
            )
            request_headers = dict(headers or {})
            if body is not None:
                request_headers["Content-Type"] = "application/json"
            if token:
                request_headers["Authorization"] = "Bearer " + token
            request = urllib.request.Request(
                base + path, data=data, method=method, headers=request_headers
            )
            try:
                with urllib.request.urlopen(request, timeout=10) as response:
                    return response.status, response.read(), response.headers
            except urllib.error.HTTPError as error:
                return error.code, error.read(), error.headers

        try:
            # Localhost status and the offline SVG endpoint.
            status, body, _ = req("GET", "/api/status")
            status_data = json.loads(body)
            assert status == 200 and status_data["qr"] is True
            status, body, headers = req("GET", "/api/qr")
            assert status == 200 and b"<svg" in body
            assert headers.get_content_type() == "image/svg+xml"
            print("PASS  localhost status + offline QR SVG")

            # Multicast neighbour entries are not physical devices.
            assert not oc._valid_arp_entry("224.0.0.251", "01:00:5e:00:00:fb")
            assert not oc._valid_arp_entry("224.0.0.252", "01:00:5e:00:00:fc")
            assert not oc._valid_arp_entry("239.255.255.250", "01:00:5e:7f:ff:fa")
            assert not oc._valid_arp_entry("255.255.255.255", "ff:ff:ff:ff:ff:ff")
            assert oc._valid_arp_entry("192.168.137.2", "02:00:00:00:00:01")
            print("PASS  multicast/broadcast device filtering")

            # PIN pairing still works alongside QR pairing.
            pin = oc.current_pin()
            status, body, _ = req("POST", "/api/pair", {
                "pin": pin, "name": "TestPhone", "kind": "phone",
            })
            assert status == 200, body
            token = json.loads(body)["token"]
            print("PASS  PIN pairing after QR support")

            # Delete is local to the authenticated device. The file remains on
            # disk and available to another paired device's Received flow.
            status, body, _ = req("POST", "/api/pair", {
                "pin": oc.current_pin(), "name": "OtherDevice", "kind": "computer",
            })
            assert status == 200, body
            other_token = json.loads(body)["token"]
            delete_name = "local-delete.bin"
            delete_data = b"keep-for-other-device"
            delete_path = os.path.join(shared_dir, delete_name)
            with open(delete_path, "wb") as f:
                f.write(delete_data)
            status, body, _ = req("GET", "/api/files", token=token)
            assert status == 200 and any(
                item["name"] == delete_name for item in json.loads(body)["files"]
            )
            status, _, _ = req(
                "DELETE", "/api/files?name=" + urllib.parse.quote(delete_name), token=token
            )
            assert status == 200
            assert os.path.isfile(delete_path), "local delete must not remove shared bytes"
            status, body, _ = req("GET", "/api/files", token=token)
            assert not any(
                item["name"] == delete_name for item in json.loads(body)["files"]
            )
            status, body, _ = req("GET", "/api/files", token=other_token)
            assert any(
                item["name"] == delete_name for item in json.loads(body)["files"]
            )
            status, _, _ = req(
                "GET", "/api/download?name=" + urllib.parse.quote(delete_name), token=token
            )
            assert status == 404
            status, data, _ = req(
                "GET", "/api/download?name=" + urllib.parse.quote(delete_name), token=other_token
            )
            assert status == 200 and data == delete_data
            assert os.path.isfile(oc.DELETION_FILE)
            oc.load_deletions()
            status, body, _ = req("GET", "/api/files", token=token)
            assert not any(
                item["name"] == delete_name for item in json.loads(body)["files"]
            )
            status, body, _ = req("GET", "/api/files", token=other_token)
            assert any(
                item["name"] == delete_name for item in json.loads(body)["files"]
            )
            print("PASS  per-device delete preserves other device access + reload")

            # A paired client's live status is visible to other paired devices.
            device_id = token.split(".", 1)[0]
            oc.report_transfer_status(device_id, [{
                "direction": "upload", "status": "uploading", "name": "live.bin",
                "size": 100, "offset": 25, "speed": 10,
            }])
            statuses = oc.transfer_status_list()
            assert any(
                item["device_id"] == device_id and item["name"] == "live.bin"
                and item["offset"] == 25 and item["device_online"] is True
                for item in statuses
            )
            oc.devices[device_id]["last_seen"] -= oc.DEVICE_TIMEOUT + 1
            disconnected = oc.transfer_status_list()
            assert any(
                item["device_id"] == device_id and item["status"] == "disconnected"
                for item in disconnected
            )
            oc.devices[device_id]["last_seen"] = time.time()
            oc.report_transfer_status(device_id, [])
            print("PASS  live transfer status broadcast + disconnect state")

            # Use the server's current signed ticket to exercise the real endpoint.
            ticket, _, _ = oc.current_qr_ticket()
            assert "#qr=" in oc.qr_payload(ticket)
            status, body, _ = req("POST", "/api/pair/qr", {
                "ticket": ticket, "name": "QRPhone", "kind": "phone",
            })
            assert status == 200, body
            status, _, _ = req("POST", "/api/pair/qr", {
                "ticket": ticket, "name": "QRPhone", "kind": "phone",
            })
            assert status == 401, "QR ticket was reusable"
            print("PASS  QR HTTP pairing + single-use replay protection")

            # A new generation is issued after the short test TTL; old tickets fail.
            old_ticket, _, _ = oc.current_qr_ticket()
            time.sleep(2.2)
            new_ticket, _, _ = oc.current_qr_ticket()
            assert old_ticket != new_ticket
            assert not oc.consume_qr_ticket(old_ticket)
            print("PASS  QR rotation + expiration")

            # Per-file limit (the test override stands in for the production 20 GB).
            status, _, _ = req("POST", "/api/upload/start", {
                "file_id": "too-big", "name": "big.bin", "size": 1000001,
            }, token)
            assert status == 413
            print("PASS  per-file size limit")

            # Two active files can both start, but their combined received bytes
            # cannot exceed the rolling quota.
            data_a, data_b = b"a" * 600000, b"b" * 600000
            for fid, data in (("quota-a", data_a), ("quota-b", data_b)):
                status, body, _ = req("POST", "/api/upload/start", {
                    "file_id": fid, "name": fid + ".bin", "size": len(data),
                }, token)
                assert status == 200, body
            status, _, _ = req(
                "POST", "/api/upload/chunk", token=token, raw=data_a,
                headers={"X-File-Id": "quota-a", "X-Offset": "0"},
            )
            assert status == 200
            status, _, _ = req(
                "POST", "/api/upload/chunk", token=token, raw=data_b,
                headers={"X-File-Id": "quota-b", "X-Offset": "0"},
            )
            assert status == 413
            print("PASS  rolling quota enforced during chunks")

            # Finishing counts the shared file; a new start beyond quota is rejected.
            status, body, _ = req("POST", "/api/upload/finish", {
                "file_id": "quota-a", "sha256": hashlib.sha256(data_a).hexdigest(),
            }, token)
            assert status == 200, body
            final_name = json.loads(body)["name"]
            assert oc.quota_used() >= len(data_a)
            oc.load_transfers()
            assert any(
                event["direction"] == "upload" and event["name"] == final_name
                for event in oc.transfer_history()
            )
            print("PASS  Received history persists across reload")

            # A receiver's computed checksum creates an authenticated receipt;
            # the sender sees completion without seeing the receiver's download.
            sender_id = token.split(".", 1)[0]
            receiver_id = other_token.split(".", 1)[0]
            status, body, _ = req("GET", "/api/files", token=other_token)
            assert status == 200, body
            shared_info = next(
                item for item in json.loads(body)["files"]
                if item["name"] == final_name
            )
            assert shared_info["sha256"] == hashlib.sha256(data_a).hexdigest()
            transfer_id = shared_info["transfer_id"]
            receipt_payload = {
                "name": final_name, "size": len(data_a),
                "sha256": hashlib.sha256(data_a).hexdigest(),
                "transfer_id": transfer_id, "method": "direct",
            }
            status, body, _ = req(
                "POST", "/api/download/complete", receipt_payload, other_token
            )
            assert status == 200, body
            receipt = json.loads(body)["receipt"]
            assert receipt["verified"] is True
            assert receipt["sha256"] == shared_info["sha256"]
            assert receipt["sender_id"] == sender_id
            assert receipt["receiver_id"] == receiver_id
            assert receipt["method"] == "direct"
            assert receipt["mtime_ns"] == os.stat(os.path.join(shared_dir, final_name)).st_mtime_ns
            # A lost response can be retried without creating duplicate receipts.
            status, body, _ = req(
                "POST", "/api/download/complete", receipt_payload, other_token
            )
            assert status == 200, body
            assert json.loads(body)["receipt"]["receipt_id"] == receipt["receipt_id"]
            assert len(oc.delivery_receipt_list()) == 1
            bad_payload = dict(receipt_payload, sha256="0" * 64)
            status, _, _ = req(
                "POST", "/api/download/complete", bad_payload, other_token
            )
            assert status == 422
            status, _, _ = req(
                "POST", "/api/download/complete",
                dict(receipt_payload, transfer_id="stale-transfer"), other_token,
            )
            assert status == 409
            status, _, _ = req("POST", "/api/download/complete", receipt_payload)
            assert status == 401

            status, body, _ = req("POST", "/api/heartbeat", {
                "name": "TestPhone", "kind": "phone",
            }, token)
            sender_view = json.loads(body)
            assert status == 200
            sender_receipt = next(
                item for item in sender_view["receipts"]
                if item["receipt_id"] == receipt["receipt_id"]
            )
            assert sender_receipt["receiver_id"] == ""
            assert sender_receipt["receiver_name"] == "Paired device"
            assert sender_receipt["receiver_identity_hidden"] is True
            assert not any(item["direction"] == "download"
                           and item["device_id"] == receiver_id
                           for item in sender_view["received"])
            status, body, _ = req("POST", "/api/heartbeat", {
                "name": "OtherDevice", "kind": "computer",
            }, other_token)
            receiver_view = json.loads(body)
            assert status == 200
            assert any(item["direction"] == "download"
                       and item["device_id"] == receiver_id
                       for item in receiver_view["received"])
            receiver_receipt = next(
                item for item in receiver_view["receipts"]
                if item["receipt_id"] == receipt["receipt_id"]
            )
            assert receiver_receipt["receiver_id"] == receiver_id
            assert receiver_receipt["sender_id"] == sender_id
            status, body, _ = req("GET", "/api/receipts", token=other_token)
            assert status == 200
            assert any(item["receipt_id"] == receipt["receipt_id"]
                       for item in json.loads(body)["receipts"])
            status, body, _ = req("GET", "/api/receipts", token=token)
            assert status == 200
            assert next(item for item in json.loads(body)["receipts"]
                        if item["receipt_id"] == receipt["receipt_id"]
                        )["receiver_identity_hidden"] is True
            status, _, _ = req("GET", "/api/receipts")
            assert status == 401

            # Live download status is filtered on the server as well as in the UI.
            oc.report_transfer_status(receiver_id, [{
                "direction": "download", "status": "uploading", "name": final_name,
                "size": len(data_a), "offset": 100, "speed": 10,
            }])
            _, body, _ = req("POST", "/api/heartbeat", {
                "name": "TestPhone", "kind": "phone",
            }, token)
            assert not any(item["device_id"] == receiver_id
                           and item["direction"] == "download"
                           for item in json.loads(body)["transfers"])
            _, body, _ = req("POST", "/api/heartbeat", {
                "name": "OtherDevice", "kind": "computer",
            }, other_token)
            assert any(item["device_id"] == receiver_id
                       and item["direction"] == "download"
                       for item in json.loads(body)["transfers"])
            oc.report_transfer_status(receiver_id, [])
            oc.load_receipts()
            assert any(item["receipt_id"] == receipt["receipt_id"]
                       for item in oc.delivery_receipt_list())
            print("PASS  authenticated checksum receipts + persistence + privacy")

            status, _, _ = req("POST", "/api/upload/start", {
                "file_id": "quota-c", "name": "quota-c.bin", "size": 500000,
            }, token)
            assert status == 413
            print("PASS  rolling quota enforced at upload start")

            # Completed transfer events expire from the rolling window even if
            # the shared file itself is deleted or its mtime is changed.
            time.sleep(1.2)
            assert oc.quota_used() < len(data_a)
            print("PASS  rolling-window expiry")

            print("\nALL IMPROVEMENT TESTS PASSED ✅")
            return 0
        finally:
            httpd.shutdown()
            httpd.server_close()


if __name__ == "__main__":
    raise SystemExit(main())
