from flask import Blueprint, render_template, request, redirect, session, flash
from werkzeug.security import generate_password_hash
from db import conectar
from utils import calcular_edad
from modulos.usuarios.helpers import (
    obtener_usuarios_por_familia,
    obtener_usuario_por_id,
    guardar_usuario,
    actualizar_usuario,
    desactivar_usuario,
    reactivar_usuario
)

from modulos.ranking.helpers import (
    obtener_ranking, podio_ya_visto, marcar_podio_visto,
    mes_anterior, nombre_mes
)

usuarios_bp = Blueprint('usuarios', __name__, template_folder='../../templates/usuarios')


# 👥 Vista principal / dashboard
@usuarios_bp.route('/')
def ver_usuarios():
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    lista      = obtener_usuarios_por_familia(usuario['familia_id'])
    familia_id = usuario['familia_id']

    # Ranking del mes actual
    ranking_mes = obtener_ranking(familia_id)

    # Podio del mes anterior (mostrar los primeros 5 días del mes)
    from datetime import date as _date
    hoy = _date.today()
    mostrar_podio = False
    podio_data    = None
    if hoy.day <= 5:
        a_ant, m_ant = mes_anterior()
        if not podio_ya_visto(usuario['id'], familia_id, a_ant, m_ant):
            podio_data    = obtener_ranking(familia_id, a_ant, m_ant)
            podio_data['nombre_mes'] = nombre_mes(m_ant) + ' ' + str(a_ant)
            mostrar_podio = True

    return render_template('usuarios.html',
        lista=lista,
        usuario_logueado=usuario,
        ranking_mes=ranking_mes,
        mostrar_podio=mostrar_podio,
        podio_data=podio_data
    )


# 🧾 Ficha por ID
@usuarios_bp.route('/ficha/<int:id>')
def ficha_usuario(id):
    usuario_logueado = session.get('usuario_logueado')
    if not usuario_logueado:
        return redirect('/login')
    usuario = obtener_usuario_por_id(id)
    if not usuario:
        flash("⚠️ Usuario no encontrado.")
        return redirect('/usuarios')

    familia_id = usuario_logueado['familia_id']
    conn = conectar()
    cursor = conn.cursor()

    # Tareas asignadas o realizadas por este usuario
    cursor.execute("""
        SELECT id, descripcion, estado, fecha, prioridad, es_rotativa, realizado_por
        FROM tareas
        WHERE familia_id=? AND (
            asignados LIKE ? OR asignados LIKE ? OR asignados LIKE ? OR asignados = ?
            OR realizado_por=?
        )
        ORDER BY fecha DESC LIMIT 20
    """, (familia_id,
          f"%,{id},%", f"{id},%", f"%,{id}", str(id),
          usuario['nombre']))
    tareas_usuario = [dict(r) for r in cursor.fetchall()]

    # Próximos eventos del usuario
    cursor.execute("""
        SELECT tipo, descripcion, fecha, hora FROM eventos
        WHERE familia_id=? AND usuario_id=? AND fecha >= date('now')
        ORDER BY fecha ASC LIMIT 10
    """, (familia_id, id))
    eventos_usuario = [dict(r) for r in cursor.fetchall()]

    # Turnos médicos
    cursor.execute("""
        SELECT fecha, hora, especialidad, profesional, lugar FROM turnos
        WHERE familia_id=? AND usuario_id=?
        ORDER BY fecha DESC LIMIT 10
    """, (familia_id, id))
    turnos_usuario = [dict(r) for r in cursor.fetchall()]

    # Diagnósticos (compatible con columna medico opcional)
    try:
        cursor.execute("""
            SELECT fecha, diagnostico,
                   COALESCE(medico,'') as medico,
                   COALESCE(observaciones,'') as observaciones
            FROM diagnosticos
            WHERE familia_id=? AND usuario_id=?
            ORDER BY fecha DESC LIMIT 5
        """, (familia_id, id))
        diagnosticos = [dict(r) for r in cursor.fetchall()]
    except Exception:
        try:
            cursor.execute("""
                SELECT fecha, diagnostico, '' as medico, '' as observaciones
                FROM diagnosticos WHERE usuario=?
                ORDER BY fecha DESC LIMIT 5
            """, (usuario['nombre'],))
            diagnosticos = [dict(r) for r in cursor.fetchall()]
        except Exception:
            diagnosticos = []

    # Puntos/ranking
    cursor.execute("""
        SELECT COALESCE(SUM(puntos),0) as total FROM ranking_puntos
        WHERE familia_id=? AND usuario_id=?
    """, (familia_id, id))
    row_pts = cursor.fetchone()
    puntos_total = row_pts['total'] if row_pts else 0

    # Tareas completadas este mes
    from datetime import date as _date
    mes_actual = _date.today().strftime('%Y-%m')
    cursor.execute("""
        SELECT COUNT(*) FROM tareas
        WHERE familia_id=? AND realizado_por=?
          AND estado IN ('realizada','completada')
          AND strftime('%Y-%m', fecha)=?
    """, (familia_id, usuario['nombre'], mes_actual))
    tareas_mes = cursor.fetchone()[0]

    conn.close()

    return render_template('usuarios/ficha_usuario.html',
        usuario=usuario,
        usuario_logueado=usuario_logueado,
        tareas_usuario=tareas_usuario,
        eventos_usuario=eventos_usuario,
        turnos_usuario=turnos_usuario,
        diagnosticos=diagnosticos,
        puntos_total=puntos_total,
        tareas_mes=tareas_mes,
    )


