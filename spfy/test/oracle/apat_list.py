"""List an APT1 audio-patch file (spfy s2m .apat): context, half range, slack, crossfade, length.
  python apat_list.py FILE.apat"""
import struct
import sys


def cstr(b):
    return b.split(b"\0", 1)[0].decode("latin-1")


def main():
    data = open(sys.argv[1], "rb").read()
    assert data[:4] == b"APT1", "not APT1"
    cnt = struct.unpack_from("<I", data, 4)[0]
    p = 8
    for i in range(cnt):
        rec = data[p:p + 124]
        slack, xf, n = struct.unpack_from("<iii", rec, 112)
        print(f"[{i}] prev={cstr(rec[0:32])!r} word={cstr(rec[32:64])!r} next={cstr(rec[64:96])!r} "
              f"first={cstr(rec[96:104])} last={cstr(rec[104:112])} slack={slack} xf={xf} n={n} "
              f"({n / 16000:.3f} s @16k)")
        p += 124 + 2 * n


if __name__ == "__main__":
    main()
