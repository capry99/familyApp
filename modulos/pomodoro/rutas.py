from flask import Blueprint, render_template, session, redirect, request, jsonify
from db import conectar
from datetime import datetime

pomodoro_bp = Blueprint('pomodoro', __name__, template_folder='../../templates/pomodoro')


@pomodoro_bp.route('/')
def ver_pomodoro():
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')

    familia_id = usuario['familia_id']
    conn = conectar()
    cursor = conn.cursor()

    # Historial de sesiones del usuario
    try:
        cursor.execute('''
            SELECT tipo, duracion_min, completado, fecha
            FROM pomodoro_sessions
            WHERE usuario_id=? AND completado=1
            ORDER BY creado DESC LIMIT 20
        ''', (usuario['id'],))
        historial = [dict(r) for r in cursor.fetchall()]

        cursor.execute('''
            SELECT COUNT(*) as total, COALESCE(SUM(duracion_min),0) as minutos
            FROM pomodoro_sessions
            WHERE usuario_id=? AND completado=1 AND tipo='trabajo'
        ''', (usuario['id'],))
        stats = dict(cursor.fetchone())
    except Exception:
        historial = []
        stats = {'total': 0, 'minutos': 0}

    conn.close()
    return render_template('pomodoro/pomodoro.html',
                           usuario_logueado=usuario,
                           historial=historial,
                           stats=stats)


@pomodoro_bp.route('/registrar', methods=['POST'])
def registrar_sesion():
    usuario = session.get('usuario_logueado')
    if not usuario:
        return jsonify({'ok': False}), 401

    data = request.get_json() or {}
    tipo = data.get('tipo', 'trabajo')
    duracion = int(data.get('duracion', 25))
    completado = 1 if data.get('completado') else 0
    hoy = datetime.now().strftime('%Y-%m-%d')

    conn = conectar()
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS pomodoro_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            usuario_id INTEGER, familia_id INTEGER,
            tipo TEXT DEFAULT 'trabajo',
            duracion_min INTEGER DEFAULT 25,
            completado INTEGER DEFAULT 0,
            fecha TEXT, creado TEXT DEFAULT (datetime('now'))
        )
    ''')
    cursor.execute('''
        INSERT INTO pomodoro_sessions (usuario_id, familia_id, tipo, duracion_min, completado, fecha)
        VALUES (?,?,?,?,?,?)
    ''', (usuario['id'], usuario['familia_id'], tipo, duracion, completado, hoy))
    conn.commit()
    conn.close()
    return jsonify({'ok': True})