# ✏️ Edición
@usuarios_bp.route('/editar/<int:id>', methods=['GET', 'POST'])
def editar_usuario(id):
    usuario_logueado = session.get('usuario_logueado')
    if not usuario_logueado:
        return redirect('/login')
    if not usuario_logueado['es_admin'] and usuario_logueado['id'] != id:
        return "Acceso denegado", 403
    if request.method == 'POST':
        datos = request.form.to_dict()
        if datos.get('clave'):
            datos['clave'] = generate_password_hash(datos['clave'])
        else:
            u = obtener_usuario_por_id(id)
            datos['clave'] = u['clave']
        actualizar_usuario(id, datos)
        flash("✅ Usuario actualizado.")
        return redirect(f'/usuarios/ficha/{id}')
    usuario = obtener_usuario_por_id(id)
    return render_template('usuarios/editar_usuario.html', usuario=usuario, usuario_logueado=usuario_logueado)


# ➕ Crear primer administrador
@usuarios_bp.route('/crear', methods=['GET', 'POST'])
def crear_usuario_inicial():
    conn = conectar()
    cursor = conn.cursor()
    cursor.execute('SELECT COUNT(*) FROM usuarios')
    hay_usuarios = cursor.fetchone()[0] > 0
    conn.close()
    if hay_usuarios:
        return redirect('/login')
    if request.method == 'POST':
        datos = request.form
        nombre     = datos['nombre'].strip()
        clave      = datos.get('clave', '')
        nacimiento = datos['nacimiento']
        parentesco = datos['parentesco']  # 'individual', 'padre', 'madre', etc.
        edad       = calcular_edad(nacimiento)
        conn = conectar()
        cursor = conn.cursor()
        cursor.execute('SELECT COUNT(*) FROM usuarios WHERE nombre=?', (nombre,))
        if cursor.fetchone()[0] > 0:
            conn.close()
            flash("⚠️ Nombre ya registrado.")
            return redirect('/usuarios/crear')
        clave_hash = generate_password_hash(clave)
        cursor.execute('''
            INSERT INTO usuarios (nombre, clave, nacimiento, parentesco, edad, perfil, es_admin, familia_id, activo)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
        ''', (nombre, clave_hash, nacimiento, parentesco, edad, 'todos', 1, 1))
        conn.commit()
        conn.close()
        flash("✅ Administrador creado. Iniciá sesión.")
        return redirect('/login')
    return render_template('usuarios/crear_usuario.html')


def _promover_a_padre_si_corresponde(familia_id, parentesco_nuevo):
    """Si el único admin es 'individual' y se agrega un hijo/a, lo promueve a padre/madre."""
    if parentesco_nuevo not in ('hijo', 'hija'):
        return
    conn = conectar()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT id, parentesco FROM usuarios WHERE familia_id=? AND es_admin=1 AND activo=1 AND parentesco='individual'",
        (familia_id,)
    )
    admins_individuales = cursor.fetchall()
    for admin in admins_individuales:
        # Preguntar género: si no se puede determinar, usar 'padre' como default
        cursor.execute(
            "UPDATE usuarios SET parentesco='padre' WHERE id=?", (admin['id'],)
        )
    conn.commit()
    conn.close()


