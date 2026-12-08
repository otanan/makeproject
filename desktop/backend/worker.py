"""Pipe-only entry point for independently supervised preview and library services."""

import json
import sys

MAX_REQUEST_BYTES = 16 * 1024 * 1024


def main():
    # Dispatch before importing the disposable preview environment. Durable
    # service lifetime is never tied to a preview cancellation or timeout.
    if "--service" in sys.argv:
        from service import main as service_main
        service_main()
        return
    from engine_adapter import preview
    strict = "--render-generation" in sys.argv
    for line in sys.stdin.buffer:
        try:
            if len(line) > MAX_REQUEST_BYTES:
                raise ValueError("Preview snapshot exceeds the 16 MB limit.")
            request = json.loads(line)
            if not isinstance(request, dict):
                raise ValueError("Preview request must be a JSON object.")
            response = preview(request, strict=strict)
        except Exception as error:
            response = {"revision": 0, "tree": [], "elapsed_ms": 0, "error": {"message": str(error)}}
        sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
