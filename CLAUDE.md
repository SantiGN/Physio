# Physio: app de fisioterapia (pacientes y especialistas)

## Stack
Django 6.1 + MariaDB (mysqlclient). Windows. Entorno virtual en venv/.
Configuración sensible en .env (python-decouple). Nunca leer, mostrar ni subir .env.

## Reglas
- Idioma del código y de la interfaz: español (es-mx), zona America/Mexico_City.
- Modelo de usuario propio: usuarios.Usuario (roles: paciente, doctor, soporte, admin).
- No trabajar en main: una rama por función (feature/nombre) y Pull Request.
- Antes de crear una rama, cambia a main y haz pull. Después de cada pull, recuerda correr python manage.py migrate.
- Nunca hagas pull ni stash con cambios sin commit. Para traer main a una rama, en este orden y cada paso en un comando aparte:
  1. git add -A y revisa lo agregado (git status y git diff --cached --name-only): nada de .env, media/, privado/, registros/, respaldos, claves ni contraseñas.
  2. git commit -F archivo.
  3. git fetch origin y después, aparte, git log HEAD..origin/main --oneline.
  4. Solo si salen commits nuevos: git pull origin main. Si hay conflictos, detente y avisa; no los resuelvas por tu cuenta.
  5. Corre todas las pruebas antes de hacer push.
- Si cambias un modelo, genera la migración y súbela en el mismo commit.
- No subir media/ (fotos de cédulas y títulos son datos sensibles).
- Explica cada cambio de forma sencilla: el equipo es principiante.
- En PowerShell, haz los commits siempre con git commit -F archivo, nunca con -m y texto de varias líneas.

## Diseño
Móvil primero (390 px), responsivo. Fuente Poppins.
Colores: fondo #345175, crema #F4E8D2, oscuro #0A1D36, azul claro #D3E2F5,
azul medio #7D96B5 (solo bordes), blanco #FFFFFF.
- Diseños de referencia en docs/disenos/ (PNG de 390 px, con el nombre de cada pantalla, por ejemplo "Inicio.png"). Antes de crear o cambiar una pantalla, compárala con su diseño. Si no existe, sigue el estilo de las pantallas parecidas.
- Adapta las plantillas y el CSS que ya existen; no copies el HTML de los diseños.
- Sin emojis en la interfaz (ni en textos, ni en botones, ni en mensajes). Los íconos son SVG.
- No uses solo el color para dar información: cada estado lleva también texto, borde o patrón.
- Si un diseño muestra datos que la app todavía no tiene (calificaciones, distancia), no los inventes: deja esa parte fuera hasta que exista el dato.

## Seguridad
Obligatoria para todo el código futuro.
- Toda vista que muestre o cambie un objeto (cita, chat, documento, perfil, reseña) comprueba que pertenece al usuario o que es administrador. Cada una lleva una prueba de que otro usuario recibe 404.
- Formularios con campos explícitos, nunca `fields='__all__'`. Rol, `is_staff` y `estado_verificacion` solo los cambia el administrador.
- Nunca `|safe` ni `mark_safe` con datos del usuario. Nunca SQL crudo.
- Subidas: solo JPG y PNG validados con Pillow, máximo 5 MB, imagen re-guardada, nombre aleatorio, fuera de la carpeta pública, servidas por una vista que revisa permisos.
- Límite de intentos en login, recuperar contraseña, chat, incidencias y canje de códigos.
- Límite de citas por paciente (usuarios/citas.py): máximo 1 cita futura solicitada o confirmada con el mismo especialista y máximo 3 solicitudes pendientes en total. Se valida dentro de la transacción que guarda la cita.
- Ninguna ruta devuelve listas de usuarios o datos personales en JSON.
- Buscar y ver perfiles y reseñas no requiere sesión. Escribir mensajes, solicitar o cambiar citas, escribir o comentar reseñas y reportar a un usuario sí requieren sesión, y después de iniciar sesión se regresa a la misma página. Excepción: el formulario público de Ayuda para reportar incidencias.
- Toda página nueva debe extender base.html para que tenga el aviso de sesión por inactividad (sesion.js). Si una página consulta al servidor de forma automática (por ejemplo, el chat o el calendario actualizándose solos), esas rutas no deben renovar la hora de la sesión: hay que excluirlas en usuarios/middleware.py igual que /sesion/estado/.
- Secretos solo en `.env`. El admin vive en la ruta `ADMIN_URL` del `.env`, no en `/admin/`.
- Cada vez que se agregue o cambie una función que trate datos personales (chat, reseñas, códigos, reportes, notificaciones), actualiza usuarios/legal.py y docs/legal/REVISION_LEGAL.md en la misma rama.

## Comandos
venv\Scripts\activate
python manage.py runserver
python manage.py makemigrations && python manage.py migrate
python manage.py test --noinput   (siempre con --noinput; en pruebas las contraseñas usan MD5 rápido, ver config/settings.py)
