"""
Módulo de conexión centralizado.
Todos los módulos deben importar desde aquí para usar una única base de datos.
"""
import sqlite3
import os

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Misma variable de entorno que db.py para que ambos apunten a la misma base
DB_PATH = os.environ.get('DB_PATH', os.path.join(BASE_DIR, 'basedatos.sqlite'))


def conectar():
    """Devuelve una conexión SQLite con row_factory configurado."""
    carpeta = os.path.dirname(DB_PATH)
    if carpeta and not os.path.exists(carpeta):
        os.makedirs(carpeta, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
    except Exception:
        pass
    return conn
