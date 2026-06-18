from flask import Blueprint, render_template, request, redirect, session, flash, jsonify
from modulos.bd import conectar
from datetime import date
import calendar as cal_mod
import os

cocina_bp = Blueprint('cocina', __name__, template_folder='../../templates/cocina')

UPLOAD_FOLDER = 'static/uploads/recetas'

# ──────────────────────────────────────────────────────────────
# HELPERS
# ──────────────────────────────────────────────────────────────

def _crear_tablas():
    conn = conectar()
    c = conn.cursor()
    c.executescript('''
        CREATE TABLE IF NOT EXISTS recetas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            familia_id INTEGER,
            nombre TEXT NOT NULL,
            descripcion TEXT,
            categoria TEXT DEFAULT 'cena',
            estacion TEXT DEFAULT 'todo',
            clima TEXT DEFAULT 'cualquiera',
            tiempo_prep INTEGER DEFAULT 30,
            dificultad TEXT DEFAULT 'media',
            raciones_base INTEGER DEFAULT 4,
            foto TEXT,
            favorita INTEGER DEFAULT 0,
            creado_por INTEGER,
            fecha TEXT DEFAULT (date('now'))
        );
        CREATE TABLE IF NOT EXISTS receta_ingredientes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            receta_id INTEGER,
            nombre TEXT NOT NULL,
            cantidad REAL DEFAULT 1,
            unidad TEXT DEFAULT 'unidad'
        );
        CREATE TABLE IF NOT EXISTS planificador_cocina (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            familia_id INTEGER,
            fecha TEXT NOT NULL,
            turno TEXT NOT NULL,
            receta_id INTEGER,
            comensales INTEGER DEFAULT 4
        );
        CREATE TABLE IF NOT EXISTS inventario_despensa (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            familia_id INTEGER,
            nombre TEXT NOT NULL,
            cantidad REAL DEFAULT 0,
            unidad TEXT DEFAULT 'unidad',
            cantidad_minima REAL DEFAULT 0,
            categoria TEXT DEFAULT 'general',
            presentacion_nombre TEXT DEFAULT '',
            presentacion_cantidad REAL DEFAULT 0,
            presentacion_unidad TEXT DEFAULT ''
        );
    ''')
    # Migración para bases existentes
    conn2 = conectar()
    c2 = conn2.cursor()
    for col, default in [('presentacion_nombre', "TEXT DEFAULT ''"), ('presentacion_cantidad', 'REAL DEFAULT 0'), ('presentacion_unidad', "TEXT DEFAULT ''")]:
        try:
            c2.execute(f'ALTER TABLE inventario_despensa ADD COLUMN {col} {default}')
        except Exception:
            pass
    conn2.commit()
    conn2.close()
    conn.commit()
    conn.close()


def _estacion_actual():
    m = date.today().month
    # Hemisferio sur (Argentina)
    if m in (12, 1, 2):   return 'verano'
    if m in (3, 4, 5):    return 'otonio'
    if m in (6, 7, 8):    return 'invierno'
    return 'primavera'


def _receta_ingredientes(receta_id):
    conn = conectar()
    c = conn.cursor()
    c.execute('SELECT * FROM receta_ingredientes WHERE receta_id=? ORDER BY id', (receta_id,))
    rows = [dict(r) for r in c.fetchall()]
    conn.close()
    return rows


def _inventario(familia_id):
    conn = conectar()
    c = conn.cursor()
    c.execute('SELECT * FROM inventario_despensa WHERE familia_id=? ORDER BY nombre', (familia_id,))
    rows = [dict(r) for r in c.fetchall()]
    conn.close()
    return {r['nombre'].lower().strip(): r for r in rows}


