import os
import sqlite3
from werkzeug.security import generate_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# DB_PATH puede sobreescribirse con la variable de entorno DB_PATH (útil en Railway/Render
# para apuntar a un volumen persistente, ej: /data/basedatos.sqlite)
DB_PATH  = os.environ.get('DB_PATH', os.path.join(BASE_DIR, 'basedatos.sqlite'))

TABLAS_PERMITIDAS = {
    # Core
    'usuarios', 'tareas', 'tareas_base', 'eventos', 'documentos',
    'notas', 'turnos', 'diagnosticos', 'medicacion', 'archivos_salud',
    'compras', 'finanzas', 'rotacion_tareas', 'cumpleanos_externos',
    # Ranking / gamificación
    'ranking_puntos', 'ranking_config', 'recompensas', 'podio_visto',
    # Anuncios / feedback
    'anuncios', 'ad_feedback',
    # Notificaciones
    'notificaciones', 'configuracion_notificaciones',
    # Finanzas avanzadas
    'servicios', 'presupuesto_rubros', 'configuracion_cobro',
    # Perfil
    'perfil_visual',
    # Cocina / despensa
    'recetas', 'receta_ingredientes', 'inventario_despensa', 'planificador_cocina',
    # Objetivos
    'objetivos', 'objetivos_hitos',
}

def verificar_bd():
    if not os.path.exists(DB_PATH):
        print("📦 Base de datos no encontrada. Creando...")
        crear_tablas()
    else:
        print("✅ Base de datos lista.")

def conectar():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    # WAL mode: mejor concurrencia para múltiples usuarios accediendo a la vez
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
    except Exception:
        pass
    return conn

def migrar_usuarios_unique_por_familia():
    """
    Corrige un bug de versiones anteriores: la columna usuarios.nombre tenía
    UNIQUE a nivel global, lo que impedía que dos familias distintas tuvieran
    un usuario con el mismo nombre (ej: "Juan" en la familia A y "Juan" en la
    familia B). Esta migración recrea la tabla con UNIQUE(nombre, familia_id),
    que es lo correcto: el nombre debe ser único DENTRO de cada familia, no
    entre todas las familias.
    """
    if not os.path.exists(DB_PATH):
        return

    conn   = conectar()
    cursor = conn.cursor()
    try:
        cursor.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='usuarios'")
        fila = cursor.fetchone()
        if not fila:
            return

        sql_actual = fila['sql'] or ''
        # Si ya no tiene "nombre TEXT NOT NULL UNIQUE" global, ya está migrada.
        if 'nombre TEXT NOT NULL UNIQUE' not in sql_actual:
            return

        print("🔧 Migrando tabla 'usuarios': permitiendo nombres repetidos entre familias distintas...")

        cursor.execute("PRAGMA foreign_keys=OFF")
        cursor.execute("ALTER TABLE usuarios RENAME TO usuarios_old_migracion")

        cursor.execute('''
            CREATE TABLE usuarios (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nombre TEXT NOT NULL,
                clave TEXT,
                nacimiento TEXT,
                parentesco TEXT,
                rol TEXT,
                es_admin INTEGER DEFAULT 0,
                perfil TEXT,
                edad INTEGER,
                familia_id INTEGER,
                activo INTEGER DEFAULT 1,
                UNIQUE(nombre, familia_id)
            );
        ''')

        cursor.execute('''
            INSERT INTO usuarios
                (id, nombre, clave, nacimiento, parentesco, rol, es_admin, perfil, edad, familia_id, activo)
            SELECT id, nombre, clave, nacimiento, parentesco, rol, es_admin, perfil, edad, familia_id, activo
            FROM usuarios_old_migracion
        ''')

        cursor.execute("DROP TABLE usuarios_old_migracion")
        cursor.execute("PRAGMA foreign_keys=ON")
        conn.commit()
        print("✅ Migración de 'usuarios' completada.")
    except Exception as e:
        conn.rollback()
        print(f"⚠️ No se pudo migrar la tabla usuarios: {e}")
    finally:
        conn.close()


