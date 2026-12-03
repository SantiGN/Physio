"""Cambia la clave de cifrado: pasa TODO lo cifrado de la clave vieja a la nueva.

Antes, en el .env (pasos completos en docs/seguridad/rotar-clave.md):
    DOCUMENTOS_CLAVE_ANTERIOR = la clave que había hasta hoy
    DOCUMENTOS_CLAVE          = la clave nueva

Uso:
    python manage.py rotar_clave_documentos --simulacro   PRIMERO: solo cuenta, no cambia nada
    python manage.py rotar_clave_documentos               rota de verdad

Qué recorre:
- verificacion/  (carpeta privada) fotos del título y la cédula.
- incidencias/   (carpeta privada) imágenes de las incidencias de Ayuda y evidencia de los
                 reportes de usuario.
- La semilla del doble factor de cada cuenta de staff (tabla DobleFactor, en la base).
Las fotos de perfil (fotos/) no se cifran, así que no se tocan.

Para que no se pierda nada si falla a la mitad (se va la luz, se cierra la terminal):
- Cada archivo se descifra con la clave vieja, se cifra con la nueva y se COMPRUEBA que la
  nueva lo abre y da exactamente lo mismo. Solo entonces se escribe en un archivo temporal
  (nombre.rotando) y se cambia por el original de un solo paso (os.replace): en el disco
  siempre queda el archivo viejo completo o el nuevo completo, nunca uno a medias.
- Las semillas del doble factor se cambian dentro de UNA transacción: o se guardan todas
  o ninguna.
- Se puede volver a correr: lo que ya tiene la clave nueva se reconoce y se deja igual.
- Mientras DOCUMENTOS_CLAVE_ANTERIOR siga en el .env, la app lee con las dos claves
  (MultiFernet en usuarios/almacen.py), así que nada deja de verse durante el cambio.
- Lo que no abre con ninguna de las dos claves NO se toca y el comando termina con error.
"""
import os
from pathlib import Path

from cryptography.fernet import InvalidToken
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from usuarios.almacen import (
    ClaveDocumentosFaltante, esta_cifrado, fernet_anterior, fernet_nuevo,
)
from usuarios.management.commands.cifrar_documentos import Command as CifrarDocumentos
from usuarios.models import DobleFactor

CARPETAS = {
    'verificacion': 'títulos y cédulas',
    'incidencias': 'imágenes de incidencias y reportes',
}
SUFIJO_TEMPORAL = '.rotando'

# Cómo está cada cosa cifrada
YA_NUEVA = 'ya_nueva'        # ya abre con la clave nueva: no hay nada que hacer
CON_ANTERIOR = 'anterior'    # abre con la clave vieja: hay que rotarla
SIN_CIFRAR = 'sin_cifrar'    # nunca se cifró (de antes de cifrar_documentos)
NO_ABRE = 'no_abre'          # ninguna de las dos claves la abre


def clasificar(datos, nuevo, anterior):
    """(estado, datos originales). Los datos solo vienen cuando el estado es CON_ANTERIOR."""
    if not esta_cifrado(datos):
        return SIN_CIFRAR, None
    try:
        nuevo.decrypt(datos)
        return YA_NUEVA, None
    except InvalidToken:
        pass
    try:
        return CON_ANTERIOR, anterior.decrypt(datos)
    except InvalidToken:
        return NO_ABRE, None


def recifrar(original, nuevo):
    """Cifra con la clave nueva y comprueba que la nueva lo abre igual."""
    cifrado = nuevo.encrypt(original)
    if nuevo.decrypt(cifrado) != original:
        raise RuntimeError('la clave nueva no devolvió exactamente lo mismo')
    return cifrado


class Contador:
    def __init__(self):
        self.rotados = self.ya_nueva = self.sin_cifrar = 0
        self.errores = []

    def sumar(self, otro):
        self.rotados += otro.rotados
        self.ya_nueva += otro.ya_nueva
        self.sin_cifrar += otro.sin_cifrar
        self.errores += otro.errores