def _verificar_ingredientes(receta_id, familia_id, factor=1.0):
    """Devuelve (tengo_todo, faltantes). faltantes = lista de dicts."""
    ingredientes = _receta_ingredientes(receta_id)
    inv = _inventario(familia_id)
    faltantes = []
    for ing in ingredientes:
        clave = ing['nombre'].lower().strip()
        necesito = ing['cantidad'] * factor
        if clave in inv:
            item = inv[clave]
            cantidad_vacio = item.get('cantidad', 0) or 0
            pres_cant = item.get('presentacion_cantidad', 0) or 0
            
            # Si el ítem tiene presentación comercial (ej: 500g), calculamos el stock real neto
            if pres_cant > 0:
                disp = cantidad_vacio * pres_cant
            else:
                disp = cantidad_vacio
                
            if disp < necesito:
                faltantes.append({**ing, 'tengo': disp, 'necesito': necesito, 'falta': necesito - disp})
        else:
            faltantes.append({**ing, 'tengo': 0, 'necesito': necesito, 'falta': necesito})
    return (len(faltantes) == 0, faltantes)


# ──────────────────────────────────────────────────────────────
# VISTA PRINCIPAL — tabs: recetas / planificador / despensa
# ──────────────────────────────────────────────────────────────

@cocina_bp.route('/')
def ver_cocina():
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    _crear_tablas()
    familia_id = usuario['familia_id']
    tab = request.args.get('tab', 'recetas')

    # ── RECETAS ──────────────────────────────────────────────
    f_cat      = request.args.get('cat', '')
    f_estacion = request.args.get('estacion', '')
    f_clima    = request.args.get('clima', '')
    f_tiempo   = request.args.get('tiempo', '')
    f_fav      = request.args.get('fav', '')
    f_tengo    = request.args.get('tengo', '')

    conn = conectar()
    c = conn.cursor()
    q = 'SELECT * FROM recetas WHERE familia_id=?'
    params = [familia_id]
    if f_cat:      q += ' AND categoria=?';    params.append(f_cat)
    if f_estacion: q += ' AND (estacion=? OR estacion="todo")'; params.append(f_estacion)
    if f_clima:    q += ' AND (clima=? OR clima="cualquiera")'; params.append(f_clima)
    if f_tiempo:   q += ' AND tiempo_prep<=?'; params.append(int(f_tiempo))
    if f_fav:      q += ' AND favorita=1'
    q += ' ORDER BY favorita DESC, nombre ASC'
    c.execute(q, params)
    recetas = [dict(r) for r in c.fetchall()]

    # Filtro "tengo ingredientes"
    if f_tengo:
        inv = _inventario(familia_id)
        recetas_con = []
        for rec in recetas:
            tengo_todo, _ = _verificar_ingredientes(rec['id'], familia_id)
            if tengo_todo:
                recetas_con.append(rec)
        recetas = recetas_con

    # Sugerencia del día — estación actual (hemisferio sur)
    estacion = _estacion_actual()
    c.execute('''SELECT * FROM recetas WHERE familia_id=?
                 AND (estacion=? OR estacion='todo')
                 ORDER BY RANDOM() LIMIT 1''', (familia_id, estacion))
    row = c.fetchone()
    sugerencia = dict(row) if row else None

    # ── PLANIFICADOR ─────────────────────────────────────────
    hoy     = date.today()
    mes_p   = request.args.get('mes', hoy.month, type=int)
    anio_p  = request.args.get('anio', hoy.year, type=int)
    # días del mes
    _, dias_mes = cal_mod.monthrange(anio_p, mes_p)
    primer_dia  = date(anio_p, mes_p, 1)
    # offset para empezar en lunes
    offset = primer_dia.weekday()

    # ANTES: (familia_id, f'{anio_p:04d}-{mes_p:02d}'))
