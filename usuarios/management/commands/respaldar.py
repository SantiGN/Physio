"""Respaldo de la base de datos y de la carpeta privada (RNF-10).

Uso:
    python manage.py respaldar                     usa RESPALDOS_DIR del .env (o la carpeta de abajo)
    python manage.py respaldar --dias 30           borra los respaldos de más de 30 días
    python manage.py respaldar --destino "E:\\Respaldos Physio"

Qué hace:
1. Crea una carpeta nueva con la fecha: physio-AAAAMMDD-HHMMSS.
2. base.sql: copia completa de la base con mysqldump (o mariadb-dump) de MariaDB.
3. privado.zip: la carpeta privada (DOCUMENTOS_PRIVADOS_ROOT). Los títulos, las cédulas y
   las imágenes de incidencias van CIFRADOS, tal como están en el disco: sin
   DOCUMENTOS_CLAVE no sirven. La clave NO se copia al respaldo: guárdala aparte.
4. LEEME.txt con la fecha y la huella SHA-256 de cada archivo (para saber si se dañó).
5. Borra los respaldos physio-... de más de --dias días (14 por defecto). Solo carpetas
   con ese nombre exacto: nunca toca otra cosa de la carpeta de respaldos.

Seguridad:
- La carpeta de respaldos debe estar FUERA del proyecto (si no, se podría subir a git).
- La contraseña de MariaDB no va en la línea de comandos (otros programas de la
  computadora la verían): va en un archivo temporal que se borra al terminar.
- Si algo falla, se borra la carpeta a medias y el comando termina con error.
Cómo restaurar: docs/seguridad/respaldos.md.
"""
import glob
import hashlib
import re
import shutil
import subprocess  # nosec B404 - solo corre mysqldump con una lista fija de argumentos
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from decouple import config
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

PATRON_CARPETA = re.compile(r'^physio-(\d{8}-\d{6})$')
FORMATO_FECHA = '%Y%m%d-%H%M%S'
DIAS_POR_DEFECTO = 14


def carpeta_por_defecto():
    return Path(config('RESPALDOS_DIR', default=str(Path.home() / 'RespaldosPhysio')))


def buscar_mysqldump():
    """El programa de respaldo de MariaDB: MYSQLDUMP del .env, el PATH o la instalación."""
    propio = config('MYSQLDUMP', default='')
    if propio:
        return propio
    for nombre in ('mariadb-dump', 'mysqldump'):
        encontrado = shutil.which(nombre)
        if encontrado:
            return encontrado
    for patron in (r'C:\Program Files\MariaDB*\bin\mariadb-dump.exe',
                   r'C:\Program Files\MariaDB*\bin\mysqldump.exe'):
        encontrados = sorted(glob.glob(patron))
        if encontrados:
            return encontrados[-1]
    return None


def esta_dentro(ruta, carpeta):
    try:
        ruta.resolve().relative_to(carpeta.resolve())
        return True
    except ValueError:
        return False


def valor_de_opcion(texto):
    """Un valor para el archivo de opciones de MariaDB, entre comillas y escapado."""
    return '"' + str(texto).replace('\\', '\\\\').replace('"', '\\"') + '"'


def sha256(ruta):
    huella = hashlib.sha256()
    with open(ruta, 'rb') as archivo:
        for bloque in iter(lambda: archivo.read(1024 * 1024), b''):
            huella.update(bloque)
    return huella.hexdigest()


