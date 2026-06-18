from flask import Blueprint, render_template, request, redirect, session, flash
from modulos.bd import conectar
from datetime import date

objetivos_bp = Blueprint('objetivos', __name__, template_folder='../../templates/objetivos')


def _crear_tablas():
    conn = conectar()
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS objetivos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            familia_id INTEGER,
            usuario_id INTEGER,
            titulo TEXT NOT NULL,
            descripcion TEXT,
            categoria TEXT DEFAULT 'general',
            fecha_inicio TEXT,
            fecha_limite TEXT,
            meta_valor REAL DEFAULT 0,
            unidad TEXT DEFAULT '',
            progreso REAL DEFAULT 0,
            estado TEXT DEFAULT 'activo',
            color TEXT DEFAULT '#4361ee',
            icono TEXT DEFAULT '🎯',
            creado TEXT DEFAULT (date('now'))
        )
    ''')
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS objetivos_hitos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            objetivo_id INTEGER,
            titulo TEXT,
            completado INTEGER DEFAULT 0,
            fecha_completado TEXT
        )
    ''')
    conn.commit()
    conn.close()


@objetivos_bp.route('/')
def ver_objetivos():
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    _crear_tablas()
    familia_id = usuario['familia_id']
    filtro = request.args.get('filtro', 'activo')  # activo | completado | todos

    conn = conectar()
    cursor = conn.cursor()

    # Objetivos con nombre del responsable
    if filtro == 'todos':
        cursor.execute('''
            SELECT o.*, u.nombre as nombre_usuario
            FROM objetivos o LEFT JOIN usuarios u ON o.usuario_id=u.id
            WHERE o.familia_id=? ORDER BY o.fecha_limite ASC, o.id DESC
        ''', (familia_id,))
    else:
        cursor.execute('''
            SELECT o.*, u.nombre as nombre_usuario
            FROM objetivos o LEFT JOIN usuarios u ON o.usuario_id=u.id
            WHERE o.familia_id=? AND o.estado=?
            ORDER BY o.fecha_limite ASC, o.id DESC
        ''', (familia_id, filtro))
    objetivos = [dict(r) for r in cursor.fetchall()]

    # Cargar hitos por objetivo
    for obj in objetivos:
        cursor.execute('SELECT * FROM objetivos_hitos WHERE objetivo_id=? ORDER BY id', (obj['id'],))
        obj['hitos'] = [dict(h) for h in cursor.fetchall()]
        # Calcular % de progreso si tiene meta_valor
        if obj.get('meta_valor') and obj['meta_valor'] > 0:
            obj['pct'] = min(100, round(obj.get('progreso', 0) / obj['meta_valor'] * 100))
        elif obj['hitos']:
            completados = sum(1 for h in obj['hitos'] if h['completado'])
            obj['pct'] = round(completados / len(obj['hitos']) * 100) if obj['hitos'] else 0
        else:
            obj['pct'] = 0

    cursor.execute('SELECT id, nombre FROM usuarios WHERE familia_id=? AND activo=1', (familia_id,))
    miembros = [dict(r) for r in cursor.fetchall()]
    conn.close()

    # Pomodoro stats para el tab embebido
    try:
        _conn = conectar()
        _cur  = _conn.cursor()
        _cur.execute('''SELECT COUNT(*) as total, COALESCE(SUM(duracion_min),0) as minutos
                        FROM pomodoro_sessions
                        WHERE usuario_id=? AND completado=1 AND tipo='trabajo' ''',
                     (usuario['id'],))
        pomo_stats = dict(_cur.fetchone())
        _conn.close()
    except Exception:
        pomo_stats = {'total': 0, 'minutos': 0}

    hoy = date.today().isoformat()
    return render_template('objetivos/objetivos.html',
        usuario_logueado=usuario,
        objetivos=objetivos,
        miembros=miembros,
        filtro=filtro,
        hoy=hoy,
        pomo_stats=pomo_stats,
    )