def crear_tablas():
    conn    = conectar()
    cursor  = conn.cursor()

    # ── Usuarios ──────────────────────────────────────────────────────────────
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS familias (
            id   INTEGER PRIMARY KEY AUTOINCREMENT,
            nombre TEXT NOT NULL UNIQUE,
            creado TEXT DEFAULT (datetime('now'))
        )
    ''')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS usuarios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nombre TEXT NOT NULL,
            clave TEXT,
            nacimiento TEXT,
            parentesco TEXT,
            rol TEXT,
            es_admin INTEGER DEFAULT 0,
            perfil TEXT,
            edad INTEGER,
            familia_id INTEGER,
            activo INTEGER DEFAULT 1,
            UNIQUE(nombre, familia_id)
        );
    ''')

    # ── Tareas ────────────────────────────────────────────────────────────────
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS tareas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            titulo TEXT,
            descripcion TEXT,
            fecha TEXT,
            hora TEXT,
            asignados TEXT,
            creador TEXT,
            creador_id TEXT,
            estado TEXT DEFAULT 'pendiente',
            prioridad TEXT DEFAULT 'media',
            notas TEXT,
            requiere_confirmacion INTEGER DEFAULT 1,
            realizado_por TEXT,
            familia_id INTEGER,
            es_rotativa INTEGER DEFAULT 0,
            tarea_base_id INTEGER,
            pendiente_confirmacion INTEGER DEFAULT 0,
            contador_mes INTEGER DEFAULT 0
        );
    ''')
    for col in [
        ('es_rotativa','INTEGER DEFAULT 0'),
        ('tarea_base_id','INTEGER'),
        ('pendiente_confirmacion','INTEGER DEFAULT 0'),
        ('contador_mes','INTEGER DEFAULT 0'),
        ('evidencia_path',"TEXT DEFAULT ''"),
        ('nota_completar',"TEXT DEFAULT ''"),
    ]:
        try:
            cursor.execute(f'ALTER TABLE tareas ADD COLUMN {col[0]} {col[1]}')
        except Exception:
            pass

    # ── Tareas base ───────────────────────────────────────────────────────────
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS tareas_base (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            descripcion TEXT UNIQUE NOT NULL,
            activa INTEGER DEFAULT 1
        );
    ''')

    # ── Rotación de tareas ────────────────────────────────────────────────────
    # Guarda quién es el próximo en la rotación para cada tarea recurrente
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS rotacion_tareas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tarea_base_id INTEGER NOT NULL,
            familia_id INTEGER NOT NULL,
            orden TEXT NOT NULL,         -- IDs separados por coma: "1,3,2"
            turno_actual INTEGER DEFAULT 0,   -- índice en la lista 'orden'
            UNIQUE(tarea_base_id, familia_id)
        );
    ''')

    # ── Eventos del calendario ────────────────────────────────────────────────
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS eventos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tipo TEXT,
            descripcion TEXT,
            fecha TEXT,
            hora TEXT,
            hora_fin TEXT,
            recurrencia TEXT DEFAULT 'ninguna',
            color TEXT DEFAULT '#6c8ebf',
            usuario_id INTEGER,
            familia_id INTEGER,
            FOREIGN KEY(usuario_id) REFERENCES usuarios(id)
        );
    ''')
    for col, defval in [('hora_fin','""'), ('recurrencia',"'ninguna'"), ('color',"'#6c8ebf'")]:
        try:
            cursor.execute(f'ALTER TABLE eventos ADD COLUMN {col} TEXT DEFAULT {defval}')
        except Exception:
            pass

    # ── Cumpleaños externos ───────────────────────────────────────────────────
    # Personas fuera de la familia (amigos, familiares, etc.)
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS cumpleanos_externos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nombre TEXT NOT NULL,
            fecha TEXT,              -- puede ser NULL si no se sabe la fecha exacta
            solo_dia_mes TEXT,       -- formato "DD-MM" para cuando solo se sabe día/mes
            notas TEXT,
            familia_id INTEGER
        );
    ''')

    # ── Documentos ───────────────────────────────────────────────────────────
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS documentos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            usuario_id INTEGER,
            nombre TEXT,
            numero TEXT,
            tipo TEXT,
            ruta TEXT,
            fecha_emision TEXT,
            fecha_vencimiento TEXT,
            observaciones TEXT,
            FOREIGN KEY(usuario_id) REFERENCES usuarios(id)
        );
    ''')

    # ── Notas ─────────────────────────────────────────────────────────────────
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS notas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            usuario_id INTEGER,
            contenido TEXT,
            fecha TEXT,
            autor TEXT,
            FOREIGN KEY(usuario_id) REFERENCES usuarios(id)
        );
    ''')

    # ── Salud ─────────────────────────────────────────────────────────────────
    cursor.execute('''CREATE TABLE IF NOT EXISTS turnos (
        id INTEGER PRIMARY KEY AUTOINCREMENT, usuario TEXT,
        fecha TEXT, hora TEXT DEFAULT '', especialidad TEXT, profesional TEXT, lugar TEXT,
        familia_id INTEGER, usuario_id INTEGER
    );''')
    for col in [('hora', "TEXT DEFAULT ''"), ('familia_id', 'INTEGER'), ('usuario_id', 'INTEGER')]:
        try:
            cursor.execute(f'ALTER TABLE turnos ADD COLUMN {col[0]} {col[1]}')
        except Exception:
            pass
    cursor.execute('''CREATE TABLE IF NOT EXISTS diagnosticos (
        id INTEGER PRIMARY KEY AUTOINCREMENT, usuario TEXT,
        fecha TEXT, diagnostico TEXT, observaciones TEXT,
        medico TEXT, familia_id INTEGER, usuario_id INTEGER
    );''')
    for col in [('medico','TEXT'), ('familia_id','INTEGER'), ('usuario_id','INTEGER')]:
        try:
            cursor.execute(f'ALTER TABLE diagnosticos ADD COLUMN {col[0]} {col[1]}')
        except Exception:
            pass
    cursor.execute('''CREATE TABLE IF NOT EXISTS medicacion (
        id INTEGER PRIMARY KEY AUTOINCREMENT, usuario TEXT,
        medicamento TEXT, dosis TEXT, horarios TEXT, duracion TEXT
    );''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS archivos_salud (
        id INTEGER PRIMARY KEY AUTOINCREMENT, usuario TEXT,
        descripcion TEXT, fecha TEXT, archivo TEXT
    );''')

    # ── Compras ───────────────────────────────────────────────────────────────
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS compras (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nombre TEXT, cantidad INTEGER, unidad TEXT,
            descripcion TEXT, lugar TEXT, comprado INTEGER DEFAULT 0,
            usuario TEXT, tipo_lista TEXT DEFAULT 'personal', familia_id INTEGER
        );
    ''')

    # ── Finanzas ──────────────────────────────────────────────────────────────
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS finanzas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fecha TEXT, descripcion TEXT, monto REAL, tipo TEXT,
            categoria TEXT, responsable TEXT, familia_id INTEGER,
            scope TEXT DEFAULT 'familiar',
            usuario_id INTEGER
        );
    ''')
    for col in [("scope","TEXT DEFAULT 'familiar'"), ("usuario_id","INTEGER")]:
        try:
            cursor.execute(f'ALTER TABLE finanzas ADD COLUMN {col[0]} {col[1]}')
        except Exception:
            pass


    # ── Servicios (facturas recurrentes) ──────────────────────────────────────
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS servicios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nombre TEXT NOT NULL,
            monto REAL NOT NULL,
            dia_vencimiento INTEGER DEFAULT 1,
            activo INTEGER DEFAULT 1,
            cuotas_total INTEGER,
            cuotas_pagas INTEGER DEFAULT 0,
            familia_id INTEGER
        );
    ''')

    conn.commit()
    conn.close()


