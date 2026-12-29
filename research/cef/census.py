"""Every closed-end fund that filed SEC Form N-CEN since 2018, including funds that later closed (Yahoo drops those).

    SEC_CONTACT=... python research/cef/census.py OUT      # SEC asks for a contact; read from the environment, sent only to SEC

Writes OUT/ncen/*.zip and prints the tables inside."""

from __future__ import annotations

import io
import sys
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from insider_fetch import Sec  # noqa: E402

BASE = "https://www.sec.gov/files/dera/data/form-n-cen-data-sets/"


def quarters() -> list[str]:
    return [f"{y}q{q}" for y in range(2018, 2027) for q in range(1, 5) if (2018, 3) <= (y, q) <= (2026, 3)]


def main() -> None:
    o = Path(sys.argv[1]) / "ncen"
    o.mkdir(exist_ok=True)

    def one(q: str) -> str:
        p = o / f"{q}.zip"
        if not p.exists():
            r = Sec().get(f"{BASE}{q}_ncen.zip")
            if r is None:
                return f"{q} missing"
            p.write_bytes(r.content)
        return f"{q} {p.stat().st_size / 1e6:.1f}MB"

    with ThreadPoolExecutor(3) as ex:
        print(*ex.map(one, quarters()), sep=", ")
    with zipfile.ZipFile(o / "2023q1.zip") as z:
        for n in z.namelist():
            if n.lower().endswith(".tsv"):
                d = pd.read_csv(io.BytesIO(z.read(n)), sep="\t", nrows=1, dtype=str)
                print(n, list(d.columns)[:14] if "CLOSED" not in n.upper() else list(d.columns))


if __name__ == "__main__":
    main()
