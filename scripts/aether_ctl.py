"""Command line for the running console's control channel.

aether_ctl.py state | buttons | events [n] | shot out.png [console|game] | press NAME | press --index N | ask TEXT
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

from control_channel import ENDPOINT_FILE


def call(path, body=None):
    end = json.loads(ENDPOINT_FILE.read_text(encoding="utf-8"))
    request = urllib.request.Request(
        f"http://127.0.0.1:{end['port']}{path}",
        data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {end['token']}"},
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never send the key to a proxy
    with opener.open(request, timeout=15) as reply:
        return reply.read()


def main(argv):
    command, rest = (argv[0], argv[1:]) if argv else ("state", [])
    try:
        if command in ("state", "buttons"):
            out = call(f"/{command}")
        elif command == "events":
            out = call(f"/events?n={int(rest[0]) if rest else 20}")
        elif command == "shot" and rest:
            target = rest[1] if len(rest) > 1 else "console"
            Path(rest[0]).write_bytes(call(f"/screenshot?target={target}"))
            out = f"saved {rest[0]}".encode()
        elif command == "press" and rest:
            body = {"index": int(rest[1])} if rest[0] == "--index" else {"name": " ".join(rest)}
            out = call("/press", body)
        elif command == "ask" and rest:
            out = call("/ask", {"text": " ".join(rest)})
        else:
            print(__doc__)
            return 2
    except urllib.error.HTTPError as err:
        print(err.code, err.read().decode())
        return 1
    except (OSError, ValueError) as err:
        print(f"console not reachable: {err}")
        return 1
    sys.stdout.buffer.write(out + b"\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
