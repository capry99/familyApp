from flask import Blueprint, render_template, request, redirect, session, url_for, make_response
from db import conectar
from modulos.usuarios.helpers import obtener_usuarios_por_familia
from datetime import datetime

salud_bp = Blueprint('salud', __name__, template_folder='../../templates/salud')


# 🏠 Vista general — muestra lista de integrantes
@salud_bp.route('/')
def ver_salud():
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    # Solo admins ven la lista completa; no-admins son redirigidos a su propia ficha
    if not usuario.get('es_admin'):
        return redirect(f"/salud/{usuario['nombre']}")
    lista = obtener_usuarios_por_familia(usuario['familia_id'])
    return render_template('salud.html', usuario_logueado=usuario, lista=lista)


# 👤 Vista de salud por usuario
@salud_bp.route('/<nombre>', methods=['GET'])
def salud_usuario(nombre):
    usuario_logueado = session.get('usuario_logueado')
    if not usuario_logueado:
        return redirect('/login')

    # Control de acceso: admin puede ver todo; no-admin solo su propia ficha si tiene 18+
    es_admin = usuario_logueado.get('es_admin', False)
    es_propio = (usuario_logueado['nombre'].lower() == nombre.lower())

    if not es_admin:
        if not es_propio:
            from flask import abort
            abort(403)
        # Verificar edad >= 18
        conn_age = conectar()
        cur_age  = conn_age.cursor()
        cur_age.execute("SELECT nacimiento FROM usuarios WHERE nombre=? AND familia_id=?",
                        (nombre, usuario_logueado['familia_id']))
        row_age = cur_age.fetchone()
        conn_age.close()
        if row_age and row_age['nacimiento']:
            from datetime import date
            try:
                fn = date.fromisoformat(str(row_age['nacimiento']))
                hoy = date.today()
                edad = hoy.year - fn.year - ((hoy.month, hoy.day) < (fn.month, fn.day))
                if edad < 18:
                    from flask import abort
                    abort(403)
            except Exception:
                pass

    conn = conectar()
    cursor = conn.cursor()

    cursor.execute("SELECT fecha, hora, especialidad, profesional, lugar FROM turnos WHERE usuario = ? ORDER BY fecha DESC", (nombre,))
    turnos = cursor.fetchall()

    cursor.execute("SELECT fecha, diagnostico, observaciones FROM diagnosticos WHERE usuario = ? ORDER BY fecha DESC", (nombre,))
    diagnosticos = cursor.fetchall()

    cursor.execute("SELECT medicamento, dosis, horarios, duracion FROM medicacion WHERE usuario = ?", (nombre,))
    medicamentos = cursor.fetchall()

    cursor.execute("SELECT descripcion, fecha, archivo FROM archivos_salud WHERE usuario = ?", (nombre,))
    datos_archivos = cursor.fetchall()
    archivos = [
        {
            'descripcion': desc,
            'fecha': fecha,
            'url': url_for('static', filename=f'salud_archivos/{nombre}/{archivo}')
        }
        for desc, fecha, archivo in datos_archivos
    ]
    conn.close()

    return render_template("salud_usuario.html",
        nombre=nombre,
        usuario_logueado=usuario_logueado,
        turnos=turnos,
        diagnosticos=diagnosticos,
        medicamentos=medicamentos,
        archivos=archivos
    )


