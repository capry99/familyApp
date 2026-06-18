"""Helpers de finanzas: disponible diario mejorado, presupuesto por rubros."""
from datetime import date, timedelta
import calendar
from db import conectar, get_config_cobro, get_presupuesto_rubros


def _proximo_cobro(config):
    """
    Calcula la próxima fecha de cobro según configuración.
    
    Lógica de ciclo:
    - Si proximo_pago está configurado y es HOY O futuro → úsarlo (ciclo activo).
    - Si proximo_pago es pasado → cobro ya recibido; calcular el siguiente según tipo.
    - Si no hay proximo_pago → calcular por dia_cobro.
    """
    hoy = date.today()
    proximo_pago = config.get('proximo_pago')
    tipo = config.get('tipo_ingreso', 'mensual')
    dia_cobro = config.get('dia_cobro') or 1

    if proximo_pago:
        try:
            fp = date.fromisoformat(str(proximo_pago))
            if fp >= hoy:
                return fp
            # Cobro ya pasado: avanzar al siguiente ciclo
            if tipo == 'semanal':
                while fp < hoy:
                    fp += timedelta(days=7)
                return fp
            elif tipo == 'quincenal':
                while fp < hoy:
                    fp += timedelta(days=15)
                return fp
            else:  # mensual / fecha_exacta → avanzar mes a mes
                while fp < hoy:
                    m = fp.month % 12 + 1
                    y = fp.year + (1 if fp.month == 12 else 0)
                    try:
                        fp = date(y, m, fp.day)
                    except ValueError:
                        fp = date(y, m, calendar.monthrange(y, m)[1])
                return fp
        except (ValueError, TypeError):
            pass

    # Sin proximo_pago: calcular por dia_cobro
    if tipo == 'semanal':
        d = hoy + timedelta(days=1)
        while d.weekday() != 0:  # próximo lunes
            d += timedelta(days=1)
        return d
    elif tipo == 'quincenal':
        if hoy.day < 15:
            try: return date(hoy.year, hoy.month, 15)
            except: pass
        m = hoy.month % 12 + 1
        y = hoy.year + (1 if hoy.month == 12 else 0)
        return date(y, m, 1)
    else:
        # Mensual: buscar dia_cobro en este mes o el siguiente
        try:
            intento = date(hoy.year, hoy.month, int(dia_cobro))
        except ValueError:
            ultimo = calendar.monthrange(hoy.year, hoy.month)[1]
            intento = date(hoy.year, hoy.month, ultimo)

        if intento <= hoy:
            m = hoy.month % 12 + 1
            y = hoy.year + (1 if hoy.month == 12 else 0)
            try:
                intento = date(y, m, int(dia_cobro))
            except ValueError:
                ultimo = calendar.monthrange(y, m)[1]
                intento = date(y, m, ultimo)
        return intento


def calcular_disponible_diario(familia_id):
    """
    Retorna dict con disponible_total, disponible_diario, dias_hasta_cobro,
    fecha_cobro, ahorro_pendiente, balance_actual y detalle.
    """
    hoy       = date.today()
    mes_clave = hoy.strftime('%Y-%m')
    configs   = get_config_cobro(familia_id)

    conn   = conectar()
    cursor = conn.cursor()

    # Fallback: si no hay configuracion_cobro, leer fecha manual de config_familia
    if not configs:
        try:
            cursor.execute(
                "SELECT valor FROM config_familia WHERE familia_id=? AND clave='proximo_cobro'",
                (familia_id,)
            )
            row_cf = cursor.fetchone()
            if row_cf and row_cf['valor']:
                configs = [{'dia_cobro': None, 'monto': 0, 'descripcion': 'Cobro',
                            'tipo_ingreso': 'fecha_exacta',
                            'proximo_pago': row_cf['valor'],
                            'monto_ahorro_mensual': 0, 'activo': 1}]
        except Exception:
            pass

    # Ingresos y egresos del mes actual
    cursor.execute('''
        SELECT tipo, SUM(monto) as total
        FROM finanzas
        WHERE familia_id=? AND strftime('%Y-%m', fecha)=?
          AND (scope='familiar' OR scope IS NULL OR scope='')
        GROUP BY tipo
    ''', (familia_id, mes_clave))
    totales = {r['tipo']: (r['total'] or 0) for r in cursor.fetchall()}
    conn.close()

    ingresos = totales.get('ingreso', 0)
    egresos  = totales.get('egreso', 0)
    balance  = ingresos - egresos

    ahorro_total = sum(c.get('monto_ahorro_mensual', 0) or 0 for c in configs)

    # Fecha de cobro más próxima
    if configs:
        fechas = [_proximo_cobro(c) for c in configs]
        fecha_cobro = min(fechas) if fechas else date(hoy.year, hoy.month,
                                                       calendar.monthrange(hoy.year, hoy.month)[1])
    else:
        fecha_cobro = date(hoy.year, hoy.month, calendar.monthrange(hoy.year, hoy.month)[1])

    dias = max(1, (fecha_cobro - hoy).days)
    disponible = balance - ahorro_total
    disponible_diario = round(disponible / dias, 2)

    # Progreso del ciclo
    # Inicio del ciclo actual: fecha en que se recibió el cobro anterior
    if configs:
        fechas_inicio = []
        for cfg in configs:
            fc_next = _proximo_cobro(cfg)
            tipo = cfg.get('tipo_ingreso', 'mensual')
            try:
                if tipo == 'semanal':
                    inicio = fc_next - timedelta(days=7)
                elif tipo == 'quincenal':
                    inicio = fc_next - timedelta(days=15)
                else:
                    # Retroceder un mes
                    m_ant = fc_next.month - 1 or 12
                    y_ant = fc_next.year - (1 if fc_next.month == 1 else 0)
                    try:
                        inicio = date(y_ant, m_ant, fc_next.day)
                    except ValueError:
                        inicio = date(y_ant, m_ant, calendar.monthrange(y_ant, m_ant)[1])
                fechas_inicio.append(inicio)
            except Exception:
                fechas_inicio.append(hoy.replace(day=1))
        inicio_ciclo = min(fechas_inicio)
    else:
        inicio_ciclo = hoy.replace(day=1)

    dias_ciclo = max(1, (fecha_cobro - inicio_ciclo).days)

    detalle_configs = []
    for c in configs:
        fc = _proximo_cobro(c)
        detalle_configs.append({
            'descripcion':    c.get('descripcion', ''),
            'monto':          c.get('monto', 0),
            'dia_cobro':      c.get('dia_cobro'),
            'tipo_ingreso':   c.get('tipo_ingreso', 'mensual'),
            'proximo_pago':   c.get('proximo_pago', ''),
            'fecha_cobro':    fc.isoformat(),
            'dias_hasta':     (fc - hoy).days,
            'ahorro':         c.get('monto_ahorro_mensual', 0),
        })

    return {
        'disponible_total':   round(disponible, 2),
        'disponible_diario':  disponible_diario,
        'dias_hasta_cobro':   dias,
        'fecha_cobro':        fecha_cobro.isoformat(),
        'ahorro_pendiente':   round(ahorro_total, 2),
        'balance_actual':     round(balance, 2),
        'ingresos_mes':       round(ingresos, 2),
        'egresos_mes':        round(egresos, 2),
        'detalle':            detalle_configs,
        'progreso_pct':       min(100, round((dias_ciclo - dias) / max(1, dias_ciclo) * 100)),
    }