class Command(BaseCommand):
    help = 'Respalda la base de datos (mysqldump) y la carpeta privada en una carpeta con fecha.'

    def add_arguments(self, parser):
        parser.add_argument('--destino', help='Carpeta de respaldos (fuera del proyecto).')
        parser.add_argument('--dias', type=int, default=DIAS_POR_DEFECTO,
                            help=f'Borra los respaldos de más de N días (por defecto {DIAS_POR_DEFECTO}).')

    def handle(self, *args, **opciones):
        destino = Path(opciones['destino']) if opciones['destino'] else carpeta_por_defecto()
        dias = opciones['dias']
        if dias < 1:
            raise CommandError('--dias debe ser 1 o más.')
        if esta_dentro(destino, Path(settings.BASE_DIR)):
            raise CommandError(
                'La carpeta de respaldos está dentro del proyecto. Elige una FUERA (por '
                'ejemplo, otro disco): si no, el respaldo se podría subir a git.')
        programa = buscar_mysqldump()
        if not programa:
            raise CommandError(
                'No encontré mysqldump ni mariadb-dump. Escribe su ruta en el .env, por ejemplo: '
                r'MYSQLDUMP=C:\Program Files\MariaDB 11.4\bin\mariadb-dump.exe')

        ahora = timezone.localtime()
        carpeta = destino / f'physio-{ahora.strftime(FORMATO_FECHA)}'
        carpeta.mkdir(parents=True, exist_ok=False)
        try:
            self.respaldar_base(programa, carpeta / 'base.sql')
            self.respaldar_privado(carpeta)
            self.escribir_leeme(carpeta, ahora)
        except BaseException:
            shutil.rmtree(carpeta, ignore_errors=True)  # nada a medias
            raise
        self.stdout.write(self.style.SUCCESS(f'Respaldo listo: {carpeta}'))

        borrados = self.borrar_viejos(destino, ahora, dias)
        self.stdout.write(f'Respaldos de más de {dias} días borrados: {borrados}.')
        self.stdout.write('Recuerda: DOCUMENTOS_CLAVE no va en el respaldo. Guárdala aparte.')

    def respaldar_base(self, programa, archivo_sql):
        base = settings.DATABASES['default']
        temporal = Path(tempfile.mkdtemp(prefix='physio-respaldo-'))
        opciones = temporal / 'cliente.cnf'
        try:
            opciones.write_text(
                '[client]\n'
                f'user={valor_de_opcion(base["USER"])}\n'
                f'password={valor_de_opcion(base["PASSWORD"])}\n'
                f'host={valor_de_opcion(base["HOST"] or "127.0.0.1")}\n'
                f'port={base["PORT"] or 3306}\n', encoding='utf-8')
            comando = [
                programa,
                f'--defaults-extra-file={opciones}',  # debe ser la primera opción
                '--single-transaction',               # copia consistente sin bloquear la app
                # Sin --routines: Django no crea rutinas, y esa opción pide permisos que el
                # usuario de la app (no root) no tiene. --triggers ya viene por defecto.
                '--default-character-set=utf8mb4',
                f'--result-file={archivo_sql}',
                base['NAME'],
            ]
            # Lista de argumentos sin shell: nada de lo que viene del .env se interpreta
            # como comando. nosec: bandit avisa de todo subprocess; aquí no hay entrada de usuarios.
            resultado = subprocess.run(  # nosec B603
                comando, capture_output=True, text=True, timeout=1800)
        finally:
            shutil.rmtree(temporal, ignore_errors=True)  # la contraseña no se queda en el disco
        if resultado.returncode != 0 or not archivo_sql.exists() or archivo_sql.stat().st_size == 0:
            raise CommandError('mysqldump falló: ' + (resultado.stderr or 'sin detalles').strip()[:500])

    def respaldar_privado(self, carpeta):
        origen = Path(settings.DOCUMENTOS_PRIVADOS_ROOT)
        if not origen.is_dir():
            self.stdout.write('No hay carpeta privada todavía: solo se respaldó la base.')
            return
        shutil.make_archive(str(carpeta / 'privado'), 'zip', root_dir=origen)

    def escribir_leeme(self, carpeta, ahora):
        lineas = [
            f'Respaldo de {settings.NOMBRE_APP} del {ahora.strftime("%d/%m/%Y %H:%M")} (hora de México).',
            '',
            'base.sql     copia de la base de datos (mysqldump).',
            'privado.zip  carpeta privada. Títulos, cédulas e imágenes de incidencias van',
            '             CIFRADOS: sin DOCUMENTOS_CLAVE no se pueden ver. La clave NO está aquí.',
            '',
            'Cómo restaurar: docs/seguridad/respaldos.md del proyecto.',
            '',
            'Huellas SHA-256 (si cambian, el archivo se dañó):',
        ]
        for archivo in sorted(carpeta.iterdir()):
            lineas.append(f'{sha256(archivo)}  {archivo.name}')
        (carpeta / 'LEEME.txt').write_text('\n'.join(lineas) + '\n', encoding='utf-8')

    @staticmethod
    def borrar_viejos(destino, ahora, dias):
        limite = ahora.replace(tzinfo=None) - timedelta(days=dias)
        borrados = 0
        for carpeta in destino.iterdir():
            coincide = PATRON_CARPETA.match(carpeta.name)
            if not (coincide and carpeta.is_dir()):
                continue
            if datetime.strptime(coincide.group(1), FORMATO_FECHA) < limite:
                shutil.rmtree(carpeta)
                borrados += 1
        return borrados
