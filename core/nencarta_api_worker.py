"""Call NenCarta's Python API in the model process, without a configuration file.

The parent sends trusted watershed dictionaries over stdin. Keeping the API in
its own process preserves FIMsim's model environment and deterministic hash seed.
This module imports NenCarta only after the request has been received.
"""
from __future__ import annotations

import pickle
import sys


def main() -> int:
    watersheds = pickle.load(sys.stdin.buffer)
    if sys.argv[1] == "validate":
        from nencarta.core.configs import NencartaConfig

        for watershed in watersheds:
            NencartaConfig(watershed)
        print(f"OK {len(watersheds)}")
        return 0

    from nencarta.main import process_many_watersheds

    # Older releases returned None and printed their ErrorSnapshot. The parent
    # still checks that output; current releases also return False on failure.
    succeeded = process_many_watersheds(watersheds)
    return 1 if succeeded is False else 0


if __name__ == "__main__":
    raise SystemExit(main())
