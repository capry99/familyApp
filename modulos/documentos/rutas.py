from flask import Blueprint, render_template, request, redirect, session, flash
from modulos.salud.rutas import _get_salud_data  # salud colapsable en docs
from db import conectar
from datetime import date

documentos_bp = Blueprint('documentos', __name__, template_folder='../../templates/documentos')


# 📁 Vista principal — lista documentos de la familia
@documentos_bp.route('/')
def ver_documentos():
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')

    conn = conectar()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT d.id, u.nombre AS usuario_nombre, d.nombre, d.tipo, d.numero,
               d.fecha_vencimiento, d.fecha_emision, d.observaciones
        FROM documentos d
        LEFT JOIN usuarios u ON d.usuario_id = u.id
        WHERE u.familia_id = ?
        ORDER BY d.fecha_vencimiento ASC
    """, (usuario['familia_id'],))
    filas = cursor.fetchall()
    conn.close()

    hoy = date.today().isoformat()
    documentos = []
    for f in filas:
        doc = dict(f)
        doc['vencido'] = bool(doc['fecha_vencimiento'] and doc['fecha_vencimiento'] < hoy)
        documentos.append(doc)

    # Salud colapsable
    try:
        salud_data = _get_salud_data(usuario)
    except Exception:
        salud_data = {}
    return render_template('documentos.html',
        usuario_logueado=usuario,
        documentos=documentos,
        salud_data=salud_data
    )


# ➕ Formulario agregar documento
@documentos_bp.route('/agregar', methods=['GET', 'POST'])
def agregar_documento():
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')

    if request.method == 'POST':
        datos = request.form
        conn = conectar()
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO documentos (usuario_id, nombre, numero, tipo, fecha_emision, fecha_vencimiento, observaciones)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            datos.get('usuario_id'),
            datos.get('nombre'),
            datos.get('numero', ''),
            datos.get('tipo', ''),
            datos.get('fecha_emision', ''),
            datos.get('fecha_vencimiento', ''),
            datos.get('observaciones', '')
        ))
        conn.commit()
        conn.close()
        flash("✅ Documento agregado.")
        return redirect('/documentos')

    # Traer usuarios de la familia para el select
    conn = conectar()
    cursor = conn.cursor()
    cursor.execute("SELECT id, nombre FROM usuarios WHERE familia_id = ? AND activo = 1", (usuario['familia_id'],))
    usuarios = cursor.fetchall()
    conn.close()
    return render_template('agregar_documento.html', usuario_logueado=usuario, usuarios=usuarios)


@documentos_bp.route('/eliminar/<int:doc_id>', methods=['POST'])
def eliminar_documento(doc_id):
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute('''
        DELETE FROM documentos WHERE id=? AND usuario_id IN (
            SELECT id FROM usuarios WHERE familia_id=?
        )
    ''', (doc_id, usuario['familia_id']))
    conn.commit()
    conn.close()
    flash('Documento eliminado.')
    return redirect('/documentos')
