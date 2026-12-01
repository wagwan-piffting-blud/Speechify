"""Concatenate s2m tables, earlier files first (s2m_match keeps the first row among equally specific matches, so
earlier tables win ties).
  python s2m_merge.py OUT.s2m IN1.s2m IN2.s2m ..."""
import sys
from pathlib import Path


def main():
    out = Path(sys.argv[1])
    lines = []
    for p in sys.argv[2:]:
        lines.append(f"# ---- {p}")
        lines += [ln for ln in Path(p).read_text(encoding="utf-8").splitlines() if ln.strip()]
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{sum(1 for ln in lines if not ln.startswith('#'))} rows -> {out}")


if __name__ == "__main__":
    main()