class Command(BaseCommand):
    help = ('Pasa los archivos privados cifrados y la semilla del doble factor de '
            'DOCUMENTOS_CLAVE_ANTERIOR a DOCUMENTOS_CLAVE.')

    def add_arguments(self, parser):
        parser.add_argument(
            '--simulacro', action='store_true',
            help='Solo muestra cuántos se rotarían, sin cambiar nada.')

    def handle(self, *args, **opciones):
        self.simulacro = opciones['simulacro']
        nuevo, anterior = self.claves()
        raiz = Path(settings.DOCUMENTOS_PRIVADOS_ROOT)
        self.limpiar_temporales(raiz)

        total = Contador()
        en_disco = set()
        for carpeta, descripcion in CARPETAS.items():
            cuenta = Contador()
            for ruta in self.archivos(raiz / carpeta):
                relativa = ruta.relative_to(raiz).as_posix()
                en_disco.add(relativa)
                self.rotar_archivo(ruta, relativa, nuevo, anterior, cuenta)
            self.resumen(f'{carpeta}/ ({descripcion})', cuenta)
            total.sumar(cuenta)

        cuenta = self.rotar_semillas(nuevo, anterior)
        self.resumen('Semillas del doble factor', cuenta)
        total.sumar(cuenta)

        faltantes = CifrarDocumentos.archivos_que_faltan(en_disco)
        for nombre in faltantes:
            self.stdout.write(self.style.WARNING(
                f'La base de datos menciona {nombre}, pero el archivo no está en el disco.'))

        verbo = 'Se rotarían' if self.simulacro else 'Rotados'
        self.stdout.write(self.style.SUCCESS(
            f'TOTAL. {verbo}: {total.rotados}. Ya tenían la clave nueva: {total.ya_nueva}. '
            f'Sin cifrar: {total.sin_cifrar}. Con error: {len(total.errores)}.'))
        if total.sin_cifrar:
            self.stdout.write(self.style.WARNING(
                'Hay archivos sin cifrar: córrelos con "python manage.py cifrar_documentos" '
                '(se cifrarán con la clave nueva).'))
        if total.errores:
            raise CommandError(
                f'{len(total.errores)} no se pudieron rotar. Revisa los mensajes de arriba: '
                'NO se tocaron y ningún archivo se perdió. NO borres DOCUMENTOS_CLAVE_ANTERIOR '
                'del .env todavía.')
        if self.simulacro:
            self.stdout.write('Simulacro: no se cambió nada. Si todo se ve bien, corre el '
                              'comando sin --simulacro.')
        else:
            self.stdout.write(self.style.SUCCESS(
                'Listo. Ya puedes borrar DOCUMENTOS_CLAVE_ANTERIOR del .env y reiniciar el '
                'servidor.'))

    # ===== Claves =====

    @staticmethod
    def claves():
        try:
            nuevo = fernet_nuevo()
            anterior = fernet_anterior()
        except ClaveDocumentosFaltante as error:
            raise CommandError(str(error))
        if anterior is None:
            raise CommandError(
                'Falta DOCUMENTOS_CLAVE_ANTERIOR en el .env. Pon ahí la clave que tenías hasta '
                'hoy y en DOCUMENTOS_CLAVE la nueva (docs/seguridad/rotar-clave.md).')
        if (settings.DOCUMENTOS_CLAVE.strip()
                == settings.DOCUMENTOS_CLAVE_ANTERIOR.strip()):
            raise CommandError(
                'DOCUMENTOS_CLAVE y DOCUMENTOS_CLAVE_ANTERIOR son iguales: no hay nada que '
                'rotar. Genera una clave nueva para DOCUMENTOS_CLAVE.')
        return nuevo, anterior

    # ===== Archivos =====

    @staticmethod
    def archivos(carpeta):
        if not carpeta.is_dir():
            return []
        return [ruta for ruta in sorted(carpeta.rglob('*'))
                if ruta.is_file() and not ruta.name.endswith(SUFIJO_TEMPORAL)]

    def limpiar_temporales(self, raiz):
        """Temporales que dejó una corrida que se cortó. El original sigue intacto junto a
        cada uno (os.replace no llegó a hacerse), así que se pueden borrar."""
        for carpeta in CARPETAS:
            base = raiz / carpeta
            if not base.is_dir():
                continue
            for temporal in base.rglob(f'*{SUFIJO_TEMPORAL}'):
                if self.simulacro:
                    self.stdout.write(f'Se borraría un temporal de una corrida anterior: '
                                      f'{temporal.relative_to(raiz).as_posix()}')
                else:
                    temporal.unlink(missing_ok=True)

    def rotar_archivo(self, ruta, relativa, nuevo, anterior, cuenta):
        try:
            datos = ruta.read_bytes()
        except OSError as error:
            cuenta.errores.append(relativa)
            self.stderr.write(self.style.ERROR(f'{relativa}: no se pudo leer ({error}).'))
            return
        estado, original = clasificar(datos, nuevo, anterior)
        if estado == YA_NUEVA:
            cuenta.ya_nueva += 1
        elif estado == SIN_CIFRAR:
            cuenta.sin_cifrar += 1
        elif estado == NO_ABRE:
            cuenta.errores.append(relativa)
            self.stderr.write(self.style.ERROR(
                f'{relativa}: no abre con ninguna de las dos claves. No se toca.'))
        elif self.simulacro:
            cuenta.rotados += 1
            self.stdout.write(f'Se rotaría: {relativa}')
        else:
            try:
                self.reemplazar(ruta, recifrar(original, nuevo))
            except Exception as error:  # el original sigue intacto
                cuenta.errores.append(relativa)
                self.stderr.write(self.style.ERROR(
                    f'{relativa}: no se pudo rotar ({error}). El archivo original sigue igual.'))
            else:
                cuenta.rotados += 1

    @staticmethod
    def reemplazar(ruta, cifrado):
        """Escribe a un temporal y lo cambia por el original de un solo paso."""
        temporal = ruta.with_name(ruta.name + SUFIJO_TEMPORAL)
        try:
            with open(temporal, 'wb') as salida:
                salida.write(cifrado)
                salida.flush()
                os.fsync(salida.fileno())
            os.replace(temporal, ruta)  # o queda el viejo completo o el nuevo completo
        finally:
            if temporal.exists():
                temporal.unlink()

    # ===== Semillas del doble factor (en la base) =====

    def rotar_semillas(self, nuevo, anterior):
        """Todas en una transacción: si algo truena a la mitad, no se guarda ninguna."""
        cuenta = Contador()
        with transaction.atomic():
            for registro in DobleFactor.objects.select_for_update().order_by('pk'):
                nombre = f'semilla del doble factor (cuenta #{registro.usuario_id})'
                estado, original = clasificar(
                    registro.secreto_cifrado.encode(), nuevo, anterior)
                if estado == YA_NUEVA:
                    cuenta.ya_nueva += 1
                elif estado in (NO_ABRE, SIN_CIFRAR):
                    cuenta.errores.append(nombre)
                    self.stderr.write(self.style.ERROR(
                        f'{nombre}: no abre con ninguna de las dos claves. No se toca. Si esa '
                        'persona ya no puede entrar: python manage.py quitar_doble_factor.'))
                elif self.simulacro:
                    cuenta.rotados += 1
                    self.stdout.write(f'Se rotaría: {nombre}')
                else:
                    registro.secreto_cifrado = recifrar(original, nuevo).decode()
                    registro.save(update_fields=['secreto_cifrado'])
                    cuenta.rotados += 1
        return cuenta

    def resumen(self, que, cuenta):
        verbo = 'se rotarían' if self.simulacro else 'rotados'
        self.stdout.write(
            f'{que}: {verbo} {cuenta.rotados}, ya con la clave nueva {cuenta.ya_nueva}, '
            f'sin cifrar {cuenta.sin_cifrar}, con error {len(cuenta.errores)}.')
