from flask import Blueprint, render_template, redirect, session, request, flash, jsonify
from db import conectar, TABLAS_PERMITIDAS, DB_PATH
from utils import calcular_edad
import sqlite3
import os
import tempfile

sistema_bp = Blueprint('sistema', __name__, template_folder='../../templates/sistema')


# ── Todas las tablas (sin filtro de lista blanca) ────────────────────────────
def get_todas_las_tablas():
    conn = conectar()
    cursor = conn.cursor()
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")
    tablas = [r['name'] for r in cursor.fetchall()]
    conn.close()
    return tablas


def get_columnas(tabla):
    conn = conectar()
    cursor = conn.cursor()
    cursor.execute(f"PRAGMA table_info({tabla})")
    cols = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return cols


@sistema_bp.route('/')
def splash():
    # Si ya está logueado, ir directo al home
    if session.get('usuario_logueado'):
        return redirect('/usuarios')
    return render_template('splash.html')


@sistema_bp.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        familia_nombre = request.form.get('familia_nombre', '').strip()
        nombre         = request.form.get('nombre', '').strip()
        clave          = request.form.get('clave', '')

        if not familia_nombre or not nombre or not clave:
            return render_template('login.html', error="⚠️ Completá todos los campos")

        conn   = conectar()
        cursor = conn.cursor()

        # Buscar la familia por nombre
        cursor.execute("SELECT id FROM familias WHERE nombre=?", (familia_nombre,))
        familia = cursor.fetchone()
        if not familia:
            conn.close()
            return render_template('login.html',
                error="❌ No existe una familia con ese nombre",
                familia_nombre=familia_nombre, nombre=nombre)

        familia_id = familia['id']

        # Buscar el usuario dentro de esa familia
        cursor.execute("""
            SELECT nombre, clave, es_admin, perfil, parentesco, nacimiento, familia_id, id
            FROM usuarios WHERE nombre=? AND familia_id=? AND activo=1
        """, (nombre, familia_id))
        datos = cursor.fetchone()
        conn.close()

        if datos is None:
            return render_template('login.html',
                error="❌ Usuario o clave incorrecta",
                familia_nombre=familia_nombre, nombre=nombre)

        clave_bd    = datos['clave'] or ''
        autenticado = False
        if clave_bd.startswith('pbkdf2:') or clave_bd.startswith('scrypt:'):
            from werkzeug.security import check_password_hash
            autenticado = check_password_hash(clave_bd, clave)
        else:
            autenticado = (clave_bd == clave)

        if autenticado:
            edad = calcular_edad(datos['nacimiento'])
            session['usuario_logueado'] = {
                "id":         datos['id'],
                "nombre":     datos['nombre'],
                "es_admin":   datos['es_admin'],
                "perfil":     datos['perfil'] if datos['perfil'] else 'tareas,calendario,compras',
                "parentesco": datos['parentesco'],
                "edad":       edad,
                "familia_id": datos['familia_id']
            }
            return redirect('/usuarios')

        return render_template('login.html',
            error="❌ Usuario o clave incorrecta",
            familia_nombre=familia_nombre, nombre=nombre)

    return render_template('login.html')