def calcular_presupuesto_vs_real(familia_id, mes_clave):
    """
    Retorna lista de rubros con gasto_real, porcentaje_real y variacion.
    """
    rubros  = get_presupuesto_rubros(familia_id)
    conn    = conectar()
    cursor  = conn.cursor()

    # Total ingresos del mes
    cursor.execute('''
        SELECT COALESCE(SUM(monto),0) FROM finanzas
        WHERE familia_id=? AND tipo='ingreso' AND strftime('%Y-%m', fecha)=?
          AND (scope='familiar' OR scope IS NULL OR scope='')
    ''', (familia_id, mes_clave))
    total_ing = cursor.fetchone()[0] or 1  # evitar div/0

    resultado = []
    for r in rubros:
        cursor.execute('''
            SELECT COALESCE(SUM(monto),0) FROM finanzas
            WHERE familia_id=? AND tipo='egreso' AND strftime('%Y-%m', fecha)=?
              AND categoria=?
        ''', (familia_id, mes_clave, r['nombre']))
        gasto = cursor.fetchone()[0] or 0
        real_pct = round(gasto / total_ing * 100, 1)
        variacion = round(real_pct - (r['porcentaje_objetivo'] or 0), 1)
        resultado.append({
            **r,
            'gasto_real':     round(gasto, 2),
            'real_pct':       real_pct,
            'variacion':      variacion,
            'sobre_objetivo': variacion > 0,
        })
    conn.close()
    return resultado


def calcular_resumen_anual(familia_id, anio):
    """Retorna lista de 12 dicts (uno por mes) con ingresos, egresos, balance."""
    conn   = conectar()
    cursor = conn.cursor()
    meses  = []
    rubros = get_presupuesto_rubros(familia_id)

    for m in range(1, 13):
        mes_clave = f"{anio}-{m:02d}"
        cursor.execute('''
            SELECT tipo, COALESCE(SUM(monto),0) as total
            FROM finanzas WHERE familia_id=? AND strftime('%Y-%m',fecha)=?
              AND (scope='familiar' OR scope IS NULL OR scope='')
            GROUP BY tipo
        ''', (familia_id, mes_clave))
        tot = {r['tipo']: r['total'] for r in cursor.fetchall()}
        ing = tot.get('ingreso', 0)
        eg  = tot.get('egreso', 0)

        # Rubros
        rubros_mes = []
        for r in rubros:
            cursor.execute('''
                SELECT COALESCE(SUM(monto),0) FROM finanzas
                WHERE familia_id=? AND tipo='egreso' AND strftime('%Y-%m',fecha)=?
                  AND categoria=?
            ''', (familia_id, mes_clave, r['nombre']))
            gasto = cursor.fetchone()[0] or 0
            real_pct = round(gasto / max(ing, 1) * 100, 1)
            rubros_mes.append({
                'nombre': r['nombre'],
                'color': r['color'],
                'porcentaje_objetivo': r['porcentaje_objetivo'],
                'gasto': round(gasto, 2),
                'real_pct': real_pct,
                'sobre': real_pct > (r['porcentaje_objetivo'] or 0) + 10,
                'bajo':  real_pct < (r['porcentaje_objetivo'] or 0) - 10,
            })

        meses.append({
            'mes': m,
            'mes_nombre': calendar.month_name[m][:3].capitalize(),
            'mes_clave': mes_clave,
            'ingresos': round(ing, 2),
            'egresos': round(eg, 2),
            'balance': round(ing - eg, 2),
            'rubros': rubros_mes,
        })
    conn.close()
    return meses