# AHORA formateado con strings correctos de Python para asegurar los dos dígitos:
    c.execute('''SELECT p.*, r.nombre as receta_nombre, r.categoria, r.tiempo_prep
             FROM planificador_cocina p
             LEFT JOIN recetas r ON p.receta_id=r.id
             WHERE p.familia_id=? AND strftime('%Y-%m', p.fecha)=?
             ORDER BY p.fecha, p.turno''',
          (familia_id, f"{anio_p:04d}-{mes_p:02d}")) # Mantiene consistencia de dos dígitos
    plan_rows = [dict(r) for r in c.fetchall()]
    # Indexar por fecha+turno
    plan = {}
    for pr in plan_rows:
        plan[f"{pr['fecha']}_{pr['turno']}"] = pr

    # Lista completa de recetas para el selector del planificador
    c.execute('SELECT id, nombre, categoria FROM recetas WHERE familia_id=? ORDER BY nombre', (familia_id,))
    recetas_selector = [dict(r) for r in c.fetchall()]

    # ── DESPENSA ─────────────────────────────────────────────
    c.execute('SELECT * FROM inventario_despensa WHERE familia_id=? ORDER BY nombre', (familia_id,))
    despensa = [dict(r) for r in c.fetchall()]
    # Marcar items bajo mínimo
    for item in despensa:
        item['alerta'] = item['cantidad'] < item['cantidad_minima']

    c.execute('SELECT id, nombre FROM usuarios WHERE familia_id=? AND activo=1', (familia_id,))
    miembros = [dict(r) for r in c.fetchall()]
    conn.close()

    mes_ant = (date(anio_p, mes_p, 1).replace(day=1) - __import__('datetime').timedelta(days=1))
    mes_sig_d = date(anio_p, mes_p, dias_mes) + __import__('datetime').timedelta(days=1)

    return render_template('cocina/cocina.html',
        usuario_logueado=usuario,
        tab=tab,
        recetas=recetas, sugerencia=sugerencia,
        f_cat=f_cat, f_estacion=f_estacion, f_clima=f_clima,
        f_tiempo=f_tiempo, f_fav=f_fav, f_tengo=f_tengo,
        estacion_actual=estacion,
        # planificador
        plan=plan, dias_mes=dias_mes, offset=offset,
        mes_p=mes_p, anio_p=anio_p,
        nombre_mes=primer_dia.strftime('%B %Y').capitalize(),
        recetas_selector=recetas_selector,
        mes_ant_mes=mes_ant.month, mes_ant_anio=mes_ant.year,
        mes_sig_mes=mes_sig_d.month, mes_sig_anio=mes_sig_d.year,
        hoy=hoy.isoformat(),
        # despensa
        despensa=despensa,
        miembros=miembros,
    )


# ──────────────────────────────────────────────────────────────
# RECETAS — CRUD
# ──────────────────────────────────────────────────────────────

@cocina_bp.route('/receta/nueva', methods=['GET', 'POST'])
def nueva_receta():
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    _crear_tablas()
    if request.method == 'POST':
        f = request.form
        familia_id = usuario['familia_id']
        nombre      = f.get('nombre', '').strip()
        if not nombre:
            flash("El nombre es obligatorio.")
            return redirect('/cocina/receta/nueva')

        # Foto
        foto_path = None
        if 'foto' in request.files:
            file = request.files['foto']
            if file and file.filename:
                import uuid
                ext = file.filename.rsplit('.', 1)[-1].lower()
                if ext in ('jpg', 'jpeg', 'png', 'webp', 'gif'):
                    os.makedirs(UPLOAD_FOLDER, exist_ok=True)
                    fname = f"{uuid.uuid4().hex}.{ext}"
                    file.save(os.path.join(UPLOAD_FOLDER, fname))
                    foto_path = f"uploads/recetas/{fname}"

        conn = conectar()
        c = conn.cursor()
        c.execute('''INSERT INTO recetas
            (familia_id, nombre, descripcion, categoria, estacion, clima,
             tiempo_prep, dificultad, raciones_base, foto, creado_por)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)''',
            (familia_id, nombre,
             f.get('descripcion', ''),
             f.get('categoria', 'cena'),
             f.get('estacion', 'todo'),
             f.get('clima', 'cualquiera'),
             int(f.get('tiempo_prep', 30) or 30),
             f.get('dificultad', 'media'),
             int(f.get('raciones_base', 4) or 4),
             foto_path,
             usuario['id']))
        receta_id = c.lastrowid

        # Ingredientes
        nombres  = f.getlist('ing_nombre[]')
        cantidades = f.getlist('ing_cantidad[]')
        unidades   = f.getlist('ing_unidad[]')
        for nom, cant, uni in zip(nombres, cantidades, unidades):
            nom = nom.strip()
            if nom:
                try: cant = float(cant)
                except: cant = 1.0
                c.execute('INSERT INTO receta_ingredientes (receta_id, nombre, cantidad, unidad) VALUES (?,?,?,?)',
                          (receta_id, nom, cant, uni))

        conn.commit()
        conn.close()
        flash(f"✅ Receta '{nombre}' creada.")
        return redirect('/cocina?tab=recetas')

    return render_template('cocina/form_receta.html',
        usuario_logueado=usuario, receta=None, ingredientes=[])