# ➕ Agregar nuevo integrante (solo admin)
@usuarios_bp.route('/agregar', methods=['GET', 'POST'])
def agregar_usuario():
    usuario_logueado = session.get('usuario_logueado')
    if not usuario_logueado or not usuario_logueado.get('es_admin'):
        return "Acceso denegado", 403
    if request.method == 'POST':
        datos = request.form
        nombre = datos['nombre'].strip()
        clave = datos.get('clave', '')
        nacimiento = datos['nacimiento']
        parentesco = datos['parentesco']
        edad = calcular_edad(nacimiento)
        perfil = ",".join(datos.getlist('perfil'))
        es_admin = 1 if datos.get('es_admin') == '1' else 0
        familia_id = usuario_logueado['familia_id']
        conn = conectar()
        cursor = conn.cursor()
        cursor.execute('SELECT COUNT(*) FROM usuarios WHERE nombre=?', (nombre,))
        if cursor.fetchone()[0] > 0:
            conn.close()
            flash("⚠️ Nombre ya registrado.")
            return redirect('/usuarios/agregar')
        clave_hash = generate_password_hash(clave) if clave else ''
        cursor.execute('''
            INSERT INTO usuarios (nombre, clave, nacimiento, parentesco, edad, perfil, es_admin, familia_id, activo)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1)
        ''', (nombre, clave_hash, nacimiento, parentesco, edad, perfil, es_admin, familia_id))
        conn.commit()
        conn.close()
        # Promover usuario individual a padre si se agrega hijo/a
        _promover_a_padre_si_corresponde(familia_id, parentesco)
        # Actualizar sesión si el admin fue promovido
        if parentesco in ('hijo', 'hija') and usuario_logueado.get('parentesco') == 'individual':
            session['usuario_logueado'] = dict(session['usuario_logueado'])
            session['usuario_logueado']['parentesco'] = 'padre'
            session.modified = True
            flash("✅ Integrante agregado. Tu perfil fue actualizado a 'Padre' automáticamente.")
        else:
            flash("✅ Integrante agregado correctamente.")
        return redirect('/usuarios')
    return render_template('usuarios/agregar_usuario.html', usuario_logueado=usuario_logueado)


# 📋 Listar todos (solo admin)
@usuarios_bp.route('/listar')
def listar_usuarios():
    usuario_logueado = session.get('usuario_logueado')
    if not usuario_logueado or not usuario_logueado['es_admin']:
        return redirect('/usuarios')
    conn = conectar()
    cursor = conn.cursor()
    cursor.execute("SELECT id, nombre, parentesco, edad, perfil, activo FROM usuarios WHERE familia_id=?",
                   (usuario_logueado['familia_id'],))
    usuarios = [dict(u) for u in cursor.fetchall()]
    conn.close()
    return render_template("usuarios/listar_usuarios.html", lista=usuarios, usuario_logueado=usuario_logueado)


# 🧹 Baja lógica
@usuarios_bp.route('/desactivar/<int:id>', methods=['POST'])
def desactivar(id):
    usuario_logueado = session.get('usuario_logueado')
    if not usuario_logueado or not usuario_logueado['es_admin']:
        return "Acceso denegado", 403
    desactivar_usuario(id)
    flash("⚠️ Usuario desactivado.")
    return redirect('/usuarios')


# ✅ Reactivación
@usuarios_bp.route('/reactivar/<int:id>', methods=['POST'])
def reactivar(id):
    usuario_logueado = session.get('usuario_logueado')
    if not usuario_logueado or not usuario_logueado['es_admin']:
        return "Acceso denegado", 403
    reactivar_usuario(id)
    flash("✅ Usuario reactivado.")
    return redirect('/usuarios')


# ══════════════════════════════════════════════════════════════════════
# NUEVAS RUTAS: Gestión admin de integrantes + Perfil visual
# ══════════════════════════════════════════════════════════════════════

import os
from flask import current_app
from werkzeug.utils import secure_filename
from db import (conectar as db_conectar, get_perfil_visual,
                crear_tablas_nuevas_v2)

ALLOWED_EXTENSIONS = {'jpg', 'jpeg', 'png', 'gif', 'webp'}

def _allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


