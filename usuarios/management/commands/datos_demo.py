"""Crea especialistas y pacientes de demostración (nombres inventados).

Uso:
    python manage.py datos_demo           crea o actualiza los datos
    python manage.py datos_demo --borrar  borra solo las cuentas demo_

Solo crea datos con DEBUG=True: son cuentas con una contraseña conocida.
La contraseña sale de DEMO_PASSWORD en el archivo .env (no está en el código).

Crea 6 especialistas ya verificados y 2 pacientes. Todos los usuarios llevan el
prefijo demo_ y el correo @demo.invalid (".invalid" es un dominio que nunca
existe, así que jamás se manda un correo real). Ninguno es staff ni superusuario.
Si lo corres otra vez no duplica nada: actualiza las cuentas que ya existen.

Es un comando distinto de datos_ejemplo (que crea 50 especialistas con prefijo ejemplo_).
"""

from datetime import date, time

from decouple import config
from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from usuarios.especialidades import ESPECIALIDADES
from usuarios.models import HorarioAtencion, PerfilEspecialista, Usuario

PREFIJO = 'demo_'
DOMINIO = '@demo.invalid'

(ORTO, NEURO, CARDIO, SUELO, ONCO, REUMA, MENTAL, DEPORTIVA, PEDIA, GERIA,
 LABORAL, COMUNITARIA, MANUAL, ACUATICA, ACUPUNTURA, ELECTRO, DERMA) = ESPECIALIDADES

# Los 6 especialistas, todos con los datos escritos aquí (nada al azar).
# Repartidos en 3 estados y 5 municipios, para que los filtros tengan qué mostrar.
ESPECIALISTAS = [
    {
        'usuario': 'demo_aurora', 'nombre': 'Aurora', 'apellidos': 'Demo Alfa',
        'telefono': '55 0000 0001', 'mostrar_telefono': True,
        'especialidad': DEPORTIVA, 'estado': 'Ciudad de México',
        'ciudad': 'Ciudad de México', 'municipio': 'Coyoacán',
        'direccion': 'Calle Ficticia 101, Colonia Demostración',
        'precio_min': 600, 'precio_max': 900, 'fecha_nacimiento': date(1990, 3, 14),
        'credenciales': 'Licenciatura en Fisioterapia (escuela inventada). '
                        'Certificación ficticia en vendaje neuromuscular.',
        'trayectoria': '8 años de experiencia inventada con corredores y futbolistas.',
    },
    {
        'usuario': 'demo_baltasar', 'nombre': 'Baltasar', 'apellidos': 'Demo Beta',
        'telefono': '55 0000 0002', 'mostrar_telefono': False,
        'especialidad': NEURO, 'estado': 'Ciudad de México',
        'ciudad': 'Ciudad de México', 'municipio': 'Cuauhtémoc',
        'direccion': 'Avenida Imaginaria 202, Colonia Demostración',
        'precio_min': 700, 'precio_max': 1100, 'fecha_nacimiento': date(1984, 7, 2),
        'credenciales': 'Licenciatura en Terapia Física (escuela inventada). '
                        'Maestría ficticia en neurorrehabilitación.',
        'trayectoria': '14 años de experiencia inventada en rehabilitación neurológica.',
    },
    {
        'usuario': 'demo_celeste', 'nombre': 'Celeste', 'apellidos': 'Demo Gamma',
        'telefono': '33 0000 0003', 'mostrar_telefono': True,
        'especialidad': GERIA, 'estado': 'Jalisco',
        'ciudad': 'Guadalajara', 'municipio': 'Guadalajara',
        'direccion': 'Calle Fantasía 303, Colonia Demostración',
        'precio_min': 500, 'precio_max': 800, 'fecha_nacimiento': date(1992, 11, 21),
        'credenciales': 'Licenciatura en Fisioterapia (escuela inventada). '
                        'Diplomado ficticio en gerontología.',
        'trayectoria': '7 años de experiencia inventada con adultos mayores.',
    },
    {
        'usuario': 'demo_dante', 'nombre': 'Dante', 'apellidos': 'Demo Delta',
        'telefono': '33 0000 0004', 'mostrar_telefono': True,
        'especialidad': PEDIA, 'estado': 'Jalisco',
        'ciudad': 'Guadalajara', 'municipio': 'Zapopan',
        'direccion': 'Avenida Quimera 404, Colonia Demostración',
        'precio_min': 550, 'precio_max': 850, 'fecha_nacimiento': date(1988, 5, 9),
        'credenciales': 'Licenciatura en Terapia Física (escuela inventada). '
                        'Certificación ficticia en estimulación temprana.',
        'trayectoria': '10 años de experiencia inventada con niñas y niños.',
    },
    {
        'usuario': 'demo_esmeralda', 'nombre': 'Esmeralda', 'apellidos': 'Demo Épsilon',
        'telefono': '81 0000 0005', 'mostrar_telefono': False,
        'especialidad': MANUAL, 'estado': 'Nuevo León',
        'ciudad': 'Monterrey', 'municipio': 'Monterrey',
        'direccion': 'Calle Espejismo 505, Colonia Demostración',
        'precio_min': 650, 'precio_max': 950, 'fecha_nacimiento': date(1986, 1, 30),
        'credenciales': 'Licenciatura en Fisioterapia (escuela inventada). '
                        'Certificación ficticia en terapia manual.',
        'trayectoria': '12 años de experiencia inventada en dolor de espalda y cuello.',
    },
    {
        'usuario': 'demo_fausto', 'nombre': 'Fausto', 'apellidos': 'Demo Zeta',
        'telefono': '81 0000 0006', 'mostrar_telefono': True,
        'especialidad': ACUPUNTURA, 'estado': 'Nuevo León',
        'ciudad': 'Monterrey', 'municipio': 'San Pedro Garza García',
        'direccion': 'Avenida Utopía 606, Colonia Demostración',
        'precio_min': 600, 'precio_max': 1000, 'fecha_nacimiento': date(1991, 9, 17),
        'credenciales': 'Licenciatura en Fisioterapia (escuela inventada). '
                        'Certificación ficticia en punción seca.',
        'trayectoria': '6 años de experiencia inventada en puntos gatillo y contracturas.',
    },
]

