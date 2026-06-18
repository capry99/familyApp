from flask import Blueprint, render_template, request, redirect, session, make_response, flash, jsonify
from datetime import datetime, date
import calendar
from db import conectar, get_config_cobro, get_presupuesto_rubros
from modulos.finanzas.helpers import (calcular_disponible_diario,
                                       calcular_presupuesto_vs_real,
                                       calcular_resumen_anual)
from io import BytesIO
import openpyxl
from openpyxl.styles import Font

finanzas_bp = Blueprint('finanzas', __name__, template_folder='../../templates/finanzas')


def _servicios(familia_id):
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS servicios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nombre TEXT NOT NULL, monto REAL NOT NULL,
            dia_vencimiento INTEGER DEFAULT 1, activo INTEGER DEFAULT 1,
            cuotas_total INTEGER, cuotas_pagas INTEGER DEFAULT 0,
            familia_id INTEGER)
    """)
    cursor.execute("""
        SELECT id, nombre, monto, dia_vencimiento, activo,
               COALESCE(cuotas_total,0) as cuotas_total,
               COALESCE(cuotas_pagas,0) as cuotas_pagas
        FROM servicios WHERE familia_id=? AND activo=1
        ORDER BY dia_vencimiento ASC
    """, (familia_id,))
    rows = cursor.fetchall()
    conn.close()
    hoy = date.today()
    servicios = []
    for r in rows:
        r = dict(r)
        dia_vcto = int(r['dia_vencimiento'])
        ct, cp   = int(r['cuotas_total']), int(r['cuotas_pagas'])
        try:
            prox = date(hoy.year, hoy.month, dia_vcto)
            if prox < hoy:
                m = hoy.month % 12 + 1
                y = hoy.year + (1 if hoy.month == 12 else 0)
                prox = date(y, m, dia_vcto)
            dias_r = (prox - hoy).days
        except Exception:
            prox = None; dias_r = None
        estado = "al_dia"
        if dias_r is not None:
            if dias_r <= 0: estado = "vencido"
            elif dias_r <= 5: estado = "proximo"
        cuotas_restantes = max(0, ct - cp) if ct > 0 else None
        servicios.append({
            'id': r['id'], 'nombre': r['nombre'], 'monto': r['monto'],
            'dia_vencimiento': dia_vcto, 'prox': prox,
            'dias_restantes': dias_r, 'estado': estado,
            'cuotas_total': ct, 'cuotas_pagas': cp,
            'cuotas_restantes': cuotas_restantes, 'tiene_cuotas': ct > 0,
        })
    return servicios



def _etapa_por_edad(edad):
    if edad < 13:   return 'infantil'
    elif edad < 16: return 'preadolescente'
    else:           return 'adolescente'

def get_datos_familia(familia_id, query, params=()):
    conn = conectar()
    try:
        cursor = conn.cursor()
        cursor.execute(query, params)
        return [dict(row) for row in cursor.fetchall()]
    finally:
        conn.close()

# Ejemplo de optimización en la ruta 'ver_finanzas'
@finanzas_bp.route('/')
def ver_finanzas():
    usuario = session.get('usuario_logueado')
    if not usuario: return redirect('/usuarios')
    
    # Lógica de acceso simplificada
    es_admin = usuario.get('es_admin', False)
    if not es_admin:
        perfil = usuario.get('perfil', '')
        if not (perfil == 'todos' or 'finanzas' in perfil.split(',')):
            return redirect('/finanzas/menor')

    # Calcular edad del usuario para decidir qué vista mostrar
    conn_e = conectar(); cur_e = conn_e.cursor()
    cur_e.execute("SELECT nacimiento FROM usuarios WHERE id=?", (usuario['id'],))
    row_e = cur_e.fetchone()
    conn_e.close()
    edad = None
    if row_e and row_e['nacimiento']:
        try:
            fn  = date.fromisoformat(str(row_e['nacimiento']))
            hd  = date.today()
            edad = hd.year - fn.year - ((hd.month, hd.day) < (fn.month, fn.day))
        except Exception:
            pass

    # Menores de 18 que no son admin → vista educativa por etapas
    if not es_admin and edad is not None and edad < 18:
        return redirect(f'/finanzas/menor?etapa={_etapa_por_edad(edad)}')

    # No-admin adulto: solo puede ver su scope individual
    solo_individual_forzado = not es_admin

    hoy        = date.today()
    # Navegación mes
    mes_param  = request.args.get('mes', hoy.month, type=int)
    anio_param = request.args.get('anio', hoy.year, type=int)
    # Clampear al futuro
    if date(anio_param, mes_param, 1) > date(hoy.year, hoy.month, 1):
        mes_param, anio_param = hoy.month, hoy.year

    mes_clave   = f"{anio_param}-{mes_param:02d}"
    mes_actual  = datetime(anio_param, mes_param, 1).strftime('%B %Y').capitalize()
    familia_id  = usuario['familia_id']

    # Mes anterior / siguiente
    from datetime import timedelta
    d_ant = date(anio_param, mes_param, 1) - timedelta(days=1)
    d_sig = date(anio_param, mes_param, calendar.monthrange(anio_param, mes_param)[1]) + timedelta(days=1)
    es_mes_actual = (mes_param == hoy.month and anio_param == hoy.year)

    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT id, fecha, descripcion, monto, tipo,
               COALESCE(categoria,'') as categoria,
               COALESCE(responsable,'') as responsable,
               COALESCE(scope,'familiar') as scope, usuario_id
        FROM finanzas
        WHERE familia_id=? AND strftime('%Y-%m', fecha)=?
          AND (scope='familiar' OR scope IS NULL OR scope='')
        ORDER BY fecha ASC
    """, (familia_id, mes_clave))
    mov_familiar = [dict(r) for r in cursor.fetchall()]

    cursor.execute("""
        SELECT id, fecha, descripcion, monto, tipo,
               COALESCE(categoria,'') as categoria,
               COALESCE(responsable,'') as responsable,
               scope, usuario_id
        FROM finanzas
        WHERE familia_id=? AND strftime('%Y-%m', fecha)=?
          AND scope='individual' AND usuario_id=?
        ORDER BY fecha ASC
    """, (familia_id, mes_clave, usuario['id']))
    mov_individual = [dict(r) for r in cursor.fetchall()]
    conn.close()

    def totales(movs):
        ing = sum(m['monto'] for m in movs if m['tipo'] == 'ingreso')
        eg  = sum(m['monto'] for m in movs if m['tipo'] == 'egreso')
        return ing, eg

    ing_fam, eg_fam    = totales(mov_familiar)
    ing_ind, eg_ind    = totales(mov_individual)
    balance_fam = ing_fam - eg_fam
    balance_ind = ing_ind - eg_ind

    # Disponible diario mejorado
    disponible_info = calcular_disponible_diario(familia_id)

    # Presupuesto vs real
    presupuesto = calcular_presupuesto_vs_real(familia_id, mes_clave)

    # Meses con movimientos (para el dropdown)
    conn2   = conectar()
    cur2    = conn2.cursor()
    cur2.execute('''
        SELECT DISTINCT strftime('%Y-%m', fecha) as ym FROM finanzas
        WHERE familia_id=? ORDER BY ym DESC LIMIT 12
    ''', (familia_id,))
    meses_disponibles = [r['ym'] for r in cur2.fetchall()]
    conn2.close()

    servicios = _servicios(familia_id)

    # Metas de ahorro
    conn_ah = conectar(); cur_ah = conn_ah.cursor()
    try:
        cur_ah.execute('''CREATE TABLE IF NOT EXISTS ahorro_metas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            familia_id INTEGER, nombre TEXT,
            monto_objetivo REAL DEFAULT 0, monto_actual REAL DEFAULT 0,
            color TEXT DEFAULT '#0d9488', activo INTEGER DEFAULT 1,
            creado TEXT DEFAULT (datetime('now')))
        ''')
        cur_ah.execute('SELECT * FROM ahorro_metas WHERE familia_id=? AND activo=1 ORDER BY creado DESC',
                       (familia_id,))
        ahorro_metas = [dict(r) for r in cur_ah.fetchall()]
    except Exception:
        ahorro_metas = []
    conn_ah.commit(); conn_ah.close()

    # Determinar modo según parentesco del usuario
    parentesco = usuario.get('parentesco', '').lower()
    es_individual = parentesco == 'individual'

    # Contar miembros activos de la familia
    conn3 = conectar()
    cur3  = conn3.cursor()
    cur3.execute('SELECT COUNT(*) FROM usuarios WHERE familia_id=? AND activo=1', (familia_id,))
    total_miembros = cur3.fetchone()[0]
    conn3.close()
    # solo_individual: usuario único SIN familia, O usuario no-admin (solo ve lo suyo)
    solo_individual = (es_individual and total_miembros == 1) or solo_individual_forzado

    return render_template("finanzas.html",
        usuario_logueado=usuario,
        mes_actual=mes_actual, mes_clave=mes_clave,
        mes_param=mes_param, anio_param=anio_param,
        mes_anterior_d=d_ant, mes_siguiente_d=d_sig,
        es_mes_actual=es_mes_actual,
        meses_disponibles=meses_disponibles,
        mov_familiar=mov_familiar, mov_individual=mov_individual,
        ing_fam=ing_fam, eg_fam=eg_fam, balance_fam=balance_fam,
        ing_ind=ing_ind, eg_ind=eg_ind, balance_ind=balance_ind,
        disponible_info=disponible_info,
        presupuesto=presupuesto,
        servicios=servicios,
        ahorro_metas=ahorro_metas,
        es_individual=es_individual,
        solo_individual=solo_individual,
    )

