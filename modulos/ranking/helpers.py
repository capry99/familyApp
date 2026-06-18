from db import conectar
from datetime import date, datetime, timedelta

PUNTOS_POR_PRIORIDAD = {'alta': 3, 'media': 2, 'baja': 1}

NOMBRES_MES = ['', 'Enero','Febrero','Marzo','Abril','Mayo','Junio',
               'Julio','Agosto','Septiembre','Octubre','Noviembre','Diciembre']

def mes_anterior():
    hoy = date.today()
    if hoy.month == 1:
        return hoy.year - 1, 12
    return hoy.year, hoy.month - 1

def nombre_mes(mes):
    return NOMBRES_MES[mes] if 1 <= mes <= 12 else '—'

def sumar_puntos(usuario_id, familia_id, prioridad, fecha_str, puntos_override=None):
    """Suma puntos y actualiza racha. Llama al completar una tarea."""
    pts  = puntos_override if puntos_override is not None else PUNTOS_POR_PRIORIDAD.get(prioridad, 1)
    hoy  = date.today()
    anio = hoy.year
    mes  = hoy.month

    conn   = conectar()
    cursor = conn.cursor()

    for (a, m) in [(anio, mes), (anio, 0)]:  # mes=0 = acumulado anual
        cursor.execute('''
            SELECT id, racha_dias, ultima_fecha
            FROM ranking_puntos WHERE usuario_id=? AND anio=? AND mes=?
        ''', (usuario_id, a, m))
        row = cursor.fetchone()

        nueva_racha = 1
        if row and row['ultima_fecha']:
            try:
                ult = datetime.strptime(row['ultima_fecha'], '%Y-%m-%d').date()
                if ult == hoy:
                    nueva_racha = row['racha_dias']          # mismo día, no rompe
                elif ult == hoy - timedelta(days=1):
                    nueva_racha = row['racha_dias'] + 1      # día siguiente
            except Exception:
                pass

        if row:
            cursor.execute('''
                UPDATE ranking_puntos
                SET puntos=puntos+?, tareas_contadas=tareas_contadas+1,
                    racha_dias=?, ultima_fecha=?
                WHERE id=?
            ''', (pts, nueva_racha, fecha_str, row['id']))
        else:
            cursor.execute('''
                INSERT INTO ranking_puntos
                    (usuario_id, familia_id, anio, mes, puntos, tareas_contadas, racha_dias, ultima_fecha)
                VALUES (?, ?, ?, ?, ?, 1, 1, ?)
            ''', (usuario_id, familia_id, a, m, pts, fecha_str))

    conn.commit()
    conn.close()

def obtener_ranking(familia_id, anio=None, mes=None):
    """Retorna dict con general / adultos / hijos ordenados por puntos."""
    if anio is None:
        hoy = date.today()
        anio, mes = hoy.year, hoy.month

    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT u.id, u.nombre, u.parentesco,
               COALESCE(r.puntos, 0)          AS puntos,
               COALESCE(r.tareas_contadas, 0) AS tareas,
               COALESCE(r.racha_dias, 0)       AS racha
        FROM usuarios u
        LEFT JOIN ranking_puntos r
          ON r.usuario_id=u.id AND r.anio=? AND r.mes=?
        WHERE u.familia_id=? AND u.activo=1
        ORDER BY puntos DESC, tareas DESC
    ''', (anio, mes, familia_id))
    rows = [dict(r) for r in cursor.fetchall()]
    conn.close()

    parentescos_adulto = {'padre','madre','tutor','abuelo','abuela','tío','tia','tio',
                           'padrastro','madrastra','padrino','madrina'}
    adultos_ids = set()
    adultos = []
    for r in rows:
        if r.get('parentesco','').lower().strip() in parentescos_adulto:
            adultos.append(r)
            adultos_ids.add(r['id'])
    hijos = [r for r in rows if r['id'] not in adultos_ids]

    return {'general': rows, 'adultos': adultos, 'hijos': hijos, 'anio': anio, 'mes': mes}

def podio_ya_visto(usuario_id, familia_id, anio, mes):
    conn   = conectar()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT id FROM podio_visto
        WHERE usuario_id=? AND familia_id=? AND anio=? AND mes=?
    ''', (usuario_id, familia_id, anio, mes))
    found = cursor.fetchone() is not None
    conn.close()
    return found

def marcar_podio_visto(usuario_id, familia_id, anio, mes):
    conn   = conectar()
    cursor = conn.cursor()
    try:
        cursor.execute('''
            INSERT OR IGNORE INTO podio_visto (usuario_id, familia_id, anio, mes)
            VALUES (?, ?, ?, ?)
        ''', (usuario_id, familia_id, anio, mes))
        conn.commit()
    except Exception:
        pass
    conn.close()
