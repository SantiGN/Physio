import unicodedata
from urllib.parse import quote

from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone


def normalizar_texto(texto):
    """Texto para comparar sin acentos, mayúsculas ni espacios de más.

    'Ciudad de  MÉXICO ' -> 'ciudad de mexico'
    """
    sin_acentos = unicodedata.normalize('NFD', texto or '')
    sin_acentos = ''.join(c for c in sin_acentos if not unicodedata.combining(c))
    return ' '.join(sin_acentos.casefold().split())


def formatear_ubicacion(*partes):
    """Une las partes de una ubicación con comas, sin repetir y sin comas sueltas.

    formatear_ubicacion('Zapopan', 'Guadalajara', 'Jalisco') -> 'Zapopan, Guadalajara, Jalisco'
    formatear_ubicacion('León', 'León', 'Guanajuato')        -> 'León, Guanajuato'
    formatear_ubicacion('', 'Puebla', 'Puebla')              -> 'Puebla'
    Es el ÚNICO lugar donde se arma la ubicación: perfil, tarjetas y títulos lo usan.
    """
    vistas = set()
    resultado = []
    for parte in partes:
        parte = ' '.join((parte or '').split())  # quita espacios de más
        clave = normalizar_texto(parte)
        if clave and clave not in vistas:  # vacía o repetida: se salta
            vistas.add(clave)
            resultado.append(parte)
    return ', '.join(resultado)


class Usuario(AbstractUser):
    class Rol(models.TextChoices):
        # valor guardado en la base de datos, etiqueta que ve la persona
        PACIENTE = 'paciente', 'Paciente'
        DOCTOR = 'doctor', 'Especialista'
        SOPORTE = 'soporte', 'Soporte'
        ADMIN = 'admin', 'Administrador'

    rol = models.CharField(max_length=10, choices=Rol.choices, default=Rol.PACIENTE)

    # Reemplaza el email de AbstractUser: ahora es obligatorio y no se puede repetir.
    email = models.EmailField('correo electrónico', unique=True)
    telefono = models.CharField('teléfono', max_length=20, blank=True)
    mostrar_telefono = models.BooleanField('mostrar teléfono', default=False)
    terminos_aceptados_en = models.DateTimeField(
        'términos aceptados en', null=True, blank=True
    )

    class Meta:
        verbose_name = 'usuario'
        verbose_name_plural = 'usuarios'


class PerfilEspecialista(models.Model):
    """Datos profesionales de un usuario con rol doctor (uno a uno con Usuario)."""

    class Verificacion(models.TextChoices):
        PENDIENTE = 'pendiente', 'Pendiente'
        VERIFICADO = 'verificado', 'Verificado'
        RECHAZADO = 'rechazado', 'Rechazado'

    usuario = models.OneToOneField(
        Usuario, on_delete=models.CASCADE, related_name='perfil_especialista'
    )
    especialidad = models.CharField('especialidad', max_length=100)
    ciudad = models.CharField('ciudad', max_length=100)
    # Obligatorio igual que ciudad. Los perfiles que existían antes quedaron con ''
    # (ver migración 0006) y la ubicación se muestra bien sin él.
    municipio = models.CharField('municipio', max_length=100)
    estado = models.CharField('estado', max_length=100)
    direccion = models.CharField('dirección', max_length=255)
    estado_verificacion = models.CharField(
        'estado de verificación', max_length=10,
        choices=Verificacion.choices, default=Verificacion.PENDIENTE,
    )
    # Lo escribe SOLO el administrador al rechazar: qué debe corregir el especialista.
    # Se muestra en "Mi perfil y verificación". No está en ningún formulario del especialista.
    motivo_rechazo = models.TextField(
        'motivo del rechazo', blank=True,
        help_text='Qué debe corregir el especialista. Se le muestra si el perfil está rechazado.',
    )

    # Datos del perfil público (RF-06). Todos opcionales.
    precio_min = models.PositiveIntegerField(
        'precio mínimo (MXN)', null=True, blank=True, validators=[MinValueValidator(1)])
    precio_max = models.PositiveIntegerField(
        'precio máximo (MXN)', null=True, blank=True, validators=[MinValueValidator(1)])
    fecha_nacimiento = models.DateField('fecha de nacimiento', null=True, blank=True)
    credenciales = models.TextField('credenciales', blank=True)
    trayectoria = models.TextField('trayectoria', blank=True)

    class Meta:
        verbose_name = 'perfil de especialista'
        verbose_name_plural = 'perfiles de especialistas'
        # Índices (RNF-02): la base encuentra rápido los perfiles por ciudad o
        # especialidad sin revisar la tabla completa. Es como el índice de un libro.
        indexes = [
            models.Index(fields=['especialidad'], name='perfil_especialidad_idx'),
            models.Index(fields=['ciudad'], name='perfil_ciudad_idx'),
            # El buscador también filtra por estado y municipio (filtros en cascada)
            models.Index(fields=['estado'], name='perfil_estado_idx'),
            models.Index(fields=['municipio'], name='perfil_municipio_idx'),
        ]

    def __str__(self):
        return f'{self.usuario.get_full_name() or self.usuario.username} ({self.especialidad})'

    def clean(self):
        """Reglas que revisa Django antes de guardar desde un formulario o el admin."""
        super().clean()
        errores = {}
        if (self.precio_min is not None and self.precio_max is not None
                and self.precio_min > self.precio_max):
            errores['precio_min'] = 'El precio mínimo no puede ser mayor que el máximo.'
        if self.fecha_nacimiento and self.fecha_nacimiento > timezone.localdate():
            errores['fecha_nacimiento'] = 'La fecha de nacimiento no puede ser futura.'
        if errores:
            raise ValidationError(errores)

    @property
    def edad(self):
        """Años cumplidos según la fecha de nacimiento (None si no hay fecha)."""
        if not self.fecha_nacimiento:
            return None
        hoy = timezone.localdate()
        nacimiento = self.fecha_nacimiento
        # Resta 1 si este año todavía no llega su cumpleaños
        ya_cumplio = (hoy.month, hoy.day) >= (nacimiento.month, nacimiento.day)
        return hoy.year - nacimiento.year - (0 if ya_cumplio else 1)

    @property
    def ubicacion(self):
        """'Municipio, Ciudad, Estado' sin repetir ni comas sueltas.

        Úsalo en las plantillas: {{ perfil.ubicacion }}
        """
        return formatear_ubicacion(self.municipio, self.ciudad, self.estado)

    @property
    def enlace_maps(self):
        """Búsqueda de Google Maps con la dirección del consultorio.

        quote() codifica espacios, comas, # y acentos para que la URL sea válida
        y nadie pueda "inyectar" otros parámetros con su dirección.
        """
        lugar = formatear_ubicacion(self.direccion, self.ubicacion)
        return 'https://www.google.com/maps/search/?api=1&query=' + quote(lugar, safe='')
