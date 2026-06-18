from flask import Blueprint, render_template, request, redirect, session, flash, jsonify
from db import conectar
from datetime import date

anuncios_bp = Blueprint('anuncios', __name__, template_folder='../../templates/anuncios')

@anuncios_bp.route('/feedback', methods=['POST'])
def registrar_feedback():
    usuario = session.get('usuario_logueado')
    if not usuario:
        return jsonify({'ok': False}), 401
    data       = request.get_json(force=True)
    anuncio_id = data.get('anuncio_id')
    percepcion = data.get('percepcion')
    formato    = data.get('formato', 'intersticial')
    if percepcion not in ('invasiva', 'normal', 'imperceptible'):
        return jsonify({'ok': False}), 400
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute('''
        INSERT INTO ad_feedback (anuncio_id, usuario_id, familia_id, formato, percepcion, fecha)
        VALUES (?, ?, ?, ?, ?, ?)
    ''', (anuncio_id, usuario['id'], usuario['familia_id'], formato, percepcion,
          date.today().isoformat()))
    conn.commit()
    conn.close()
    return jsonify({'ok': True})

@anuncios_bp.route('/obtener/<formato>')
def obtener_anuncio(formato):
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT id, titulo, contenido, imagen_url, url_destino, formato
        FROM anuncios WHERE activo=1 AND formato=?
        ORDER BY RANDOM() LIMIT 1
    ''', (formato,))
    row = cursor.fetchone()
    conn.close()
    return jsonify(dict(row) if row else None)

@anuncios_bp.route('/stats')
def stats():
    usuario = session.get('usuario_logueado')
    if not usuario or not usuario.get('es_admin'):
        return redirect('/')
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT a.titulo, a.formato, f.percepcion, COUNT(*) as total
        FROM ad_feedback f JOIN anuncios a ON f.anuncio_id=a.id
        WHERE f.familia_id=?
        GROUP BY a.id, f.percepcion ORDER BY a.id
    ''', (usuario['familia_id'],))
    stats = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return render_template('stats_anuncios.html', usuario_logueado=usuario, stats=stats)

@anuncios_bp.route('/crear', methods=['GET','POST'])
def crear():
    usuario = session.get('usuario_logueado')
    if not usuario or not usuario.get('es_admin'):
        return redirect('/')
    if request.method == 'POST':
        conn   = conectar()
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO anuncios (titulo, contenido, imagen_url, url_destino, formato, creado)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', (request.form.get('titulo'), request.form.get('contenido'),
              request.form.get('imagen_url',''), request.form.get('url_destino',''),
              request.form.get('formato','intersticial'), date.today().isoformat()))
        conn.commit()
        conn.close()
        flash('Anuncio creado ✓')
        return redirect('/anuncios/stats')
    return render_template('crear_anuncio.html', usuario_logueado=usuario)
