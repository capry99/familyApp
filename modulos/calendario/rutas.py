from flask import Blueprint, render_template, request, redirect, session, flash, jsonify
from datetime import datetime, date, timedelta
from db import (conectar, crear_notificacion, get_config_notificaciones,
                get_notificaciones_no_leidas)
from modulos.tareas.helpers import guardar_tarea

calendario_bp = Blueprint('calendario', __name__, template_folder='../../templates/calendario')


def _proximos_cumples(familia_id, hoy):
    conn   = conectar()
    cursor = conn.cursor()
    cumples = []
    cursor.execute('SELECT nombre, nacimiento FROM usuarios WHERE familia_id=? AND activo=1', (familia_id,))
    for row in cursor.fetchall():
        if row['nacimiento']:
            try:
                fn   = datetime.strptime(row['nacimiento'], '%Y-%m-%d')
                prox = date(hoy.year, fn.month, fn.day)
                if prox < hoy:
                    prox = date(hoy.year + 1, fn.month, fn.day)
                edad = hoy.year - fn.year if prox.year == hoy.year else hoy.year - fn.year + 1
                cumples.append({'nombre': row['nombre'], 'fecha': prox.strftime('%d/%m'),
                                'dias': (prox - hoy).days, 'edad': edad, 'tipo': 'integrante'})
            except Exception:
                pass
    cursor.execute('SELECT nombre, fecha, solo_dia_mes FROM cumpleanos_externos WHERE familia_id=?', (familia_id,))
    for row in cursor.fetchall():
        try:
            if row['fecha']:
                fn   = datetime.strptime(row['fecha'], '%Y-%m-%d')
                prox = date(hoy.year, fn.month, fn.day)
                if prox < hoy:
                    prox = date(hoy.year + 1, fn.month, fn.day)
                edad = hoy.year - fn.year if prox.year == hoy.year else hoy.year - fn.year + 1
                cumples.append({'nombre': row['nombre'], 'fecha': prox.strftime('%d/%m'),
                                'dias': (prox - hoy).days, 'edad': edad, 'tipo': 'externo'})
            elif row['solo_dia_mes']:
                d2, m2 = map(int, row['solo_dia_mes'].split('-'))
                prox = date(hoy.year, m2, d2)
                if prox < hoy:
                    prox = date(hoy.year + 1, m2, d2)
                cumples.append({'nombre': row['nombre'], 'fecha': prox.strftime('%d/%m'),
                                'dias': (prox - hoy).days, 'edad': None, 'tipo': 'externo'})
        except Exception:
            pass
    conn.close()
    cumples.sort(key=lambda x: x['dias'])
    return cumples