@sistema_bp.route('/registro', methods=['GET', 'POST'])
def registro():
    """Crea una nueva familia y su primer usuario administrador."""
    if session.get('usuario_logueado'):
        return redirect('/usuarios')

    if request.method == 'POST':
        from werkzeug.security import generate_password_hash
        familia_nombre = request.form.get('familia_nombre', '').strip()
        nombre         = request.form.get('nombre', '').strip()
        clave          = request.form.get('clave', '')
        clave2         = request.form.get('clave2', '')
        nacimiento     = request.form.get('nacimiento', '')
        parentesco     = request.form.get('parentesco', 'Padre')

        if not familia_nombre or not nombre or not clave or not nacimiento:
            return render_template('registro.html',
                error="⚠️ Completá todos los campos",
                familia_nombre=familia_nombre, nombre=nombre)

        if clave != clave2:
            return render_template('registro.html',
                error="❌ Las contraseñas no coinciden",
                familia_nombre=familia_nombre, nombre=nombre)

        if len(clave) < 4:
            return render_template('registro.html',
                error="❌ La contraseña debe tener al menos 4 caracteres",
                familia_nombre=familia_nombre, nombre=nombre)

        conn   = conectar()
        cursor = conn.cursor()


        # Verificar que la familia no exista
        cursor.execute("SELECT id FROM familias WHERE nombre=?", (familia_nombre,))
        if cursor.fetchone():
            conn.close()
            return render_template('registro.html',
                error=f"❌ Ya existe una familia llamada '{familia_nombre}'. Elegí otro nombre.",
                familia_nombre=familia_nombre, nombre=nombre)

        # Crear la familia
        cursor.execute("INSERT INTO familias (nombre) VALUES (?)", (familia_nombre,))
        familia_id = cursor.lastrowid

        # Crear el primer usuario admin
        edad = calcular_edad(nacimiento)
        cursor.execute("""
            INSERT INTO usuarios
                (nombre, clave, nacimiento, parentesco, edad, perfil, es_admin, familia_id, activo)
            VALUES (?, ?, ?, ?, ?, 'todos', 1, ?, 1)
        """, (nombre, generate_password_hash(clave), nacimiento, parentesco, edad, familia_id))

        conn.commit()
        conn.close()

        flash(f"✅ ¡Familia '{familia_nombre}' creada! Ya podés iniciar sesión.")
        return redirect('/login')
    try:
            # Verificar que la familia no exista
            cursor.execute("SELECT id FROM familias WHERE nombre=?", (familia_nombre,))
            familia_existente = cursor.fetchone()

            if familia_existente:
                familia_id = familia_existente['id']
            else:
                # Crear la familia si todavía no existe
                cursor.execute("INSERT INTO familias (nombre) VALUES (?)", (familia_nombre,))
                familia_id = cursor.lastrowid

            # Verificar que el nombre no esté usado DENTRO de esta misma familia
            cursor.execute(
                "SELECT id FROM usuarios WHERE nombre=? AND familia_id=?",
                (nombre, familia_id)
            )
            if cursor.fetchone():
                conn.rollback()
                conn.close()
                return render_template('registro.html',
                    error=f"❌ Ya existe un usuario llamado '{nombre}' en la familia '{familia_nombre}'. Elegí otro nombre.",
                    familia_nombre=familia_nombre, nombre=nombre)

            # Crear el usuario (admin si es el primero de la familia, sino usuario normal)
            cursor.execute("SELECT COUNT(*) AS total FROM usuarios WHERE familia_id=?", (familia_id,))
            es_primero = cursor.fetchone()['total'] == 0

            edad = calcular_edad(nacimiento)
            cursor.execute("""
                INSERT INTO usuarios
                    (nombre, clave, nacimiento, parentesco, edad, perfil, es_admin, familia_id, activo)
                VALUES (?, ?, ?, ?, ?, 'todos', ?, ?, 1)
            """, (nombre, generate_password_hash(clave), nacimiento, parentesco, edad,
                  1 if es_primero else 0, familia_id))

            conn.commit()

            if es_primero:
                flash(f"✅ ¡Familia '{familia_nombre}' creada! Ya podés iniciar sesión.")
            else:
                flash(f"✅ ¡Usuario '{nombre}' agregado a la familia '{familia_nombre}'! Ya podés iniciar sesión.")
            return redirect('/login')

    except sqlite3.IntegrityError:
            conn.rollback()
            return render_template('registro.html',
                error=f"❌ Ya existe un usuario llamado '{nombre}' en esa familia. Elegí otro nombre.",
                familia_nombre=familia_nombre, nombre=nombre)
    except Exception as e:
            conn.rollback()
            return render_template('registro.html',
                error=f"❌ Ocurrió un error al registrar: {e}",
                familia_nombre=familia_nombre, nombre=nombre)
    finally:
            conn.close()

    return render_template('registro.html')


