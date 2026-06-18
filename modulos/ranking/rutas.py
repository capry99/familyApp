from flask import Blueprint, render_template, request, redirect, session, flash, jsonify
from db import conectar
from modulos.ranking.helpers import (
    obtener_ranking, podio_ya_visto, marcar_podio_visto,
    mes_anterior, nombre_mes
)
from datetime import date

ranking_bp = Blueprint('ranking', __name__, template_folder='../../templates/ranking')

@ranking_bp.route('/')
def ver_ranking():
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    anio = int(request.args.get('anio', date.today().year))
    mes  = int(request.args.get('mes',  date.today().month))
    data = obtener_ranking(usuario['familia_id'], anio, mes)

    # Recompensas del usuario logueado (historial últimas 6)
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT id, anio, mes, categoria, recompensa, estado, nota_admin, creado
        FROM recompensas
        WHERE familia_id=? AND ganador_id=?
        ORDER BY creado DESC LIMIT 6
    """, (usuario['familia_id'], usuario['id']))
    mis_recompensas = [dict(r) for r in cursor.fetchall()]

    # Contar pendientes de aprobación (para admin badge)
    cursor.execute(
        "SELECT COUNT(*) as c FROM recompensas WHERE familia_id=? AND estado='pendiente'",
        (usuario['familia_id'],)
    )
    recompensas_pendientes_count = cursor.fetchone()['c']
    conn.close()

    return render_template('ranking.html',
        usuario_logueado=usuario,
        ranking=data,
        nombre_mes_actual=nombre_mes(mes),
        anio=anio, mes=mes,
        hoy_mes=date.today().month,
        hoy_anio=date.today().year,
        mis_recompensas=mis_recompensas,
        recompensas_pendientes_count=recompensas_pendientes_count,
    )

@ranking_bp.route('/marcar_podio_visto', methods=['POST'])
def marcar_visto():
    usuario = session.get('usuario_logueado')
    if not usuario:
        return jsonify({'ok': False})
    a, m = mes_anterior()
    marcar_podio_visto(usuario['id'], usuario['familia_id'], a, m)
    return jsonify({'ok': True})

@ranking_bp.route('/recompensa/solicitar', methods=['POST'])
def solicitar_recompensa():
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    recompensa = request.form.get('recompensa', '').strip()
    categoria  = request.form.get('categoria', 'hijos')
    if not recompensa:
        flash('Escribí tu recompensa.')
        return redirect('/ranking')
    a, m = mes_anterior()
    data = obtener_ranking(usuario['familia_id'], a, m)
    lista = data['adultos'] if categoria == 'adultos' else data['hijos']
    if not lista or lista[0]['id'] != usuario['id']:
        flash('⚠️ Solo el ganador del mes pasado puede pedir recompensa.')
        return redirect('/ranking')
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute('''
        INSERT OR IGNORE INTO recompensas
            (familia_id, anio, mes, ganador_id, categoria, recompensa, estado, creado)
        VALUES (?, ?, ?, ?, ?, ?, 'pendiente', ?)
    ''', (usuario['familia_id'], a, m, usuario['id'], categoria, recompensa,
          date.today().isoformat()))
    conn.commit()
    conn.close()
    flash('🎁 Recompensa solicitada — el admin la revisará.')
    return redirect('/ranking')

@ranking_bp.route('/recompensa/responder/<int:rid>', methods=['POST'])
def responder_recompensa(rid):
    usuario = session.get('usuario_logueado')
    if not usuario or not usuario.get('es_admin'):
        return redirect('/')
    estado = request.form.get('estado')
    nota   = request.form.get('nota', '')
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute('''
        UPDATE recompensas SET estado=?, nota_admin=? WHERE id=? AND familia_id=?
    ''', (estado, nota, rid, usuario['familia_id']))
    conn.commit()
    conn.close()
    flash(f'Recompensa {"✅ aceptada" if estado=="aceptada" else "❌ rechazada"}.')
    return redirect('/ranking')

@ranking_bp.route('/recompensas/pendientes')
def pendientes():
    usuario = session.get('usuario_logueado')
    if not usuario or not usuario.get('es_admin'):
        return redirect('/')
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT r.*, u.nombre as ganador_nombre
        FROM recompensas r JOIN usuarios u ON r.ganador_id=u.id
        WHERE r.familia_id=? AND r.estado='pendiente'
        ORDER BY r.creado DESC
    ''', (usuario['familia_id'],))
    pendientes = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return render_template('recompensas_pendientes.html',
        usuario_logueado=usuario, pendientes=pendientes)