PACIENTES = [
    ('demo_gaspar', 'Gaspar', 'Paciente Uno'),
    ('demo_hortensia', 'Hortensia', 'Paciente Dos'),
]

# Horarios (día, inicio, fin). Días: 0 = lunes ... 5 = sábado (como HorarioAtencion.DiaSemana).
# Se reparten en orden entre los especialistas, así siempre da lo mismo.
LUNES_A_VIERNES = (0, 1, 2, 3, 4)
PLANTILLAS_HORARIO = [
    [(LUNES_A_VIERNES, 9, 13)],                                  # mañanas
    [(LUNES_A_VIERNES, 15, 20)],                                 # tardes
    [(LUNES_A_VIERNES, 9, 13), (LUNES_A_VIERNES, 16, 19)],       # mañana y tarde
    [(LUNES_A_VIERNES, 8, 12), ((5,), 9, 14)],                   # mañanas y sábado
    [((1, 3), 14, 19), ((5,), 10, 14)],                          # martes, jueves y sábado
    [((0, 2, 4), 10, 14), ((0, 2, 4), 15, 18)],                  # lunes, miércoles y viernes
]


def horario_de(posicion):
    """Rangos (día, inicio, fin) del especialista número `posicion`."""
    plantilla = PLANTILLAS_HORARIO[posicion % len(PLANTILLAS_HORARIO)]
    return [(dia, time(inicio), time(fin))
            for dias, inicio, fin in plantilla for dia in dias]


def contrasena_demo():
    """La contraseña de las cuentas demo: viene de DEMO_PASSWORD en el .env."""
    return config('DEMO_PASSWORD', default='')


def cuentas_demo():
    """Solo las cuentas de demostración.

    Se piden TRES cosas a la vez (prefijo, correo @demo.invalid y sin permisos de
    administración) para que, aunque alguien se registre con un nombre de usuario
    que empiece con demo_, nunca se borre una cuenta real ni una de administrador.
    """
    return Usuario.objects.filter(
        username__startswith=PREFIJO, email__endswith=DOMINIO,
        is_staff=False, is_superuser=False)


