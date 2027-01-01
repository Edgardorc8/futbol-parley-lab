"""Repositorio OOP de usuarios y consultas administrativas de identidad."""
from __future__ import annotations

from app.repositories.base import BaseRepository


class UserRepository(BaseRepository):
    """Consultas parametrizadas con columnas explícitas sobre la tabla users."""

    def find_first_active_admin_id(self) -> int | None:
        """Retorna el ID del primer administrador activo o None."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT id FROM users WHERE role = 'admin' AND status = 'ACTIVE' "
                "ORDER BY id ASC LIMIT 1"
            ).fetchone()
        return int(row["id"]) if row else None

    def count_admins(self) -> int:
        """Cuenta cuántos administradores existen en la base de datos."""
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) FROM users WHERE role = 'admin'").fetchone()
        return int(row[0] or 0) if row else 0
