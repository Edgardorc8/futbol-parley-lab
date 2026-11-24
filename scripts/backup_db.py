"""Utilidad oficial de respaldo consistente usando SQLite Online Backup API.
Incluye verificación PRAGMA integrity_check, conteos 1:1, prueba de restauración en BD temporal,
cálculo SHA-256, rotación segura y protección estricta del backup canónico del Bloque 0.

Uso: python scripts/backup_db.py [etiqueta]
"""
import datetime as dt
import hashlib
import json
import re
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB_SRC = ROOT / "historial.db"
BKP_DIR = ROOT / "backups"

PROTECTED_NAMES = {"historial_v3_baseline.db", "manifest_v3_baseline.json"}
PROTECTED_PREFIXES = ("historial_v3_baseline_", "pre_migracion_")
DAILY_PATTERN = re.compile(r"^historial_\d{8}\.db$")


def es_backup_protegido(path: Path) -> bool:
    name = path.name
    return name in PROTECTED_NAMES or any(name.startswith(p) for p in PROTECTED_PREFIXES)


def _verificar_integridad_y_conteos(src_path: Path, dst_path: Path) -> dict:
    chk_src = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True, timeout=15)
    chk_dst = sqlite3.connect(f"file:{dst_path}?mode=ro", uri=True, timeout=15)
    try:
        integ = chk_dst.execute("PRAGMA integrity_check").fetchone()[0]
        if integ != "ok":
            raise RuntimeError(f"Fallo integrity_check en respaldo {dst_path.name}: {integ}")
        tablas_src = [
            r[0]
            for r in chk_src.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name!='sqlite_sequence' ORDER BY name"
            )
        ]
        tablas_dst = [
            r[0]
            for r in chk_dst.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name!='sqlite_sequence' ORDER BY name"
            )
        ]
        if tablas_src != tablas_dst:
            raise RuntimeError(f"Tablas difieren: {tablas_src} != {tablas_dst}")
        conteos = {}
        for t in tablas_src:
            cs = chk_src.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            cd = chk_dst.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            if cs != cd:
                raise RuntimeError(f"Conteo distinto en tabla {t}: {cs} != {cd}")
            conteos[t] = cd
        return {"integrity_check": integ, "conteos": conteos}
    finally:
        chk_dst.close()
        chk_src.close()


def probar_restauracion_temporal(backup_path: Path, conteos_esperados: dict | None = None) -> bool:
    """Restaura backup_path en una BD SQLite temporal, verifica integridad y conteos, y cierra todo."""
    if not backup_path.exists():
        raise FileNotFoundError(f"No existe el respaldo a restaurar: {backup_path}")
    with tempfile.TemporaryDirectory() as tmp_dir:
        restored_path = Path(tmp_dir) / "restored_verify.db"
        src = sqlite3.connect(f"file:{backup_path}?mode=ro", uri=True, timeout=15)
        dst = sqlite3.connect(restored_path, timeout=15)
        try:
            with dst:
                src.backup(dst, pages=100)
        finally:
            dst.close()
            src.close()

        chk = sqlite3.connect(f"file:{restored_path}?mode=ro", uri=True, timeout=15)
        try:
            integ = chk.execute("PRAGMA integrity_check").fetchone()[0]
            if integ != "ok":
                raise RuntimeError(f"Restauración temporal falló integrity_check: {integ}")
            if conteos_esperados is not None:
                for t, exp_n in conteos_esperados.items():
                    got_n = chk.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                    if got_n != exp_n:
                        raise RuntimeError(f"Restauración temporal {t}: {got_n} != {exp_n}")
        finally:
            chk.close()
    return True


def rotar_backups_diarios(bkp_dir: Path, max_diarios: int = 14) -> list[str]:
    """Rota únicamente respaldos diarios historial_YYYYMMDD.db, sin tocar jamás el backup canónico Bloque 0."""
    if not bkp_dir.exists():
        return []
    diarios = sorted(
        p for p in bkp_dir.iterdir()
        if p.is_file() and DAILY_PATTERN.match(p.name) and not es_backup_protegido(p)
    )
    eliminados = []
    if max_diarios >= 0 and len(diarios) > max_diarios:
        for viejo in diarios[: len(diarios) - max_diarios]:
            if not es_backup_protegido(viejo):
                viejo.unlink(missing_ok=True)
                eliminados.append(viejo.name)
    return eliminados


def realizar_backup_sqlite(
    src_path: Path,
    dst_path: Path,
    verificar_restauracion: bool = True,
) -> dict:
    """Ejecuta respaldo atómico mediante sqlite3.Connection.backup() con validación completa."""
    src_path = Path(src_path)
    dst_path = Path(dst_path)
    if not src_path.exists():
        raise FileNotFoundError(f"No existe la base origen: {src_path}")
    if es_backup_protegido(dst_path):
        raise PermissionError(f"PROHIBIDO sobrescribir respaldo protegido del Bloque 0: {dst_path.name}")

    dst_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_dst = dst_path.with_suffix(dst_path.suffix + ".tmp")
    if tmp_dst.exists():
        tmp_dst.unlink()

    src = sqlite3.connect(src_path, timeout=30)
    dst = sqlite3.connect(tmp_dst, timeout=30)
    try:
        with dst:
            src.backup(dst, pages=100, sleep=0.01)
    except Exception:
        dst.close()
        src.close()
        tmp_dst.unlink(missing_ok=True)
        raise
    else:
        dst.close()
        src.close()

    try:
        verif = _verificar_integridad_y_conteos(src_path, tmp_dst)
        rest_ok = False
        if verificar_restauracion:
            rest_ok = probar_restauracion_temporal(tmp_dst, verif["conteos"])
        tmp_dst.replace(dst_path)
    except Exception:
        tmp_dst.unlink(missing_ok=True)
        raise

    sha256 = hashlib.sha256(dst_path.read_bytes()).hexdigest()
    return {
        "archivo": str(dst_path),
        "bytes": dst_path.stat().st_size,
        "integrity_check": verif["integrity_check"],
        "restauracion_ok": rest_ok,
        "conteos": verif["conteos"],
        "sha256": sha256,
        "created_at": dt.datetime.now().strftime("%Y%m%d_%H%M%S"),
    }


def crear_backup_consistente(etiqueta: str = "manual", src_path: Path = DB_SRC, bkp_dir: Path = BKP_DIR) -> dict:
    if etiqueta in ("v3_baseline", "baseline") or etiqueta.startswith("v3_baseline"):
        raise PermissionError("La etiqueta 'v3_baseline' está reservada al respaldo canónico del Bloque 0.")
    ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    dst_path = Path(bkp_dir) / f"historial_{etiqueta}_{ts}.db"
    return realizar_backup_sqlite(src_path, dst_path, verificar_restauracion=True)


if __name__ == "__main__":
    tag = sys.argv[1] if len(sys.argv) > 1 else "v3_check"
    res = crear_backup_consistente(tag)
    print(json.dumps(res, indent=2, ensure_ascii=False))
