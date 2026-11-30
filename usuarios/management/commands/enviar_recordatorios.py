"""Manda por correo el recordatorio de las citas confirmadas de mañana (RF-12).

Uso (una vez al día, por ejemplo con el Programador de tareas de Windows o cron):
    python manage.py enviar_recordatorios

- Avisa al paciente y al especialista de cada cita CONFIRMADA de mañana (hora de México).
- No manda dos veces el mismo recordatorio: cada cita guarda, por separado para el
  paciente y para el especialista, para qué fecha y hora ya se les avisó
  (Cita.recordatorio_paciente_para y recordatorio_especialista_para). Si a uno le
  falla el correo, en la siguiente corrida solo se le reintenta a él. Si la cita
  se reprograma, se vuelve a avisar para la hora nueva.
- En desarrollo el correo sale en la consola (MAILERS en config/settings.py).
La lógica está en usuarios/notificaciones.py (enviar_recordatorios).
"""
from django.core.management.base import BaseCommand

from usuarios.notificaciones import enviar_recordatorios


class Command(BaseCommand):
    help = 'Manda el recordatorio por correo de las citas confirmadas de mañana.'

    def handle(self, *args, **opciones):
        enviados = enviar_recordatorios()
        self.stdout.write(self.style.SUCCESS(
            f'Recordatorios enviados: {enviados} correo(s) de citas de mañana.'))
