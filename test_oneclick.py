#!/usr/bin/env python3
"""End-to-end tests for OneClick: pairing, security, upload/resume, download, delete.
Run:  python3 test_oneclick.py
"""
import hashlib
import json
import os
import socket
import subprocess
import sys
import tempfile
import shutil
import time
import urllib.error
import urllib.parse
import urllib.request


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


PORT = free_port()
BASE = f"http://127.0.0.1:{PORT}"


def req(method, path, body=None, headers=None, raw=None):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    request = urllib.request.Request(BASE + path, data=data, method=method)
    if body is not None:
        request.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, response.read(), response.headers
    except urllib.error.HTTPError as error:
        return error.code, error.read(), error.headers


def json_body(body):
    return json.loads(body)


def start_upload(token, file_id, name, size):
    return req("POST", "/api/upload/start",
               {"file_id": file_id, "name": name, "size": size},
               {"Authorization": f"Bearer {token}"})


def send_chunk(token, file_id, offset, data):
    return req("POST", "/api/upload/chunk", headers={
        "Authorization": f"Bearer {token}", "X-File-Id": file_id, "X-Offset": str(offset),
    }, raw=data)


def finish_upload(token, file_id, sha):
    return req("POST", "/api/upload/finish", {"file_id": file_id, "sha256": sha},
               {"Authorization": f"Bearer {token}"})


def send_stream(token, file_id, offset, data):
    return req("POST", "/api/upload/stream", headers={
        "Authorization": f"Bearer {token}", "X-File-Id": file_id,
        "X-Offset": str(offset), "Content-Type": "application/octet-stream",
    }, raw=data)