@sistema_bp.route('/logout')
def logout():
    session.pop('usuario_logueado', None)
    return redirect('/login')


@sistema_bp.route('/cambiar_clave', methods=['GET', 'POST'])
def cambiar_clave():
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')

    if request.method == 'POST':
        from werkzeug.security import generate_password_hash, check_password_hash
        clave_actual = request.form.get('clave_actual', '')
        nueva_clave  = request.form.get('nueva_clave', '')
        confirmar    = request.form.get('confirmar', '')

        if nueva_clave != confirmar:
            flash("❌ Las claves nuevas no coinciden.")
            return redirect('/cambiar_clave')

        conn   = conectar()
        cursor = conn.cursor()
        cursor.execute("SELECT clave FROM usuarios WHERE id=?", (usuario['id'],))
        fila = cursor.fetchone()
        clave_bd = fila['clave'] if fila else ''
        valida = (check_password_hash(clave_bd, clave_actual)
                  if clave_bd.startswith('pbkdf2:') or clave_bd.startswith('scrypt:')
                  else clave_bd == clave_actual)

        if not valida:
            conn.close()
            flash("❌ La clave actual es incorrecta.")
            return redirect('/cambiar_clave')

        cursor.execute("UPDATE usuarios SET clave=? WHERE id=?",
                       (generate_password_hash(nueva_clave), usuario['id']))
        conn.commit()
        conn.close()
        flash("✅ Clave actualizada correctamente.")
        return redirect('/usuarios')

    return render_template('cambiar_clave.html')


# ══════════════════════════════════════════════════════════════════════════════
# VER TABLAS — vista principal con TODAS las tablas
# ══════════════════════════════════════════════════════════════════════════════

@sistema_bp.route('/ver_tablas')
def ver_tablas():
    usuario = session.get('usuario_logueado')
    if not usuario or not usuario.get('es_admin'):
        flash("⛔ Acceso restringido a administradores.")
        return redirect('/usuarios')

    tabla_activa = request.args.get('tabla', None)
    todas = get_todas_las_tablas()

    conn   = conectar()
    cursor = conn.cursor()

    # Resumen: conteo por tabla
    resumen = {}
    for t in todas:
        try:
            cursor.execute(f"SELECT COUNT(*) as c FROM {t}")
            resumen[t] = cursor.fetchone()['c']
        except Exception:
            resumen[t] = 0

    filas    = []
    columnas = []
    tabla_datos = {}

    if tabla_activa and tabla_activa in todas:
        cursor.execute(f"SELECT * FROM {tabla_activa}")
        filas = [dict(r) for r in cursor.fetchall()]
        columnas = get_columnas(tabla_activa)
        tabla_datos = {
            'nombre': tabla_activa,
            'filas':  filas,
            'columnas': columnas,
            'count': resumen.get(tabla_activa, 0)
        }

    conn.close()
    return render_template('ver_tablas.html',
                           todas_tablas=todas,
                           resumen=resumen,
                           tabla_activa=tabla_activa,
                           tabla_datos=tabla_datos)


