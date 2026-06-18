from flask import Blueprint, render_template, request, redirect, session, flash
from modulos.bd import conectar
from db import conectar as db_conectar
from datetime import date

compras_bp = Blueprint('compras', __name__, template_folder='../../templates/compras')


@compras_bp.route('/')
def lista_compras():
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    conn   = conectar()
    cursor = conn.cursor()
    # Migración: agregar columna precio si no existe en la BD ya creada
    try:
        cursor.execute('ALTER TABLE compras ADD COLUMN precio REAL')
        conn.commit()
    except Exception:
        pass
    cursor.execute("""
        SELECT id, nombre, cantidad, unidad, descripcion, lugar,
               comprado, COALESCE(precio, 0) as precio, tipo_lista
        FROM compras
        WHERE (usuario=? OR tipo_lista='familiar') AND familia_id=?
        ORDER BY comprado ASC, id DESC
    """, (usuario['nombre'], usuario['familia_id']))
    rows  = cursor.fetchall()
    conn.close()
    lista = [dict(r) for r in rows]
    return render_template('compras/compras.html', lista_compras=lista, usuario_logueado=usuario)


@compras_bp.route('/agregar', methods=['POST'])
def agregar_item():
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    nombre   = request.form.get('nombre', '').strip()
    cantidad = request.form.get('cantidad')
    unidad   = request.form.get('unidad')
    desc     = request.form.get('descripcion', '')
    lugar    = request.form.get('lugar', '')
    tipo     = request.form.get('tipo_lista', 'personal')
    precio   = request.form.get('precio', '') or None

    if not nombre or not cantidad or not unidad:
        flash("Completá nombre, cantidad y unidad.")
        return redirect('/compras')

    conn   = conectar()
    cursor = conn.cursor()
    # Migración: agregar columna precio si no existe
    try:
        cursor.execute('ALTER TABLE compras ADD COLUMN precio REAL')
    except Exception:
        pass
    cursor.execute('''
        INSERT INTO compras (nombre, cantidad, unidad, descripcion, lugar, tipo_lista, usuario, familia_id, precio)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    ''', (nombre, cantidad, unidad, desc, lugar, tipo, usuario['nombre'],
          usuario['familia_id'], float(precio) if precio else None))
    conn.commit()
    conn.close()
    flash("✅ Producto agregado.")
    return redirect('/compras')


@compras_bp.route('/marcar/<int:item_id>', methods=['POST'])
def marcar_comprado(item_id):
    """Marca un ítem como comprado. Si tiene precio y el user quiere, registra egreso."""
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')

    registrar_egreso = request.form.get('registrar_egreso') == '1'
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM compras WHERE id=? AND familia_id=?',
                   (item_id, usuario['familia_id']))
    item = cursor.fetchone()
    if not item:
        conn.close()
        flash("Ítem no encontrado.")
        return redirect('/compras')

    item = dict(item)
    cursor.execute('UPDATE compras SET comprado=1 WHERE id=?', (item_id,))

    # Registrar egreso en finanzas si se pidió y hay precio
    if registrar_egreso and item.get('precio'):
        conn2   = db_conectar()
        cursor2 = conn2.cursor()
        cursor2.execute('''
            INSERT INTO finanzas (fecha, descripcion, monto, tipo, categoria,
                                  responsable, familia_id, scope, usuario_id)
            VALUES (?, ?, ?, 'egreso', 'compras', ?, ?, 'familiar', ?)
        ''', (date.today().isoformat(), f"Compra: {item['nombre']}",
              item['precio'], usuario['nombre'], usuario['familia_id'], usuario['id']))
        conn2.commit()
        conn2.close()
        flash(f"✅ '{item['nombre']}' comprado y registrado como egreso (${item['precio']:.2f}).")
    else:
        flash(f"✅ '{item['nombre']}' marcado como comprado.")

    conn.commit()
    conn.close()
    return redirect('/compras')


@compras_bp.route('/actualizar', methods=['POST'])
def actualizar():
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute('SELECT id FROM compras WHERE familia_id=?', (usuario['familia_id'],))
    ids = [row[0] for row in cursor.fetchall()]
    for item_id in ids:
        estado = 1 if f'comprado_{item_id}' in request.form else 0
        cursor.execute('UPDATE compras SET comprado=? WHERE id=?', (estado, item_id))
    conn.commit()
    conn.close()
    return redirect('/compras')


@compras_bp.route('/limpiar', methods=['POST'])
def limpiar():
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM compras WHERE comprado=1 AND familia_id=?",
                   (usuario['familia_id'],))
    conn.commit()
    conn.close()
    flash("🗑️ Ítems comprados eliminados.")
    return redirect('/compras')


@compras_bp.route('/eliminar/<int:item_id>', methods=['POST'])
def eliminar_item(item_id):
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM compras WHERE id=? AND familia_id=?",
                   (item_id, usuario['familia_id']))
    conn.commit()
    conn.close()
    flash("🗑️ Ítem eliminado.")
    return redirect('/compras')