# ── Helpers globales ──────────────────────────────────────────────────────────

def obtener_usuarios_familia(familia_id):
    conn = conectar()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM usuarios WHERE familia_id=? AND activo=1", (familia_id,))
    resultado = cursor.fetchall()
    conn.close()
    return resultado

def obtener_nombres(familia_id):
    conn = conectar()
    cursor = conn.cursor()
    cursor.execute("SELECT nombre FROM usuarios WHERE familia_id=? AND activo=1", (familia_id,))
    nombres = [fila["nombre"] for fila in cursor.fetchall()]
    conn.close()
    return nombres

def obtener_tareas_por_familia(familia_id):
    conn = conectar()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM tareas WHERE familia_id=?", (familia_id,))
    tareas = cursor.fetchall()
    conn.close()
    return [dict(t) for t in tareas]

def obtener_tareas_comunes():
    conn = conectar()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM tareas_base WHERE activa=1 ORDER BY descripcion ASC")
    resultado = cursor.fetchall()
    conn.close()
    return resultado

def obtener_tarea_base_por_id(tarea_id):
    conn = conectar()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM tareas_base WHERE id=?", (tarea_id,))
    resultado = cursor.fetchone()
    conn.close()
    return resultado

def crear_tablas_nuevas():
    """Tablas adicionales: ranking, recompensas, anuncios, podio_visto."""
    conn   = conectar()
    cursor = conn.cursor()

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS ranking_puntos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            usuario_id INTEGER NOT NULL,
            familia_id INTEGER NOT NULL,
            anio INTEGER NOT NULL,
            mes INTEGER NOT NULL,
            puntos INTEGER DEFAULT 0,
            tareas_contadas INTEGER DEFAULT 0,
            racha_dias INTEGER DEFAULT 0,
            ultima_fecha TEXT,
            UNIQUE(usuario_id, anio, mes)
        )
    ''')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS recompensas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            familia_id INTEGER NOT NULL,
            anio INTEGER NOT NULL,
            mes INTEGER NOT NULL,
            ganador_id INTEGER NOT NULL,
            categoria TEXT NOT NULL,
            recompensa TEXT,
            estado TEXT DEFAULT 'pendiente',
            nota_admin TEXT,
            creado TEXT
        )
    ''')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS anuncios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            titulo TEXT NOT NULL,
            contenido TEXT NOT NULL,
            imagen_url TEXT,
            url_destino TEXT,
            formato TEXT NOT NULL,
            activo INTEGER DEFAULT 1,
            creado TEXT
        )
    ''')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS ad_feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            anuncio_id INTEGER NOT NULL,
            usuario_id INTEGER NOT NULL,
            familia_id INTEGER NOT NULL,
            formato TEXT NOT NULL,
            percepcion TEXT NOT NULL,
            fecha TEXT NOT NULL
        )
    ''')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS podio_visto (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            usuario_id INTEGER NOT NULL,
            familia_id INTEGER NOT NULL,
            anio INTEGER NOT NULL,
            mes INTEGER NOT NULL,
            UNIQUE(usuario_id, anio, mes)
        )
    ''')

    # Migración: columna puntos en tareas
    try:
        cursor.execute('ALTER TABLE tareas ADD COLUMN puntos INTEGER DEFAULT 0')
    except Exception:
        pass

    conn.commit()
    conn.close()


# ═══════════════════════════════════════════════════════════════════════════════
# TABLAS NUEVAS v2
# ═══════════════════════════════════════════════════════════════════════════════

def crear_tablas_nuevas_v2():
    """Tablas de notificaciones, presupuesto, cobro, perfil visual y ranking config."""
    conn   = conectar()
    cursor = conn.cursor()

    # ── TABLA 1: configuracion_notificaciones ──────────────────────────────────
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS configuracion_notificaciones (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            usuario_id INTEGER NOT NULL,
            tipo TEXT NOT NULL,
            activo INTEGER DEFAULT 1,
            anticipacion_minutos INTEGER DEFAULT 60,
            FOREIGN KEY(usuario_id) REFERENCES usuarios(id),
            UNIQUE(usuario_id, tipo)
        )
    ''')

    # ── TABLA 2: notificaciones ────────────────────────────────────────────────
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS notificaciones (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            familia_id INTEGER,
            usuario_id INTEGER,
            tipo TEXT,
            titulo TEXT,
            mensaje TEXT,
            url TEXT,
            leido INTEGER DEFAULT 0,
            creado TEXT,
            expira TEXT
        )
    ''')

    # ── TABLA 3: presupuesto_rubros ────────────────────────────────────────────
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS presupuesto_rubros (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            familia_id INTEGER,
            nombre TEXT,
            color TEXT DEFAULT '#2E86AB',
            porcentaje_objetivo REAL DEFAULT 0,
            activo INTEGER DEFAULT 1
        )
    ''')

    # ── TABLA 4: configuracion_cobro ───────────────────────────────────────────
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS configuracion_cobro (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            familia_id INTEGER,
            usuario_id INTEGER,
            descripcion TEXT,
            monto REAL,
            dia_cobro INTEGER,
            monto_ahorro_mensual REAL DEFAULT 0,
            activo INTEGER DEFAULT 1,
            tipo_ingreso TEXT DEFAULT 'mensual',
            proximo_pago TEXT
        )
    ''')
    for col in [("tipo_ingreso", "TEXT DEFAULT 'mensual'"), ("proximo_pago", "TEXT")]:
        try:
            cursor.execute(f'ALTER TABLE configuracion_cobro ADD COLUMN {col[0]} {col[1]}')
        except Exception:
            pass

    # ── TABLA 5: perfil_visual ─────────────────────────────────────────────────
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS perfil_visual (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            usuario_id INTEGER UNIQUE,
            avatar_path TEXT,
            color_avatar TEXT DEFAULT '#2E86AB',
            tema TEXT DEFAULT 'auto',
            emoji_perfil TEXT DEFAULT '',
            fondo_id TEXT DEFAULT '',
            tema_ext TEXT DEFAULT ''
        )
    ''')

    # Tabla config_familia (fecha próximo cobro manual, etc.)
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS config_familia (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            familia_id INTEGER,
            clave TEXT,
            valor TEXT,
            UNIQUE(familia_id, clave)
        )
    ''')

    # Migración perfil_visual: agregar columnas si no existen
    for col_def in [("fondo_id", "TEXT DEFAULT ''"), ("tema_ext", "TEXT DEFAULT ''")]:
        try:
            cursor.execute(f'ALTER TABLE perfil_visual ADD COLUMN {col_def[0]} {col_def[1]}')
        except Exception:
            pass

    # ── TABLA 6: ranking_config ────────────────────────────────────────────────
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS ranking_config (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            familia_id INTEGER,
            tarea_id INTEGER,
            puntos_base INTEGER DEFAULT 10,
            multiplicador REAL DEFAULT 1.0,
            UNIQUE(familia_id, tarea_id)
        )
    ''')

    # Migración: estado en usuarios
    try:
        cursor.execute("ALTER TABLE usuarios ADD COLUMN estado TEXT DEFAULT 'activo'")
    except Exception:
        pass

    conn.commit()
    conn.close()


