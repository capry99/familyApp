import os
from flask import Flask, session

# 🔧 Funciones de inicialización de la base de datos
from db import verificar_bd, crear_tablas, crear_tablas_nuevas, crear_tablas_nuevas_v2, migrar_usuarios_unique_por_familia

# 🚀 Inicialización de la App
app = Flask(__name__)

# 🔐 Configuración de seguridad
app.secret_key = os.environ.get('SECRET_KEY') or os.urandom(32)

# --- 🛠️ INICIALIZACIÓN DE LA BASE DE DATOS (PRODUCCIÓN) ---
# Se ejecuta apenas la aplicación carga, asegurando que las tablas existan
try:
    print("Verificando integridad de la base de datos...")
    verificar_bd()
    crear_tablas()
    crear_tablas_nuevas()
    crear_tablas_nuevas_v2()
    migrar_usuarios_unique_por_familia()
    print("Base de datos lista.")
except Exception as e:
    print(f"Error crítico durante la inicialización de la BD: {e}")

# 📦 Importamos los blueprints después de inicializar la app
from modulos.usuarios.rutas import usuarios_bp
from modulos.tareas.rutas import tareas_bp
from modulos.compras.rutas import compras_bp
from modulos.sistema.rutas import sistema_bp
from modulos.calendario.rutas import calendario_bp
from modulos.documentos.rutas import documentos_bp
from modulos.salud.rutas import salud_bp
from modulos.finanzas.rutas import finanzas_bp
from modulos.ranking.rutas import ranking_bp
from modulos.anuncios.rutas import anuncios_bp
from modulos.notificaciones.rutas import notificaciones_bp
from modulos.objetivos.rutas import objetivos_bp
from modulos.pomodoro.rutas import pomodoro_bp
from modulos.cocina.rutas import cocina_bp

# 🌐 Contexto global para templates
@app.context_processor
def contexto_global():
    return dict(usuario_logueado=session.get('usuario_logueado'))

@app.context_processor
def inject_notificaciones():
    usuario = session.get('usuario_logueado')
    if not usuario:
        return {'notif_count': 0, 'notif_lista': [], 'perfil_visual': {}}
    from db import get_notificaciones_no_leidas, get_perfil_visual
    try:
        uid       = usuario['id']
        fid       = usuario.get('familia_id', 1)
        no_leidas = get_notificaciones_no_leidas(uid, fid)
        perfil    = get_perfil_visual(uid)
        return {
            'notif_count':   len(no_leidas),
            'notif_lista':   no_leidas[:5],
            'perfil_visual': perfil,
        }
    except Exception:
        return {'notif_count': 0, 'notif_lista': [], 'perfil_visual': {}}

# 🔌 Registro de Blueprints
app.register_blueprint(usuarios_bp, url_prefix='/usuarios')
app.register_blueprint(tareas_bp, url_prefix='/tareas')
app.register_blueprint(compras_bp, url_prefix='/compras')
app.register_blueprint(calendario_bp, url_prefix='/calendario')
app.register_blueprint(documentos_bp, url_prefix='/documentos')
app.register_blueprint(salud_bp, url_prefix='/salud')
app.register_blueprint(finanzas_bp, url_prefix='/finanzas')
app.register_blueprint(sistema_bp)
app.register_blueprint(ranking_bp, url_prefix='/ranking')
app.register_blueprint(anuncios_bp, url_prefix='/anuncios')
app.register_blueprint(notificaciones_bp, url_prefix='/notificaciones')
app.register_blueprint(objetivos_bp, url_prefix='/objetivos')
app.register_blueprint(cocina_bp, url_prefix='/cocina')
app.register_blueprint(pomodoro_bp, url_prefix='/objetivos/pomodoro')

# 🟢 Punto de entrada principal
if __name__ == '__main__':
    debug_mode = os.environ.get('FLASK_DEBUG', 'false').lower() == 'true'
    app.run(host='0.0.0.0', port=5000, debug=debug_mode)