@cocina_bp.route('/receta/<int:id>')
def ver_receta(id):
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    _crear_tablas()
    familia_id = usuario['familia_id']
    conn = conectar()
    c = conn.cursor()
    c.execute('SELECT * FROM recetas WHERE id=? AND familia_id=?', (id, familia_id))
    row = c.fetchone()
    if not row:
        flash("Receta no encontrada.")
        conn.close()
        return redirect('/cocina')
    receta = dict(row)
    c.execute('SELECT * FROM receta_ingredientes WHERE receta_id=? ORDER BY id', (id,))
    ingredientes = [dict(r) for r in c.fetchall()]
    conn.close()

    # Verificar disponibilidad en despensa
    tengo_todo, faltantes = _verificar_ingredientes(id, familia_id)
    comensales = request.args.get('comensales', receta['raciones_base'], type=int)
    factor = comensales / max(receta['raciones_base'], 1)

    return render_template('cocina/ver_receta.html',
        usuario_logueado=usuario,
        receta=receta,
        ingredientes=ingredientes,
        tengo_todo=tengo_todo,
        faltantes=faltantes,
        comensales=comensales,
        factor=factor,
    )


@cocina_bp.route('/receta/<int:id>/editar', methods=['GET', 'POST'])
def editar_receta(id):
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    _crear_tablas()
    familia_id = usuario['familia_id']
    conn = conectar()
    c = conn.cursor()
    c.execute('SELECT * FROM recetas WHERE id=? AND familia_id=?', (id, familia_id))
    receta = dict(c.fetchone() or {})
    if not receta:
        conn.close()
        flash("Receta no encontrada.")
        return redirect('/cocina')

    if request.method == 'POST':
        f = request.form
        foto_path = receta.get('foto')
        if 'foto' in request.files:
            file = request.files['foto']
            if file and file.filename:
                import uuid
                ext = file.filename.rsplit('.', 1)[-1].lower()
                if ext in ('jpg', 'jpeg', 'png', 'webp', 'gif'):
                    os.makedirs(UPLOAD_FOLDER, exist_ok=True)
                    fname = f"{uuid.uuid4().hex}.{ext}"
                    file.save(os.path.join(UPLOAD_FOLDER, fname))
                    foto_path = f"uploads/recetas/{fname}"

        c.execute('''UPDATE recetas SET nombre=?, descripcion=?, categoria=?,
            estacion=?, clima=?, tiempo_prep=?, dificultad=?, raciones_base=?, foto=?
            WHERE id=?''',
            (f.get('nombre'), f.get('descripcion'), f.get('categoria'),
             f.get('estacion'), f.get('clima'),
             int(f.get('tiempo_prep', 30) or 30),
             f.get('dificultad'), int(f.get('raciones_base', 4) or 4),
             foto_path, id))
        # Regenerar ingredientes
        c.execute('DELETE FROM receta_ingredientes WHERE receta_id=?', (id,))
        for nom, cant, uni in zip(f.getlist('ing_nombre[]'), f.getlist('ing_cantidad[]'), f.getlist('ing_unidad[]')):
            nom = nom.strip()
            if nom:
                try: cant = float(cant)
                except: cant = 1.0
                c.execute('INSERT INTO receta_ingredientes (receta_id, nombre, cantidad, unidad) VALUES (?,?,?,?)',
                          (id, nom, cant, uni))
        conn.commit()
        conn.close()
        flash("✅ Receta actualizada.")
        return redirect(f'/cocina/receta/{id}')

    c.execute('SELECT * FROM receta_ingredientes WHERE receta_id=? ORDER BY id', (id,))
    ingredientes = [dict(r) for r in c.fetchall()]
    conn.close()
    return render_template('cocina/form_receta.html',
        usuario_logueado=usuario, receta=receta, ingredientes=ingredientes)