def _generar_notificaciones_eventos(usuario, familia_id):
    """Generación lazy de notificaciones para eventos próximos 7 días."""
    uid = usuario['id']
    config = get_config_notificaciones(uid, 'evento')
    if not config or not config.get('activo'):
        return

    anticipacion = config.get('anticipacion_minutos', 60)
    hoy   = date.today()
    limit = hoy + timedelta(days=7)

    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT * FROM eventos
        WHERE familia_id=? AND (usuario_id=? OR usuario_id IS NULL)
          AND fecha >= ? AND fecha <= ?
        ORDER BY fecha ASC, hora ASC
    ''', (familia_id, uid, hoy.isoformat(), limit.isoformat()))
    eventos = [dict(r) for r in cursor.fetchall()]
    conn.close()

    ahora = datetime.now()
    for ev in eventos:
        try:
            hora_str = ev.get('hora') or '00:00'
            dt_ev    = datetime.strptime(f"{ev['fecha']} {hora_str}", '%Y-%m-%d %H:%M')
            minutos_faltan = (dt_ev - ahora).total_seconds() / 60
            if 0 < minutos_faltan <= anticipacion:
                url_clave = f"/calendario?evento={ev['id']}"
                # Verificar si ya existe notificación reciente para este evento
                conn2   = conectar()
                cur2    = conn2.cursor()
                cur2.execute('''
                    SELECT id FROM notificaciones
                    WHERE usuario_id=? AND url=? AND leido=0
                      AND creado >= datetime('now', '-1 day')
                ''', (uid, url_clave))
                existe = cur2.fetchone()
                conn2.close()
                if not existe:
                    horas = int(minutos_faltan // 60)
                    mins  = int(minutos_faltan % 60)
                    tiempo_txt = f"{horas}h {mins}min" if horas else f"{mins} min"
                    crear_notificacion(
                        familia_id, 'evento',
                        f"📅 Próximo: {ev['descripcion']}",
                        f"En {tiempo_txt} — {ev['fecha']} {hora_str}",
                        url_clave,
                        usuario_id=uid
                    )
        except Exception:
            pass


@calendario_bp.route('/')
def calendario():
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')

    familia_id     = usuario.get('familia_id')
    hoy            = date.today()
    filtro_usuario = request.args.get('usuario', '')
    filtro_tipo    = request.args.get('tipo', '')
    filtro_mes     = request.args.get('mes', hoy.strftime('%Y-%m'))
    filtro_dia     = request.args.get('dia', '')   # YYYY-MM-DD para vista día
    vista          = request.args.get('vista', 'mes')  # 'mes' | 'semana' | 'dia'
    mostrar_pasados = request.args.get('pasados', '0') == '1'

    # Generar notificaciones lazy
    _generar_notificaciones_eventos(usuario, familia_id)

    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute('SELECT id, nombre FROM usuarios WHERE familia_id=? AND activo=1', (familia_id,))
    miembros = [dict(r) for r in cursor.fetchall()]

    # Determinar rango de fechas según vista
    if vista == 'dia':
        try:
            dia_dt = datetime.strptime(filtro_dia or hoy.isoformat(), '%Y-%m-%d').date()
        except ValueError:
            dia_dt = hoy
        filtro_dia   = dia_dt.isoformat()
        filtro_mes   = dia_dt.strftime('%Y-%m')
        fecha_desde  = dia_dt.isoformat()
        fecha_hasta  = dia_dt.isoformat()
        dia_ant      = (dia_dt - timedelta(days=1)).isoformat()
        dia_sig      = (dia_dt + timedelta(days=1)).isoformat()
    elif vista == 'semana':
        try:
            dia_dt = datetime.strptime(filtro_dia or hoy.isoformat(), '%Y-%m-%d').date()
        except ValueError:
            dia_dt = hoy
        # Lunes de la semana actual
        lunes        = dia_dt - timedelta(days=dia_dt.weekday())
        domingo      = lunes + timedelta(days=6)
        filtro_dia   = lunes.isoformat()
        filtro_mes   = lunes.strftime('%Y-%m')
        fecha_desde  = lunes.isoformat()
        fecha_hasta  = domingo.isoformat()
        dia_ant      = (lunes - timedelta(weeks=1)).isoformat()
        dia_sig      = (lunes + timedelta(weeks=1)).isoformat()
        # Para el template: lista de días de la semana
        dias_semana  = [(lunes + timedelta(days=i)) for i in range(7)]
    else:
        # Vista mes: comportamiento original
        dia_ant = None
        dia_sig = None
        fecha_desde = None
        fecha_hasta = None
        dias_semana = []
        lunes = None

    # Query de eventos
    if not mostrar_pasados:
        fecha_filtro = " AND (e.fecha >= DATE('now') OR e.recurrencia != 'ninguna')"
    else:
        fecha_filtro = ""

    if vista in ('dia', 'semana'):
        query  = f'''
            SELECT e.id, e.tipo, e.descripcion, e.fecha, e.hora, e.hora_fin,
                   e.recurrencia, e.color, e.usuario_id, u.nombre as nombre_usuario
            FROM eventos e LEFT JOIN usuarios u ON e.usuario_id=u.id
            WHERE e.familia_id=? AND e.fecha BETWEEN ? AND ?
            {fecha_filtro}
        '''
        params = [familia_id, fecha_desde, fecha_hasta]
    else:
        query  = f'''
            SELECT e.id, e.tipo, e.descripcion, e.fecha, e.hora, e.hora_fin,
                   e.recurrencia, e.color, e.usuario_id, u.nombre as nombre_usuario
            FROM eventos e LEFT JOIN usuarios u ON e.usuario_id=u.id
            WHERE e.familia_id=? AND strftime('%Y-%m', e.fecha)=?
            {fecha_filtro}
        '''
        params = [familia_id, filtro_mes]

    if filtro_usuario:
        query  += ' AND e.usuario_id=?'; params.append(filtro_usuario)
    if filtro_tipo:
        query  += ' AND e.tipo=?'; params.append(filtro_tipo)

    # No-admin: solo puede ver sus propios eventos O los de toda la familia (usuario_id IS NULL)
    if not usuario.get('es_admin'):
        query  += ' AND (e.usuario_id=? OR e.usuario_id IS NULL)'
        params.append(usuario['id'])

    query  += ' ORDER BY e.fecha ASC, e.hora ASC'
    cursor.execute(query, params)
    eventos = [dict(r) for r in cursor.fetchall()]

    cursor.execute('''
        SELECT e.tipo, e.descripcion, e.hora, u.nombre as nombre_usuario
        FROM eventos e LEFT JOIN usuarios u ON e.usuario_id=u.id
        WHERE e.familia_id=? AND e.fecha=? ORDER BY e.hora ASC
    ''', (familia_id, hoy.isoformat()))
    eventos_hoy = [dict(r) for r in cursor.fetchall()]
    conn.close()

    cumples = _proximos_cumples(familia_id, hoy)
    y, m = map(int, filtro_mes.split('-'))
    mes_anterior  = f"{y-1}-12" if m == 1 else f"{y}-{m-1:02d}"
    mes_siguiente = f"{y+1}-01" if m == 12 else f"{y}-{m+1:02d}"
    nombre_mes    = datetime(y, m, 1).strftime('%B %Y').capitalize()

    return render_template('calendario.html',
        usuario_logueado=usuario,
        eventos=eventos, eventos_hoy=eventos_hoy,
        miembros=miembros, cumples=cumples,
        fecha_actual=hoy.strftime('%d/%m/%Y'),
        hora_actual=datetime.now().strftime('%H:%M'),
        filtro_usuario=filtro_usuario, filtro_tipo=filtro_tipo,
        filtro_mes=filtro_mes, mes_anterior=mes_anterior,
        mes_siguiente=mes_siguiente, nombre_mes=nombre_mes,
        hoy=hoy.isoformat(),
        mostrar_pasados=mostrar_pasados,
        vista=vista,
        filtro_dia=filtro_dia,
        dia_ant=dia_ant,
        dia_sig=dia_sig,
        dias_semana=dias_semana if vista == 'semana' else [],
    )


@calendario_bp.route('/config_notificaciones', methods=['GET', 'POST'])
def config_notificaciones():
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')

    uid = usuario['id']
    conn   = conectar()
    cursor = conn.cursor()

    if request.method == 'POST':
        for tipo in ('evento', 'turno_medico'):
            activo      = 1 if request.form.get(f'activo_{tipo}') else 0
            anticipacion = int(request.form.get('anticipacion', 60))
            cursor.execute('''
                INSERT INTO configuracion_notificaciones (usuario_id, tipo, activo, anticipacion_minutos)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(usuario_id, tipo)
                DO UPDATE SET activo=excluded.activo, anticipacion_minutos=excluded.anticipacion_minutos
            ''', (uid, tipo, activo, anticipacion))
        conn.commit()
        conn.close()
        flash('✅ Configuración de notificaciones guardada.')
        return redirect('/calendario')

    # GET: cargar configs actuales
    configs = {}
    for tipo in ('evento', 'turno_medico'):
        cursor.execute('SELECT * FROM configuracion_notificaciones WHERE usuario_id=? AND tipo=?',
                       (uid, tipo))
        row = cursor.fetchone()
        configs[tipo] = dict(row) if row else {'activo': 1, 'anticipacion_minutos': 60}
    conn.close()

    return render_template('config_notificaciones.html',
        usuario_logueado=usuario,
        configs=configs,
    )


@calendario_bp.route('/agregar', methods=['POST'])
def agregar_evento():
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')

    familia_id  = usuario.get('familia_id')
    tipo        = request.form.get('tipo', 'evento')
    descripcion = request.form.get('descripcion', '').strip()
    fecha       = request.form.get('fecha', '')
    hora        = request.form.get('hora', '')
    hora_fin    = request.form.get('hora_fin', '')
    recurrencia = request.form.get('recurrencia', 'ninguna')
    color       = request.form.get('color', '#6c8ebf')
    usuario_id  = request.form.get('usuario_id') or usuario['id']

    if not descripcion or not fecha:
        flash('Completá descripción y fecha.')
        return redirect('/calendario')

    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute('''
        INSERT INTO eventos (tipo, descripcion, fecha, hora, hora_fin, recurrencia, color, usuario_id, familia_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    ''', (tipo, descripcion, fecha, hora, hora_fin, recurrencia, color, usuario_id, familia_id))
    evento_id = cursor.lastrowid

    crear_tarea = request.form.get('crear_tarea') == '1'
    if crear_tarea and descripcion and fecha:
        tarea_asignado = request.form.get('tarea_asignado') or usuario_id
        prioridad      = request.form.get('tarea_prioridad', 'media')
        conn.commit()
        conn.close()
        guardar_tarea({
            'titulo': f"📅 {descripcion}",
            'descripcion': f"Generada desde evento del calendario ({fecha})",
            'fecha': fecha, 'hora': hora or '',
            'requiere_confirmacion': 0,
            'asignados': [tarea_asignado], 'notas': '',
            'prioridad': prioridad, 'familia_id': familia_id,
            'creador_id': usuario['id'], 'es_rotativa': 0, 'tarea_base_id': None,
        })
        flash('Evento y tarea creados ✓')
    else:
        conn.commit()
        conn.close()
        flash('Evento agregado ✓')

    return redirect('/calendario')


@calendario_bp.route('/evento/<int:evento_id>/crear_tarea', methods=['POST'])
def crear_tarea_desde_evento(evento_id):
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    familia_id = usuario.get('familia_id')
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM eventos WHERE id=? AND familia_id=?', (evento_id, familia_id))
    ev = cursor.fetchone()
    conn.close()
    if not ev:
        flash('Evento no encontrado.')
        return redirect('/calendario')
    ev = dict(ev)
    prioridad = request.form.get('prioridad', 'media')
    asignado  = request.form.get('usuario_id') or ev.get('usuario_id') or usuario['id']
    guardar_tarea({
        'titulo': f"📅 {ev['descripcion']}",
        'descripcion': f"Generada desde evento del calendario ({ev['fecha']})",
        'fecha': ev['fecha'], 'hora': ev.get('hora', ''),
        'requiere_confirmacion': 0, 'asignados': [asignado],
        'notas': '', 'prioridad': prioridad, 'familia_id': familia_id,
        'creador_id': usuario['id'], 'es_rotativa': 0, 'tarea_base_id': None,
    })
    flash(f"✅ Tarea creada desde el evento '{ev['descripcion']}'")
    return redirect('/calendario')


@calendario_bp.route('/cumple/agregar', methods=['POST'])
def agregar_cumple_externo():
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    nombre  = request.form.get('nombre', '').strip()
    fecha   = request.form.get('fecha', '').strip()
    solo_dm = request.form.get('solo_dia_mes', '').strip()
    notas   = request.form.get('notas', '').strip()
    if not nombre:
        flash('El nombre es obligatorio.')
        return redirect('/calendario')
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute('''
        INSERT INTO cumpleanos_externos (nombre, fecha, solo_dia_mes, notas, familia_id)
        VALUES (?, ?, ?, ?, ?)
    ''', (nombre, fecha or None, solo_dm or None, notas, usuario['familia_id']))
    conn.commit()
    conn.close()
    flash(f'🎂 Cumpleaños de {nombre} guardado.')
    return redirect('/calendario')


@calendario_bp.route('/cumple/eliminar/<int:cid>', methods=['POST'])
def eliminar_cumple_externo(cid):
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute('DELETE FROM cumpleanos_externos WHERE id=? AND familia_id=?',
                   (cid, usuario['familia_id']))
    conn.commit()
    conn.close()
    flash('Cumpleaños eliminado.')
    return redirect('/calendario')


@calendario_bp.route('/eliminar/<int:evento_id>', methods=['POST'])
def eliminar_evento(evento_id):
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute('DELETE FROM eventos WHERE id=? AND familia_id=?',
                   (evento_id, usuario.get('familia_id')))
    conn.commit()
    conn.close()
    flash('Evento eliminado.')
    return redirect('/calendario')


@calendario_bp.route('/usuario/<int:uid>')
def calendario_usuario(uid):
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    familia_id = usuario.get('familia_id')
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM usuarios WHERE id=? AND familia_id=?', (uid, familia_id))
    miembro = cursor.fetchone()
    if not miembro:
        conn.close()
        return "Usuario no encontrado", 404
    hoy = date.today()
    cursor.execute('''
        SELECT id, tipo, descripcion, fecha, hora, hora_fin, color
        FROM eventos WHERE usuario_id=? AND familia_id=? AND fecha>=?
        ORDER BY fecha ASC, hora ASC
    ''', (uid, familia_id, hoy.isoformat()))
    eventos = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return render_template('calendario_usuario.html',
        usuario_logueado=usuario, miembro=dict(miembro),
        eventos=eventos, hoy=hoy.isoformat())
