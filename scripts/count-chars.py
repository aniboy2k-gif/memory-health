"""Print a file's length in UTF-16 code units, the unit of the MEMORY.md cap (CSR #1825).

Newlines are normalized first, so CRLF counts as one.
scripts/memory-line-check.sh and tests/cap-boundary-probe.sh hold the same formula; change all together.
"""
import sys

with open(sys.argv[1], encoding="utf-8", errors="replace") as f:
    print(sum(2 if ord(c) > 0xFFFF else 1 for c in f.read()))