# ─── Helpers de notificaciones ─────────────────────────────────────────────────

def get_notificaciones_no_leidas(usuario_id, familia_id):
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT * FROM notificaciones
        WHERE leido=0
          AND (usuario_id=? OR usuario_id IS NULL)
          AND familia_id=?
          AND (expira IS NULL OR expira > datetime('now'))
        ORDER BY creado DESC
    ''', (usuario_id, familia_id))
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows


def marcar_notificacion_leida(notif_id):
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute('UPDATE notificaciones SET leido=1 WHERE id=?', (notif_id,))
    conn.commit()
    conn.close()


def crear_notificacion(familia_id, tipo, titulo, mensaje, url,
                       usuario_id=None, expira=None):
    from datetime import datetime
    conn   = conectar()
    cursor = conn.cursor()
    ahora  = datetime.now().strftime('%Y-%m-%dT%H:%M:%S')
    cursor.execute('''
        INSERT INTO notificaciones (familia_id, usuario_id, tipo, titulo, mensaje, url, leido, creado, expira)
        VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)
    ''', (familia_id, usuario_id, tipo, titulo, mensaje, url, ahora, expira))
    conn.commit()
    conn.close()


def get_config_notificaciones(usuario_id, tipo):
    """Devuelve la config de notificación para un usuario+tipo, o None."""
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute(
        'SELECT * FROM configuracion_notificaciones WHERE usuario_id=? AND tipo=?',
        (usuario_id, tipo)
    )
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else None


# ─── Helpers de cobro ──────────────────────────────────────────────────────────

def get_config_cobro(familia_id):
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT cc.*, u.nombre as nombre_usuario
        FROM configuracion_cobro cc
        LEFT JOIN usuarios u ON cc.usuario_id=u.id
        WHERE cc.familia_id=? AND cc.activo=1
        ORDER BY cc.dia_cobro ASC
    ''', (familia_id,))
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows


# ─── Helpers de presupuesto ────────────────────────────────────────────────────

def get_presupuesto_rubros(familia_id):
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute(
        'SELECT * FROM presupuesto_rubros WHERE familia_id=? AND activo=1 ORDER BY nombre',
        (familia_id,)
    )
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows


# ─── Helpers de perfil visual ──────────────────────────────────────────────────

def get_perfil_visual(usuario_id):
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM perfil_visual WHERE usuario_id=?', (usuario_id,))
    row = cursor.fetchone()
    conn.close()
    return dict(row) if row else {}


# ─── Helpers de ranking ────────────────────────────────────────────────────────

def get_puntos_tarea(familia_id, tarea_id):
    """Retorna puntos base para una tarea (config específica > default familia > 10)."""
    conn   = conectar()
    cursor = conn.cursor()
    # Config específica para la tarea
    cursor.execute(
        'SELECT puntos_base, multiplicador FROM ranking_config WHERE familia_id=? AND tarea_id=?',
        (familia_id, tarea_id)
    )
    row = cursor.fetchone()
    if not row:
        # Default de la familia (tarea_id IS NULL)
        cursor.execute(
            'SELECT puntos_base, multiplicador FROM ranking_config WHERE familia_id=? AND tarea_id IS NULL',
            (familia_id,)
        )
        row = cursor.fetchone()
    conn.close()
    if row:
        return int(round(row['puntos_base'] * row['multiplicador']))
    return 10