@usuarios_bp.route('/admin/integrantes')
def admin_integrantes():
    usuario_logueado = session.get('usuario_logueado')
    if not usuario_logueado or not usuario_logueado.get('es_admin'):
        flash("Acceso restringido.")
        return redirect('/')
    familia_id = usuario_logueado['familia_id']
    conn   = db_conectar()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT u.*, pv.avatar_path, pv.color_avatar, pv.emoji_perfil
        FROM usuarios u
        LEFT JOIN perfil_visual pv ON u.id = pv.usuario_id
        WHERE u.familia_id=? ORDER BY u.es_admin DESC, u.nombre ASC
    ''', (familia_id,))
    integrantes = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return render_template('usuarios/admin_integrantes.html',
        usuario_logueado=usuario_logueado,
        integrantes=integrantes)


@usuarios_bp.route('/admin/editar/<int:id>', methods=['GET', 'POST'])
def admin_editar(id):
    usuario_logueado = session.get('usuario_logueado')
    if not usuario_logueado or not usuario_logueado.get('es_admin'):
        return "Acceso denegado", 403
    familia_id = usuario_logueado['familia_id']
    conn   = db_conectar()
    cursor = conn.cursor()

    if request.method == 'POST':
        nombre    = request.form.get('nombre', '').strip()
        parentesco= request.form.get('parentesco', '')
        rol       = request.form.get('rol', '')
        es_admin  = 1 if request.form.get('es_admin') else 0
        # No quitarse a sí mismo el admin
        if id == usuario_logueado['id'] and not es_admin:
            es_admin = 1
        perfil    = ','.join(request.form.getlist('perfil')) or 'todos'
        estado    = request.form.get('estado', 'activo')
        clave_new = request.form.get('clave', '').strip()

        if clave_new:
            from werkzeug.security import generate_password_hash
            clave_hash = generate_password_hash(clave_new)
            cursor.execute('''
                UPDATE usuarios SET nombre=?, parentesco=?, rol=?, es_admin=?,
                perfil=?, estado=?, clave=? WHERE id=? AND familia_id=?
            ''', (nombre, parentesco, rol, es_admin, perfil, estado, clave_hash, id, familia_id))
        else:
            cursor.execute('''
                UPDATE usuarios SET nombre=?, parentesco=?, rol=?, es_admin=?,
                perfil=?, estado=? WHERE id=? AND familia_id=?
            ''', (nombre, parentesco, rol, es_admin, perfil, estado, id, familia_id))
        conn.commit(); conn.close()
        flash(f"✅ {nombre} actualizado.")
        return redirect('/usuarios/admin/integrantes')

    cursor.execute('SELECT * FROM usuarios WHERE id=? AND familia_id=?', (id, familia_id))
    u = cursor.fetchone()
    conn.close()
    if not u:
        flash("Usuario no encontrado.")
        return redirect('/usuarios/admin/integrantes')
    u = dict(u)
    u['perfil_lista'] = u['perfil'].split(',') if u.get('perfil') and u['perfil'] != 'todos' else []
    modulos_disponibles = [
        ('tareas','Tareas'), ('calendario','Calendario'), ('compras','Compras'),
        ('cocina','Cocina'), ('salud','Salud'), ('documentos','Documentos'),
        ('finanzas','Finanzas'), ('objetivos','Objetivos'), ('ranking','Ranking'),
    ]
    return render_template('usuarios/admin_editar.html',
        usuario_logueado=usuario_logueado,
        u=u,
        modulos=modulos_disponibles)


@usuarios_bp.route('/admin/pausar/<int:id>', methods=['POST'])
def admin_pausar(id):
    usuario_logueado = session.get('usuario_logueado')
    if not usuario_logueado or not usuario_logueado.get('es_admin'):
        return "Acceso denegado", 403
    conn   = db_conectar()
    cursor = conn.cursor()
    cursor.execute("SELECT estado FROM usuarios WHERE id=?", (id,))
    row = cursor.fetchone()
    nuevo_estado = 'activo' if row and row['estado'] == 'pausado' else 'pausado'
    cursor.execute("UPDATE usuarios SET estado=? WHERE id=?", (nuevo_estado, id))
    conn.commit(); conn.close()
    flash(f"Usuario {'reactivado' if nuevo_estado=='activo' else 'pausado'}.")
    return redirect('/usuarios/admin/integrantes')


@usuarios_bp.route('/admin/eliminar/<int:id>', methods=['POST'])
def admin_eliminar(id):
    usuario_logueado = session.get('usuario_logueado')
    if not usuario_logueado or not usuario_logueado.get('es_admin'):
        return "Acceso denegado", 403
    if id == usuario_logueado['id']:
        flash("No podés eliminarte a vos mismo.")
        return redirect('/usuarios/admin/integrantes')
    confirmacion = request.form.get('confirmar_nombre', '').strip()
    conn   = db_conectar()
    cursor = conn.cursor()
    cursor.execute("SELECT nombre FROM usuarios WHERE id=?", (id,))
    row = cursor.fetchone()
    if not row or row['nombre'] != confirmacion:
        conn.close()
        flash("⚠️ El nombre no coincide. Cancelado.")
        return redirect('/usuarios/admin/integrantes')
    cursor.execute("UPDATE usuarios SET activo=0, estado='eliminado' WHERE id=?", (id,))
    conn.commit(); conn.close()
    flash(f"Usuario '{confirmacion}' desactivado.")
    return redirect('/usuarios/admin/integrantes')


@usuarios_bp.route('/mi_perfil', methods=['GET', 'POST'])
def mi_perfil():
    usuario_logueado = session.get('usuario_logueado')
    if not usuario_logueado:
        return redirect('/login')
    uid = usuario_logueado['id']
    conn   = db_conectar()
    cursor = conn.cursor()

    if request.method == 'POST':
        color_avatar = request.form.get('color_avatar', '#2E86AB')
        tema         = request.form.get('tema', 'auto')
        emoji        = request.form.get('emoji_perfil', '')[:2]
        avatar_path  = None

        # Subida de foto
        foto = request.files.get('foto')
        if foto and foto.filename and _allowed_file(foto.filename):
            if foto.content_length and foto.content_length > 2 * 1024 * 1024:
                flash("⚠️ La imagen supera los 2MB.")
                conn.close()
                return redirect('/usuarios/mi_perfil')
            ext = foto.filename.rsplit('.', 1)[1].lower()
            avatars_dir = os.path.join(current_app.root_path, 'static', 'uploads', 'avatars')
            os.makedirs(avatars_dir, exist_ok=True)
            filename    = secure_filename(f"{uid}.{ext}")
            foto.save(os.path.join(avatars_dir, filename))
            avatar_path = f"uploads/avatars/{filename}"

        if avatar_path:
            cursor.execute('''
                INSERT INTO perfil_visual (usuario_id, avatar_path, color_avatar, tema, emoji_perfil)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(usuario_id)
                DO UPDATE SET avatar_path=excluded.avatar_path, color_avatar=excluded.color_avatar,
                              tema=excluded.tema, emoji_perfil=excluded.emoji_perfil
            ''', (uid, avatar_path, color_avatar, tema, emoji))
        else:
            cursor.execute('''
                INSERT INTO perfil_visual (usuario_id, color_avatar, tema, emoji_perfil)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(usuario_id)
                DO UPDATE SET color_avatar=excluded.color_avatar,
                              tema=excluded.tema, emoji_perfil=excluded.emoji_perfil
            ''', (uid, color_avatar, tema, emoji))
        conn.commit(); conn.close()
        flash("✅ Perfil guardado.")
        return redirect('/usuarios/mi_perfil')

    perfil = get_perfil_visual(uid)
    cursor.execute("SELECT nombre FROM usuarios WHERE id=?", (uid,))
    u = cursor.fetchone()
    conn.close()
    nombre = u['nombre'] if u else usuario_logueado.get('nombre', '?')
    iniciales = nombre[0].upper() if nombre else '?'
    return render_template('usuarios/mi_perfil.html',
        usuario_logueado=usuario_logueado,
        perfil=perfil,
        iniciales=iniciales,
        nombre=nombre)


@usuarios_bp.route('/preferencia', methods=['POST'])
def guardar_preferencia():
    """Guarda campo de perfil_visual desde JS (tema_ext, fondo_id)."""
    from flask import jsonify
    usuario = session.get('usuario_logueado')
    if not usuario:
        return jsonify({'error': 'no autenticado'}), 401

    datos  = request.get_json()
    campo  = datos.get('campo', '')
    valor  = datos.get('valor', '')

    CAMPOS_PERMITIDOS = {'tema_ext', 'fondo_id'}
    if campo not in CAMPOS_PERMITIDOS:
        return jsonify({'error': 'campo no permitido'}), 400

    uid  = usuario['id']
    conn = db_conectar()
    c    = conn.cursor()
    # Upsert
    c.execute('SELECT id FROM perfil_visual WHERE usuario_id=?', (uid,))
    if c.fetchone():
        c.execute(f'UPDATE perfil_visual SET {campo}=? WHERE usuario_id=?', (valor, uid))
    else:
        c.execute(f'INSERT INTO perfil_visual (usuario_id, {campo}) VALUES (?,?)', (uid, valor))
    conn.commit()
    conn.close()
    return jsonify({'ok': True})
