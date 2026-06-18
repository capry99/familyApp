from datetime import datetime


def calcular_edad(fecha_nacimiento_str):
    """Calcula la edad a partir de una fecha de nacimiento en formato YYYY-MM-DD."""
    try:
        nacimiento = datetime.strptime(fecha_nacimiento_str, "%Y-%m-%d")
        hoy = datetime.today()
        return hoy.year - nacimiento.year - (
            (hoy.month, hoy.day) < (nacimiento.month, nacimiento.day)
        )
    except Exception:
        return 0
