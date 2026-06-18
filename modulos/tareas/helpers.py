from modulos.bd import conectar
from modulos.usuarios.helpers import obtener_nombres
import sqlite3

def guardar_tarea(tarea):
    conn   = conectar()
    cursor = conn.cursor()
    # asignados puede ser lista de ints, lista de strings, o string "1,2,3"
    asignados_raw = tarea['asignados']
    if isinstance(asignados_raw, list):
        asignados_str = ",".join(str(a) for a in asignados_raw if str(a).strip())
    else:
        asignados_str = str(asignados_raw)

    cursor.execute('''
        INSERT INTO tareas (
            titulo, descripcion, fecha, hora, requiere_confirmacion,
            asignados, notas, prioridad, familia_id, creador_id,
            es_rotativa, tarea_base_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ''', (
        tarea['titulo'], tarea['descripcion'], tarea['fecha'],
        tarea['hora'], int(tarea['requiere_confirmacion']),
        asignados_str,
        tarea['notas'], tarea['prioridad'],
        tarea['familia_id'], tarea['creador_id'],
        int(tarea.get('es_rotativa', 0)),
        tarea.get('tarea_base_id')
    ))
    conn.commit()
    conn.close()


def obtener_tareas_comunes():
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM tareas_base WHERE activa=1 ORDER BY descripcion ASC")
    resultado = cursor.fetchall()
    conn.close()
    return resultado


def obtener_tarea_base_por_id(tarea_id):
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM tareas_base WHERE id=?", (tarea_id,))
    resultado = cursor.fetchone()
    conn.close()
    return resultado


def obtener_tareas_por_familia(familia_id):
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM tareas WHERE familia_id=? ORDER BY fecha ASC", (familia_id,))
    tareas = cursor.fetchall()
    conn.close()
    return [dict(t) for t in tareas]


def obtener_nombres_asignados(asignados_str):
    """Convierte '1,3,2' en ['Ana', 'Luis', 'Pedro']"""
    if not asignados_str:
        return []
    ids = [x.strip() for x in str(asignados_str).split(',') if x.strip()]
    if not ids:
        return []
    conn   = conectar()
    cursor = conn.cursor()
    # Mantener el orden del string
    placeholders = ",".join("?" * len(ids))
    cursor.execute(
        f"SELECT id, nombre FROM usuarios WHERE id IN ({placeholders})", ids
    )
    filas = {str(r['id']): r['nombre'] for r in cursor.fetchall()}
    conn.close()
    return [filas[i] for i in ids if i in filas]


# ── Rotación de tareas ────────────────────────────────────────────────────────

def obtener_rotacion(tarea_base_id, familia_id):
    """Devuelve el dict de rotación, o None si no existe."""
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT * FROM rotacion_tareas WHERE tarea_base_id=? AND familia_id=?",
        (tarea_base_id, familia_id)
    )
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None


def crear_o_actualizar_rotacion(tarea_base_id, familia_id, orden_ids):
    """Crea o reemplaza la rotación con la lista de IDs dada.
    turno_actual siempre arranca en 0 (el primero de la lista empieza)."""
    conn   = conectar()
    cursor = conn.cursor()
    orden_str = ",".join(str(i) for i in orden_ids)
    cursor.execute('''
        INSERT INTO rotacion_tareas (tarea_base_id, familia_id, orden, turno_actual)
        VALUES (?, ?, ?, 0)
        ON CONFLICT(tarea_base_id, familia_id)
        DO UPDATE SET orden=excluded.orden, turno_actual=0
    ''', (tarea_base_id, familia_id, orden_str))
    conn.commit()
    conn.close()


def avanzar_turno(tarea_base_id, familia_id):
    """
    Mueve al PRIMERO de la lista al FINAL (rotación física del string orden).
    Así la tarjeta siempre muestra quién va primero = el responsable actual.
    Devuelve el ID del nuevo responsable (el que quedó primero).
    """
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT orden, turno_actual FROM rotacion_tareas WHERE tarea_base_id=? AND familia_id=?",
        (tarea_base_id, familia_id)
    )
    row = cursor.fetchone()
    if not row:
        conn.close()
        return None

    ids = [x for x in row['orden'].split(',') if x]
    if len(ids) == 0:
        conn.close()
        return None

    # El que estaba primero (index 0) se va al final
    quien_hizo = ids[0]
    nuevo_orden = ids[1:] + [quien_hizo]

    cursor.execute(
        "UPDATE rotacion_tareas SET orden=?, turno_actual=0 WHERE tarea_base_id=? AND familia_id=?",
        (",".join(nuevo_orden), tarea_base_id, familia_id)
    )
    conn.commit()
    conn.close()

    # Retorna el nuevo primero (el que sigue)
    return nuevo_orden[0] if nuevo_orden else None


def responsable_actual(tarea_base_id, familia_id):
    """Devuelve el ID del primer usuario en la lista orden (= el que sigue)."""
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT orden FROM rotacion_tareas WHERE tarea_base_id=? AND familia_id=?",
        (tarea_base_id, familia_id)
    )
    row = cursor.fetchone()
    conn.close()
    if not row:
        return None
    ids = [x for x in row['orden'].split(',') if x]
    return ids[0] if ids else None
