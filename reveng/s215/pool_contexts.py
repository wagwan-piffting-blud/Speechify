"""The ids of the vote contexts whose key matches a pattern, as the chosen_cids.json that vote_alts_pass.py reads.
  python pool_contexts.py CONTEXTS.json 'REGEX' OUT.json"""
import json
import re
import sys
from pathlib import Path


def main():
    ctx = json.loads(Path(sys.argv[1]).read_text())
    pat = re.compile(sys.argv[2])
    ids = [cid for k, cid in ctx.items() if pat.search(k)]
    Path(sys.argv[3]).write_text(json.dumps(ids))
    print(f"{len(ids)} contexts match: " + "; ".join(k for k in ctx if pat.search(k))[:1500])


if __name__ == "__main__":
    main()