class Command(BaseCommand):
    help = 'Crea especialistas y pacientes de demostración (solo para desarrollo).'

    def add_arguments(self, parser):
        parser.add_argument(
            '--borrar', action='store_true',
            help='Borra las cuentas demo_ y todo lo suyo, en lugar de crearlas.')

    def handle(self, *args, **opciones):
        if opciones['borrar']:
            self._borrar()
            return

        if not settings.DEBUG:
            raise CommandError(
                'Este comando solo se usa en desarrollo (DEBUG=True): '
                'crea cuentas con una contraseña conocida.')
        contrasena = contrasena_demo()
        if not contrasena:
            raise CommandError(
                'Falta DEMO_PASSWORD en el archivo .env. Escribe ahí la contraseña '
                'que tendrán las cuentas demo (mira .env.example).')

        # Cifrar una contraseña es lento a propósito: se cifra una vez y se reusa.
        cifrada = make_password(contrasena)

        with transaction.atomic():  # todo o nada
            for usuario, nombre, apellidos in PACIENTES:
                self._cuenta(usuario, nombre, apellidos, Usuario.Rol.PACIENTE, cifrada)

            for posicion, datos in enumerate(ESPECIALISTAS):
                cuenta = self._cuenta(
                    datos['usuario'], datos['nombre'], datos['apellidos'],
                    Usuario.Rol.DOCTOR, cifrada,
                    telefono=datos['telefono'], mostrar_telefono=datos['mostrar_telefono'])
                # update_or_create: si el perfil ya existe lo actualiza (no duplica)
                PerfilEspecialista.objects.update_or_create(
                    usuario=cuenta,
                    defaults={
                        'especialidad': datos['especialidad'],
                        'estado': datos['estado'],
                        'ciudad': datos['ciudad'],
                        'municipio': datos['municipio'],
                        'direccion': datos['direccion'],
                        'estado_verificacion': PerfilEspecialista.Verificacion.VERIFICADO,
                        'motivo_rechazo': '',
                        'precio_min': datos['precio_min'],
                        'precio_max': datos['precio_max'],
                        'fecha_nacimiento': datos['fecha_nacimiento'],
                        'credenciales': datos['credenciales'],
                        'trayectoria': datos['trayectoria'],
                    })
                # Horario: se borra y se vuelve a crear, así correrlo otra vez no duplica
                HorarioAtencion.objects.filter(especialista=cuenta).delete()
                HorarioAtencion.objects.bulk_create([
                    HorarioAtencion(especialista=cuenta, dia_semana=dia,
                                    hora_inicio=inicio, hora_fin=fin)
                    for dia, inicio, fin in horario_de(posicion)])

        self.stdout.write(self.style.SUCCESS(
            f'Listo: {len(ESPECIALISTAS)} especialistas verificados y '
            f'{len(PACIENTES)} pacientes de demostración.'))
        self.stdout.write('Usuarios: demo_<nombre> (por ejemplo demo_aurora, demo_gaspar).')
        self.stdout.write('La contraseña es la de DEMO_PASSWORD en tu .env.')

    def _cuenta(self, usuario, nombre, apellidos, rol, contrasena_cifrada,
                telefono='', mostrar_telefono=False):
        """Crea la cuenta o la actualiza si ya existe (así no se duplica)."""
        cuenta, _ = Usuario.objects.update_or_create(
            username=usuario,
            defaults={
                'email': f'{usuario}{DOMINIO}',
                'first_name': nombre,
                'last_name': apellidos,
                'rol': rol,
                'telefono': telefono,
                'mostrar_telefono': mostrar_telefono,
                'terminos_aceptados_en': timezone.now(),
                'password': contrasena_cifrada,
                # Nunca administradores, aunque la cuenta ya existiera con otros valores
                'is_staff': False,
                'is_superuser': False,
                'is_active': True,
            },
        )
        return cuenta

    def _borrar(self):
        """Borra las cuentas demo y, en cascada, su perfil, horarios y solicitudes."""
        with transaction.atomic():
            cuentas = cuentas_demo()
            total = cuentas.count()  # se cuenta antes: delete() cuenta también lo borrado en cascada
            cuentas.delete()
        self.stdout.write(self.style.SUCCESS(f'Se borraron {total} usuarios demo.'))
