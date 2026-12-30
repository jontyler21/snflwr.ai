"""Gives the voice server its voice. Runs once at every start and ends.

The voice server (Speaches) starts without a voice and refuses to read until it is told to
fetch one. When it has the voice already, nothing is asked of the internet.
"""

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

SERVER = os.environ["VOICE_URL"].rstrip("/")
VOICE = os.environ["VOICE_TTS_MODEL"]
HALF_AN_HOUR = 1800


def installed() -> bool:
    with urllib.request.urlopen(f"{SERVER}/v1/models", timeout=30) as answer:
        return any(model["id"] == VOICE for model in json.load(answer)["data"])


def main() -> int:
    try:
        if installed():
            print(f"The voice {VOICE} is there.")
            return 0
        print(f"Fetching the voice {VOICE}. This happens once.", flush=True)
        address = f"{SERVER}/v1/models/{urllib.parse.quote(VOICE)}"
        fetch = urllib.request.Request(address, method="POST")
        with urllib.request.urlopen(fetch, timeout=HALF_AN_HOUR):
            pass
        if installed():
            print("The voice is there.")
            return 0
        print("The voice server took the order, but has no voice.", file=sys.stderr)
    except (OSError, ValueError, KeyError) as error:
        print(f"Could not fetch the voice: {error}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