@finanzas_bp.route('/fecha_rapida', methods=['POST'])
def fecha_rapida():
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')

    # Acepta tanto 'nueva_fecha' (form del template) como 'proximo_cobro' (fallback)
    nueva_fecha = (request.form.get('nueva_fecha') or request.form.get('proximo_cobro') or '').strip()

    if not nueva_fecha:
        flash('Ingresá una fecha válida.')
        return redirect('/finanzas/')

    familia_id = usuario['familia_id']
    conn   = conectar()
    cursor = conn.cursor()

    # Garantizar tabla config_familia (compatible con DBs viejas)
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS config_familia (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            familia_id INTEGER, clave TEXT, valor TEXT,
            UNIQUE(familia_id, clave))
    ''')

    # 1. Si hay configuracion_cobro para esta familia → actualizar proximo_pago
    cursor.execute(
        'SELECT id FROM configuracion_cobro WHERE familia_id=? AND activo=1 ORDER BY dia_cobro ASC LIMIT 1',
        (familia_id,)
    )
    row = cursor.fetchone()
    if row:
        cursor.execute(
            'UPDATE configuracion_cobro SET proximo_pago=? WHERE id=?',
            (nueva_fecha, row['id'])
        )
    else:
        # 2. Sin configuracion_cobro → guardar en config_familia
        cursor.execute(
            'INSERT INTO config_familia (familia_id, clave, valor) VALUES (?,?,?) '
            'ON CONFLICT(familia_id, clave) DO UPDATE SET valor=excluded.valor',
            (familia_id, 'proximo_cobro', nueva_fecha)
        )

    conn.commit()
    conn.close()
    flash(f'✅ Próximo cobro actualizado: {nueva_fecha}')
    return redirect('/finanzas/')

@finanzas_bp.route('/config_cobro', methods=['GET', 'POST'])
def config_cobro():
    usuario = session.get('usuario_logueado')
    if not usuario or not usuario['es_admin']:
        flash("Solo admins.")
        return redirect('/finanzas')

    familia_id = usuario['familia_id']
    conn   = conectar()
    cursor = conn.cursor()

    if request.method == 'POST':
        accion = request.form.get('accion')
        if accion == 'agregar':
            tipo_ingreso  = request.form.get('tipo_ingreso', 'mensual')
            proximo_pago  = request.form.get('proximo_pago', '') or None
            dia_cobro     = int(request.form.get('dia_cobro', 1) or 1)
            cursor.execute('''
                INSERT INTO configuracion_cobro
                  (familia_id, usuario_id, descripcion, monto, dia_cobro,
                   monto_ahorro_mensual, activo, tipo_ingreso, proximo_pago)
                VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)
            ''', (familia_id,
                  request.form.get('usuario_id') or None,
                  request.form.get('descripcion', ''),
                  float(request.form.get('monto', 0) or 0),
                  dia_cobro,
                  float(request.form.get('monto_ahorro', 0) or 0),
                  tipo_ingreso,
                  proximo_pago))
            conn.commit()
            flash("✅ Ingreso agregado.")
        elif accion == 'editar':
            cid          = request.form.get('id')
            tipo_ingreso = request.form.get('tipo_ingreso', 'mensual')
            proximo_pago = request.form.get('proximo_pago', '') or None
            dia_cobro    = int(request.form.get('dia_cobro', 1) or 1)
            cursor.execute('''
                UPDATE configuracion_cobro
                SET descripcion=?, monto=?, dia_cobro=?, monto_ahorro_mensual=?,
                    tipo_ingreso=?, proximo_pago=?
                WHERE id=? AND familia_id=?
            ''', (request.form.get('descripcion', ''),
                  float(request.form.get('monto', 0) or 0),
                  dia_cobro,
                  float(request.form.get('monto_ahorro', 0) or 0),
                  tipo_ingreso, proximo_pago, cid, familia_id))
            conn.commit()
            flash("✅ Ingreso actualizado.")
        elif accion == 'eliminar':
            cid = request.form.get('id')
            cursor.execute('DELETE FROM configuracion_cobro WHERE id=? AND familia_id=?',
                           (cid, familia_id))
            conn.commit()
            flash("🗑️ Eliminado.")
        conn.close()
        return redirect('/finanzas/config_cobro')

    configs  = get_config_cobro(familia_id)
    cursor.execute('SELECT id, nombre FROM usuarios WHERE familia_id=? AND activo=1',
                   (familia_id,))
    miembros = [dict(r) for r in cursor.fetchall()]
    conn.close()

    # Preview próximo cobro para cada config
    from modulos.finanzas.helpers import _proximo_cobro
    hoy = date.today()
    for c in configs:
        fc = _proximo_cobro(c)
        c['proximo_cobro_fecha'] = fc.isoformat()
        c['dias_hasta'] = (fc - hoy).days

    return render_template('config_cobro.html',
        usuario_logueado=usuario,
        configs=configs,
        miembros=miembros,
    )


@finanzas_bp.route('/presupuesto', methods=['GET', 'POST'])
def presupuesto_rubros():
    usuario = session.get('usuario_logueado')
    if not usuario or not usuario['es_admin']:
        flash("Solo admins.")
        return redirect('/finanzas')

    familia_id = usuario['familia_id']
    conn   = conectar()
    cursor = conn.cursor()

    if request.method == 'POST':
        accion = request.form.get('accion')
        if accion == 'agregar':
            cursor.execute('''
                INSERT INTO presupuesto_rubros (familia_id, nombre, color, porcentaje_objetivo, activo)
                VALUES (?, ?, ?, ?, 1)
            ''', (familia_id,
                  request.form.get('nombre', ''),
                  request.form.get('color', '#2E86AB'),
                  float(request.form.get('porcentaje', 0) or 0)))
            conn.commit()
            flash("✅ Rubro agregado.")
        elif accion == 'editar':
            rid = request.form.get('id')
            cursor.execute('''
                UPDATE presupuesto_rubros
                SET nombre=?, color=?, porcentaje_objetivo=?
                WHERE id=? AND familia_id=?
            ''', (request.form.get('nombre'),
                  request.form.get('color', '#2E86AB'),
                  float(request.form.get('porcentaje', 0) or 0),
                  rid, familia_id))
            conn.commit()
            flash("✅ Rubro actualizado.")
        elif accion == 'eliminar':
            rid = request.form.get('id')
            cursor.execute('UPDATE presupuesto_rubros SET activo=0 WHERE id=? AND familia_id=?',
                           (rid, familia_id))
            conn.commit()
            flash("🗑️ Rubro desactivado.")
        conn.close()
        return redirect('/finanzas/presupuesto')

    rubros = get_presupuesto_rubros(familia_id)
    conn.close()
    total_pct = sum(r.get('porcentaje_objetivo', 0) or 0 for r in rubros)
    return render_template('presupuesto.html',
        usuario_logueado=usuario,
        rubros=rubros,
        total_pct=total_pct,
    )


@finanzas_bp.route('/anual')
def anual():
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    perfil = usuario.get('perfil', '')
    if perfil != 'todos' and 'finanzas' not in perfil.split(','):
        return "Acceso denegado", 403

    anio       = request.args.get('anio', date.today().year, type=int)
    familia_id = usuario['familia_id']
    meses      = calcular_resumen_anual(familia_id, anio)
    rubros     = get_presupuesto_rubros(familia_id)

    return render_template('anual.html',
        usuario_logueado=usuario,
        anio=anio,
        meses=meses,
        rubros=rubros,
        anio_ant=anio - 1,
        anio_sig=anio + 1,
        anio_actual=date.today().year,
    )


@finanzas_bp.route('/registrar', methods=['POST'])
def registrar_movimiento():
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    d           = request.form
    fecha       = d.get('fecha', date.today().isoformat())
    descripcion = d.get('descripcion', '').strip()
    monto       = float(d.get('monto', 0) or 0)
    tipo        = d.get('tipo', 'egreso')
    categoria   = d.get('categoria', '')
    scope       = d.get('scope', 'familiar')
    es_cuota    = d.get('es_cuota') == '1'
    cuotas_total = int(d.get('cuotas_total', 0) or 0)
    dia_vcto    = int(d.get('dia_vencimiento', 1) or 1)
    familia_id  = usuario['familia_id']
    if not descripcion or not monto:
        flash("Completá descripción y monto.")
        return redirect('/finanzas')
    conn   = conectar()
    cursor = conn.cursor()
    if es_cuota and cuotas_total > 0:
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS servicios (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nombre TEXT NOT NULL, monto REAL NOT NULL,
                dia_vencimiento INTEGER DEFAULT 1, activo INTEGER DEFAULT 1,
                cuotas_total INTEGER DEFAULT 0, cuotas_pagas INTEGER DEFAULT 0,
                familia_id INTEGER)
        """)
        cursor.execute("""
            INSERT INTO servicios (nombre, monto, dia_vencimiento, familia_id, activo, cuotas_total, cuotas_pagas)
            VALUES (?, ?, ?, ?, 1, ?, 0)
        """, (descripcion, monto, dia_vcto, familia_id, cuotas_total))
        conn.commit(); conn.close()
        flash(f"✅ '{descripcion}' agregado con {cuotas_total} cuotas de ${monto:.2f}.")
    else:
        cursor.execute("""
            INSERT INTO finanzas (fecha, descripcion, monto, tipo, categoria,
                                  responsable, familia_id, scope, usuario_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (fecha, descripcion, monto, tipo, categoria,
              usuario['nombre'], familia_id, scope, usuario['id']))
        conn.commit(); conn.close()
        flash("✅ Movimiento registrado.")
    return redirect('/finanzas')


@finanzas_bp.route('/eliminar/<int:id>', methods=['POST'])
def eliminar_movimiento(id):
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute("SELECT usuario_id, scope FROM finanzas WHERE id=?", (id,))
    row = cursor.fetchone()
    if row:
        puede = usuario['es_admin'] or (row['scope'] == 'individual' and row['usuario_id'] == usuario['id'])
        if puede:
            cursor.execute("DELETE FROM finanzas WHERE id=?", (id,))
            conn.commit()
            flash("🗑️ Eliminado.")
        else:
            flash("Sin permiso.")
    conn.close()
    return redirect('/finanzas')


@finanzas_bp.route('/servicios/pagar/<int:sid>', methods=['POST'])
def pagar_servicio(sid):
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM servicios WHERE id=? AND familia_id=?", (sid, usuario['familia_id']))
    serv = cursor.fetchone()
    if not serv:
        conn.close(); flash("Servicio no encontrado."); return redirect('/finanzas')
    serv = dict(serv)
    hoy  = date.today().isoformat()
    ct   = int(serv.get('cuotas_total') or 0)
    cp   = int(serv.get('cuotas_pagas') or 0)
    desc = f"Pago cuota {cp+1}/{ct}: {serv['nombre']}" if ct > 0 else f"Pago servicio: {serv['nombre']}"
    cursor.execute("""
        INSERT INTO finanzas (fecha, descripcion, monto, tipo, categoria, responsable, familia_id, scope, usuario_id)
        VALUES (?, ?, ?, 'egreso', 'servicio', ?, ?, 'familiar', ?)
    """, (hoy, desc, serv['monto'], usuario['nombre'], usuario['familia_id'], usuario['id']))
    if ct > 0:
        nuevas = cp + 1
        cursor.execute("UPDATE servicios SET cuotas_pagas=? WHERE id=?", (nuevas, sid))
        if nuevas >= ct:
            cursor.execute("UPDATE servicios SET activo=0 WHERE id=?", (sid,))
            flash(f"✅ ¡Última cuota de '{serv['nombre']}' pagada!")
        else:
            flash(f"✅ Cuota {nuevas}/{ct} — quedan {ct-nuevas}.")
    else:
        flash(f"✅ '{serv['nombre']}' pagado.")
    conn.commit(); conn.close()
    return redirect('/finanzas')


@finanzas_bp.route('/servicios/editar/<int:sid>', methods=['POST'])
def editar_servicio(sid):
    usuario = session.get('usuario_logueado')
    if not usuario or not usuario['es_admin']:
        return "Acceso denegado", 403
    d = request.form
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute("""
        UPDATE servicios SET nombre=?, monto=?, dia_vencimiento=?, cuotas_total=?, cuotas_pagas=?
        WHERE id=? AND familia_id=?
    """, (d.get('nombre'), float(d.get('monto',0)), int(d.get('dia_vencimiento',1)),
          int(d.get('cuotas_total') or 0), int(d.get('cuotas_pagas',0)), sid, usuario['familia_id']))
    conn.commit(); conn.close()
    flash("✅ Servicio actualizado.")
    return redirect('/finanzas')


@finanzas_bp.route('/servicios/eliminar/<int:sid>', methods=['POST'])
def eliminar_servicio(sid):
    usuario = session.get('usuario_logueado')
    if not usuario or not usuario['es_admin']:
        return "Acceso denegado", 403
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM servicios WHERE id=? AND familia_id=?", (sid, usuario['familia_id']))
    conn.commit(); conn.close()
    flash("Servicio eliminado.")
    return redirect('/finanzas')


@finanzas_bp.route('/exportar_excel')
def exportar_excel():
    usuario = session.get('usuario_logueado')
    if not usuario or not usuario['es_admin']:
        return "Acceso denegado", 403
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute(
        'SELECT fecha, descripcion, monto, tipo, categoria, responsable, scope '
        'FROM finanzas WHERE familia_id=? ORDER BY fecha', (usuario['familia_id'],))
    datos = cursor.fetchall()
    conn.close()
    libro = openpyxl.Workbook()
    hoja  = libro.active; hoja.title = "Historial"
    hoja.append(["Fecha","Descripción","Monto","Tipo","Categoría","Responsable","Scope"])
    for c in hoja[1]: c.font = Font(bold=True)
    for fila in datos: hoja.append(list(fila))
    buf = BytesIO(); libro.save(buf); buf.seek(0)
    resp = make_response(buf.read())
    resp.headers['Content-Disposition'] = 'attachment; filename=finanzas.xlsx'
    resp.headers['Content-Type'] = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    return resp


@finanzas_bp.route('/ahorro/agregar', methods=['POST'])
def agregar_ahorro():
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    familia_id = usuario['familia_id']
    nombre     = request.form.get('nombre','').strip()
    objetivo   = float(request.form.get('monto_objetivo', 0) or 0)
    color      = request.form.get('color', '#0d9488')
    if not nombre or objetivo <= 0:
        flash("Completá nombre y monto objetivo.")
        return redirect('/finanzas')
    conn = conectar(); cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS ahorro_metas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            familia_id INTEGER, nombre TEXT,
            monto_objetivo REAL DEFAULT 0,
            monto_actual REAL DEFAULT 0,
            color TEXT DEFAULT '#0d9488',
            activo INTEGER DEFAULT 1,
            creado TEXT DEFAULT (datetime('now')))
    ''')
    cursor.execute('''INSERT INTO ahorro_metas (familia_id, nombre, monto_objetivo, color)
        VALUES (?,?,?,?)''', (familia_id, nombre, objetivo, color))
    conn.commit(); conn.close()
    flash(f"✅ Meta de ahorro '{nombre}' creada.")
    return redirect('/finanzas')