def main():
    shared_dir = tempfile.mkdtemp(prefix="oneclick-test-")
    env = dict(os.environ, ONECLICK_PORT=str(PORT), ONECLICK_SHARED_DIR=shared_dir)
    proc = subprocess.Popen(
        [sys.executable, "server.py", "--no-browser"],
        cwd=os.path.dirname(os.path.abspath(__file__)), env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    created = []
    try:
        for _ in range(60):
            try:
                status, _, _ = req("GET", "/api/status")
                if status == 200:
                    break
            except Exception:
                pass
            time.sleep(0.1)
        else:
            print("FAIL: server did not start")
            return 1

        # localhost-only status exposes the pairing PIN
        status, body, _ = req("GET", "/api/status")
        pin = json_body(body)["pin"]
        assert status == 200 and len(pin) == 6 and pin.isdigit()
        print(f"PASS  status + localhost PIN ({pin})")

        status, _, _ = req("POST", "/api/pair", {"pin": "000000", "name": "Test", "kind": "phone"})
        assert status == 401
        print("PASS  wrong PIN rejected (401)")

        status, body, _ = req("POST", "/api/pair", {"pin": pin, "name": "TestPhone", "kind": "phone"})
        assert status == 200, body
        token = json_body(body)["token"]
        auth = {"Authorization": f"Bearer {token}"}
        print("PASS  pairing -> HMAC token issued")

        status, _, _ = req("GET", "/api/files", headers={"Authorization": "Bearer " + token + "x"})
        assert status == 401
        print("PASS  tampered token rejected (401)")

        content = os.urandom(700_000)  # multiple 256 KB browser chunks
        sha = hashlib.sha256(content).hexdigest()
        name = f"test-photo-📷-{os.getpid()}.bin"
        file_id = "testfile123"
        status, body, _ = start_upload(token, file_id, name, len(content))
        assert status == 200 and json_body(body)["received"] == 0, body

        first = content[:262144]
        status, body, _ = send_chunk(token, file_id, 0, first)
        assert status == 200 and json_body(body)["received"] == len(first), body

        # Starting the same upload again must resume at the saved offset.
        status, body, _ = start_upload(token, file_id, name, len(content))
        assert status == 200 and json_body(body)["received"] == len(first), body
        print("PASS  chunked upload + resume offset")

        # A stale/retracted offset must not overwrite data.
        status, _, _ = send_chunk(token, file_id, 0, content[len(first):len(first) + 100])
        assert status == 409
        print("PASS  mismatched upload offset rejected (409)")

        # A second paired device cannot take over somebody else's upload.
        status, body, _ = req("POST", "/api/pair", {"pin": pin, "name": "OtherPhone", "kind": "phone"})
        assert status == 200, body
        other_token = json_body(body)["token"]
        status, _, _ = start_upload(other_token, file_id, name, len(content))
        assert status == 409
        status, _, _ = send_chunk(other_token, file_id, len(first), b"not allowed")
        assert status == 404
        print("PASS  upload ownership enforced")

        offset = len(first)
        while offset < len(content):
            chunk = content[offset:offset + 262144]
            status, body, _ = send_chunk(token, file_id, offset, chunk)
            assert status == 200, body
            offset = json_body(body)["received"]

        # Finish requires a real checksum, not an optional/empty value.
        status, _, _ = req("POST", "/api/upload/finish", {"file_id": file_id},
                           {"Authorization": f"Bearer {token}"})
        assert status == 400
        status, body, _ = finish_upload(token, file_id, sha)
        assert status == 200, body
        final_name = json_body(body)["final_name"] if "final_name" in json_body(body) else json_body(body)["name"]
        created.append(final_name)
        print("PASS  mandatory SHA-256 verification + completed upload")

        status, body, _ = req("GET", "/api/files", headers=auth)
        assert any(item["name"] == final_name for item in json_body(body)["files"])
        status, data, headers = req("GET", "/api/download?name=" + urllib.parse.quote(final_name), headers=auth)
        assert status == 200 and data == content, "downloaded bytes differ"
        assert "filename*=" in headers.get("Content-Disposition", "")
        print("PASS  Unicode download is byte-identical")

        # More than three files can be active at once. Interleaved offsets must
        # remain isolated so a concurrent batch cannot overwrite another part.
        concurrent_data = [
            ("concurrent-a", "concurrent-a.bin", os.urandom(300_000)),
            ("concurrent-b", "concurrent-b.bin", os.urandom(400_000)),
            ("concurrent-c", "concurrent-c.bin", os.urandom(500_000)),
            ("concurrent-d", "concurrent-d.bin", os.urandom(600_000)),
            ("concurrent-e", "concurrent-e.bin", os.urandom(700_000)),
        ]
        for file_id, name, data in concurrent_data:
            status, body, _ = start_upload(token, file_id, name, len(data))
            assert status == 200, body
        for offset in range(0, 700_000, 100_000):
            for file_id, name, data in concurrent_data:
                if offset >= len(data):
                    continue
                status, body, _ = send_chunk(
                    token, file_id, offset, data[offset:offset + 100_000]
                )
                assert status == 200, body
        for file_id, name, data in concurrent_data:
            status, body, _ = finish_upload(
                token, file_id, hashlib.sha256(data).hexdigest()
            )
            assert status == 200, body
            created.append(json_body(body)["name"])
        print("PASS  five concurrent uploads + interleaved offsets (no three-file cap)")

        # Large-file streaming resumes from a chunk boundary and still requires
        # the client checksum to match the server's streaming hash.
        stream_content = os.urandom(300_000)
        stream_id = "streamfile123"
        status, _, _ = start_upload(token, stream_id, "stream.bin", len(stream_content))
        assert status == 200
        status, _, _ = send_chunk(token, stream_id, 0, stream_content[:100_000])
        assert status == 200
        status, body, _ = start_upload(token, stream_id, "stream.bin", len(stream_content))
        assert status == 200 and json_body(body)["received"] == 100_000
        status, body, _ = send_stream(token, stream_id, 100_000, stream_content[100_000:])
        assert status == 200 and json_body(body)["received"] == len(stream_content), body
        status, body, _ = finish_upload(token, stream_id, hashlib.sha256(stream_content).hexdigest())
        assert status == 200, body
        created.append(json_body(body)["name"])
        print("PASS  streaming resume + server/client SHA-256")

        # Pause keeps the partial offset; resume continues without overwriting it.
        control_content = os.urandom(200_000)
        control_id = "control-resume"
        status, _, _ = start_upload(token, control_id, "control.bin", len(control_content))
        assert status == 200
        status, _, _ = send_chunk(token, control_id, 0, control_content[:50_000])
        assert status == 200
        status, body, _ = req("POST", "/api/upload/pause", {"file_id": control_id}, auth)
        assert status == 200 and json_body(body)["paused"] is True
        status, _, _ = send_chunk(token, control_id, 50_000, control_content[50_000:50_100])
        assert status == 423
        status, body, _ = req("POST", "/api/upload/resume", {"file_id": control_id}, auth)
        assert status == 200 and json_body(body)["received"] == 50_000
        status, _, _ = send_chunk(token, control_id, 50_000, control_content[50_000:])
        assert status == 200
        status, body, _ = finish_upload(token, control_id, hashlib.sha256(control_content).hexdigest())
        assert status == 200, body
        created.append(json_body(body)["name"])
        print("PASS  pause keeps offset + resume completes")

        # Cancel removes an incomplete part and does not create a Received event.
        cancel_id = "control-cancel"
        status, _, _ = start_upload(token, cancel_id, "cancelled.bin", 100)
        assert status == 200
        status, _, _ = send_chunk(token, cancel_id, 0, b"partial")
        assert status == 200
        status, _, _ = req("POST", "/api/upload/cancel", {"file_id": cancel_id}, auth)
        assert status == 200
        assert not os.path.exists(os.path.join(shared_dir, ".tmp", cancel_id + ".part"))
        status, _, _ = req("GET", "/api/upload/status?file_id=" + cancel_id, headers=auth)
        assert status == 404
        print("PASS  cancel removes incomplete upload")

        # Completed downloads are recorded separately from uploads in Received.
        status, _, _ = req("POST", "/api/download/complete", {
            "name": final_name, "size": len(content),
        }, auth)
        assert status == 200
        status, body, _ = req("POST", "/api/heartbeat", {
            "name": "TestPhone", "kind": "phone",
        }, auth)
        events = json_body(body)["received"]
        assert any(e["direction"] == "upload" and e["name"] == final_name for e in events)
        assert any(e["direction"] == "download" and e["name"] == final_name for e in events)
        print("PASS  Received history labels upload and download")

        # Tokens in URLs are deliberately not accepted.
        status, _, _ = req("GET", "/api/download?name=" + urllib.parse.quote(final_name) + "&token=" + token)
        assert status == 401
        print("PASS  URL token rejected (401)")

        # Incomplete uploads cannot be finalized; completing them later works.
        inc_id = "incomplete123"
        status, _, _ = start_upload(token, inc_id, "incomplete.bin", 4)
        assert status == 200
        status, _, _ = send_chunk(token, inc_id, 0, b"abc")
        assert status == 200
        status, _, _ = finish_upload(token, inc_id, hashlib.sha256(b"abc").hexdigest())
        assert status == 409
        status, _, _ = send_chunk(token, inc_id, 3, b"d")
        assert status == 200
        status, body, _ = finish_upload(token, inc_id, hashlib.sha256(b"abcd").hexdigest())
        assert status == 200, body
        created.append(json_body(body)["name"])
        print("PASS  incomplete upload rejected until complete")

        # A bad checksum is rejected and never becomes a shared file.
        bad_id = "badchecksum123"
        status, _, _ = start_upload(token, bad_id, "bad.bin", 3)
        assert status == 200
        status, _, _ = send_chunk(token, bad_id, 0, b"bad")
        assert status == 200
        status, _, _ = finish_upload(token, bad_id, hashlib.sha256(b"good").hexdigest())
        assert status == 422
        status, body, _ = req("GET", "/api/files", headers=auth)
        assert not any(item["name"] == "bad.bin" for item in json_body(body)["files"])
        print("PASS  checksum mismatch rejected (422)")

        status, body, _ = req("POST", "/api/heartbeat", {"name": "TestPhone", "kind": "phone"}, auth)
        devices = json_body(body)["devices"]
        assert any(item["name"] == "TestPhone" and item["paired"] for item in devices)
        print("PASS  paired device detected in registry")

        for item in created:
            status, _, _ = req("DELETE", "/api/files?name=" + urllib.parse.quote(item), headers=auth)
            assert status == 200, item
        print("PASS  delete works")

        # Five failures lock the source IP; the next attempt is rate-limited.
        for _ in range(5):
            status, _, _ = req("POST", "/api/pair", {"pin": "000000", "name": "Test", "kind": "phone"})
            assert status == 401
        status, _, _ = req("POST", "/api/pair", {"pin": "000000", "name": "Test", "kind": "phone"})
        assert status == 429
        print("PASS  PIN rate limiting -> lockout (429)")

        print("\nALL TESTS PASSED ✅")
        return 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        shutil.rmtree(shared_dir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
