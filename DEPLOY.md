# Cómo subir FamilyApp a producción (Railway)

Esta guía asume que nunca usaste Railway. Son 4 pasos.

## 1. Subir el código a GitHub

Si todavía no tenés un repositorio:

```
cd family_v25
git init
git add .
git commit -m "FamilyApp lista para deploy"
```

Creá un repo nuevo en GitHub (puede ser privado) y subí el código:

```
git remote add origin https://github.com/TU_USUARIO/familyapp.git
git branch -M main
git push -u origin main
```

## 2. Crear el proyecto en Railway

1. Entrá a https://railway.app y logueate con GitHub.
2. "New Project" → "Deploy from GitHub repo" → elegí tu repositorio.
3. Railway detecta automáticamente que es una app Python/Flask gracias al
   `requirements.txt`, `Procfile` y `railway.json` que ya están en el proyecto.
4. Esperá el primer build (1-2 minutos). Va a fallar el primer arranque si
   no configuraste las variables de entorno — pasá al paso 3.

## 3. Configurar variables de entorno

En el panel de tu servicio dentro de Railway, pestaña "Variables":

| Variable | Valor |
|---|---|
| `SECRET_KEY` | Una clave larga random. Generala con `python -c "import secrets; print(secrets.token_hex(32))"` |
| `DB_PATH` | `/data/basedatos.sqlite` (ver paso 4 para el volumen) |
| `FLASK_DEBUG` | `false` |

## 4. Agregar un volumen persistente (importante)

Sin esto, cada vez que Railway reinicie el contenedor (deploys, reinicios
automáticos) **perdés toda la base de datos**.

1. En el panel del servicio → pestaña "Settings" → sección "Volumes".
2. "New Volume" → Mount path: `/data`
3. Guardá. Railway reinicia el servicio automáticamente.

Como `DB_PATH=/data/basedatos.sqlite` apunta justo ahí, la base de datos
ahora vive en el volumen y sobrevive a los reinicios.

## 5. Dominio público

Railway te da un dominio gratuito tipo `tuapp.up.railway.app` automáticamente
en la pestaña "Settings" → "Networking" → "Generate Domain". Ya viene con
HTTPS incluido, no necesitás configurar nada más.

## Notas sobre límites del free tier

Railway da un crédito gratuito mensual (suele rondar los $5 USD) que para una
app de uso familiar (no es alto tráfico) normalmente alcanza sin problema.
Si se acaba el crédito, el servicio se pausa hasta el próximo mes o podés
agregar una tarjeta para seguir.

## Alternativa: Render

Si preferís Render en vez de Railway, el proceso es muy similar:

1. https://render.com → "New" → "Web Service" → conectá tu repo de GitHub.
2. Build command: `pip install -r requirements.txt`
3. Start command: `gunicorn app:app --workers 2 --threads 4 --timeout 60 --bind 0.0.0.0:$PORT`
4. Variables de entorno: las mismas que en el paso 3 de arriba.
5. Para persistencia, Render también ofrece "Disks" — montá uno en `/data`
   y usá la misma variable `DB_PATH=/data/basedatos.sqlite`.

El free tier de Render "duerme" el servicio tras 15 minutos sin tráfico y
tarda unos segundos en despertar con la primera visita — para una app
familiar esto generalmente no es un problema, pero si te molesta, el plan
pago elimina ese comportamiento.

## Verificación post-deploy

Una vez que el deploy esté arriba, probá en este orden:
1. Crear el primer usuario admin desde `/usuarios/agregar` o el flujo de
   onboarding que tenga la app.
2. Loguearte y verificar que las tareas, calendario y finanzas cargan bien.
3. Subir una foto de evidencia en una tarea para confirmar que el volumen
   persistente también guarda archivos correctamente (no solo la base de
   datos) — si las fotos de evidencia, avatares o recetas se borran al
   reiniciar, significa que esas carpetas (`static/uploads/...`) también
   necesitan vivir dentro del volumen montado.
