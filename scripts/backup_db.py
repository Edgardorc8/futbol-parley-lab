"""Utilidad oficial de respaldo consistente usando SQLite Online Backup API.
Uso: python scripts/backup_db.py [etiqueta]
"""
import datetime as dt
import hashlib
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB_SRC = ROOT / "historial.db"
BKP_DIR = ROOT / "backups"


def crear_backup_consistente(etiqueta: str = "manual") -> dict:
    if not DB_SRC.exists():
        raise FileNotFoundError(f"No existe {DB_SRC}")
    BKP_DIR.mkdir(exist_ok=True)
    ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    dst_path = BKP_DIR / f"historial_{etiqueta}_{ts}.db"

    src = sqlite3.connect(DB_SRC, timeout=30)
    dst = sqlite3.connect(dst_path, timeout=30)
    try:
        with dst:
            src.backup(dst, pages=100)
    finally:
        dst.close()
        src.close()

    chk_src = sqlite3.connect(f"file:{DB_SRC}?mode=ro", uri=True)
    chk_dst = sqlite3.connect(f"file:{dst_path}?mode=ro", uri=True)
    try:
        integ = chk_dst.execute("PRAGMA integrity_check").fetchone()[0]
        if integ != "ok":
            raise RuntimeError(f"Fallo integrity_check en backup: {integ}")
        tablas = [
            r[0]
            for r in chk_src.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name!='sqlite_sequence'"
            )
        ]
        conteos = {}
        for t in tablas:
            cs = chk_src.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            cd = chk_dst.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            if cs != cd:
                raise RuntimeError(f"Conteo distinto en tabla {t}: {cs} != {cd}")
            conteos[t] = cd
    finally:
        chk_dst.close()
        chk_src.close()

    sha256 = hashlib.sha256(dst_path.read_bytes()).hexdigest()
    meta = {
        "archivo": str(dst_path),
        "bytes": dst_path.stat().st_size,
        "integrity_check": integ,
        "conteos": conteos,
        "sha256": sha256,
        "created_at": ts,
    }
    return meta


if __name__ == "__main__":
    tag = sys.argv[1] if len(sys.argv) > 1 else "v3_check"
    res = crear_backup_consistente(tag)
    print(json.dumps(res, indent=2, ensure_ascii=False))
