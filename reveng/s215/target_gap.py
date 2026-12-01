"""Does the selector do what its own targets ask? Over a folder of renders (word_pitch.py's .words.json), per voiced
half-phone: the chosen unit's pitch minus the pitch asked for (stored steps), how often it is far below / above, the
length against the length asked for, and recording changes per word. Needs no real recording.
  python target_gap.py NAME=RENDER_DIR [NAME=RENDER_DIR ...]"""
import glob
import json
import sys

import numpy as np


def main():
    print(f"{'renders':16} {'half-phones':>11} | pitch chosen - asked: {'median':>6} {'4+ low':>7} {'7+ low':>7} {'4+ high':>7} {'7+ high':>7} | "
          f"length: {'1.4x long':>9} {'1.4x short':>10} | {'cuts/word':>9}")
    for a in sys.argv[1:]:
        name, d = a.split("=", 1)
        H, cuts = [], []
        for f in sorted(glob.glob(f"{d}/*.words.json")):
            for x in json.load(open(f)):
                H += x["hp"]
                cuts.append(x["cuts"] + x["cut_before"])
        H = np.array(H)
        asked, chosen = H[:, 0::2][:, :5], H[:, 1::2][:, :5]
        vo = (chosen[:, 1] != 0) & (asked[:, 3] > 0.8)
        dl = 100 * 2 ** (chosen[vo, 1] / 12) - 100 * 2 ** (asked[vo, 1] / 12)
        lr = chosen[:, 4] - asked[:, 4]
        print(f"{name:16} {len(H):11d} |                       {np.median(dl):6.2f} {100 * np.mean(dl <= -4):6.1f}% {100 * np.mean(dl <= -7):6.1f}% "
              f"{100 * np.mean(dl >= 4):6.1f}% {100 * np.mean(dl >= 7):6.1f}% |         {100 * np.mean(lr > np.log(1.4)):8.1f}% {100 * np.mean(lr < -np.log(1.4)):9.1f}% | "
              f"{np.mean(cuts):9.2f}")


if __name__ == "__main__":
    main()
