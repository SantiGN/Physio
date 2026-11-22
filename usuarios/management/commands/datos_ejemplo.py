"""Crea pacientes y especialistas de ejemplo para desarrollo.

Uso:
    python manage.py datos_ejemplo           crea o actualiza los datos
    python manage.py datos_ejemplo --borrar  borra solo las cuentas de ejemplo

Solo funciona con DEBUG=True: crea cuentas con una contraseña conocida.
"""

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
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

        with transaction.atomic():  # todo o nada
            for usuario, nombre, apellidos in PACIENTES:
                self._cuenta(usuario, nombre, apellidos, Usuario.Rol.PACIENTE)

            for (usuario, nombre, apellidos, especialidad, ciudad, estado,
                 direccion, telefono, verificacion) in ESPECIALISTAS:
                cuenta = self._cuenta(usuario, nombre, apellidos, Usuario.Rol.DOCTOR,
                                      telefono=telefono)
                PerfilEspecialista.objects.update_or_create(
                    usuario=cuenta,
                    defaults={
                        'especialidad': especialidad,
                        'ciudad': ciudad,
                        'estado': estado,
                        'direccion': direccion,
                        'estado_verificacion': verificacion,
                    },
                )

        self.stdout.write(self.style.SUCCESS(
            f'Listo: {len(ESPECIALISTAS)} especialistas y {len(PACIENTES)} pacientes de ejemplo.'))
        self.stdout.write(f'Contraseña de todas las cuentas: {CONTRASENA_EJEMPLO}')
        for especialista in ESPECIALISTAS:
            self.stdout.write(f'  {especialista[0]}  (especialista, {especialista[-1]})')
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