@finanzas_bp.route('/ahorro/abonar/<int:mid>', methods=['POST'])
def abonar_ahorro(mid):
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    familia_id = usuario['familia_id']
    monto = float(request.form.get('monto', 0) or 0)
    if monto <= 0:
        flash("Monto inválido.")
        return redirect('/finanzas')
    conn = conectar(); cursor = conn.cursor()
    cursor.execute('SELECT * FROM ahorro_metas WHERE id=? AND familia_id=?', (mid, familia_id))
    meta = cursor.fetchone()
    if meta:
        nuevo = (meta['monto_actual'] or 0) + monto
        cursor.execute('UPDATE ahorro_metas SET monto_actual=? WHERE id=?', (nuevo, mid))
        conn.commit()
        flash(f"✅ ${monto:.2f} abonados al ahorro \'{meta['nombre']}\'.")
    conn.close()
    return redirect('/finanzas')


@finanzas_bp.route('/ahorro/eliminar/<int:mid>', methods=['POST'])
def eliminar_ahorro(mid):
    usuario = session.get('usuario_logueado')
    if not usuario or not usuario['es_admin']:
        return redirect('/finanzas')
    conn = conectar(); cursor = conn.cursor()
    cursor.execute('DELETE FROM ahorro_metas WHERE id=? AND familia_id=?',
                   (mid, usuario['familia_id']))
    conn.commit(); conn.close()
    flash("🗑️ Meta de ahorro eliminada.")
    return redirect('/finanzas')