@objetivos_bp.route('/crear', methods=['POST'])
def crear_objetivo():
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    _crear_tablas()
    familia_id = usuario['familia_id']
    f = request.form
    titulo       = f.get('titulo', '').strip()
    descripcion  = f.get('descripcion', '')
    categoria    = f.get('categoria', 'general')
    fecha_inicio = f.get('fecha_inicio', date.today().isoformat())
    fecha_limite = f.get('fecha_limite', '')
    meta_valor   = float(f.get('meta_valor', 0) or 0)
    unidad       = f.get('unidad', '')
    color        = f.get('color', '#4361ee')
    icono        = f.get('icono', '🎯')
    usuario_id   = f.get('usuario_id') or usuario['id']

    if not titulo:
        flash("El título es obligatorio.")
        return redirect('/objetivos')

    conn = conectar()
    cursor = conn.cursor()
    cursor.execute('''
        INSERT INTO objetivos (familia_id, usuario_id, titulo, descripcion, categoria,
            fecha_inicio, fecha_limite, meta_valor, unidad, color, icono, estado)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'activo')
    ''', (familia_id, usuario_id, titulo, descripcion, categoria,
          fecha_inicio, fecha_limite, meta_valor, unidad, color, icono))
    obj_id = cursor.lastrowid

    # Hitos opcionales
    hitos = f.getlist('hito[]')
    for h in hitos:
        h = h.strip()
        if h:
            cursor.execute('INSERT INTO objetivos_hitos (objetivo_id, titulo) VALUES (?, ?)', (obj_id, h))

    conn.commit()
    conn.close()
    flash("✅ Objetivo creado.")
    return redirect('/objetivos')


@objetivos_bp.route('/progreso/<int:id>', methods=['POST'])
def actualizar_progreso(id):
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    nuevo_progreso = float(request.form.get('progreso', 0) or 0)
    conn = conectar()
    cursor = conn.cursor()
    cursor.execute('SELECT meta_valor FROM objetivos WHERE id=?', (id,))
    row = cursor.fetchone()
    if row:
        estado = 'completado' if nuevo_progreso >= row[0] and row[0] > 0 else 'activo'
        cursor.execute('UPDATE objetivos SET progreso=?, estado=? WHERE id=?',
                       (nuevo_progreso, estado, id))
        if estado == 'completado':
            flash("🎉 ¡Objetivo completado!")
        conn.commit()
    conn.close()
    return redirect('/objetivos')


@objetivos_bp.route('/hito/<int:hito_id>/toggle', methods=['POST'])
def toggle_hito(hito_id):
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    conn = conectar()
    cursor = conn.cursor()
    cursor.execute('SELECT completado FROM objetivos_hitos WHERE id=?', (hito_id,))
    row = cursor.fetchone()
    if row:
        nuevo = 0 if row[0] else 1
        fecha = date.today().isoformat() if nuevo else None
        cursor.execute('UPDATE objetivos_hitos SET completado=?, fecha_completado=? WHERE id=?',
                       (nuevo, fecha, hito_id))
        conn.commit()
    conn.close()
    return redirect('/objetivos')


@objetivos_bp.route('/completar/<int:id>', methods=['POST'])
def completar_objetivo(id):
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    conn = conectar()
    cursor = conn.cursor()
    cursor.execute("UPDATE objetivos SET estado='completado', progreso=meta_valor WHERE id=?", (id,))
    conn.commit()
    conn.close()
    flash("🎉 ¡Objetivo marcado como completado!")
    return redirect('/objetivos')


@objetivos_bp.route('/eliminar/<int:id>', methods=['POST'])
def eliminar_objetivo(id):
    usuario = session.get('usuario_logueado')
    if not usuario or not usuario.get('es_admin'):
        flash("Solo admins pueden eliminar objetivos.")
        return redirect('/objetivos')
    conn = conectar()
    cursor = conn.cursor()
    cursor.execute('DELETE FROM objetivos_hitos WHERE objetivo_id=?', (id,))
    cursor.execute('DELETE FROM objetivos WHERE id=?', (id,))
    conn.commit()
    conn.close()
    flash("🗑️ Objetivo eliminado.")
    return redirect('/objetivos')