@cocina_bp.route('/receta/<int:id>/eliminar', methods=['POST'])
def eliminar_receta(id):
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    conn = conectar()
    c = conn.cursor()
    c.execute('DELETE FROM receta_ingredientes WHERE receta_id=?', (id,))
    c.execute('DELETE FROM planificador_cocina WHERE receta_id=?', (id,))
    c.execute('DELETE FROM recetas WHERE id=? AND familia_id=?', (id, usuario['familia_id']))
    conn.commit()
    conn.close()
    flash("🗑️ Receta eliminada.")
    return redirect('/cocina?tab=recetas')


@cocina_bp.route('/receta/<int:id>/favorita', methods=['POST'])
def toggle_favorita(id):
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    conn = conectar()
    c = conn.cursor()
    c.execute('SELECT favorita FROM recetas WHERE id=?', (id,))
    row = c.fetchone()
    if row:
        c.execute('UPDATE recetas SET favorita=? WHERE id=?', (0 if row[0] else 1, id))
        conn.commit()
    conn.close()
    return redirect(request.referrer or '/cocina')


# ──────────────────────────────────────────────────────────────
# MARCAR COMO COCINADA → descuenta del inventario
# ──────────────────────────────────────────────────────────────

@cocina_bp.route('/receta/<int:id>/cocinar', methods=['POST'])
def marcar_cocinada(id):
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    familia_id = usuario['familia_id']
    comensales = int(request.form.get('comensales', 4) or 4)
    conn = conectar()
    c = conn.cursor()
    c.execute('SELECT raciones_base FROM recetas WHERE id=?', (id,))
    row = c.fetchone()
    if not row:
        conn.close()
        return redirect('/cocina')
    factor = comensales / max(row[0], 1)
    c.execute('SELECT * FROM receta_ingredientes WHERE receta_id=?', (id,))
    ings = c.fetchall()
    for ing in ings:
        clave = ing['nombre'].lower().strip()
        c.execute('SELECT id, cantidad, presentacion_cantidad FROM inventario_despensa WHERE familia_id=? AND LOWER(TRIM(nombre))=?',
                  (familia_id, clave))
        inv_row = c.fetchone()
        if inv_row:
            # Calculamos cuántos gramos/unidades netas se consumen en total
            consumo_total = ing['cantidad'] * factor
            pres_cant = inv_row['presentacion_cantidad'] or 0

            if pres_cant > 0:
                # Si se mide en paquetes, convertimos el consumo de gramos a su equivalente en fracciones de paquete
                nueva_cant = max(0, inv_row['cantidad'] - (consumo_total / pres_cant))
            else:
                # Si es un ítem suelto, resta directa estándar
                nueva_cant = max(0, inv_row['cantidad'] - consumo_total)
                
            c.execute('UPDATE inventario_despensa SET cantidad=? WHERE id=?', (nueva_cant, inv_row['id']))
    conn.commit()
    conn.close()
    flash("🍳 ¡Receta cocinada! Inventario actualizado.")
    return redirect(f'/cocina/receta/{id}')


# ──────────────────────────────────────────────────────────────
# PLANIFICADOR
# ──────────────────────────────────────────────────────────────

@cocina_bp.route('/planificador/asignar', methods=['POST'])
def asignar_plan():
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    _crear_tablas()
    familia_id  = usuario['familia_id']
    fecha       = request.form.get('fecha')
    turno       = request.form.get('turno')
    receta_id   = request.form.get('receta_id') or None
    comensales  = int(request.form.get('comensales', 4) or 4)
    mes_p       = request.form.get('mes_p', date.today().month)
    anio_p      = request.form.get('anio_p', date.today().year)

    conn = conectar()
    c = conn.cursor()
    c.execute('SELECT id FROM planificador_cocina WHERE familia_id=? AND fecha=? AND turno=?',
              (familia_id, fecha, turno))
    existing = c.fetchone()
    if receta_id:
        if existing:
            c.execute('UPDATE planificador_cocina SET receta_id=?, comensales=? WHERE id=?',
                      (receta_id, comensales, existing['id']))
        else:
            c.execute('INSERT INTO planificador_cocina (familia_id, fecha, turno, receta_id, comensales) VALUES (?,?,?,?,?)',
                      (familia_id, fecha, turno, receta_id, comensales))
    elif existing:
        c.execute('DELETE FROM planificador_cocina WHERE id=?', (existing['id'],))
    conn.commit()
    conn.close()
    return redirect(f'/cocina?tab=planificador&mes={mes_p}&anio={anio_p}')


