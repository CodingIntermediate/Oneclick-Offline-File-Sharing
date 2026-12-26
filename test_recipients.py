#!/usr/bin/env python3
"""Recipient selection and multi-user sharing regression tests."""

import hashlib
import json
import os
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request


UNSET = object()


def main():
    with tempfile.TemporaryDirectory() as shared_dir:
        os.environ.update({
            "ONECLICK_SHARED_DIR": shared_dir,
            "ONECLICK_QUOTA_BYTES": "10000000",
            "ONECLICK_MAX_FILE_BYTES": "1000000",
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

        def pair(name, kind="phone"):
            status, body, _ = req("POST", "/api/pair", {
                "pin": oc.current_pin(), "name": name, "kind": kind,
            })
            assert status == 200, body
            data = json.loads(body)
            return data["token"], data["device_id"]

        def view(token):
            status, body, _ = req("GET", "/api/files", token=token)
            assert status == 200, body
            return json.loads(body)

        def start(token, file_id, name, size, recipients=UNSET):
            body = {"file_id": file_id, "name": name, "size": size}
            if recipients is not UNSET:
                body["recipients"] = recipients
            return req("POST", "/api/upload/start", body, token)

        def chunk(token, file_id, data, offset=0):
            return req("POST", "/api/upload/chunk", token=token, raw=data, headers={
                "X-File-Id": file_id, "X-Offset": str(offset),
            })

        def finish(token, file_id, data, recipients=UNSET):
            body = {
                "file_id": file_id, "sha256": hashlib.sha256(data).hexdigest(),
            }
            if recipients is not UNSET:
                body["recipients"] = recipients
            return req("POST", "/api/upload/finish", body, token)

        def upload(token, file_id, name, data, recipients=UNSET):
            status, body, _ = start(token, file_id, name, len(data), recipients)
            assert status == 200, body
            status, body, _ = chunk(token, file_id, data)
            assert status == 200, body
            status, body, _ = finish(token, file_id, data, recipients)
            assert status == 200, body
            return json.loads(body)

        def has_file(data, name):
            return any(item["name"] == name for item in data["files"])

        def has_upload(data, name, sender_id):
            return any(
                event.get("direction") == "upload"
                and event.get("name") == name
                and event.get("device_id") == sender_id
                for event in data["received"]
            )

        try:
            a_token, a_id = pair("Recipient A", "computer")
            b_token, b_id = pair("Recipient B", "phone")
            c_token, c_id = pair("Recipient C", "computer")
            assert len(view(a_token)["paired_devices"]) >= 3
            print("PASS three paired users available for sending and receiving")

            # Omitting recipients preserves the original all-paired behavior.
            legacy_data = b"legacy-all-paired"
            upload(a_token, "legacy", "legacy.bin", legacy_data)
            for token in (a_token, b_token, c_token):
                assert has_file(view(token), "legacy.bin")
            status, body, _ = req(
                "GET", "/api/download?name=legacy.bin", token=c_token
            )
            assert status == 200 and body == legacy_data
            print("PASS legacy uploads remain available to all paired devices")

            # A chooses B only for this file.
            alpha_data = b"alpha-for-b-only"
            alpha = upload(a_token, "alpha", "alpha.bin", alpha_data, [b_id])
            a_view, b_view, c_view = view(a_token), view(b_token), view(c_token)
            assert has_file(a_view, "alpha.bin") and has_file(b_view, "alpha.bin")
            assert not has_file(c_view, "alpha.bin")
            alpha_a = next(item for item in a_view["files"] if item["name"] == "alpha.bin")
            alpha_b = next(item for item in b_view["files"] if item["name"] == "alpha.bin")
            assert alpha_a["recipients"] == [b_id]
            assert "recipients" not in alpha_b
            assert has_upload(b_view, "alpha.bin", a_id)
            assert not has_upload(c_view, "alpha.bin", a_id)
            alpha_event = next(
                event for event in b_view["received"]
                if event.get("name") == "alpha.bin" and event.get("direction") == "upload"
            )
            assert "recipients" not in alpha_event
            status, _, _ = req("GET", "/api/download?name=alpha.bin", token=c_token)
            assert status == 404
            status, body, _ = req("GET", "/api/download?name=alpha.bin", token=b_token)
            assert status == 200 and body == alpha_data
            status, _, _ = req("DELETE", "/api/files?name=alpha.bin", token=c_token)
            assert status == 404
            print("PASS A can restrict a file to B; C cannot list, download, or delete it")

            # Receiver receipts remain authenticated and invisible to C.
            receipt_payload = {
                "name": alpha["name"], "size": len(alpha_data),
                "sha256": hashlib.sha256(alpha_data).hexdigest(),
                "transfer_id": alpha["transfer_id"],
            }
            status, body, _ = req(
                "POST", "/api/download/complete", receipt_payload, b_token
            )
            assert status == 200, body
            status, _, _ = req(
                "POST", "/api/download/complete", receipt_payload, c_token
            )
            assert status == 404
            assert any(
                item["name"] == "alpha.bin" and item.get("receiver_identity_hidden")
                for item in view(a_token)["receipts"]
            )
            assert not any(
                item["name"] == "alpha.bin" for item in view(c_token)["receipts"]
            )
            print("PASS recipient-only verified receipts preserve sender/receiver privacy")

            # An explicit empty list is sender-only.
            upload(a_token, "sender-only", "sender-only.bin", b"only-a", [])
            assert has_file(view(a_token), "sender-only.bin")
            assert not has_file(view(b_token), "sender-only.bin")
            assert not has_file(view(c_token), "sender-only.bin")
            print("PASS explicit empty recipient list means sender-only")

            # B can send to A and C: multiple users can both send and receive.
            gamma_data = b"gamma-from-b-to-a-and-c"
            upload(b_token, "gamma", "gamma.bin", gamma_data, [a_id, c_id])
            assert has_file(view(a_token), "gamma.bin")
            assert has_file(view(c_token), "gamma.bin")
            assert has_upload(view(a_token), "gamma.bin", b_id)
            assert has_upload(view(c_token), "gamma.bin", b_id)
            status, body, _ = req("GET", "/api/download?name=gamma.bin", token=a_token)
            assert status == 200 and body == gamma_data
            status, body, _ = req("GET", "/api/download?name=gamma.bin", token=c_token)
            assert status == 200 and body == gamma_data
            print("PASS B can send to A and C while A and C receive byte-identical files")

            # The owner can change recipients during an upload; finish retains
            # that update when the finish request omits the field.
            delta_data = b"delta-recipient-update"
            status, body, _ = start(a_token, "delta", "delta.bin", len(delta_data), [b_id])
            assert status == 200, body
            status, _, _ = req("POST", "/api/upload/recipients", {
                "file_id": "delta", "recipients": [c_id],
            }, a_token)
            assert status == 200
            status, _, _ = req("POST", "/api/upload/recipients", {
                "file_id": "delta", "recipients": [],
            }, b_token)
            assert status == 404  # upload ownership is still enforced
            status, _, _ = chunk(a_token, "delta", delta_data)
            assert status == 200
            status, body, _ = finish(a_token, "delta", delta_data)
            assert status == 200, body
            assert json.loads(body)["recipients"] == [c_id]
            assert not has_file(view(b_token), "delta.bin")
            assert has_file(view(c_token), "delta.bin")
            status, _, _ = req("GET", "/api/download?name=delta.bin", token=b_token)
            assert status == 404
            print("PASS owner-only mid-upload recipient update is enforced")

            # Live upload status follows the same recipient scope.
            live_data = b"live-recipient-status"
            status, _, _ = start(a_token, "live-secret", "live-secret.bin", len(live_data), [b_id])
            assert status == 200
            status, _, _ = req("POST", "/api/heartbeat", {
                "name": "Recipient A", "kind": "computer", "transfers": [{
                    "direction": "upload", "status": "uploading", "name": "live-secret.bin",
                    "size": len(live_data), "offset": 0, "speed": 1,
                    "file_id": "live-secret", "recipients": [b_id],
                }],
            }, a_token)
            assert status == 200
            _, body, _ = req("POST", "/api/heartbeat", {
                "name": "Recipient B", "kind": "phone",
            }, b_token)
            assert any(item.get("name") == "live-secret.bin" for item in json.loads(body)["transfers"])
            _, body, _ = req("POST", "/api/heartbeat", {
                "name": "Recipient C", "kind": "computer",
            }, c_token)
            assert not any(item.get("name") == "live-secret.bin" for item in json.loads(body)["transfers"])
            status, _, _ = chunk(a_token, "live-secret", live_data)
            assert status == 200
            status, _, _ = finish(a_token, "live-secret", live_data, [b_id])
            assert status == 200
            print("PASS live upload status is visible only to sender and selected recipient")

            # Unknown recipients and malformed scopes are rejected.
            status, _, _ = start(a_token, "bad-recipient", "bad.bin", 4, ["not-paired"])
            assert status == 400
            status, _, _ = start(a_token, "bad-scope", "bad2.bin", 4, "not-a-list")
            assert status == 400
            print("PASS unknown and malformed recipient scopes are rejected")

            # Persisted history retains the recipient scope without exposing it
            # to unselected devices after a metadata reload.
            oc.load_transfers()
            assert has_file(view(b_token), "alpha.bin")
            assert not has_file(view(c_token), "alpha.bin")
            assert has_file(view(c_token), "delta.bin")
            assert not has_file(view(b_token), "delta.bin")
            print("PASS recipient scopes survive transfer-history reload")

            print("\nALL RECIPIENT TESTS PASSED ✅")
            return 0
        finally:
            httpd.shutdown()
            httpd.server_close()


if __name__ == "__main__":
    raise SystemExit(main())