# ── API: obtener filas de una tabla (JSON) ───────────────────────────────────
@sistema_bp.route('/api/tabla/<nombre>')
def api_tabla(nombre):
    usuario = session.get('usuario_logueado')
    if not usuario or not usuario.get('es_admin'):
        return jsonify({'error': 'No autorizado'}), 403

    todas = get_todas_las_tablas()
    if nombre not in todas:
        return jsonify({'error': 'Tabla no encontrada'}), 404

    pagina = int(request.args.get('pagina', 1))
    por_pagina = int(request.args.get('por_pagina', 50))
    busqueda = request.args.get('q', '').strip()
    offset = (pagina - 1) * por_pagina

    conn = conectar()
    cursor = conn.cursor()
    cols = get_columnas(nombre)
    col_names = [c['name'] for c in cols]

    if busqueda and col_names:
        where = ' OR '.join([f"CAST({c} AS TEXT) LIKE ?" for c in col_names])
        param = f'%{busqueda}%'
        cursor.execute(f"SELECT COUNT(*) as c FROM {nombre} WHERE {where}", [param]*len(col_names))
        total = cursor.fetchone()['c']
        cursor.execute(f"SELECT * FROM {nombre} WHERE {where} LIMIT ? OFFSET ?",
                       [param]*len(col_names) + [por_pagina, offset])
    else:
        cursor.execute(f"SELECT COUNT(*) as c FROM {nombre}")
        total = cursor.fetchone()['c']
        cursor.execute(f"SELECT * FROM {nombre} LIMIT ? OFFSET ?", (por_pagina, offset))

    filas = [dict(r) for r in cursor.fetchall()]
    conn.close()

    return jsonify({
        'columnas': cols,
        'filas': filas,
        'total': total,
        'pagina': pagina,
        'por_pagina': por_pagina,
        'paginas': (total + por_pagina - 1) // por_pagina
    })


# ── Editar fila ──────────────────────────────────────────────────────────────
@sistema_bp.route('/tabla/<nombre>/editar/<int:fila_id>', methods=['POST'])
def editar_fila(nombre, fila_id):
    usuario = session.get('usuario_logueado')
    if not usuario or not usuario.get('es_admin'):
        return jsonify({'error': 'No autorizado'}), 403

    todas = get_todas_las_tablas()
    if nombre not in todas:
        return jsonify({'error': 'Tabla no encontrada'}), 404

    datos = request.get_json()
    if not datos:
        return jsonify({'error': 'Sin datos'}), 400

    # Quitar 'id' para no editarlo
    datos.pop('id', None)
    if not datos:
        return jsonify({'error': 'Nada para actualizar'}), 400

    sets = ', '.join([f"{k}=?" for k in datos.keys()])
    vals = list(datos.values()) + [fila_id]

    try:
        conn = conectar()
        cursor = conn.cursor()
        cursor.execute(f"UPDATE {nombre} SET {sets} WHERE id=?", vals)
        conn.commit()
        conn.close()
        return jsonify({'ok': True})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ── Eliminar fila ────────────────────────────────────────────────────────────
@sistema_bp.route('/tabla/<nombre>/eliminar/<int:fila_id>', methods=['POST'])
def eliminar_fila(nombre, fila_id):
    usuario = session.get('usuario_logueado')
    if not usuario or not usuario.get('es_admin'):
        return jsonify({'error': 'No autorizado'}), 403

    todas = get_todas_las_tablas()
    if nombre not in todas:
        return jsonify({'error': 'Tabla no encontrada'}), 404

    try:
        conn = conectar()
        cursor = conn.cursor()
        cursor.execute(f"DELETE FROM {nombre} WHERE id=?", (fila_id,))
        conn.commit()
        conn.close()
        return jsonify({'ok': True})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ── Insertar fila ────────────────────────────────────────────────────────────
@sistema_bp.route('/tabla/<nombre>/insertar', methods=['POST'])
def insertar_fila(nombre):
    usuario = session.get('usuario_logueado')
    if not usuario or not usuario.get('es_admin'):
        return jsonify({'error': 'No autorizado'}), 403

    todas = get_todas_las_tablas()
    if nombre not in todas:
        return jsonify({'error': 'Tabla no encontrada'}), 404

    datos = request.get_json()
    if not datos:
        return jsonify({'error': 'Sin datos'}), 400

    datos.pop('id', None)
    # Filtrar vacíos
    datos = {k: v for k, v in datos.items() if v != ''}
    if not datos:
        return jsonify({'error': 'Sin valores para insertar'}), 400

    cols = ', '.join(datos.keys())
    ph   = ', '.join(['?'] * len(datos))
    try:
        conn = conectar()
        cursor = conn.cursor()
        cursor.execute(f"INSERT INTO {nombre} ({cols}) VALUES ({ph})", list(datos.values()))
        nuevo_id = cursor.lastrowid
        conn.commit()
        conn.close()
        return jsonify({'ok': True, 'id': nuevo_id})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ── Agregar columna ──────────────────────────────────────────────────────────
