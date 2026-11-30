"""Cifra los documentos de verificación que ya estaban guardados sin cifrar (RNF-04).

Uso (una vez, después de poner DOCUMENTOS_CLAVE en el .env):
    python manage.py cifrar_documentos              cifra lo que falte
    python manage.py cifrar_documentos --simulacro  solo muestra qué haría, sin tocar nada

Se puede repetir las veces que sea necesario:
- Un archivo que ya está cifrado se deja igual (no se cifra dos veces). Se reconoce porque
  todo texto cifrado con Fernet empieza con "gAAAA", algo que una foto JPG o PNG nunca hace.
- Antes de reemplazar un archivo se comprueba que el cifrado se pueda descifrar y dé
  exactamente la misma foto. El reemplazo se hace escribiendo una copia temporal y
  cambiándola de nombre de un solo paso (os.replace): si algo falla a medias, el archivo
  original sigue intacto.
- Si un archivo ya cifrado no se abre con la clave actual (otra clave o archivo dañado), NO
  se toca y el comando termina con error para que lo revises.
- Un documento que la base de datos menciona pero que no está en el disco solo se avisa.

Recorre la carpeta verificacion/ de DOCUMENTOS_PRIVADOS_ROOT (títulos y cédulas). Las fotos
de perfil y las imágenes de los reportes no se cifran.
"""
import os
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from usuarios.almacen import (
    ClaveDocumentosFaltante, DocumentoNoDescifrable, cifrar, descifrar, esta_cifrado,
    obtener_fernet,
)
from usuarios.models import SolicitudVerificacion

CARPETA = 'verificacion'
SUFIJO_TEMPORAL = '.cifrando'


class Command(BaseCommand):
    help = 'Cifra los documentos de verificación que todavía están sin cifrar.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--simulacro', action='store_true',
            help='Solo muestra cuántos archivos se cifrarían, sin cambiar nada.')

    def handle(self, *args, **opciones):
        simulacro = opciones['simulacro']
        try:
            obtener_fernet()  # sin clave válida no se hace nada
        except ClaveDocumentosFaltante as error:
            raise CommandError(str(error))

        raiz = Path(settings.DOCUMENTOS_PRIVADOS_ROOT)
        carpeta = raiz / CARPETA
        en_disco = set()
        cifrados_ahora = ya_cifrados = 0
        errores = []

        if carpeta.is_dir():
            for ruta in sorted(carpeta.rglob('*')):
                if not ruta.is_file() or ruta.name.endswith(SUFIJO_TEMPORAL):
                    continue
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

        faltantes = self.documentos_que_faltan(en_disco)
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
    def documentos_que_faltan(en_disco):
        """Nombres que la base menciona pero no están en el disco."""
        nombres = set()
        for titulo, cedula in SolicitudVerificacion.objects.values_list(
                'ruta_titulo', 'ruta_cedula'):
            nombres.update(n for n in (titulo, cedula) if n)
        return sorted(nombres - en_disco)
