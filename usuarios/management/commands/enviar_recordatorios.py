"""Recordatorio por correo de las citas confirmadas de mañana (RF-12), una vez al día.

La lógica está en notificaciones.enviar_recordatorios.
"""
from django.core.management.base import BaseCommand

from usuarios.notificaciones import enviar_recordatorios


class Command(BaseCommand):
    help = 'Manda el recordatorio por correo de las citas confirmadas de mañana.'

    def handle(self, *args, **opciones):
        enviados = enviar_recordatorios()
        self.stdout.write(self.style.SUCCESS(
            f'Recordatorios enviados: {enviados} correo(s) de citas de mañana.'))
