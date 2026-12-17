"""Local institutional memory backed by authoritative partition event logs.

Use im.core for append/replay APIs and im.cli for the command dispatcher.
Core captures configuration at import time; importing this package alone
loads no stores. Actor labels are local data, not authenticated identities.
See docs/API.md for the callable map and durability boundaries.
"""
