# Respaldos (RNF-10)

## Qué se respalda

`python manage.py respaldar` crea una carpeta nueva con la fecha, por ejemplo
`D:\RespaldosPhysio\physio-20261130-020000\`, con:

| Archivo | Qué es |
| --- | --- |
| `base.sql` | Toda la base de datos (`mariadb-dump --single-transaction`, sin detener la app) |
| `privado.zip` | La carpeta privada (`DOCUMENTOS_PRIVADOS_ROOT`) |
| `LEEME.txt` | Fecha y huella SHA-256 de cada archivo (si no coincide, el archivo se dañó) |

Después borra las carpetas `physio-...` de más de `--dias` días (14 por defecto). Nunca
borra otra cosa.

> **Importante: la clave va aparte.** En `privado.zip` los títulos, las cédulas y las
> imágenes de incidencias y reportes siguen **cifrados**, igual que en el disco. Sin
> `DOCUMENTOS_CLAVE` no sirven. La clave **no** se copia al respaldo, a propósito: si
> alguien se roba el respaldo, no puede ver los documentos. Guarda una copia de la clave
> en otro lugar (por ejemplo, un gestor de contraseñas o una memoria USB guardada aparte).
> Si pierdes la clave, los documentos del respaldo no se pueden recuperar.
> La semilla del doble factor (en `base.sql`) también está cifrada con esa clave.
> Si cambias la clave (`rotar-clave.md`), los respaldos de antes siguen con la clave
> **vieja**: guárdala hasta que esos respaldos se borren.

## Configuración

En tu `.env` (opcional; ver `.env.example`):

```
RESPALDOS_DIR=D:\RespaldosPhysio
```

Si no lo pones, se usa `C:\Users\<tu usuario>\RespaldosPhysio`. La carpeta **debe estar
fuera del proyecto** (el comando se niega si está dentro, para que no se suba a git).
Mejor aún en otro disco o en una memoria externa.

El comando busca `mariadb-dump` solo (PATH o `C:\Program Files\MariaDB*\bin`). Si no lo
encuentra, agrega `MYSQLDUMP=` con la ruta completa en el `.env`.

## Correrlo

```powershell
venv\Scripts\activate
python manage.py respaldar               # 14 días
python manage.py respaldar --dias 30
```

Para que corra solo cada día: [tareas-programadas.md](tareas-programadas.md).

La contraseña de MariaDB no aparece en la línea de comandos: el comando la pasa en un
archivo temporal que borra al terminar.

## Restaurar

Hazlo primero en una base de prueba para comprobar que el respaldo sirve.

1. **Crea la base vacía** (cambia `physio` si vas a probar en otra, por ejemplo `physio_prueba`):
   ```powershell
   & "C:\Program Files\MariaDB 13.0\bin\mariadb.exe" -u root -p -e "CREATE DATABASE physio CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
   ```
2. **Carga `base.sql`** (con `/` en la ruta; PowerShell no acepta `<`):
   ```powershell
   & "C:\Program Files\MariaDB 13.0\bin\mariadb.exe" -u root -p physio -e "source D:/RespaldosPhysio/physio-20261130-020000/base.sql"
   ```
3. **Revisa las huellas** antes de descomprimir:
   ```powershell
   Get-FileHash D:\RespaldosPhysio\physio-20261130-020000\privado.zip -Algorithm SHA256
   ```
   Compárala con la de `LEEME.txt`.
4. **Devuelve la carpeta privada** (con la app detenida):
   ```powershell
   Expand-Archive D:\RespaldosPhysio\physio-20261130-020000\privado.zip -DestinationPath privado\documentos
   ```
   (`privado\documentos` es el valor por defecto de `DOCUMENTOS_PRIVADOS_ROOT`.)
5. **Pon la misma `DOCUMENTOS_CLAVE`** que tenía el sistema cuando se hizo el respaldo.
6. Comprueba:
   ```powershell
   python manage.py migrate
   python manage.py check
   python manage.py cifrar_documentos --simulacro   # debe decir "Con error: 0"
   ```
   y abre en el panel la foto de una solicitud de verificación.

## Usuario de MariaDB que no sea root

Hoy el `.env.example` usa `DB_USER=root`. Si alguien lograra una inyección SQL o leyera el
`.env`, con `root` tendría **todas** las bases de la computadora. Con un usuario propio solo
tendría la de Physio.

1. Abre la consola de MariaDB como root:
   ```powershell
   & "C:\Program Files\MariaDB 13.0\bin\mariadb.exe" -u root -p
   ```
2. Crea el usuario (cambia la contraseña por una larga y nueva; **no** la escribas en ningún
   archivo del repositorio):
   ```sql
   CREATE USER 'physio_app'@'localhost' IDENTIFIED BY 'escribe-aqui-una-contrasena-larga';
   CREATE USER 'physio_app'@'127.0.0.1' IDENTIFIED BY 'escribe-aqui-una-contrasena-larga';

   -- Lo que necesita la app y "migrate" (crear y cambiar tablas e índices), solo en physio
   GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX, DROP, REFERENCES,
         LOCK TABLES, SHOW VIEW, TRIGGER
     ON physio.* TO 'physio_app'@'localhost', 'physio_app'@'127.0.0.1';

   -- "python manage.py test" crea y borra la base test_physio
   GRANT ALL PRIVILEGES ON test_physio.* TO 'physio_app'@'localhost', 'physio_app'@'127.0.0.1';

   FLUSH PRIVILEGES;
   ```
   Se crean dos (`localhost` y `127.0.0.1`) porque según cómo se conecte, MariaDB lo ve
   con uno u otro nombre.
3. En **tu `.env`** (no en `.env.example`) cambia solo estas dos líneas:
   ```
   DB_USER=physio_app
   DB_PASSWORD=la-contrasena-que-pusiste
   ```
4. Comprueba: `python manage.py check`, `python manage.py migrate`,
   `python manage.py test --noinput` y `python manage.py respaldar`.
5. Guarda la contraseña de root aparte y deja de usarla para la app.

Con este usuario, la app **no** puede tocar otras bases, crear usuarios ni leer archivos
de la computadora con SQL (`FILE`), que es justo lo que se busca.
