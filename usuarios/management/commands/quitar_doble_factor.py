"""Quita el doble factor de una cuenta que perdió el celular y sus códigos de respaldo.

Confirmar en persona que quien lo pide es el dueño. Queda en el registro de seguridad.
"""
import logging

from django.core.management.base import BaseCommand, CommandError

from usuarios import doble_factor
from usuarios.models import Usuario
from usuarios.registro_seguridad import registrar


class Command(BaseCommand):
    help = 'Quita la app de autenticación y los códigos de respaldo de una cuenta.'

    def add_arguments(self, parser):
        parser.add_argument('usuario', help='Nombre de usuario de la cuenta.')

    def handle(self, *args, **opciones):
        usuario = Usuario.objects.filter(username=opciones['usuario']).first()
        if usuario is None:
            raise CommandError('No existe una cuenta con ese usuario.')
        if not doble_factor.tiene_doble_factor(usuario):
            self.stdout.write('Esa cuenta no tenía el doble factor activado. No se cambió nada.')
            return
        doble_factor.quitar(usuario)
        registrar('doble_factor_quitado', logging.WARNING, usuario_id=usuario.pk, por='comando')
        self.stdout.write(self.style.SUCCESS(
            'Listo. La próxima vez que abra el panel tendrá que activarlo con un QR nuevo.'))
