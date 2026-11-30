# Seguridad de Physio

Documentos de esta carpeta:

| Archivo | Para qué |
| --- | --- |
| [modelo-amenazas.md](modelo-amenazas.md) | Qué puede atacar alguien (el profesor) y cómo está protegido |
| [asvs-nivel1.md](asvs-nivel1.md) | Lista de verificación OWASP ASVS nivel 1: qué cumple y qué no |
| [doble-factor.md](doble-factor.md) | Cómo activar la verificación en dos pasos del administrador |
| [respaldos.md](respaldos.md) | Respaldar, restaurar y crear un usuario de MariaDB que no sea root |
| [tareas-programadas.md](tareas-programadas.md) | Programar recordatorios y respaldos en Windows |
| [escaneo-zap.md](escaneo-zap.md) | Escaneo dinámico con OWASP ZAP (cuando lo instalen) |

## Herramientas y cómo correrlas

Todas se corren desde la carpeta del proyecto, con el venv activado. **Ninguna lee el `.env`.**

```powershell
pip install bandit pip-audit            # solo para revisar; no van en requirements.txt
bandit -r config usuarios manage.py -x usuarios/migrations
pip-audit -r requirements.txt
python manage.py test --noinput
$env:DEBUG = 'False'; python manage.py check --deploy; Remove-Item Env:DEBUG
```

**semgrep** no se instala en el venv del proyecto: con Python 3.15 su dependencia
`ruamel.yaml.clib` no tiene versión lista y necesita compilador. Se instaló aparte (otro
venv, sin esa pieza opcional) y se corrió con `--metrics=off` (no manda datos a semgrep.dev):

```powershell
semgrep scan --metrics=off --config p/django --config p/python --config p/secrets --config p/xss --exclude venv --exclude staticfiles --exclude privado --exclude media --exclude registros --exclude .env .
```

## Resultados de la revisión del 30 de noviembre de 2026 (rama chore/seguridad-2)

### bandit 1.9.4: 0 hallazgos en el código de la app

Los 17 avisos (todos de severidad baja) están en archivos de **pruebas**:

| Aviso | Dónde | Por qué es falso positivo |
| --- | --- | --- |
| B105/B106 "contraseña escrita en el código" | `tests*.py` | Son contraseñas de mentira para las pruebas (`'mala'`, `'Fisio-2026-segura'`), en una base de datos temporal que se borra al terminar |
| B404/B603 "uso de subprocess" | `tests_ajustes.py` | Abre un Python nuevo para leer los ajustes; la lista de argumentos es fija, sin shell |

En `usuarios/management/commands/respaldar.py` y `tests_seguridad_2.py` se marcó `# nosec`
con la razón escrita al lado: corren `mysqldump` o Python con una lista fija de argumentos,
sin shell y sin nada escrito por usuarios.

### semgrep 1.187: 5 avisos, todos falsos positivos

`django-no-csrf-token` en 5 plantillas (`chat/conversacion.html`, `includes/form_horario.html`,
`promociones/proponer.html`, `usuarios/confirmar_cita.html` y el `motivo.html` del panel).
Los 5 formularios **sí tienen** `{% csrf_token %}` en la línea siguiente; la regla de semgrep
se confunde con formularios largos. Se comprobó en todas las plantillas que cada `<form method="post">`
tiene su `{% csrf_token %}`, y `CsrfViewMiddleware` rechaza cualquier POST sin token
(`tests_seguridad.CsrfTests`). Las reglas de secretos (`p/secrets`) no encontraron nada.

### pip-audit 2.10: sin vulnerabilidades conocidas

En `requirements.txt` (incluidos `pyotp` y `qrcode`, nuevos en esta rama).

### Secretos en el historial de git

No había `gitleaks` instalado; se revisó con `git log -p` todo el historial (todas las ramas):

- `.env` nunca se subió.
- `SECRET_KEY` siempre se leyó del `.env`; nunca hubo una clave `django-insecure-...`.
- `.env.example` solo tuvo valores de ejemplo.
- Lo único con forma de clave es la clave Fernet **de pruebas** de `config/settings.py`
  (commit `dec366b`). Es pública a propósito y solo se usa en `manage.py test`. Desde esta
  rama, `python manage.py check` avisa (`usuarios.W002`) si alguien la copia a su `.env`.

### `check --deploy` con DEBUG=False

| Aviso | Qué hacer |
| --- | --- |
| `mail.E001` correo de consola | A propósito: por ahora el correo sale en la consola. Al contratar un proveedor de correo se cambia `MAILERS` |
| `security.W004` sin HSTS | A propósito en la demo local (http). Con HTTPS en todo el sitio: `SECURE_HSTS_SECONDS=31536000` en el `.env` |
| `security.W008` sin redirección a HTTPS | Igual: `SECURE_SSL_REDIRECT=True` solo cuando el sitio tenga HTTPS |

Ya no salen W012 ni W016 (cookies sin `Secure`): con `DEBUG=False` ahora son `Secure` solas.