@finanzas_bp.route('/menor')
def ver_finanzas_menor():
    """Vista educativa de finanzas para menores de 18, adaptada por etapa."""
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')

    # Calcular edad real desde DB — siempre, para no confiar en URL param
    conn = conectar(); cursor = conn.cursor()
    cursor.execute("SELECT nacimiento FROM usuarios WHERE id=?", (usuario['id'],))
    row = cursor.fetchone()
    edad = None
    if row and row['nacimiento']:
        try:
            fn  = date.fromisoformat(str(row['nacimiento']))
            hd  = date.today()
            edad = hd.year - fn.year - ((hd.month, hd.day) < (fn.month, fn.day))
        except Exception:
            pass

    # Determinar etapa por edad real (ignorar URL param para no manipular)
    if edad is not None:
        etapa = _etapa_por_edad(edad)
    else:
        etapa = request.args.get('etapa', 'infantil')

    familia_id = usuario['familia_id']
    usuario_id = usuario['id']
    mes_clave  = date.today().strftime('%Y-%m')

    # Movimientos personales del mes
    cursor.execute("""
        SELECT tipo, SUM(monto) as total FROM finanzas
        WHERE familia_id=? AND usuario_id=? AND strftime('%Y-%m', fecha)=?
        GROUP BY tipo
    """, (familia_id, usuario_id, mes_clave))
    totales = {r['tipo']: (r['total'] or 0) for r in cursor.fetchall()}
    ingresos_mes = totales.get('ingreso', 0)
    egresos_mes  = totales.get('egreso', 0)
    balance      = ingresos_mes - egresos_mes

    # Últimos 6 movimientos personales
    cursor.execute("""
        SELECT fecha, descripcion, monto, tipo, categoria
        FROM finanzas
        WHERE familia_id=? AND usuario_id=?
        ORDER BY fecha DESC LIMIT 6
    """, (familia_id, usuario_id))
    movimientos = [dict(r) for r in cursor.fetchall()]

    # Objetivos personales activos (para etapa preadolescente/adolescente)
    try:
        cursor.execute("""
            SELECT id, titulo, meta_valor, progreso, unidad, fecha_limite, icono, color
            FROM objetivos
            WHERE familia_id=? AND usuario_id=? AND estado='activo'
            ORDER BY fecha_limite ASC LIMIT 3
        """, (familia_id, usuario_id))
        mis_metas = [dict(r) for r in cursor.fetchall()]
        for m in mis_metas:
            if m['meta_valor'] and m['meta_valor'] > 0:
                m['pct'] = min(100, round((m['progreso'] or 0) / m['meta_valor'] * 100))
                m['falta'] = max(0, m['meta_valor'] - (m['progreso'] or 0))
                # Semanas para la fecha límite
                if m['fecha_limite']:
                    dias_r = (date.fromisoformat(m['fecha_limite']) - date.today()).days
                    m['dias_restantes'] = max(0, dias_r)
                    m['ahorro_semanal'] = round(m['falta'] / max(1, dias_r / 7), 2) if dias_r > 0 else m['falta']
                else:
                    m['dias_restantes'] = None; m['ahorro_semanal'] = None
            else:
                m['pct'] = 0; m['falta'] = 0; m['dias_restantes'] = None; m['ahorro_semanal'] = None
    except Exception:
        mis_metas = []

    # Alcancía: distribución guardada en perfil_visual (JSON simple)
    alcancia = {'ahorro': 0, 'gasto': 0, 'donacion': 0}
    try:
        import json
        cursor.execute("SELECT alcancia FROM perfil_visual WHERE usuario_id=?", (usuario_id,))
        r_alc = cursor.fetchone()
        if r_alc and r_alc['alcancia']:
            alcancia = json.loads(r_alc['alcancia'])
    except Exception:
        pass

    conn.close()

    return render_template('finanzas/finanzas_menor.html',
        usuario_logueado=usuario,
        etapa=etapa,
        edad=edad,
        balance=balance,
        ingresos_mes=ingresos_mes,
        egresos_mes=egresos_mes,
        movimientos=movimientos,
        mis_metas=mis_metas,
        alcancia=alcancia,
        hoy=date.today().isoformat(),
    )


