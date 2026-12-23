"""Is every program part of a Mac app made for both kinds of Mac?   python packaging/both_macs.py dist/Rouge.app"""
import os
import struct
import sys

BOTH = {0x01000007, 0x0100000C}                         # Intel, Apple
ONE_KIND = (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe")

good, bad = 0, []
for folder, _, names in os.walk(sys.argv[1]):
    for path in (os.path.join(folder, n) for n in names):
        if os.path.islink(path):
            continue
        with open(path, "rb") as f:
            start = f.read(4096)
        if start[:4] == b"\xca\xfe\xba\xbe":            # several kinds in one file: how many, then 20 bytes about each
            count = struct.unpack(">I", start[4:8])[0]
            kinds = {struct.unpack(">I", start[8 + 20 * i:12 + 20 * i])[0] for i in range(min(count, 100))}
            if BOTH <= kinds:
                good += 1
            else:
                bad.append(path)
        elif start[:4] in ONE_KIND:
            bad.append(path)
print(f"{good} parts are for both kinds of Mac" + "".join(f"\nonly for one kind of Mac: {p}" for p in bad))
sys.exit(bool(bad) or not good)
