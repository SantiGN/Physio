"""Crea pacientes y especialistas de ejemplo para desarrollo.

Uso:
    python manage.py datos_ejemplo           crea o actualiza los datos
    python manage.py datos_ejemplo --borrar  borra solo las cuentas de ejemplo

Solo funciona con DEBUG=True: crea cuentas con una contraseña conocida.
"""

from datetime import date

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from usuarios.models import PerfilEspecialista, Usuario

CONTRASENA_EJEMPLO = 'Physio-Ejemplo-2026'
PREFIJO = 'ejemplo_'  # así se distinguen de las cuentas reales

VERIFICADO = PerfilEspecialista.Verificacion.VERIFICADO
PENDIENTE = PerfilEspecialista.Verificacion.PENDIENTE

# usuario, nombre, apellidos, especialidad, ciudad, estado, dirección, teléfono, verificación
ESPECIALISTAS = [
    ('ejemplo_laura', 'Laura', 'Méndez Ruiz', 'Fisioterapia deportiva',
     'Ciudad de México', 'Ciudad de México', 'Av. Insurgentes Sur 1234, Del Valle',
     '55 1234 5678', VERIFICADO),
    ('ejemplo_carlos', 'Carlos', 'Hernández Soto', 'Rehabilitación neurológica',
     'Ciudad de México', 'Ciudad de México', 'Calz. de Tlalpan 456, Coyoacán',
     '55 2345 6789', VERIFICADO),
    ('ejemplo_sofia', 'Sofía', 'Ramírez Ortega', 'Fisioterapia geriátrica',
     'Guadalajara', 'Jalisco', 'Av. Vallarta 789, Arcos Vallarta',
     '33 3456 7890', VERIFICADO),
    ('ejemplo_diego', 'Diego', 'Torres Vega', 'Fisioterapia pediátrica',
     'Monterrey', 'Nuevo León', 'Av. Constitución 321, Centro',
     '81 4567 8901', VERIFICADO),
    ('ejemplo_marta', 'Marta', 'Jiménez Cruz', 'Fisioterapia respiratoria',
     'Ciudad de México', 'Ciudad de México', 'Av. Universidad 654, Narvarte',
     '55 5678 9012', PENDIENTE),
]

# Datos del perfil público (RF-06), por usuario. Todo inventado.
DETALLES_PERFIL = {
    'ejemplo_laura': {
        'precio_min': 600, 'precio_max': 900,
        'fecha_nacimiento': date(1988, 4, 12),
        'credenciales': 'Licenciada en Fisioterapia (UNAM). '
                        'Certificación en vendaje neuromuscular.',
        'trayectoria': '10 años atendiendo a corredores y futbolistas amateur. '
                       'Fisioterapeuta de un club deportivo en Coyoacán.',
    },
    'ejemplo_carlos': {
        'precio_min': 700, 'precio_max': 1100,
        'fecha_nacimiento': date(1982, 9, 3),
        'credenciales': 'Licenciado en Terapia Física. '
                        'Maestría en Neurorrehabilitación.',
        'trayectoria': '15 años en rehabilitación tras infarto cerebral y lesión medular. '
                       'Trabajó en un hospital público de la CDMX.',
    },
    'ejemplo_sofia': {
        'precio_min': 500, 'precio_max': 800,
        'fecha_nacimiento': date(1991, 1, 27),
        'credenciales': 'Licenciada en Fisioterapia (UdeG). '
                        'Diplomado en Gerontología.',
        'trayectoria': '8 años trabajando con adultos mayores: equilibrio, '
                       'prevención de caídas y artrosis. Atiende también a domicilio.',
    },
    'ejemplo_diego': {
        'precio_min': 550, 'precio_max': 850,
        'fecha_nacimiento': date(1993, 6, 18),
        'credenciales': 'Licenciado en Terapia Física (UANL). '
                        'Certificación en estimulación temprana.',
        'trayectoria': '6 años con niñas y niños con retraso motor y parálisis cerebral.',
    },
    'ejemplo_marta': {
        'precio_min': 650, 'precio_max': 950,
        'fecha_nacimiento': date(1986, 11, 5),
        'credenciales': 'Licenciada en Fisioterapia. '
                        'Especialidad en Fisioterapia Cardiorrespiratoria.',
        'trayectoria': '12 años en rehabilitación pulmonar, asma y recuperación post-COVID.',
    },
}

# usuario, nombre, apellidos
PACIENTES = [
    ('ejemplo_ana', 'Ana', 'López García'),
    ('ejemplo_luis', 'Luis', 'Martínez Flores'),
]


class Command(BaseCommand):
    help = 'Crea pacientes y especialistas de ejemplo (solo para desarrollo).'

    def add_arguments(self, parser):
        parser.add_argument(
            '--borrar', action='store_true',
            help='Borra las cuentas de ejemplo en lugar de crearlas.')

    def handle(self, *args, **opciones):
        if not settings.DEBUG:
            raise CommandError(
                'Este comando solo se usa en desarrollo (DEBUG=True): '
                'crea cuentas con una contraseña conocida.')

        if opciones['borrar']:
            cuentas = Usuario.objects.filter(username__startswith=PREFIJO)
            total = cuentas.count()
            cuentas.delete()  # sus perfiles se borran con ellas
            self.stdout.write(self.style.SUCCESS(f'Se borraron {total} cuentas de ejemplo.'))
            return

        perfiles = {}  # usuario -> perfil, para imprimir la dirección de cada uno
        with transaction.atomic():  # todo o nada
            for usuario, nombre, apellidos in PACIENTES:
                self._cuenta(usuario, nombre, apellidos, Usuario.Rol.PACIENTE)

            for (usuario, nombre, apellidos, especialidad, ciudad, estado,
                 direccion, telefono, verificacion) in ESPECIALISTAS:
                cuenta = self._cuenta(usuario, nombre, apellidos, Usuario.Rol.DOCTOR,
                                      telefono=telefono)
                perfiles[usuario], _ = PerfilEspecialista.objects.update_or_create(
                    usuario=cuenta,
                    defaults={
                        'especialidad': especialidad,
                        'ciudad': ciudad,
                        'estado': estado,
                        'direccion': direccion,
                        'estado_verificacion': verificacion,
                        **DETALLES_PERFIL[usuario],
                    },
                )

        self.stdout.write(self.style.SUCCESS(
            f'Listo: {len(ESPECIALISTAS)} especialistas y {len(PACIENTES)} pacientes de ejemplo.'))
        self.stdout.write(f'Contraseña de todas las cuentas: {CONTRASENA_EJEMPLO}')
        for especialista in ESPECIALISTAS:
            usuario, verificacion = especialista[0], especialista[-1]
            linea = f'  {usuario}  (especialista, {verificacion})'
            if verificacion == VERIFICADO:
                linea += f'  perfil: {reverse("perfil_especialista", args=[perfiles[usuario].pk])}'
            self.stdout.write(linea)
        for paciente in PACIENTES:
            self.stdout.write(f'  {paciente[0]}  (paciente)')

    def _cuenta(self, usuario, nombre, apellidos, rol, telefono=''):
        """Crea la cuenta o la actualiza si ya existe (así no se duplica)."""
        cuenta, _ = Usuario.objects.update_or_create(
            username=usuario,
            defaults={
                'email': f'{usuario}@example.com',
                'first_name': nombre,
                'last_name': apellidos,
                'rol': rol,
                'telefono': telefono,
                'mostrar_telefono': bool(telefono),
                'terminos_aceptados_en': timezone.now(),
            },
        )
        cuenta.set_password(CONTRASENA_EJEMPLO)
        cuenta.save()
        return cuenta