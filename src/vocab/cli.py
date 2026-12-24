"""Explicit stdin capture through the running local application."""

import argparse
import http.client
import json
import sys
from uuid import UUID, uuid4

MAX_BYTES = 512 * 1024


def capture(text, language, identifier):
    connection = http.client.HTTPConnection("127.0.0.1", 8787, timeout=5)
    try:
        connection.request("POST", "/api/capture",
                           body=json.dumps({"request_id": identifier, "text": text, "language": language}).encode(),
                           headers={"Content-Type": "application/json", "X-Vocabulary-Capture": "cli"})
        response = connection.getresponse()
        result = json.loads(response.read(65537))
        if not isinstance(result, dict):
            raise ValueError("Invalid capture response.")
        if response.status != 201 or result.get("saved") is not True or result.get("request_id") != identifier:
            raise ValueError(result.get("error", "Capture was not confirmed."))
        return result
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("capture",))
    parser.add_argument("--language", default="en")
    parser.add_argument("--request-id")
    args = parser.parse_args()
    identifier = args.request_id or str(uuid4())
    try:
        if str(UUID(identifier)) != identifier:
            raise ValueError("Use a canonical UUID request ID.")
        raw = sys.stdin.buffer.read(MAX_BYTES + 1)
        if not raw or len(raw) > MAX_BYTES:
            raise ValueError("Supply up to 512 KiB of UTF-8 text on stdin.")
        result = capture(raw.decode("utf-8"), args.language, identifier)
        print(json.dumps(result))
    except (ValueError, UnicodeError, OSError, http.client.HTTPException) as exc:
        parser.exit(1, f"Capture not confirmed. Retry the same input with --request-id {identifier}. {exc}\n")


if __name__ == "__main__":
    main()