@finanzas_bp.route('/menor/movimiento', methods=['POST'])
def registrar_movimiento_menor():
    """Registra ingreso o egreso personal para menores."""
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    f = request.form
    monto       = float(f.get('monto', 0) or 0)
    descripcion = f.get('descripcion', '').strip() or 'Sin descripción'
    tipo        = f.get('tipo', 'ingreso')
    categoria   = f.get('categoria', 'personal')
    if monto <= 0:
        flash("El monto debe ser mayor a 0.")
        return redirect('/finanzas/menor')
    conn = conectar(); cursor = conn.cursor()
    cursor.execute("""
        INSERT INTO finanzas (familia_id, usuario_id, fecha, descripcion, monto, tipo, categoria, scope)
        VALUES (?, ?, ?, ?, ?, ?, ?, 'individual')
    """, (usuario['familia_id'], usuario['id'], date.today().isoformat(),
          descripcion, monto, tipo, categoria))
    conn.commit(); conn.close()
    flash("✅ Movimiento registrado.")
    return redirect('/finanzas/menor')


@finanzas_bp.route('/menor/alcancia', methods=['POST'])
def guardar_alcancia():
    """Guarda la distribución de la alcancía para etapa infantil."""
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    import json
    ahorro   = float(request.form.get('ahorro', 0) or 0)
    gasto    = float(request.form.get('gasto', 0) or 0)
    donacion = float(request.form.get('donacion', 0) or 0)
    data = json.dumps({'ahorro': ahorro, 'gasto': gasto, 'donacion': donacion})
    conn = conectar(); cursor = conn.cursor()
    try:
        cursor.execute("ALTER TABLE perfil_visual ADD COLUMN alcancia TEXT DEFAULT ''")
    except Exception:
        pass
    cursor.execute("""
        INSERT INTO perfil_visual (usuario_id, alcancia) VALUES (?, ?)
        ON CONFLICT(usuario_id) DO UPDATE SET alcancia=excluded.alcancia
    """, (usuario['id'], data))
    conn.commit(); conn.close()
    flash("✅ Alcancía actualizada.")
    return redirect('/finanzas/menor')