@sistema_bp.route('/tabla/<nombre>/agregar_columna', methods=['POST'])
def agregar_columna(nombre):
    usuario = session.get('usuario_logueado')
    if not usuario or not usuario.get('es_admin'):
        return jsonify({'error': 'No autorizado'}), 403

    todas = get_todas_las_tablas()
    if nombre not in todas:
        return jsonify({'error': 'Tabla no encontrada'}), 404

    datos = request.get_json()
    col_nombre = datos.get('nombre', '').strip()
    col_tipo   = datos.get('tipo', 'TEXT').strip()
    col_default = datos.get('default', '').strip()

    if not col_nombre:
        return jsonify({'error': 'Nombre de columna requerido'}), 400

    tipos_validos = {'TEXT', 'INTEGER', 'REAL', 'BLOB', 'NUMERIC'}
    if col_tipo.upper() not in tipos_validos:
        col_tipo = 'TEXT'

    sql = f"ALTER TABLE {nombre} ADD COLUMN {col_nombre} {col_tipo.upper()}"
    if col_default:
        sql += f" DEFAULT {repr(col_default)}"

    try:
        conn = conectar()
        cursor = conn.cursor()
        cursor.execute(sql)
        conn.commit()
        conn.close()
        return jsonify({'ok': True})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ── Crear tabla nueva ────────────────────────────────────────────────────────
@sistema_bp.route('/tabla/crear', methods=['POST'])
def crear_tabla():
    usuario = session.get('usuario_logueado')
    if not usuario or not usuario.get('es_admin'):
        return jsonify({'error': 'No autorizado'}), 403

    datos = request.get_json()
    nombre = datos.get('nombre', '').strip()
    columnas = datos.get('columnas', [])

    if not nombre or not nombre.replace('_', '').isalnum():
        return jsonify({'error': 'Nombre de tabla inválido'}), 400

    if not columnas:
        return jsonify({'error': 'Debe tener al menos una columna'}), 400

    col_defs = ['id INTEGER PRIMARY KEY AUTOINCREMENT']
    for c in columnas:
        cn = c.get('nombre', '').strip()
        ct = c.get('tipo', 'TEXT').upper()
        if not cn:
            continue
        cd = c.get('default', '').strip()
        defn = f"{cn} {ct}"
        if cd:
            defn += f" DEFAULT {repr(cd)}"
        col_defs.append(defn)

    sql = f"CREATE TABLE IF NOT EXISTS {nombre} ({', '.join(col_defs)})"

    try:
        conn = conectar()
        cursor = conn.cursor()
        cursor.execute(sql)
        conn.commit()
        conn.close()
        return jsonify({'ok': True})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ── Vaciar tabla ─────────────────────────────────────────────────────────────
@sistema_bp.route('/tabla/<nombre>/vaciar', methods=['POST'])
def vaciar_tabla(nombre):
    usuario = session.get('usuario_logueado')
    if not usuario or not usuario.get('es_admin'):
        return jsonify({'error': 'No autorizado'}), 403

    todas = get_todas_las_tablas()
    if nombre not in todas:
        return jsonify({'error': 'Tabla no encontrada'}), 404

    try:
        conn = conectar()
        cursor = conn.cursor()
        cursor.execute(f"DELETE FROM {nombre}")
        conn.commit()
        conn.close()
        return jsonify({'ok': True})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ── Exportar tabla como CSV ──────────────────────────────────────────────────