# 📅 Registrar nuevo turno
@salud_bp.route('/<nombre>/turnos', methods=['POST'])
def registrar_turno(nombre):
    usuario = session.get('usuario_logueado')
    if not usuario:
        return redirect('/login')
    datos = request.form
    fecha        = datos.get('fecha', '')
    hora         = datos.get('hora', '')
    especialidad = datos.get('especialidad', '')
    profesional  = datos.get('profesional', '')
    lugar        = datos.get('lugar', '')
    familia_id   = usuario.get('familia_id')

    # Buscar usuario_id del paciente
    conn = conectar()
    cursor = conn.cursor()
    cursor.execute('SELECT id FROM usuarios WHERE nombre=? AND familia_id=?', (nombre, familia_id))
    row = cursor.fetchone()
    paciente_id = row['id'] if row else usuario['id']

    cursor.execute(
        "INSERT INTO turnos (usuario, fecha, hora, especialidad, profesional, lugar, familia_id, usuario_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (nombre, fecha, hora, especialidad, profesional, lugar, familia_id, paciente_id)
    )

    # Sincronizar al calendario como evento tipo 'turno_medico'
    desc_evento = f"🏥 {especialidad} – {nombre}"
    if profesional:
        desc_evento += f" ({profesional})"
    cursor.execute('''
        INSERT INTO eventos (tipo, descripcion, fecha, hora, hora_fin, recurrencia, color, usuario_id, familia_id)
        VALUES (?, ?, ?, ?, '', 'ninguna', '#e67e22', ?, ?)
    ''', ('turno_medico', desc_evento, fecha, hora, paciente_id, familia_id))

    conn.commit()
    conn.close()
    return redirect(f"/salud/{nombre}")


# 🧾 Registrar diagnóstico
@salud_bp.route('/<nombre>/diagnostico', methods=['POST'])
def registrar_diagnostico(nombre):
    if not session.get('usuario_logueado'):
        return redirect('/login')
    datos = request.form
    conn = conectar()
    cursor = conn.cursor()
    cursor.execute("INSERT INTO diagnosticos (usuario, fecha, diagnostico, observaciones) VALUES (?, ?, ?, ?)",
                   (nombre, datos['fecha'], datos['diagnostico'], datos.get('observaciones','')))
    conn.commit()
    conn.close()
    return redirect(f"/salud/{nombre}")


# 💊 Registrar medicación
@salud_bp.route('/<nombre>/medicacion', methods=['POST'])
def registrar_medicacion(nombre):
    if not session.get('usuario_logueado'):
        return redirect('/login')
    datos = request.form
    conn = conectar()
    cursor = conn.cursor()
    cursor.execute("INSERT INTO medicacion (usuario, medicamento, dosis, horarios, duracion) VALUES (?, ?, ?, ?, ?)",
                   (nombre, datos['medicamento'], datos.get('dosis',''), datos.get('horarios',''), datos.get('duracion','')))
    conn.commit()
    conn.close()
    return redirect(f"/salud/{nombre}")


# 📎 Subir archivo médico
@salud_bp.route('/<nombre>/archivo', methods=['POST'])
def subir_archivo(nombre):
    if not session.get('usuario_logueado'):
        return redirect('/login')

    archivo = request.files.get('archivo')
    descripcion = request.form.get('descripcion', '')
    fecha = request.form.get('fecha', datetime.today().strftime('%Y-%m-%d'))

    if archivo and archivo.filename:
        import os
        from werkzeug.utils import secure_filename
        carpeta = os.path.join('static', 'salud_archivos', nombre)
        os.makedirs(carpeta, exist_ok=True)
        nombre_archivo = secure_filename(archivo.filename)
        archivo.save(os.path.join(carpeta, nombre_archivo))

        conn = conectar()
        cursor = conn.cursor()
        cursor.execute("INSERT INTO archivos_salud (usuario, descripcion, fecha, archivo) VALUES (?, ?, ?, ?)",
                       (nombre, descripcion, fecha, nombre_archivo))
        conn.commit()
        conn.close()

    return redirect(f"/salud/{nombre}")


def _get_salud_data(usuario):
    """Helper para cargar datos de salud — reutilizable desde documentos."""
    familia_id = usuario.get('familia_id')
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM usuarios WHERE familia_id=? AND activo=1', (familia_id,))
    miembros = [dict(r) for r in cursor.fetchall()]
    cursor.execute('SELECT * FROM salud WHERE familia_id=? ORDER BY fecha DESC', (familia_id,))
    registros = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return {'miembros': miembros, 'registros': registros}