@cocina_bp.route('/planificador/lista-compras', methods=['POST'])
def plan_a_compras():
    """Consolida ingredientes del mes y los envía a /compras."""
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    familia_id = usuario['familia_id']
    mes_p  = int(request.form.get('mes_p', date.today().month))
    anio_p = int(request.form.get('anio_p', date.today().year))

    conn = conectar()
    c = conn.cursor()
    c.execute('''SELECT p.receta_id, p.comensales, r.raciones_base
                 FROM planificador_cocina p
                 JOIN recetas r ON p.receta_id=r.id
                 WHERE p.familia_id=? AND strftime('%Y-%m', p.fecha)=?''',
              (familia_id, f'{anio_p:04d}-{mes_p:02d}'))
    plan_items = c.fetchall()

    # Consolidar ingredientes
    totales = {}  # nombre_lower → {nombre, cantidad, unidad}
    for pi in plan_items:
        factor = pi['comensales'] / max(pi['raciones_base'], 1)
        c.execute('SELECT * FROM receta_ingredientes WHERE receta_id=?', (pi['receta_id'],))
        for ing in c.fetchall():
            key = f"{ing['nombre'].lower().strip()}_{ing['unidad']}"
            if key in totales:
                totales[key]['cantidad'] += ing['cantidad'] * factor
            else:
                totales[key] = {
                    'nombre':   ing['nombre'],
                    'cantidad': ing['cantidad'] * factor,
                    'unidad':   ing['unidad'],
                }

    # Insertar en tabla compras
    agregados = 0
    for item in totales.values():
        c.execute('''INSERT INTO compras (nombre, cantidad, unidad, descripcion, tipo_lista, usuario, familia_id)
                     VALUES (?,?,?,?,?,?,?)''',
                  (item['nombre'], round(item['cantidad'], 2), item['unidad'],
                   f"Planificador {mes_p}/{anio_p}", 'familiar',
                   usuario['nombre'], familia_id))
        agregados += 1

    conn.commit()
    conn.close()
    flash(f"🛒 {agregados} ingredientes exportados a la lista de compras.")
    return redirect('/compras')


# ──────────────────────────────────────────────────────────────
# DESPENSA — CRUD
# ──────────────────────────────────────────────────────────────

@cocina_bp.route('/despensa/agregar', methods=['POST'])
def agregar_despensa():
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    _crear_tablas()
    f = request.form
    familia_id = usuario['familia_id']
    nombre = f.get('nombre', '').strip()
    if not nombre:
        flash("El nombre es obligatorio.")
        return redirect('/cocina?tab=despensa')
    pres_nombre = f.get('presentacion_nombre', '').strip()
    pres_cant   = float(f.get('presentacion_cantidad', 0) or 0)
    pres_unidad = f.get('presentacion_unidad', '').strip()
    conn = conectar()
    c = conn.cursor()
    edit_id = f.get('edit_id', '').strip()
    if edit_id and edit_id.isdigit():
        c.execute('SELECT id FROM inventario_despensa WHERE id=? AND familia_id=?', (int(edit_id), familia_id))
    else:
        c.execute('SELECT id FROM inventario_despensa WHERE familia_id=? AND LOWER(TRIM(nombre))=?', (familia_id, nombre.lower()))
    existing = c.fetchone()
    if existing:
        c.execute('''UPDATE inventario_despensa
                     SET cantidad=?, unidad=?, cantidad_minima=?, categoria=?,
                         presentacion_nombre=?, presentacion_cantidad=?, presentacion_unidad=?
                     WHERE id=?''',
                  (float(f.get('cantidad', 0) or 0), f.get('unidad', 'unidad'),
                   float(f.get('cantidad_minima', 0) or 0), f.get('categoria', 'general'),
                   pres_nombre, pres_cant, pres_unidad, existing['id']))
    else:
        c.execute('''INSERT INTO inventario_despensa
                     (familia_id, nombre, cantidad, unidad, cantidad_minima, categoria,
                      presentacion_nombre, presentacion_cantidad, presentacion_unidad)
                     VALUES (?,?,?,?,?,?,?,?,?)''',
                  (familia_id, nombre, float(f.get('cantidad', 0) or 0),
                   f.get('unidad', 'unidad'), float(f.get('cantidad_minima', 0) or 0),
                   f.get('categoria', 'general'), pres_nombre, pres_cant, pres_unidad))
    conn.commit()
    conn.close()
    flash("✅ Ítem actualizado en despensa.")
    return redirect('/cocina?tab=despensa')


