from modulos.bd import conectar  # Acceso centralizado a la base de datos
import sqlite3

# 🆕 Guarda un nuevo usuario en la base de datos
def guardar_usuario(datos):
    conn = conectar()
    cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO usuarios (nombre, clave, nacimiento, parentesco, edad, perfil, es_admin, familia_id, activo)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
    """, (
        datos['nombre'],
        datos.get('clave', ''),
        datos['nacimiento'],
        datos['parentesco'],
        datos['edad'],
        datos['perfil'],
        datos['es_admin'],
        datos['familia_id']
    ))
    conn.commit()
    conn.close()

def actualizar_usuario(usuario_id, datos):
    conn = conectar()
    cursor = conn.cursor()
    cursor.execute("""
        UPDATE usuarios
        SET nombre = ?, clave = ?, nacimiento = ?, parentesco = ?, edad = ?, perfil = ?, es_admin = ?
        WHERE id = ?
    """, (
        datos['nombre'],
        datos.get('clave', ''),
        datos['nacimiento'],
        datos['parentesco'],
        datos['edad'],
        datos['perfil'],
        datos['es_admin'],
        usuario_id
    ))
    conn.commit()
    conn.close()

# 📋 Devuelve una lista de usuarios con campos específicos para una familia
def obtener_usuarios_familia(familia_id):
    conn = conectar()
    cursor = conn.cursor()

    cursor.execute("""
        SELECT id, nombre, parentesco, edad, perfil
        FROM usuarios
        WHERE familia_id = ?
    """, (familia_id,))

    usuarios = cursor.fetchall()
    conn.close()
    return usuarios


# 🔍 Devuelve todos los usuarios activos de una familia
def obtener_usuarios_por_familia(familia_id):
    conn = conectar()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM usuarios WHERE familia_id = ? AND activo = 1 ORDER BY edad DESC", (familia_id,))
    usuarios = cursor.fetchall()
    conn.close()
    return [dict(u) for u in usuarios]

# 🧠 Devuelve el nombre de un usuario por su ID
def obtener_nombre_por_id(usuario_id):
    conn = conectar()
    cursor = conn.cursor()
    cursor.execute("SELECT nombre FROM usuarios WHERE id = ?", (usuario_id,))
    resultado = cursor.fetchone()
    conn.close()
    return resultado[0] if resultado else None

# 📛 Devuelve todos los nombres de una lista de IDs
def obtener_nombres(lista_ids):
    if isinstance(lista_ids, str):
        lista_ids = lista_ids.split(",")
    conn = conectar()
    cursor = conn.cursor()
    cursor.execute("SELECT nombre FROM usuarios WHERE id IN ({})".format(
        ",".join("?" * len(lista_ids))
    ), lista_ids)
    nombres = [fila[0] for fila in cursor.fetchall()]
    conn.close()
    return nombres

# 🆔 Devuelve el ID de un usuario por su nombre (útil para formularios)
def obtener_id_por_nombre(nombre):
    conn = conectar()
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM usuarios WHERE nombre = ?", (nombre,))
    resultado = cursor.fetchone()
    conn.close()
    return resultado[0] if resultado else None

# 🧾 Devuelve todos los datos de un usuario por su ID
def obtener_usuario_por_id(usuario_id):
    conn = conectar()
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM usuarios WHERE id = ?", (usuario_id,))
    usuario = cursor.fetchone()
    conn.close()
    return dict(usuario) if usuario else None

# 🧹 Desactiva un usuario sin eliminarlo (baja lógica)
def desactivar_usuario(usuario_id):
    conn = conectar()
    cursor = conn.cursor()
    cursor.execute("UPDATE usuarios SET activo = 0 WHERE id = ?", (usuario_id,))
    conn.commit()
    conn.close()

# ✅ Reactiva un usuario previamente desactivado
def reactivar_usuario(usuario_id):
    conn = conectar()
    cursor = conn.cursor()
    cursor.execute("UPDATE usuarios SET activo = 1 WHERE id = ?", (usuario_id,))
    conn.commit()
    conn.close()
