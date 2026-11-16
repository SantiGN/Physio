# Physio: app de fisioterapia (pacientes y especialistas)

## Stack
Django 6.1 + MariaDB (mysqlclient). Windows. Entorno virtual en venv/.
Configuración sensible en .env (python-decouple). Nunca leer, mostrar ni subir .env.

## Reglas
- Idioma del código y de la interfaz: español (es-mx), zona America/Mexico_City.
- Modelo de usuario propio: usuarios.Usuario (roles: paciente, doctor, soporte, admin).
- No trabajar en main: una rama por función (feature/nombre) y Pull Request.
- Si cambias un modelo, genera la migración y súbela en el mismo commit.
- No subir media/ (fotos de cédulas y títulos son datos sensibles).
- Explica cada cambio de forma sencilla: el equipo es principiante.

## Diseño
Móvil primero (390 px), responsivo. Fuente Poppins.
Colores: fondo #345175, crema #F4E8D2, oscuro #0A1D36, azul claro #D3E2F5,
azul medio #7D96B5 (solo bordes), blanco #FFFFFF.

## Comandos
venv\Scripts\activate
python manage.py runserver
python manage.py makemigrations && python manage.py migrate
