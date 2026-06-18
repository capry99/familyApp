from modulos.bd import conectar  # Función central para acceder a la base de datos
from modulos.usuarios.helpers import obtener_nombres  # Para mostrar nombres en vez de IDs
import sqlite3

# 💾 Guarda una nueva tarea en la base de datos
def guardar_tarea(tarea):
    conn = conectar()
    cursor = conn.cursor()

    query = '''
        INSERT INTO tareas (
            titulo, descripcion, fecha, hora, requiere_confirmacion,
            asignados, notas, prioridad, familia_id, creador_id
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    '''

    valores = (
        tarea['titulo'],
        tarea['descripcion'],
        tarea['fecha'],
        tarea['hora'],
        int(tarea['requiere_confirmacion']),
        ",".join(tarea['asignados']),  # Se guarda como string separado por comas
        tarea['notas'],
        tarea['prioridad'],
        tarea['familia_id'],
        tarea['creador_id']
    )

    cursor.execute(query, valores)
    conn.commit()
    conn.close()

# 📋 Devuelve todas las tareas base activas
def obtener_tareas_comunes():
    conn = conectar()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM tareas_base WHERE activa = 1 ORDER BY descripcion ASC")
    resultado = cursor.fetchall()
    conn.close()
    return resultado

# 🔍 Devuelve una tarea base específica por ID
def obtener_tarea_base_por_id(tarea_id):
    conn = conectar()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM tareas_base WHERE id = ?", (tarea_id,))
    resultado = cursor.fetchone()
    conn.close()
    return resultado

# 📋 Devuelve todas las tareas creadas para una familia
def obtener_tareas_por_familia(familia_id):
    conn = conectar()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM tareas WHERE familia_id = ?", (familia_id,))
    tareas = cursor.fetchall()
    conn.close()
    return [dict(t) for t in tareas]

# 🧠 Devuelve los nombres de los usuarios asignados a una tarea
def obtener_nombres(asignados_ids):
    if isinstance(asignados_ids, str):
        asignados_ids = asignados_ids.split(",")
    conn = conectar()
    cursor = conn.cursor()
    cursor.execute("SELECT nombre FROM usuarios WHERE id IN ({})".format(
        ",".join("?" * len(asignados_ids))
    ), asignados_ids)
    nombres = [fila[0] for fila in cursor.fetchall()]
    conn.close()
    return nombres
