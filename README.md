# Physio

## Instalación

Pasos para instalar y correr Physio en Windows con MariaDB. Los comandos se copian y pegan
en **PowerShell**, dentro de la carpeta del proyecto.

### 1. Requisitos

- **Python 3.12 o más nuevo** (Django 6.1 no funciona con versiones anteriores). Al
  instalarlo, marca la casilla **"Add python.exe to PATH"**.
- **MariaDB** (servidor). Durante la instalación te pide una contraseña para el usuario
  `root`: anótala, la vas a necesitar en el paso 5.

Para comprobar que Python quedó instalado:

```powershell
python --version
```

### 2. Descargar el proyecto

Con Git:

```powershell
git clone https://github.com/SantiGN/Physio.git
cd Physio
```

O sin Git: en GitHub, botón **Code → Download ZIP**, descomprímelo y abre PowerShell dentro
de la carpeta que contiene `manage.py`.

### 3. Crear la base de datos en MariaDB

Abre el cliente de MariaDB (por ejemplo, "MySQL Client (MariaDB)" en el menú Inicio, o
HeidiSQL), entra con el usuario `root` y ejecuta:

```sql
CREATE DATABASE physio CHARACTER SET utf8mb4;
```

### 4. Crear el entorno virtual e instalar las dependencias

```powershell
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
```

Después de `activate`, la línea de PowerShell empieza con `(venv)`. Si PowerShell no deja
ejecutar `activate` por la política de scripts, corre una vez
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` y vuelve a intentarlo.

`requirements.txt` ya incluye `mysqlclient`, el conector de Python con MariaDB; no hace
falta instalar nada más.

### 5. Crear el archivo `.env`

El proyecto lee su configuración de un archivo `.env` que no está en el repositorio. Cópialo
del ejemplo:

```powershell
Copy-Item .env.example .env
notepad .env
```

En el Bloc de notas llena estas tres líneas:

| Línea | Qué poner |
| --- | --- |
| `DB_PASSWORD=` | La contraseña de `root` de MariaDB (paso 1). |
| `SECRET_KEY=` | El resultado del primer comando de abajo. |
| `DOCUMENTOS_CLAVE=` | El resultado del segundo comando de abajo. |

Genera cada clave con estos comandos (con el venv activado) y pega el resultado después del
`=`, sin espacios ni comillas:

```powershell
# SECRET_KEY
python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"

# DOCUMENTOS_CLAVE (cifra las fotos de cédulas y títulos y el doble factor)
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Lo demás puede quedarse como viene (`DB_NAME=physio`, `DB_USER=root`, `DEBUG=True`,
`ADMIN_URL=panel-interno/`). Guarda el archivo.

### 6. Preparar la base y abrir la app

```powershell
python manage.py migrate
python manage.py datos_ejemplo
python manage.py runserver
```

- `migrate` crea las tablas.
- `datos_ejemplo` crea las cuentas, citas, reseñas, chats y códigos de descuento de ejemplo.
  Solo funciona con `DEBUG=True`. Se puede repetir sin duplicar datos.
- `runserver` arranca la app. Abre **http://127.0.0.1:8000** en el navegador. Para
  detenerla, `Ctrl + C` en PowerShell.

La próxima vez solo hace falta:

```powershell
venv\Scripts\activate
python manage.py runserver
```

### 7. Cuentas de ejemplo

Todas usan la misma contraseña: **`Physio-Ejemplo-2026`**. Se entra en
**http://127.0.0.1:8000/entrar/** con el usuario de la tabla.

| Usuario | Rol | Para qué sirve |
| --- | --- | --- |
| `ejemplo_ana` | Paciente | La más completa: citas en todos los estados, chats con mensajes sin leer, una cita por calificar, un código de descuento aplicado y notificaciones. |
| `ejemplo_luis` | Paciente | Tiene reseñas escritas y comentarios. |
| `ejemplo_maria`, `ejemplo_jose`, `ejemplo_carmen`, `ejemplo_pedro` | Paciente | Autores de otras reseñas de ejemplo. |
| `ejemplo_laura` | Especialista (verificada) | Fisioterapia deportiva. Recibe la solicitud de cita y los mensajes de Ana, tiene reseñas y códigos de descuento. |
| `ejemplo_carlos` | Especialista (verificado) | Fisioterapia neurológica. Tiene una contrapropuesta de código pendiente. |
| `ejemplo_sofia` | Especialista (verificada) | Fisioterapia geriátrica, en Guadalajara. |
| `ejemplo_diego` | Especialista (verificado) | Fisioterapia pediátrica, en Monterrey. |
| `ejemplo_marta` | Especialista (pendiente) | Su verificación todavía no se aprueba: no aparece en las búsquedas. |
| `ejemplo_soporte` | Soporte | Atiende incidencias y reportes. |
| `ejemplo_marketing` | Marketing | Propone códigos de descuento a los especialistas. |

Además hay otros 45 especialistas de ejemplo en varias ciudades (por ejemplo
`ejemplo_alejandro`, `ejemplo_gabriela`, `ejemplo_daniela`) para probar la búsqueda y los
filtros; usan la misma contraseña.

No hay administrador de ejemplo: se crea en el paso siguiente.

### 8. Entrar al panel de administración

1. Crea tu propio usuario administrador (con el venv activado):

   ```powershell
   python manage.py createsuperuser
   ```

   Sugerencia de usuario: `profesor`. Te pide un correo y una contraseña que tú eliges
   (mínimo 10 caracteres).
2. Con `runserver` corriendo, abre **http://127.0.0.1:8000/panel-interno/** (es la ruta de
   `ADMIN_URL` en tu `.env`) y entra con ese usuario y contraseña.
3. **La primera vez** Physio te pide activar la verificación en dos pasos:
   - Instala **Google Authenticator** en tu celular.
   - En la app: botón **+** → **Escanear un código QR** y escanea el QR de la pantalla. Si
     la cámara no lo lee, escribe a mano la clave que aparece debajo del QR.
   - Escribe en **Código** los 6 dígitos que muestra la app y pulsa **Activar**.
   - Aparecen **10 códigos de respaldo**. Guárdalos: no se vuelven a mostrar y sirven si
     pierdes el celular.
4. Las siguientes veces, después de la contraseña, solo escribe el código de 6 dígitos de la
   app. La hora del celular debe estar en automático.

Si pierdes el celular y los códigos de respaldo:

```powershell
python manage.py quitar_doble_factor profesor
```

Al volver a entrar al panel te pedirá activarlo de nuevo. Más detalles en
[docs/seguridad/doble-factor.md](docs/seguridad/doble-factor.md).
