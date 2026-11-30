# Escaneo dinámico con OWASP ZAP

ZAP **no está instalado** en la computadora donde se hizo esta revisión (30/11/2026), así
que no se corrió. Estos son los pasos para cuando el equipo decida instalarlo. Se descarga
solo de la página oficial (zaproxy.org) y requiere Java incluido en el instalador de Windows.

## 1. Usa una base de datos aparte

El escaneo activo manda cientos de formularios (registros, incidencias, mensajes). Para
no llenar tu base de basura, usa una base de prueba **solo en esa ventana**:

```powershell
& "C:\Program Files\MariaDB 13.0\bin\mariadb.exe" -u root -p -e "CREATE DATABASE physio_zap CHARACTER SET utf8mb4"
venv\Scripts\activate
$env:DB_NAME = 'physio_zap'      # las variables de la ventana ganan al .env
python manage.py migrate
python manage.py datos_ejemplo   # si quieres datos de ejemplo
```

## 2. Arranca el modo presentación (DEBUG=False)

En la misma ventana, igual que en `PRESENTACION.md`:

```powershell
$env:DEBUG = 'False'
$env:ALLOWED_HOSTS = '127.0.0.1,localhost'
$env:SESSION_COOKIE_SECURE = 'False'   # ZAP habla http con tu computadora
$env:CSRF_COOKIE_SECURE = 'False'
python manage.py collectstatic --noinput
python manage.py runserver
```

## 3. Escaneo básico (pasivo): seguro y rápido

En ZAP: **Automated Scan** → URL `http://127.0.0.1:8000/` → marca solo **Use traditional
spider** → **Attack**. Un escaneo pasivo solo lee las respuestas (encabezados, cookies,
errores); no intenta romper nada.

Con Docker en lugar del programa (también pasivo):

```powershell
docker run --rm -t zaproxy/zap-stable zap-baseline.py -t http://host.docker.internal:8000/
```

(agrega `host.docker.internal` a `ALLOWED_HOSTS` en esa ventana).

## 4. Escaneo activo (opcional)

Solo contra `physio_zap`, nunca contra la base real. Espera que dispare los límites:
bloqueos de axes, 429 en formularios, 413 en peticiones enormes. Eso es la app
defendiéndose, no un error. Todo queda en `registros\seguridad.log`.

## 5. Qué hallazgos esperar y qué significan

| Aviso de ZAP | Explicación |
| --- | --- |
| CSP: `style-src 'unsafe-inline'` | Conocido: lo pide el panel de Django. Los scripts sí están bloqueados |
| Cookie sin `Secure` | Porque en el paso 2 se apagó para http. Con HTTPS va encendida |
| Falta HSTS | A propósito en http local (ver `docs/seguridad/README.md`) |
| Recursos de otro dominio (Google Fonts) | Conocido; pendiente servir la fuente desde el sitio |
| "Application Error Disclosure" o rastros de Django | **No** debería salir: si sale, es un hallazgo real |

## 6. Al terminar

```powershell
Remove-Item Env:DB_NAME, Env:DEBUG, Env:ALLOWED_HOSTS, Env:SESSION_COOKIE_SECURE, Env:CSRF_COOKIE_SECURE
```

Si quieres, borra la base de prueba: `DROP DATABASE physio_zap;`