@cocina_bp.route('/despensa/actualizar/<int:id>', methods=['POST'])
def actualizar_despensa(id):
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    nueva_cantidad = float(request.form.get('cantidad', 0) or 0)
    conn = conectar()
    c = conn.cursor()
    c.execute('UPDATE inventario_despensa SET cantidad=? WHERE id=? AND familia_id=?',
              (nueva_cantidad, id, usuario['familia_id']))
    conn.commit()
    conn.close()
    return redirect('/cocina?tab=despensa')


@cocina_bp.route('/despensa/eliminar/<int:id>', methods=['POST'])
def eliminar_despensa(id):
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    conn = conectar()
    c = conn.cursor()
    c.execute('DELETE FROM inventario_despensa WHERE id=? AND familia_id=?', (id, usuario['familia_id']))
    conn.commit()
    conn.close()
    return redirect('/cocina?tab=despensa')


@cocina_bp.route('/despensa/compras', methods=['POST'])
def despensa_a_compras():
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    familia_id = usuario['familia_id']
    conn = conectar()
    c = conn.cursor()
    c.execute('''SELECT * FROM inventario_despensa
                 WHERE familia_id=? AND cantidad < cantidad_minima''', (familia_id,))
    faltantes = c.fetchall()
    agregados = 0
    for item in faltantes:
        falta_raw = item['cantidad_minima'] - item['cantidad']
        pres_cant = item['presentacion_cantidad'] if item['presentacion_cantidad'] else 0
        pres_nom  = item['presentacion_nombre']   if item['presentacion_nombre']   else ''
        
        if pres_cant and pres_cant > 0:
            import math
            unidades_comerciales = math.ceil(falta_raw / pres_cant)
            pres_label    = pres_nom if pres_nom else f'{pres_cant} {item["unidad"]}'
            nombre_compra = f"{item['nombre']} ({pres_label} c/u)"
            cant_compra   = unidades_comerciales
            uni_compra    = 'unidad'
            desc_compra   = f"Reponer despensa — {round(falta_raw,1)} {item['unidad']} faltantes → {unidades_comerciales} {pres_nom or 'paquete/s'}"
        else:
            nombre_compra = item['nombre']
            cant_compra   = round(falta_raw, 2)
            uni_compra    = item['unidad']
            desc_compra   = 'Reponer despensa'
            
        c.execute('''INSERT INTO compras (nombre, cantidad, unidad, descripcion, tipo_lista, usuario, familia_id)
                     VALUES (?,?,?,?,?,?,?)''',
                  (nombre_compra, cant_compra, uni_compra, desc_compra,
                   'familiar', usuario['nombre'], familia_id))
        agregados += 1
    conn.commit()
    conn.close()
    flash(f"🛒 {agregados} ítems enviados a la lista de compras.")
    return redirect('/compras')


# ──────────────────────────────────────────────────────────────
# API: verificar ingredientes (AJAX)
# ──────────────────────────────────────────────────────────────

@cocina_bp.route('/api/verificar/<int:receta_id>')
def api_verificar(receta_id):
    usuario = session.get('usuario_logueado')
    if not usuario:
        return jsonify({'error': 'no auth'}), 401
    tengo, faltantes = _verificar_ingredientes(receta_id, usuario['familia_id'])
    return jsonify({'tengo_todo': tengo, 'faltantes': faltantes})