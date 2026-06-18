from flask import Blueprint, render_template, request, redirect, session, flash, current_app
import os
from modulos.ranking.helpers import sumar_puntos
from modulos.tareas.helpers import (
    guardar_tarea, obtener_tarea_base_por_id, obtener_tareas_por_familia,
    obtener_tareas_comunes, obtener_nombres_asignados,
    obtener_rotacion, crear_o_actualizar_rotacion, avanzar_turno, responsable_actual
)
from modulos.usuarios.helpers import obtener_usuarios_familia
from modulos.bd import conectar
from db import (crear_notificacion, get_config_notificaciones,
                get_puntos_tarea, conectar as db_conectar)
from datetime import datetime, timedelta

tareas_bp = Blueprint('tareas', __name__, template_folder='../../templates/tareas')


def _notificar_turno(usuario_id, familia_id, tarea):
    """Genera notificación de tarea_turno si corresponde (lazy)."""
    config = get_config_notificaciones(usuario_id, 'tarea_turno')
    if not config or not config.get('activo'):
        return
    hace_24h = (datetime.now() - timedelta(hours=24)).strftime('%Y-%m-%dT%H:%M:%S')
    conn   = db_conectar()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT id FROM notificaciones
        WHERE usuario_id=? AND tipo='tarea_turno' AND leido=0
          AND mensaje LIKE ? AND creado >= ?
    ''', (usuario_id, f"%{tarea['titulo']}%", hace_24h))
    existe = cursor.fetchone()
    conn.close()
    if not existe:
        crear_notificacion(
            familia_id, 'tarea_turno',
            f"📝 Te toca: {tarea['titulo']}",
            f"Es tu turno de {tarea['titulo']}. ¡Hacelo antes de que alguien lo reclame!",
            '/tareas',
            usuario_id=usuario_id
        )


@tareas_bp.route('/')
def ver_tareas():
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')

    familia_id = usuario['familia_id']
    # Asegurar tabla tareas_libres_admin
    _c = conectar(); _cur = _c.cursor()
    _cur.execute("""CREATE TABLE IF NOT EXISTS tareas_libres_admin (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        familia_id INTEGER, descripcion TEXT,
        realizado_por TEXT, estado TEXT DEFAULT 'pendiente',
        creado TEXT)""")
    _c.commit()
    # Libres pendientes de confirmación (solo para admins)
    _cur.execute("SELECT * FROM tareas_libres_admin WHERE familia_id=? AND estado='pendiente' ORDER BY creado DESC",
                 (familia_id,))
    tareas_libres_pendientes = [dict(r) for r in _cur.fetchall()]
    _c.close()

    lista_raw  = obtener_tareas_por_familia(familia_id)
    tareas     = []
    hoy        = datetime.today()
    uid_str    = str(usuario['id'])

    for t in lista_raw:
        if t.get('es_rotativa'):
            _conn = conectar()
            _cur  = _conn.cursor()
            _ids  = None

            # Intentar leer de rotacion_tareas si hay tarea_base_id
            if t.get('tarea_base_id'):
                _cur.execute('SELECT orden FROM rotacion_tareas WHERE tarea_base_id=? AND familia_id=?',
                             (t['tarea_base_id'], familia_id))
                _rot = _cur.fetchone()
                if _rot:
                    _ids = [x for x in _rot['orden'].split(',') if x]

            # Fallback: leer del campo asignados de la tarea (siempre actualizado)
            if not _ids:
                _ids = [x.strip() for x in str(t.get('asignados', '')).split(',') if x.strip()]

            # Construir lista de nombres en orden actual
            _nombres_ord = []
            for _uid in _ids:
                _cur.execute('SELECT nombre FROM usuarios WHERE id=?', (_uid,))
                _u = _cur.fetchone()
                if _u: _nombres_ord.append(_u[0])
            t['asignados_nombres'] = _nombres_ord

            # Responsable = siempre el primero de la lista
            turno_uid = _ids[0] if _ids else None
            if turno_uid:
                _cur.execute('SELECT nombre FROM usuarios WHERE id=?', (turno_uid,))
                _rrow = _cur.fetchone()
                t['responsable_turno_nombre'] = _rrow[0] if _rrow else None
            else:
                t['responsable_turno_nombre'] = None
            t['es_mi_turno'] = (turno_uid == uid_str)

            if t['es_mi_turno'] and t['estado'] not in ('realizada', 'completada'):
                _notificar_turno(usuario['id'], familia_id, t)
            _conn.close()
        else:
            t['asignados_nombres'] = obtener_nombres_asignados(t.get('asignados', ''))
            t['responsable_turno_nombre'] = None
            t['es_mi_turno'] = False

        # Puntos configurables
        t['puntos_config'] = get_puntos_tarea(familia_id, t.get('id'))

        # Contador mensual
        if t.get('tarea_base_id'):
            _conn = conectar()
            _cur  = _conn.cursor()
            _cur.execute(
                "SELECT COUNT(*) FROM tareas WHERE tarea_base_id=? AND familia_id=? "
                "AND estado IN ('realizada','completada') "
                "AND strftime('%Y-%m', fecha) = ?",
                (t['tarea_base_id'], familia_id, hoy.strftime('%Y-%m'))
            )
            t['veces_mes'] = _cur.fetchone()[0]
            _conn.close()
        else:
            t['veces_mes'] = None

        tareas.append(t)

    # No-admins: solo ven sus tareas asignadas (rotativas o no)
    if not usuario['es_admin']:
        tareas = [
            t for t in tareas
            if uid_str in [x.strip() for x in str(t.get('asignados', '')).split(',') if x.strip()]
        ]

    return render_template('tareas.html',
                           usuario_logueado=usuario,
                           lista_usuarios=obtener_usuarios_familia(familia_id),
                           tareas=tareas,
                           tareas_libres_pendientes=tareas_libres_pendientes if usuario['es_admin'] else [])


@tareas_bp.route('/crear', methods=['GET', 'POST'])
def crear_tarea():
    usuario_logueado = session.get('usuario_logueado')
    if not usuario_logueado or not usuario_logueado.get('es_admin'):
        flash("Acceso restringido: solo administradores pueden crear tareas.")
        return redirect('/tareas')

    familia_id = usuario_logueado['familia_id']

    if request.method == 'POST':
        tarea_base_id = request.form.get('tarea_base_id')
        desc_manual   = request.form.get('descripcion_manual', '').strip()
        fecha         = request.form.get('fecha')
        hora          = request.form.get('hora', '')
        req_conf      = request.form.get('requiere_confirmacion') == 'on'
        notas         = request.form.get('notas', '')
        prioridad     = request.form.get('prioridad', 'media')
        es_rotativa   = request.form.get('es_rotativa') == 'on'
        asignados_ids = request.form.getlist('asignados')

        tarea_base  = obtener_tarea_base_por_id(tarea_base_id) if tarea_base_id else None
        descripcion = tarea_base['descripcion'] if tarea_base else desc_manual

        if not descripcion or not asignados_ids or not fecha:
            flash("Faltan datos obligatorios (descripción, fecha, al menos un asignado).")
            return redirect('/tareas/crear')

        nueva = {
            'titulo': descripcion, 'descripcion': descripcion,
            'fecha': fecha, 'hora': hora,
            'requiere_confirmacion': req_conf,
            'asignados': asignados_ids,
            'notas': notas, 'prioridad': prioridad,
            'familia_id': familia_id,
            'creador_id': usuario_logueado['id'],
            'es_rotativa': es_rotativa,
            'tarea_base_id': tarea_base_id or None
        }
        guardar_tarea(nueva)

        if es_rotativa and tarea_base_id and len(asignados_ids) > 1:
            crear_o_actualizar_rotacion(int(tarea_base_id), familia_id, asignados_ids)

        flash("✅ Tarea creada correctamente.")
        return redirect('/tareas')

    usuarios       = obtener_usuarios_familia(familia_id)
    tareas_comunes = obtener_tareas_comunes()
    return render_template("crear_tarea.html",
                           usuarios=usuarios,
                           tareas_comunes=tareas_comunes,
                           usuario_logueado=usuario_logueado)


def _guardar_evidencia(archivo):
    """Guarda la foto de evidencia subida y devuelve la ruta relativa, o '' si no hay archivo."""
    if not archivo or not archivo.filename:
        return ''
    import uuid
    ext = os.path.splitext(archivo.filename)[1].lower() or '.jpg'
    if ext not in ('.jpg', '.jpeg', '.png', '.webp', '.gif'):
        ext = '.jpg'
    nombre_archivo = f"{uuid.uuid4().hex}{ext}"
    carpeta = os.path.join(current_app.root_path, 'static', 'uploads', 'evidencias')
    os.makedirs(carpeta, exist_ok=True)
    ruta_completa = os.path.join(carpeta, nombre_archivo)
    archivo.save(ruta_completa)
    return f"uploads/evidencias/{nombre_archivo}"


@tareas_bp.route('/completar/<int:id>', methods=['POST'])
def completar_tarea(id):
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')

    realizado_por  = request.form.get('realizado_por', usuario['nombre'])
    nota_completar = request.form.get('nota_completar', '').strip()
    archivo_ev     = request.files.get('evidencia')
    evidencia_path = _guardar_evidencia(archivo_ev)

    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM tareas WHERE id=?", (id,))
    tarea = cursor.fetchone()
    conn.close()

    if not tarea:
        flash("Tarea no encontrada.")
        return redirect('/tareas')

    tarea_dict  = dict(tarea)
    uid_str     = str(usuario['id'])
    asignados   = [x.strip() for x in str(tarea_dict.get('asignados', '')).split(',') if x.strip()]
    es_rotativa = bool(tarea_dict.get('es_rotativa'))
    es_admin    = bool(usuario['es_admin'])
    requiere_conf = bool(tarea_dict.get('requiere_confirmacion'))

    # Resolver ID del que dice haber hecho la tarea
    conn2  = conectar()
    cur2   = conn2.cursor()
    cur2.execute("SELECT id FROM usuarios WHERE nombre=? AND familia_id=?",
                 (realizado_por, tarea_dict.get('familia_id')))
    row_hacedor = cur2.fetchone()
    conn2.close()
    hacedor_id = str(row_hacedor['id']) if row_hacedor else None

    if es_rotativa:
        # Admin que no está en la lista NO debe rotar
        if es_admin and hacedor_id and hacedor_id not in asignados:
            flash("⚠️ Como admin no estás en la lista de esta tarea rotativa. Usá 'Marcar como...' solo si la persona está en la lista.")
            return redirect('/tareas')

        # Si el admin mismo está confirmando (es admin Y está en la lista, o usa 'Marcar como'),
        # se completa directo y rota. Si es un usuario normal Y la tarea requiere confirmación,
        # queda pendiente y NO rota hasta que el admin la apruebe.
        if requiere_conf and not es_admin:
            conn   = conectar()
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE tareas SET estado='pendiente_confirmacion', "
                "realizado_por=?, pendiente_confirmacion=1, evidencia_path=?, nota_completar=? "
                "WHERE id=?",
                (realizado_por, evidencia_path, nota_completar, id)
            )
            conn.commit()
            conn.close()
            flash("✅ Marcaste la tarea como hecha. Queda pendiente de confirmación del admin — el turno NO rota todavía.")
            return redirect('/tareas')

        # Admin confirmando (directo o vía 'Marcar como') → completar y rotar
        _completar_directa(id, tarea_dict, realizado_por, usuario)
        return redirect('/tareas')

    # TAREAS NO ROTATIVAS
    if not es_admin:
        if uid_str not in asignados:
            flash("⚠️ Solo el asignado puede completar esta tarea.")
            return redirect('/tareas')
        if requiere_conf:
            conn   = conectar()
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE tareas SET estado='pendiente_confirmacion', "
                "realizado_por=?, pendiente_confirmacion=1, evidencia_path=?, nota_completar=? "
                "WHERE id=?",
                (realizado_por, evidencia_path, nota_completar, id)
            )
            conn.commit()
            conn.close()
            flash("✅ Marcaste la tarea como hecha. Queda pendiente de confirmación.")
            return redirect('/tareas')

    # Admin o sin confirmación → completar directo
    _completar_directa(id, tarea_dict, realizado_por, usuario)
    return redirect('/tareas')


@tareas_bp.route('/confirmar/<int:id>', methods=['POST'])
def confirmar_tarea(id):
    usuario = session.get('usuario_logueado')
    if not usuario or not usuario['es_admin']:
        flash("Solo el administrador puede confirmar tareas.")
        return redirect('/tareas')

    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM tareas WHERE id=?", (id,))
    tarea = cursor.fetchone()
    conn.close()

    if not tarea:
        return redirect('/tareas')

    tarea_dict    = dict(tarea)
    realizado_por = tarea_dict.get('realizado_por', '')
    familia_id    = tarea_dict.get('familia_id')
    es_rotativa   = bool(tarea_dict.get('es_rotativa'))

    if es_rotativa:
        # Rotativas: confirmar = completar directo + rotar
        _completar_directa(id, tarea_dict, realizado_por, usuario)
        flash(f"✅ Confirmaste que '{tarea_dict.get('titulo', tarea_dict.get('descripcion',''))}' fue realizada por {realizado_por}.")
    else:
        # No rotativas: simplemente marcar como realizada, sumar puntos
        conn   = conectar()
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE tareas SET estado='realizada', pendiente_confirmacion=0, "
            "contador_mes=contador_mes+1 WHERE id=?", (id,)
        )
        conn.commit()
        conn.close()
        # Sumar puntos al que la hizo
        try:
            from datetime import date as _date
            _conn = conectar()
            _cur  = _conn.cursor()
            _cur.execute('SELECT id FROM usuarios WHERE nombre=? AND familia_id=?',
                         (realizado_por, familia_id))
            _row = _cur.fetchone()
            _conn.close()
            if _row:
                puntos = get_puntos_tarea(familia_id, id)
                sumar_puntos(_row['id'], familia_id,
                             tarea_dict.get('prioridad', 'media'),
                             _date.today().isoformat(),
                             puntos_override=puntos)
        except Exception:
            pass
        flash(f"✅ Confirmaste que '{tarea_dict.get('titulo', tarea_dict.get('descripcion',''))}' fue realizada por {realizado_por}.")

    return redirect('/tareas')


@tareas_bp.route('/rechazar/<int:id>', methods=['POST'])
def rechazar_tarea(id):
    usuario = session.get('usuario_logueado')
    if not usuario or not usuario['es_admin']:
        return redirect('/tareas')

    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE tareas SET estado='pendiente', realizado_por=NULL, "
        "pendiente_confirmacion=0, evidencia_path='', nota_completar='' WHERE id=?", (id,)
    )
    conn.commit()
    conn.close()
    flash("⚠️ Tarea devuelta a pendiente. Le pediremos al integrante que la repita.")
    return redirect('/tareas')


def _completar_directa(tarea_id, tarea_dict, realizado_por, usuario):
    familia_id  = tarea_dict.get('familia_id')
    es_rotativa = bool(tarea_dict.get('es_rotativa'))
    tb_id       = tarea_dict.get('tarea_base_id')

    conn   = conectar()
    cursor = conn.cursor()

    if es_rotativa:
        # ── Guardar historial ──────────────────────────────────────────────
        try:
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS historial_rotacion (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    tarea_base_id INTEGER, familia_id INTEGER,
                    realizado_por TEXT, fecha TEXT
                )
            """)
            cursor.execute("""
                INSERT INTO historial_rotacion (tarea_base_id, familia_id, realizado_por, fecha)
                VALUES (?, ?, ?, date('now'))
            """, (tb_id, familia_id, realizado_por))
        except Exception:
            pass

        cursor.execute(
            "UPDATE tareas SET contador_mes=contador_mes+1, realizado_por=? WHERE id=?",
            (realizado_por, tarea_id)
        )
        conn.commit()

        # ── Rotar el orden ─────────────────────────────────────────────────
        nuevo_resp_id = None

        # Resolver ID del que hizo la tarea (para saber si era el responsable o no)
        _row_hacedor = cursor.execute(
            "SELECT id FROM usuarios WHERE nombre=? AND familia_id=?", (realizado_por, familia_id)
        ).fetchone()
        quien_hizo_id = str(_row_hacedor['id']) if _row_hacedor else None

        if tb_id:
            # Caso normal: existe rotacion_tareas
            rot = cursor.execute(
                "SELECT orden FROM rotacion_tareas WHERE tarea_base_id=? AND familia_id=?",
                (tb_id, familia_id)
            ).fetchone()

            if rot:
                ids = [x for x in rot['orden'].split(',') if x]
            else:
                # No existe fila: crearla desde el campo asignados de la tarea
                ids = [x.strip() for x in str(tarea_dict.get('asignados', '')).split(',') if x.strip()]
                if ids:
                    cursor.execute(
                        "INSERT INTO rotacion_tareas (tarea_base_id, familia_id, orden, turno_actual) VALUES (?,?,?,0)",
                        (tb_id, familia_id, ','.join(ids))
                    )
                    conn.commit()
        else:
            # Tarea rotativa sin tarea_base_id: rotar directamente en campo asignados
            ids = [x.strip() for x in str(tarea_dict.get('asignados', '')).split(',') if x.strip()]

        if len(ids) > 1:
            if ids[0] == quien_hizo_id:
                # El responsable actual hizo su tarea → rotación normal, va al final
                nuevo_orden = ids[1:] + [ids[0]]
            else:
                # Alguien que NO era el responsable la hizo → él va al final, el orden del resto no cambia
                if quien_hizo_id in ids:
                    ids_sin_hacedor = [x for x in ids if x != quien_hizo_id]
                    nuevo_orden = ids_sin_hacedor + [quien_hizo_id]
                else:
                    # El que la hizo no estaba en la lista (raro), rotación normal
                    nuevo_orden = ids[1:] + [ids[0]]
            nuevo_resp_id = nuevo_orden[0]

            if tb_id:
                cursor.execute(
                    "UPDATE rotacion_tareas SET orden=?, turno_actual=0 WHERE tarea_base_id=? AND familia_id=?",
                    (','.join(nuevo_orden), tb_id, familia_id)
                )
            # También actualizar campo asignados de la tarea para reflejar nuevo orden
            cursor.execute(
                "UPDATE tareas SET asignados=? WHERE id=?",
                (','.join(nuevo_orden), tarea_id)
            )
        elif len(ids) == 1:
            nuevo_resp_id = ids[0]

        # ── Volver a PENDIENTE (limpia evidencia para el próximo turno) ─────
        cursor.execute(
            "UPDATE tareas SET estado='pendiente', pendiente_confirmacion=0, "
            "realizado_por=NULL, evidencia_path='', nota_completar='' WHERE id=?",
            (tarea_id,)
        )
        conn.commit()
        conn.close()

        # Notificar al nuevo responsable
        if nuevo_resp_id:
            try:
                _c = conectar()
                _cur = _c.cursor()
                _cur.execute('SELECT nombre FROM usuarios WHERE id=?', (nuevo_resp_id,))
                _row = _cur.fetchone()
                _c.close()
                crear_notificacion(
                    familia_id, 'tarea_turno',
                    f"📝 Te toca: {tarea_dict.get('titulo', tarea_dict.get('descripcion', 'tarea'))}",
                    f"Es tu turno de '{tarea_dict.get('titulo', tarea_dict.get('descripcion', 'la tarea'))}'. "
                    f"{realizado_por} acaba de hacerla.",
                    '/tareas',
                    usuario_id=int(nuevo_resp_id)
                )
            except Exception:
                pass

        flash(f"✅ {realizado_por} completó la tarea. ¡Turno avanzado al siguiente!")

    else:
        cursor.execute(
            "UPDATE tareas SET estado='realizada', realizado_por=?, "
            "pendiente_confirmacion=0, contador_mes=contador_mes+1 WHERE id=?",
            (realizado_por, tarea_id)
        )
        conn.commit()
        conn.close()
        flash("✅ Tarea marcada como realizada.")

    # Sumar puntos al que hizo la tarea
    from datetime import date as _date
    _conn = conectar()
    _cur  = _conn.cursor()
    _cur.execute('SELECT id FROM usuarios WHERE nombre=? AND familia_id=?',
                 (realizado_por, familia_id))
    _row = _cur.fetchone()
    _conn.close()
    if _row:
        puntos = get_puntos_tarea(familia_id, tarea_id)
        sumar_puntos(_row['id'], familia_id,
                     tarea_dict.get('prioridad', 'media'), _date.today().isoformat(),
                     puntos_override=puntos)


@tareas_bp.route('/config_puntos', methods=['GET', 'POST'])
def config_puntos():
    usuario = session.get('usuario_logueado')
    if not usuario or not usuario['es_admin']:
        flash("Solo admins pueden configurar puntos.")
        return redirect('/tareas')

    familia_id = usuario['familia_id']
    conn   = db_conectar()
    cursor = conn.cursor()

    if request.method == 'POST':
        # Guardar config global (tarea_id=NULL)
        puntos_global = int(request.form.get('puntos_global', 10))
        multi_global  = float(request.form.get('multi_global', 1.0))
        cursor.execute('''
            INSERT INTO ranking_config (familia_id, tarea_id, puntos_base, multiplicador)
            VALUES (?, NULL, ?, ?)
            ON CONFLICT(familia_id, tarea_id)
            DO UPDATE SET puntos_base=excluded.puntos_base, multiplicador=excluded.multiplicador
        ''', (familia_id, puntos_global, multi_global))

        # Guardar config por tarea
        cursor.execute('SELECT id FROM tareas WHERE familia_id=?', (familia_id,))
        tarea_ids = [r['id'] for r in cursor.fetchall()]
        for tid in tarea_ids:
            pb  = request.form.get(f'puntos_{tid}')
            mul = request.form.get(f'multi_{tid}')
            if pb:
                cursor.execute('''
                    INSERT INTO ranking_config (familia_id, tarea_id, puntos_base, multiplicador)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(familia_id, tarea_id)
                    DO UPDATE SET puntos_base=excluded.puntos_base, multiplicador=excluded.multiplicador
                ''', (familia_id, tid, int(pb), float(mul or 1.0)))
        conn.commit()
        conn.close()
        flash("✅ Configuración de puntos guardada.")
        return redirect('/tareas/config_puntos')

    # GET
    cursor.execute('SELECT * FROM tareas WHERE familia_id=? ORDER BY titulo', (familia_id,))
    tareas = [dict(r) for r in cursor.fetchall()]

    # Cargar config actual por tarea
    config_map = {}
    cursor.execute('SELECT * FROM ranking_config WHERE familia_id=?', (familia_id,))
    for row in cursor.fetchall():
        key = row['tarea_id'] if row['tarea_id'] is not None else 'global'
        config_map[key] = dict(row)
    conn.close()

    cfg_global = config_map.get('global', {'puntos_base': 10, 'multiplicador': 1.0})

    return render_template('config_puntos.html',
        usuario_logueado=usuario,
        tareas=tareas,
        config_map=config_map,
        cfg_global=cfg_global,
    )


@tareas_bp.route('/ceder_turno/<int:tarea_base_id>', methods=['POST'])
def ceder_turno(tarea_base_id):
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    familia_id = usuario['familia_id']
    rot = obtener_rotacion(tarea_base_id, familia_id)
    if not rot:
        flash("No hay rotación para esta tarea.")
        return redirect('/tareas')
    ids      = [x for x in rot['orden'].split(',') if x]
    uid_str  = str(usuario['id'])
    id_turno = ids[rot['turno_actual'] % len(ids)] if ids else None
    if id_turno != uid_str:
        flash("No es tu turno actual, no podés cederlo.")
        return redirect('/tareas')
    avanzar_turno(tarea_base_id, familia_id)
    flash("↩️ Cediste tu turno al siguiente integrante.")
    return redirect('/tareas')


@tareas_bp.route('/editar/<int:id>', methods=['GET', 'POST'])
def editar_tarea(id):
    usuario = session.get('usuario_logueado')
    if not usuario or not usuario['es_admin']:
        flash("Solo administradores pueden editar tareas.")
        return redirect('/tareas')
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM tareas WHERE id=?", (id,))
    tarea = cursor.fetchone()
    conn.close()
    if not tarea:
        flash("Tarea no encontrada.")
        return redirect('/tareas')
    familia_id = usuario['familia_id']
    if request.method == 'POST':
        descripcion = request.form.get('descripcion', '').strip()
        fecha       = request.form.get('fecha', '')
        hora        = request.form.get('hora', '')
        prioridad   = request.form.get('prioridad', 'media')
        notas       = request.form.get('notas', '')
        req_conf    = 1 if request.form.get('requiere_confirmacion') == 'on' else 0
        asignados   = ','.join(request.form.getlist('asignados'))
        conn   = conectar()
        cursor = conn.cursor()
        cursor.execute('''
            UPDATE tareas SET descripcion=?, titulo=?, fecha=?, hora=?, prioridad=?,
            notas=?, requiere_confirmacion=?, asignados=? WHERE id=?
        ''', (descripcion, descripcion, fecha, hora, prioridad, notas, req_conf, asignados, id))
        conn.commit()
        conn.close()
        flash("✅ Tarea actualizada.")
        return redirect('/tareas')
    tarea_dict = dict(tarea)
    tarea_dict['asignados_lista'] = [x.strip() for x in str(tarea_dict.get('asignados', '')).split(',') if x.strip()]
    usuarios = obtener_usuarios_familia(familia_id)
    return render_template("editar_tarea.html", tarea=tarea_dict, usuarios=usuarios, usuario_logueado=usuario)




@tareas_bp.route('/completar_admin/<int:id>', methods=['POST'])
def completar_tarea_admin(id):
    """Admin completa una tarea (no rotativa) con confirmación por PIN o registra como pendiente para otro admin."""
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')

    pin_admin = request.form.get('pin_admin', '').strip()
    realizado_por = request.form.get('realizado_por', usuario['nombre'])

    conn = conectar()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM tareas WHERE id=?", (id,))
    tarea = cursor.fetchone()
    conn.close()

    if not tarea:
        flash("Tarea no encontrada.")
        return redirect('/tareas')

    tarea_dict = dict(tarea)

    if not pin_admin:
        flash("⚠️ Se requiere la clave de admin para certificar la tarea.")
        return redirect('/tareas')

    # Verificar PIN: buscar admin de la familia que tenga esa clave
    from werkzeug.security import check_password_hash
    conn2 = conectar()
    cur2 = conn2.cursor()
    cur2.execute("SELECT id, clave FROM usuarios WHERE familia_id=? AND es_admin=1 AND activo=1",
                 (tarea_dict['familia_id'],))
    admins = cur2.fetchall()
    conn2.close()

    admin_verificado = False
    for adm in admins:
        try:
            if check_password_hash(adm['clave'], pin_admin):
                admin_verificado = True
                break
        except Exception:
            if adm['clave'] == pin_admin:
                admin_verificado = True
                break

    if not admin_verificado:
        flash("❌ Clave incorrecta. La tarea no fue certificada.")
        return redirect('/tareas')

    _completar_directa(id, tarea_dict, realizado_por, usuario)
    flash(f"✅ Tarea certificada por admin. Realizada por {realizado_por}.")
    return redirect('/tareas')


@tareas_bp.route('/registrar_admin/<int:id>', methods=['POST'])
def registrar_tarea_admin_libre(id):
    """Admin registra una tarea puntual que no está en lista (solo suma puntos, no afecta la lista)."""
    usuario = session.get('usuario_logueado')
    if not usuario or not usuario['es_admin']:
        flash("Solo administradores.")
        return redirect('/tareas')

    realizado_por = request.form.get('realizado_por', usuario['nombre'])
    descripcion   = request.form.get('descripcion_libre', '').strip()
    pin_admin     = request.form.get('pin_confirm', '').strip()

    if not descripcion:
        flash("Ingresá una descripción de la tarea realizada.")
        return redirect('/tareas')

    familia_id = usuario['familia_id']

    # Si hay otro admin, crear pendiente de confirmación; sino registrar directo
    from werkzeug.security import check_password_hash
    conn = conectar()
    cur  = conn.cursor()
    cur.execute("SELECT COUNT(*) as c FROM usuarios WHERE familia_id=? AND es_admin=1 AND activo=1",
                (familia_id,))
    cant_admins = cur.fetchone()['c']
    conn.close()

    if cant_admins >= 2 and not pin_admin:
        # Guardar como pendiente de confirmación por otro admin
        conn = conectar()
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO tareas_libres_admin (familia_id, descripcion, realizado_por, estado, creado)
            VALUES (?, ?, ?, 'pendiente', datetime('now'))
        """, (familia_id, descripcion, realizado_por))
        conn.commit()
        conn.close()
        flash(f"📋 Tarea libre registrada. Queda pendiente de confirmación por otro admin.")
        return redirect('/tareas')

    # Sin segundo admin o con PIN: sumar puntos directo
    if cant_admins >= 2 and pin_admin:
        conn2 = conectar()
        cur2  = conn2.cursor()
        cur2.execute("SELECT id, clave FROM usuarios WHERE familia_id=? AND es_admin=1 AND activo=1 AND nombre != ?",
                     (familia_id, usuario['nombre']))
        otros_admins = cur2.fetchall()
        conn2.close()
        ok = False
        for adm in otros_admins:
            try:
                if check_password_hash(adm['clave'], pin_admin):
                    ok = True; break
            except Exception:
                if adm['clave'] == pin_admin:
                    ok = True; break
        if not ok:
            flash("❌ PIN incorrecto.")
            return redirect('/tareas')

    # Sumar puntos
    from datetime import date as _date
    from modulos.ranking.helpers import sumar_puntos
    conn3 = conectar()
    cur3  = conn3.cursor()
    cur3.execute("SELECT id FROM usuarios WHERE nombre=? AND familia_id=?", (realizado_por, familia_id))
    row = cur3.fetchone()
    conn3.close()
    if row:
        sumar_puntos(row['id'], familia_id, 'media', _date.today().isoformat())
        flash(f"✅ Puntos registrados para {realizado_por} por: {descripcion}")
    else:
        flash("Usuario no encontrado.")
    return redirect('/tareas')


@tareas_bp.route('/confirmar_libre/<int:id>', methods=['POST'])
def confirmar_tarea_libre(id):
    """Admin confirma una tarea libre registrada por otro admin."""
    usuario = session.get('usuario_logueado')
    if not usuario or not usuario['es_admin']:
        return redirect('/tareas')

    conn = conectar()
    cur  = conn.cursor()
    try:
        cur.execute("SELECT * FROM tareas_libres_admin WHERE id=? AND estado='pendiente'", (id,))
        tarea_libre = cur.fetchone()
        if not tarea_libre:
            conn.close()
            flash("No encontrada.")
            return redirect('/tareas')
        tarea_libre = dict(tarea_libre)
        cur.execute("UPDATE tareas_libres_admin SET estado='confirmada' WHERE id=?", (id,))
        conn.commit()
    except Exception:
        conn.close()
        flash("Error.")
        return redirect('/tareas')
    conn.close()

    # Sumar puntos
    from datetime import date as _date
    from modulos.ranking.helpers import sumar_puntos
    familia_id = tarea_libre['familia_id']
    conn4 = conectar()
    cur4  = conn4.cursor()
    cur4.execute("SELECT id FROM usuarios WHERE nombre=? AND familia_id=?",
                 (tarea_libre['realizado_por'], familia_id))
    row = cur4.fetchone()
    conn4.close()
    if row:
        sumar_puntos(row['id'], familia_id, 'media', _date.today().isoformat())
    flash(f"✅ Confirmado: {tarea_libre['descripcion']} por {tarea_libre['realizado_por']}.")
    return redirect('/tareas')

@tareas_bp.route('/eliminar/<int:id>', methods=['POST'])
def eliminar_tarea(id):
    usuario = session.get('usuario_logueado')
    if not usuario or not usuario['es_admin']:
        flash("Solo administradores pueden eliminar tareas.")
        return redirect('/tareas')
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM tareas WHERE id=?", (id,))
    conn.commit()
    conn.close()
    flash("🗑️ Tarea eliminada.")
    return redirect('/tareas')