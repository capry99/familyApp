from flask import Blueprint, render_template, request, redirect, session, jsonify
from db import conectar, get_notificaciones_no_leidas, marcar_notificacion_leida
from datetime import datetime, timedelta

notificaciones_bp = Blueprint('notificaciones', __name__,
                               template_folder='../../templates/notificaciones')


@notificaciones_bp.route('/')
def ver_notificaciones():
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')

    uid   = usuario['id']
    fid   = usuario.get('familia_id', 1)
    tipo  = request.args.get('tipo', '')
    estado = request.args.get('estado', 'todas')
    pagina = int(request.args.get('p', 1))
    por_pag = 20
    offset  = (pagina - 1) * por_pag

    conn   = conectar()
    cursor = conn.cursor()

    filtro_tipo  = ' AND tipo=?' if tipo else ''
    filtro_leido = ''
    params_extra = []

    if tipo:
        params_extra.append(tipo)

    if estado == 'no_leidas':
        filtro_leido = ' AND leido=0'
    elif estado == 'leidas':
        filtro_leido = ' AND leido=1'

    base_where = f'''
        WHERE (usuario_id=? OR usuario_id IS NULL) AND familia_id=?
              {filtro_tipo}{filtro_leido}
              AND (expira IS NULL OR expira > datetime('now'))
    '''
    params_base = [uid, fid] + params_extra

    cursor.execute(
        f'SELECT COUNT(*) FROM notificaciones {base_where}',
        params_base
    )
    total = cursor.fetchone()[0]

    cursor.execute(
        f'SELECT * FROM notificaciones {base_where} ORDER BY creado DESC LIMIT ? OFFSET ?',
        params_base + [por_pag, offset]
    )
    notificaciones = [dict(r) for r in cursor.fetchall()]

    # Marcar todas las mostradas como leídas
    ids_mostrados = [n['id'] for n in notificaciones if not n['leido']]
    for nid in ids_mostrados:
        cursor.execute('UPDATE notificaciones SET leido=1 WHERE id=?', (nid,))
    conn.commit()
    conn.close()

    total_pags = (total + por_pag - 1) // por_pag

    return render_template('notificaciones.html',
        usuario_logueado=usuario,
        notificaciones=notificaciones,
        pagina=pagina,
        total_pags=total_pags,
        tipo=tipo,
        estado=estado,
    )


@notificaciones_bp.route('/marcar_leida/<int:nid>', methods=['POST'])
def marcar_leida(nid):
    usuario = session.get('usuario_logueado')
    if not usuario:
        return jsonify({'ok': False}), 401
    marcar_notificacion_leida(nid)
    return jsonify({'ok': True})


@notificaciones_bp.route('/limpiar', methods=['POST'])
def limpiar_antiguas():
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    hace_30 = (datetime.now() - timedelta(days=30)).strftime('%Y-%m-%dT%H:%M:%S')
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute(
        'DELETE FROM notificaciones WHERE leido=1 AND creado < ? AND familia_id=?',
        (hace_30, usuario.get('familia_id', 1))
    )
    conn.commit()
    conn.close()
    return redirect('/notificaciones')