@sistema_bp.route('/tabla/<nombre>/exportar')
def exportar_tabla(nombre):
    usuario = session.get('usuario_logueado')
    if not usuario or not usuario.get('es_admin'):
        flash("⛔ Acceso restringido.")
        return redirect('/usuarios')

    todas = get_todas_las_tablas()
    if nombre not in todas:
        flash("Tabla no encontrada.")
        return redirect('/ver_tablas')

    import csv
    import io
    from flask import Response

    conn = conectar()
    cursor = conn.cursor()
    cursor.execute(f"SELECT * FROM {nombre}")
    filas = cursor.fetchall()
    conn.close()

    output = io.StringIO()
    if filas:
        writer = csv.DictWriter(output, fieldnames=filas[0].keys())
        writer.writeheader()
        for fila in filas:
            writer.writerow(dict(fila))

    return Response(
        output.getvalue(),
        mimetype='text/csv',
        headers={'Content-Disposition': f'attachment; filename={nombre}.csv'}
    )


# ══════════════════════════════════════════════════════════════════════════════
# IMPORTAR BD
# ══════════════════════════════════════════════════════════════════════════════

@sistema_bp.route('/importar', methods=['GET', 'POST'])
def importar_bd():
    usuario = session.get('usuario_logueado')
    if not usuario or not usuario.get('es_admin'):
        flash("⛔ Solo administradores pueden importar datos.")
        return redirect('/usuarios')

    if request.method == 'GET':
        return render_template('sistema/importar.html', usuario_logueado=usuario)

    archivo = request.files.get('archivo_bd')
    tabla_destino = request.form.get('tabla', '')
    modo          = request.form.get('modo', 'agregar')

    if not archivo or not archivo.filename.endswith('.sqlite'):
        flash("⚠️ Subí un archivo .sqlite válido.")
        return redirect('/importar')

    tmp = tempfile.NamedTemporaryFile(delete=False, suffix='.sqlite')
    archivo.save(tmp.name)
    tmp.close()

    try:
        origen = sqlite3.connect(tmp.name)
        origen.row_factory = sqlite3.Row

        cur_o = origen.cursor()
        cur_o.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tablas_origen = {r['name'] for r in cur_o.fetchall()}

        destino = conectar()
        cur_d   = destino.cursor()
        cur_d.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tablas_destino = {r['name'] for r in cur_d.fetchall()}

        tablas_comunes = (tablas_origen & tablas_destino & TABLAS_PERMITIDAS)

        if tabla_destino and tabla_destino in tablas_comunes:
            tablas_a_importar = {tabla_destino}
        else:
            tablas_a_importar = tablas_comunes

        reporte = []

        for tabla in sorted(tablas_a_importar):
            cur_o.execute(f"PRAGMA table_info({tabla})")
            cols_origen = [r['name'] for r in cur_o.fetchall()]

            cur_d.execute(f"PRAGMA table_info({tabla})")
            cols_destino = [r['name'] for r in cur_d.fetchall()]

            cols_comunes = [c for c in cols_origen if c in cols_destino and c != 'id']

            if not cols_comunes:
                reporte.append(f"⚠️ {tabla}: sin columnas compatibles, omitida.")
                continue

            cur_o.execute(f"SELECT {','.join(cols_comunes)} FROM {tabla}")
            filas = cur_o.fetchall()

            if not filas:
                reporte.append(f"ℹ️ {tabla}: vacía en el archivo origen.")
                continue

            if modo == 'reemplazar':
                cur_d.execute(f"DELETE FROM {tabla}")

            ph   = ','.join(['?'] * len(cols_comunes))
            cols_str = ','.join(cols_comunes)
            insertados = 0
            errores    = 0
            for fila in filas:
                try:
                    cur_d.execute(
                        f"INSERT OR IGNORE INTO {tabla} ({cols_str}) VALUES ({ph})",
                        tuple(fila[c] for c in cols_comunes)
                    )
                    insertados += 1
                except Exception as e:
                    errores += 1

            destino.commit()
            reporte.append(f"✅ {tabla}: {insertados} filas importadas"
                           + (f", {errores} errores." if errores else "."))

        origen.close()
        destino.close()
        flash(" | ".join(reporte))

    except Exception as e:
        flash(f"❌ Error al importar: {e}")
    finally:
        os.unlink(tmp.name)

    return redirect('/importar')
