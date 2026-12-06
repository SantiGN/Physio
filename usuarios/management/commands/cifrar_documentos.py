"""Cifra los archivos privados que estaban guardados sin cifrar (RNF-04).

Correr primero con --simulacro. Recorre verificacion/ e incidencias/; las fotos de
perfil no se cifran. Se puede repetir: lo ya cifrado se deja igual. Cada archivo se
comprueba antes de reemplazarlo con os.replace, así un fallo a medias no daña el
original. Lo que no abre con la clave actual no se toca y el comando termina con error.
"""
import os
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from usuarios.almacen import (
    ClaveDocumentosFaltante, DocumentoNoDescifrable, cifrar, descifrar, esta_cifrado,
    obtener_fernet,
)
from usuarios.models import ImagenIncidencia, SolicitudVerificacion

CARPETAS = {
    'verificacion': 'títulos y cédulas',
    'incidencias': 'imágenes de incidencias y reportes',
}
SUFIJO_TEMPORAL = '.cifrando'
# Temporales de este comando y de rotar_clave_documentos: nunca son documentos
SUFIJOS_TEMPORALES = (SUFIJO_TEMPORAL, '.rotando')


class Command(BaseCommand):
    help = ('Cifra los documentos de verificación y las imágenes de incidencias que todavía '
            'están sin cifrar.')

    def add_arguments(self, parser):
        parser.add_argument(
            '--simulacro', action='store_true',
            help='Solo muestra cuántos archivos se cifrarían, sin cambiar nada.')

    def handle(self, *args, **opciones):
        simulacro = opciones['simulacro']
        try:
            obtener_fernet()
        except ClaveDocumentosFaltante as error:
            raise CommandError(str(error))

        raiz = Path(settings.DOCUMENTOS_PRIVADOS_ROOT)
        en_disco = set()
        cifrados_ahora = ya_cifrados = 0
        errores = []

        for carpeta, descripcion in CARPETAS.items():
            antes = cifrados_ahora
            for ruta in self.archivos(raiz / carpeta):
                relativa = ruta.relative_to(raiz).as_posix()
                en_disco.add(relativa)
                datos = ruta.read_bytes()
                if esta_cifrado(datos):
                    try:
                        descifrar(datos)
                    except DocumentoNoDescifrable:
                        errores.append(relativa)
                        self.stderr.write(self.style.ERROR(
                            f'{relativa}: ya está cifrado pero esta clave no lo abre. No se toca.'))
                    else:
                        ya_cifrados += 1
                    continue
                if simulacro:
                    cifrados_ahora += 1
                    self.stdout.write(f'Se cifraría: {relativa}')
                    continue
                try:
                    self.cifrar_archivo(ruta, datos)
                except Exception as error:  # el original sigue intacto
                    errores.append(relativa)
                    self.stderr.write(self.style.ERROR(
                        f'{relativa}: no se pudo cifrar ({error}). El archivo original sigue igual.'))
                else:
                    cifrados_ahora += 1
            verbo = 'se cifrarían' if simulacro else 'cifrados ahora'
            self.stdout.write(f'{carpeta}/ ({descripcion}): {verbo} {cifrados_ahora - antes}.')

        faltantes = self.archivos_que_faltan(en_disco)
        for nombre in faltantes:
            self.stdout.write(self.style.WARNING(
                f'La base de datos menciona {nombre}, pero el archivo no está en el disco.'))

        verbo = 'Se cifrarían' if simulacro else 'Cifrados ahora'
        self.stdout.write(self.style.SUCCESS(
            f'{verbo}: {cifrados_ahora}. Ya estaban cifrados: {ya_cifrados}. '
            f'Con error: {len(errores)}. Faltan en el disco: {len(faltantes)}.'))
        if errores:
            raise CommandError(
                f'{len(errores)} archivo(s) no se pudieron cifrar o abrir con la clave actual. '
                'Revisa los mensajes de arriba; ningún archivo se perdió.')

    @staticmethod
    def archivos(carpeta):
        if not carpeta.is_dir():
            return []
        return [ruta for ruta in sorted(carpeta.rglob('*'))
                if ruta.is_file() and not ruta.name.endswith(SUFIJOS_TEMPORALES)]

    @staticmethod
    def cifrar_archivo(ruta, datos):
        """Reemplaza el archivo por su versión cifrada, solo si el cifrado se comprueba."""
        cifrado = cifrar(datos)
        if descifrar(cifrado) != datos:
            raise RuntimeError('el cifrado no devolvió la misma foto')
        temporal = ruta.with_name(ruta.name + SUFIJO_TEMPORAL)
        try:
            with open(temporal, 'wb') as salida:
                salida.write(cifrado)
                salida.flush()
                os.fsync(salida.fileno())
            os.replace(temporal, ruta)  # de un solo paso: o queda el viejo o queda el nuevo
        finally:
            if temporal.exists():
                temporal.unlink()

    @staticmethod
    def archivos_que_faltan(en_disco):
        """Nombres que la base menciona pero no están en el disco."""
        nombres = set()
        for titulo, cedula in SolicitudVerificacion.objects.values_list(
                'ruta_titulo', 'ruta_cedula'):
            nombres.update(n for n in (titulo, cedula) if n)
        nombres.update(n for n in ImagenIncidencia.objects.values_list('archivo', flat=True) if n)
        return sorted(nombres - en_disco)
