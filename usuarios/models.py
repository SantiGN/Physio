import unicodedata
from datetime import timedelta
from urllib.parse import quote

from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.utils import timezone

from .almacen import (
    almacen_cifrado, almacen_documentos, borrar_archivo, ruta_documento, ruta_foto,
    ruta_incidencia,
)

# Cada cita dura una hora. agenda.py también la usa (agenda.DURACION_CITA).
DURACION_CITA = timedelta(hours=1)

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
        # Crea códigos de descuento (RF-19). Solo ve sus códigos y cuántas veces se
        # usaron: nunca chats, citas, pacientes ni documentos. Lo asigna el administrador.
        MARKETING = 'marketing', 'Marketing'

    rol = models.CharField(max_length=10, choices=Rol.choices, default=Rol.PACIENTE)

    # Reemplaza el email de AbstractUser: ahora es obligatorio y no se puede repetir.
    email = models.EmailField('correo electrónico', unique=True)
    telefono = models.CharField('teléfono', max_length=20, blank=True)
    mostrar_telefono = models.BooleanField('mostrar teléfono', default=False)
    terminos_aceptados_en = models.DateTimeField(
        'términos aceptados en', null=True, blank=True
    )
    # Consentimiento expreso para datos sensibles (de salud), casilla separada del registro.
    # Lo pide el artículo 8 de la Ley Federal de Protección de Datos Personales.
    datos_sensibles_aceptados_en = models.DateTimeField(
        'datos sensibles aceptados en', null=True, blank=True
    )

    class Meta:
        verbose_name = 'usuario'
        verbose_name_plural = 'usuarios'

    @property
    def es_administrador(self):
        """True si esta cuenta es "el Administrador": trabaja SOLO en el panel interno
        (al entrar va ahí y las páginas de la app lo regresan ahí, ver middleware.py).

        Es una cuenta de staff (is_staff) que no tiene otro rol de trabajo:
        un especialista, Soporte o Marketing con is_staff siguen con su propia
        pantalla. Así una cuenta creada con createsuperuser (rol paciente por
        defecto) ya no llega a la pantalla del paciente.
        Es una propiedad (no un campo): no cambia la base ni necesita migración.
        """
        return self.is_staff and self.rol not in (
            self.Rol.DOCTOR, self.Rol.SOPORTE, self.Rol.MARKETING)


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
    # Con largo máximo: sin él, alguien podría guardar 2 MB de texto y cada visita a
    # su perfil público descargaría esos 2 MB. max_length en un TextField lo revisa
    # el formulario (la columna de la base no cambia).
    MAX_CREDENCIALES = 500
    MAX_TRAYECTORIA = 1500
    credenciales = models.TextField('credenciales', max_length=MAX_CREDENCIALES, blank=True)
    trayectoria = models.TextField('trayectoria', max_length=MAX_TRAYECTORIA, blank=True)
    # Foto de perfil. Se guarda en la carpeta PRIVADA (como los documentos) y se ve
    # solo con la vista foto_perfil. Vacía = se muestran las iniciales.
    foto = models.FileField(
        'foto de perfil', storage=almacen_documentos, upload_to=ruta_foto,
        max_length=255, blank=True)
    # El administrador lo oculta desde un reporte (usuarios/moderacion.py): sale de la
    # búsqueda, su perfil público da 404 y no se le agenda, pero SÍ puede iniciar sesión.
    # Solo cambia con una AccionModeracion (y se revierte desde el panel).
    oculto = models.BooleanField('oculto en público', default=False, editable=False)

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


class SolicitudVerificacion(models.Model):
    """Documentos que envía el especialista para que el administrador lo verifique (RF-04, RF-05).

    Nombres de la tabla de la Fase 3 -> campos de aquí:
      idSolicitud -> id (lo crea Django)       especialistaID -> especialista
      adminID     -> admin                     numeroCedula   -> numero_cedula
      rutaTitulo  -> ruta_titulo               rutaCedula     -> ruta_cedula
      estado      -> estado                    fechaEnvio     -> fecha_envio
      fechaRevision -> fecha_revision
    Un especialista puede tener varias (por ejemplo, si una fue rechazada),
    pero solo UNA pendiente a la vez (lo revisa la vista al enviar).
    Las fotos se guardan en la carpeta privada (ver usuarios/almacen.py).
    """

    class Estado(models.TextChoices):
        PENDIENTE = 'pendiente', 'Pendiente'
        APROBADA = 'aprobada', 'Aprobada'
        RECHAZADA = 'rechazada', 'Rechazada'

    especialista = models.ForeignKey(
        Usuario, on_delete=models.CASCADE,  # si se borra la cuenta, se borran sus solicitudes
        related_name='solicitudes_verificacion',
        limit_choices_to={'rol': Usuario.Rol.DOCTOR},
    )
    # Quién la revisó. Si se borra la cuenta del administrador, la solicitud se queda.
    admin = models.ForeignKey(
        Usuario, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='solicitudes_revisadas', verbose_name='revisada por',
    )
    numero_cedula = models.CharField('número de cédula', max_length=8)
    ruta_titulo = models.FileField(
        'foto del título', storage=almacen_cifrado, upload_to=ruta_documento, max_length=255)
    ruta_cedula = models.FileField(
        'foto de la cédula', storage=almacen_cifrado, upload_to=ruta_documento, max_length=255)
    estado = models.CharField(
        'estado', max_length=10, choices=Estado.choices, default=Estado.PENDIENTE)
    fecha_envio = models.DateTimeField('fecha de envío', auto_now_add=True)
    fecha_revision = models.DateTimeField('fecha de revisión', null=True, blank=True)

    class Meta:
        verbose_name = 'solicitud de verificación'
        verbose_name_plural = 'solicitudes de verificación'
        ordering = ['-fecha_envio']
        indexes = [models.Index(fields=['estado'], name='solicitud_estado_idx')]

    def __str__(self):
        nombre = self.especialista.get_full_name() or self.especialista.username
        return f'{nombre} - {self.get_estado_display()}'

    @property
    def esta_pendiente(self):
        return self.estado == self.Estado.PENDIENTE

    @property
    def esta_revisada(self):
        """True si ya está aprobada o rechazada (se puede "volver a pendiente")."""
        return self.estado in (self.Estado.APROBADA, self.Estado.RECHAZADA)

    def _cambiar_estado(self, desde, estado_solicitud, estado_perfil, admin, fecha, motivo='',
                        actor=None, accion=''):
        """Cambia la solicitud y el perfil JUNTOS (si algo falla, no cambia ninguno).

        desde: estados en los que debe estar la solicitud para poder cambiarla.
        Devuelve False (y no cambia nada) si ya estaba en otro estado.
        actor y accion: quién del panel lo hizo y qué hizo; se anota en el registro de
        auditoría dentro de la misma transacción (usuarios/auditoria.py).
        """
        from . import auditoria  # aquí adentro: auditoria.py importa este archivo
        with transaction.atomic():
            # select_for_update "aparta" la fila: si dos administradores revisan
            # al mismo tiempo, el segundo espera y ve que el estado ya cambió.
            actual = SolicitudVerificacion.objects.select_for_update().get(pk=self.pk)
            if actual.estado not in desde:
                return False
            self.estado = estado_solicitud
            self.admin = admin
            self.fecha_revision = fecha
            self.save(update_fields=['estado', 'admin', 'fecha_revision'])
            PerfilEspecialista.objects.filter(usuario_id=self.especialista_id).update(
                estado_verificacion=estado_perfil, motivo_rechazo=motivo)
            if actor is not None:
                auditoria.registrar(actor, accion, self)
        return True

    def _revisar_y_avisar(self, *datos, **extra):
        """Cambia el estado y, si cambió, avisa al especialista (campana), todo junto.

        El import va aquí adentro porque notificaciones.py importa este archivo
        (si fuera arriba se harían un círculo).
        """
        from . import notificaciones
        with transaction.atomic():
            cambio = self._cambiar_estado(*datos, **extra)
            if cambio:
                notificaciones.verificacion_revisada(self)
        return cambio

    def aprobar(self, admin):
        """Solicitud aprobada y perfil verificado (se borra el motivo de un rechazo anterior)."""
        return self._revisar_y_avisar(
            [self.Estado.PENDIENTE], self.Estado.APROBADA,
            PerfilEspecialista.Verificacion.VERIFICADO, admin, timezone.now(),
            actor=admin, accion=RegistroAuditoria.Accion.APROBAR)

    def rechazar(self, admin, motivo):
        """Solicitud rechazada y perfil rechazado con el motivo que verá el especialista.
        El aviso de la campana no lleva el motivo: lo ve en Mi perfil y verificación."""
        return self._revisar_y_avisar(
            [self.Estado.PENDIENTE], self.Estado.RECHAZADA,
            PerfilEspecialista.Verificacion.RECHAZADO, admin, timezone.now(), motivo,
            actor=admin, accion=RegistroAuditoria.Accion.RECHAZAR)

    def volver_a_pendiente(self, admin):
        """Deshace una revisión: solicitud y perfil vuelven a pendiente.

        El perfil sale del buscador (solo se ven los verificados) y se borra el
        motivo del rechazo. También se borran "revisada por" y la fecha de revisión,
        porque la solicitud vuelve a estar sin revisar: quién lo hizo, cuándo y
        por qué queda en el historial del admin (lo anota SolicitudVerificacionAdmin).
        No se permite si el especialista ya tiene OTRA solicitud pendiente
        (solo puede haber una a la vez).
        admin: quien lo hace; solo se usa para el registro de auditoría.
        """
        otra_pendiente = SolicitudVerificacion.objects.filter(
            especialista_id=self.especialista_id, estado=self.Estado.PENDIENTE,
        ).exclude(pk=self.pk).exists()
        if otra_pendiente:
            return False
        return self._cambiar_estado(
            [self.Estado.APROBADA, self.Estado.RECHAZADA], self.Estado.PENDIENTE,
            PerfilEspecialista.Verificacion.PENDIENTE, None, None,
            actor=admin, accion=RegistroAuditoria.Accion.VOLVER_A_PENDIENTE)


def formato_hora(hora):
    """time(9, 0) -> '9:00' (sin cero al inicio, igual que |time:"G:i" en las plantillas)."""
    return f'{hora.hour}:{hora.minute:02d}'


class HorarioAtencion(models.Model):
    """Un rango de horas en que el especialista atiende un día de la semana (RF-14, CU-16).

    Nombres de la tabla de la Fase 3 -> campos de aquí:
      idHorario -> id (lo crea Django)     especialistaID -> especialista
      diaSemana -> dia_semana              horaInicio     -> hora_inicio
      horaFin   -> hora_fin
    Un especialista puede tener varios rangos, incluso el mismo día
    (por ejemplo, lunes de 9 a 13 y lunes de 16 a 19), pero no pueden encimarse.
    Las citas duran una hora: el calendario parte cada rango en bloques de una hora
    (ver usuarios/agenda.py).
    """

    class DiaSemana(models.IntegerChoices):
        # Mismos números que date.weekday() de Python: lunes = 0 ... domingo = 6
        LUNES = 0, 'Lunes'
        MARTES = 1, 'Martes'
        MIERCOLES = 2, 'Miércoles'
        JUEVES = 3, 'Jueves'
        VIERNES = 4, 'Viernes'
        SABADO = 5, 'Sábado'
        DOMINGO = 6, 'Domingo'

    especialista = models.ForeignKey(
        Usuario, on_delete=models.CASCADE,  # si se borra la cuenta, se borra su horario
        related_name='horarios',
        limit_choices_to={'rol': Usuario.Rol.DOCTOR},
    )
    dia_semana = models.PositiveSmallIntegerField('día de la semana', choices=DiaSemana.choices)
    hora_inicio = models.TimeField('hora de inicio')
    hora_fin = models.TimeField('hora de fin')

    class Meta:
        verbose_name = 'horario de atención'
        verbose_name_plural = 'horarios de atención'
        ordering = ['dia_semana', 'hora_inicio']
        indexes = [
            # El calendario busca "los horarios de este especialista": así es rápido
            models.Index(fields=['especialista', 'dia_semana'], name='horario_especialista_idx'),
        ]
        constraints = [
            # Segunda protección, en la propia base de datos: el fin va después del inicio
            models.CheckConstraint(
                condition=models.Q(hora_fin__gt=models.F('hora_inicio')),
                name='horario_fin_mayor_que_inicio',
            ),
        ]

    def __str__(self):
        return f'{self.get_dia_semana_display()} {self.rango_texto}'

    @property
    def rango_texto(self):
        """'9:00 a 13:00'. Se usa en mensajes y en el admin."""
        return f'{formato_hora(self.hora_inicio)} a {formato_hora(self.hora_fin)}'

    def clean(self):
        """Reglas que revisa Django antes de guardar desde un formulario o el admin."""
        super().clean()
        if self.hora_inicio is None or self.hora_fin is None:
            return  # falta un dato: Django ya marca el campo como obligatorio

        if self.hora_fin <= self.hora_inicio:
            raise ValidationError({'hora_fin': 'La hora de fin debe ser después de la de inicio.'})

        # Cada cita dura una hora: un rango más corto no tendría ninguna cita
        inicio = self.hora_inicio.hour * 60 + self.hora_inicio.minute
        fin = self.hora_fin.hour * 60 + self.hora_fin.minute
        if fin - inicio < 60:
            raise ValidationError({'hora_fin': 'El rango debe durar al menos una hora.'})

        if self.especialista_id is None:
            return
        if self.especialista.rol != Usuario.Rol.DOCTOR:
            raise ValidationError('Solo un especialista puede tener horario de atención.')

        # Dos rangos se enciman si uno empieza antes de que el otro termine.
        # 9-13 y 13-17 NO se enciman (uno termina justo cuando empieza el otro).
        # exclude(pk=self.pk): al EDITAR un rango, no se compara consigo mismo.
        encimados = HorarioAtencion.objects.filter(
            especialista_id=self.especialista_id,
            dia_semana=self.dia_semana,
            hora_inicio__lt=self.hora_fin,
            hora_fin__gt=self.hora_inicio,
        ).exclude(pk=self.pk)
        if encimados.exists():
            otro = encimados.first()
            raise ValidationError(
                f'Ese rango se encima con otro que ya tienes el '
                f'{self.get_dia_semana_display().lower()}: {otro.rango_texto}.')


class CodigoDescuento(models.Model):
    """Código de descuento que Marketing propone a un especialista (RF-19, RF-20).

    Nombres de la tabla de la Fase 3 -> campos de aquí:
      idCodigo       -> id (lo crea Django)   codigo         -> codigo
      beneficio      -> beneficio             vigenciaInicio -> vigencia_inicio
      vigenciaFin    -> vigencia_fin          estado         -> estado
      especialistaID -> especialista          creadoPorID    -> creado_por
      fechaCreacion  -> fecha_creacion
    Agregados en esta rama (anotarlos en la Fase 3): fecha_respuesta (cuándo se
    aceptó o rechazó), dirigido_a (a quién va la promoción, opcional), el estado
    "contrapropuesta" y la tabla PropuestaCodigo (historial de la negociación).
    Reglas (ver usuarios/promociones.py):
    - Lo crea Marketing para un especialista verificado. Nace "propuesto".
    - Propuesto: el especialista lo acepta, lo rechaza o propone cambios
      (pasa a "contrapropuesta").
    - Contrapropuesta: Marketing la acepta (queda aceptado con esos cambios), la
      rechaza o envía otra propuesta (vuelve a "propuesto").
    - Aceptado y rechazado son finales: ya no se negocian.
    - beneficio, dirigido_a y la vigencia son SIEMPRE la última propuesta sobre la
      mesa (de Marketing o del especialista). Lo anterior queda en el historial.
    - Un paciente lo usa al confirmar una cita SOLO si es de ese especialista,
      está aceptado, ya empezó su vigencia y la fecha de la cita cabe en ella.
    - La app no cobra: el beneficio es un texto que el especialista aplica en la consulta.
    El código se guarda siempre en MAYÚSCULAS y sin espacios (único en la tabla).
    Si se borra la cuenta del especialista, se borran sus códigos.
    """

    class Estado(models.TextChoices):
        PROPUESTO = 'propuesto', 'Propuesto'
        CONTRAPROPUESTA = 'contrapropuesta', 'Contrapropuesta'
        ACEPTADO = 'aceptado', 'Aceptado'
        RECHAZADO = 'rechazado', 'Rechazado'

    LARGO_MIN = 6
    LARGO_MAX = 20
    MAX_BENEFICIO = 150
    MAX_DIRIGIDO = 80

    codigo = models.CharField('código', max_length=LARGO_MAX, unique=True)
    beneficio = models.CharField('beneficio', max_length=MAX_BENEFICIO)
    # Opcional: "Primera consulta", "Adultos mayores"...
    dirigido_a = models.CharField('dirigido a', max_length=MAX_DIRIGIDO, blank=True)
    vigencia_inicio = models.DateField('vigente desde')
    vigencia_fin = models.DateField('vigente hasta')
    estado = models.CharField(
        'estado', max_length=15, choices=Estado.choices, default=Estado.PROPUESTO)
    especialista = models.ForeignKey(
        Usuario, on_delete=models.CASCADE, related_name='codigos_descuento',
        limit_choices_to={'rol': Usuario.Rol.DOCTOR},
    )
    # Quién de Marketing lo creó. Si se borra esa cuenta, el código se queda.
    creado_por = models.ForeignKey(
        Usuario, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='codigos_creados', verbose_name='creado por',
    )
    fecha_creacion = models.DateTimeField('fecha de creación', auto_now_add=True)
    fecha_respuesta = models.DateTimeField('fecha de respuesta', null=True, blank=True)

    class Meta:
        verbose_name = 'código de descuento'
        verbose_name_plural = 'códigos de descuento'
        ordering = ['-fecha_creacion', '-pk']
        indexes = [
            # "Mis promociones" busca los códigos de un especialista por estado
            models.Index(fields=['especialista', 'estado'], name='codigo_especialista_idx'),
        ]
        constraints = [
            # Segunda protección, en la propia base de datos: el fin no va antes del inicio
            models.CheckConstraint(
                condition=models.Q(vigencia_fin__gte=models.F('vigencia_inicio')),
                name='codigo_vigencia_ordenada',
            ),
        ]

    def __str__(self):
        return self.codigo

    def vencido(self, hoy):
        """True si su vigencia ya terminó (el último día cuenta como vigente)."""
        return self.vigencia_fin < hoy

    def vigente(self, hoy):
        return self.vigencia_inicio <= hoy <= self.vigencia_fin

    def puede_responderse(self, hoy):
        """El ESPECIALISTA responde (acepta, rechaza o propone cambios) solo un
        código propuesto que no ha vencido."""
        return self.estado == self.Estado.PROPUESTO and not self.vencido(hoy)

    def marketing_puede_responder(self, hoy):
        """MARKETING responde solo una contrapropuesta que no ha vencido."""
        return self.estado == self.Estado.CONTRAPROPUESTA and not self.vencido(hoy)

    def terminos(self):
        """Lo que se negocia: {'beneficio', 'dirigido_a', 'vigencia_inicio', 'vigencia_fin'}."""
        return {campo: getattr(self, campo) for campo in CAMPOS_NEGOCIABLES}

    @property
    def cambio_pendiente(self):
        """Mientras se negocia: el último paso si fue una contrapropuesta o una nueva
        propuesta (con lo que cambió y la nota), para mostrarlo arriba. Si no, None.

        Usa self.propuestas.all(): si la vista hizo prefetch_related('propuestas'),
        no consulta la base otra vez.
        """
        if self.estado not in (self.Estado.PROPUESTO, self.Estado.CONTRAPROPUESTA):
            return None
        pasos = list(self.propuestas.all())
        if pasos and pasos[-1].tipo in (PropuestaCodigo.Tipo.CONTRAPROPUESTA,
                                        PropuestaCodigo.Tipo.NUEVA_PROPUESTA):
            return pasos[-1]
        return None

    def responder(self, aceptar, hoy, autor=None):
        """responderCodigo de la Fase 3: el especialista acepta (True) o rechaza (False).

        select_for_update "aparta" la fila: si el especialista pulsa dos veces o
        en dos pestañas, la segunda espera y ve que ya no está propuesto.
        Anota el paso en el historial. Devuelve False (sin cambiar nada) si ya no
        se podía responder.
        """
        with transaction.atomic():
            actual = CodigoDescuento.objects.select_for_update().get(pk=self.pk)
            if not actual.puede_responderse(hoy):
                return False
            actual.cerrar(aceptar, autor)
        self.estado, self.fecha_respuesta = actual.estado, actual.fecha_respuesta
        return True

    def cerrar(self, aceptar, autor):
        """Deja el código aceptado o rechazado (final) y lo anota en el historial.
        Va DENTRO de una transacción, con la fila ya apartada."""
        self.estado = self.Estado.ACEPTADO if aceptar else self.Estado.RECHAZADO
        self.fecha_respuesta = timezone.now()
        self.save(update_fields=['estado', 'fecha_respuesta'])
        PropuestaCodigo.anotar(
            self, PropuestaCodigo.Tipo.ACEPTADO if aceptar else PropuestaCodigo.Tipo.RECHAZADO,
            autor)


# Campos que se pueden negociar en una contrapropuesta o una nueva propuesta
CAMPOS_NEGOCIABLES = ('beneficio', 'dirigido_a', 'vigencia_inicio', 'vigencia_fin')


class PropuestaCodigo(models.Model):
    """Historial de la negociación de un código (un renglón por paso).

    Tabla nueva de esta rama (anotarla en la Fase 3). Campos:
      codigo -> el código           autor  -> quién dio el paso (Marketing o el especialista)
      tipo   -> qué paso fue        fecha  -> cuándo
      beneficio, dirigido_a, vigencia_inicio, vigencia_fin -> los términos en ese paso
      cambios -> qué cambió respecto a la propuesta anterior (texto que arma el servidor)
      nota    -> lo que escribió la persona (opcional, máximo 300)
    En la app solo lo ven el especialista dueño y la cuenta de Marketing que creó el
    código; el administrador lo consulta en el panel, en solo lectura.
    Nadie lo edita: solo se agregan renglones (promociones.py).
    Si se borra el código (al eliminar la cuenta del especialista), se borra su historial.
    """

    class Tipo(models.TextChoices):
        CREADO = 'creado', 'Propuesta inicial de Marketing'
        CONTRAPROPUESTA = 'contrapropuesta', 'Contrapropuesta del especialista'
        NUEVA_PROPUESTA = 'nueva_propuesta', 'Nueva propuesta de Marketing'
        ACEPTADO = 'aceptado', 'Aceptado'
        RECHAZADO = 'rechazado', 'Rechazado'

    MAX_NOTA = 300

    codigo = models.ForeignKey(
        CodigoDescuento, on_delete=models.CASCADE, related_name='propuestas')
    # Si se borra la cuenta de quien lo escribió, el paso se queda sin autor
    autor = models.ForeignKey(
        Usuario, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
        verbose_name='autor')
    tipo = models.CharField('tipo', max_length=20, choices=Tipo.choices)
    beneficio = models.CharField('beneficio', max_length=CodigoDescuento.MAX_BENEFICIO)
    dirigido_a = models.CharField(
        'dirigido a', max_length=CodigoDescuento.MAX_DIRIGIDO, blank=True)
    vigencia_inicio = models.DateField('vigente desde')
    vigencia_fin = models.DateField('vigente hasta')
    cambios = models.TextField('qué cambió', blank=True)
    nota = models.TextField('nota', max_length=MAX_NOTA, blank=True)
    fecha = models.DateTimeField('fecha', auto_now_add=True)

    class Meta:
        verbose_name = 'paso de la negociación'
        verbose_name_plural = 'historial de negociación'
        ordering = ['fecha', 'pk']

    def __str__(self):
        return f'{self.get_tipo_display()} ({self.codigo_id})'

    @classmethod
    def anotar(cls, codigo, tipo, autor, cambios='', nota=''):
        """Agrega un paso con los términos que el código tiene AHORA y avisa al otro
        lado (campana de Marketing o del especialista).

        Todos los pasos (crear, contraproponer, nueva propuesta, aceptar, rechazar)
        pasan por aquí, siempre dentro de una transacción. El import va aquí
        adentro porque notificaciones.py importa este archivo.
        """
        from . import notificaciones
        paso = cls.objects.create(codigo=codigo, tipo=tipo, autor=autor, cambios=cambios,
                                  nota=nota, **codigo.terminos())
        notificaciones.codigo_cambio(paso)
        return paso


class Cita(models.Model):
    """Cita de un paciente con un especialista (RF-08, RF-15, CU-09, CU-10, CU-17).

    Nombres de la tabla de la Fase 3 -> campos de aquí:
      idCita        -> id (lo crea Django)   pacienteID     -> paciente
      especialistaID -> especialista         fechaHora      -> fecha_hora
      estado        -> estado                codigoID       -> codigo
      fechaCreacion -> fecha_creacion
    Reglas:
    - Cada cita dura una hora (DURACION_CITA, aquí abajo).
    - Nace "solicitada"; el especialista la confirma o la rechaza.
    - Solo las solicitadas y confirmadas ocupan el horario. Si se rechaza, se
      cancela o se completa, la hora vuelve a quedar libre en el calendario.
    - Reprogramar (CU-10) cambia fecha_hora de ESTA MISMA cita y guarda la hora
      anterior y quién la cambió. Si la cambia el paciente queda "solicitada";
      si la cambia el especialista queda "confirmada".
    - "Completada" la marca el especialista cuando la cita confirmada ya terminó.
    Para crear o reprogramar una cita usa usuarios/citas.py (agendar, reprogramar),
    que revisa todas las reglas.
    """

    class Estado(models.TextChoices):
        SOLICITADA = 'solicitada', 'Solicitada'
        CONFIRMADA = 'confirmada', 'Confirmada'
        RECHAZADA = 'rechazada', 'Rechazada'
        CANCELADA = 'cancelada', 'Cancelada'
        COMPLETADA = 'completada', 'Completada'

    class ReprogramadaPor(models.TextChoices):
        PACIENTE = 'paciente', 'Paciente'
        ESPECIALISTA = 'especialista', 'Especialista'

    # Estados que "apartan" la hora: no se puede pedir otra cita a esa hora
    ESTADOS_QUE_OCUPAN = (Estado.SOLICITADA, Estado.CONFIRMADA)

    # Si se borra la cuenta del paciente o del especialista, se borran sus citas (RNF-15)
    paciente = models.ForeignKey(
        Usuario, on_delete=models.CASCADE, related_name='citas_como_paciente',
        limit_choices_to={'rol': Usuario.Rol.PACIENTE},
    )
    especialista = models.ForeignKey(
        Usuario, on_delete=models.CASCADE, related_name='citas_como_especialista',
        limit_choices_to={'rol': Usuario.Rol.DOCTOR},
    )
    # Con USE_TZ = True, Django guarda la fecha y hora en UTC en la base de datos
    # y la convierte a la hora de México al mostrarla. Así no hay confusiones.
    fecha_hora = models.DateTimeField('fecha y hora')
    estado = models.CharField(
        'estado', max_length=10, choices=Estado.choices, default=Estado.SOLICITADA)
    # Código de descuento que el paciente escribió al confirmar (opcional, RF-20).
    # Solo lo pone citas.agendar() después de revisarlo. La columna sigue
    # llamándose codigo_id. Si el código se borra, la cita se queda sin él.
    codigo = models.ForeignKey(
        CodigoDescuento, on_delete=models.SET_NULL, null=True, blank=True, editable=False,
        related_name='citas', verbose_name='código de descuento')
    fecha_creacion = models.DateTimeField('fecha de creación', auto_now_add=True)
    # Solo se llenan al reprogramar (vacíos si nunca se cambió la hora).
    # Si se reprograma dos veces, guarda la hora inmediatamente anterior.
    fecha_hora_anterior = models.DateTimeField(
        'fecha y hora anterior', null=True, blank=True, editable=False)
    reprogramada_por = models.CharField(
        'reprogramada por', max_length=12, choices=ReprogramadaPor.choices,
        blank=True, default='', editable=False)
    # Recordatorio por correo un día antes (comando enviar_recordatorios, RF-12).
    # Uno por persona: guardan la fecha y hora de la cita PARA LA QUE ya se le mandó
    # el recordatorio. Si a una le falla el correo, al reintentar solo se le manda a
    # ella. Si la cita se reprograma, ya no coinciden y se avisa para la hora nueva.
    recordatorio_paciente_para = models.DateTimeField(
        'recordatorio al paciente enviado para', null=True, blank=True, editable=False)
    recordatorio_especialista_para = models.DateTimeField(
        'recordatorio al especialista enviado para', null=True, blank=True, editable=False)

    # Columna que CALCULA la propia base de datos (no se escribe a mano):
    #   1    si la cita está solicitada o confirmada (ocupa la hora)
    #   NULL si está rechazada, cancelada o completada
    # Sirve para las restricciones de abajo: en un índice único, MariaDB permite
    # repetir NULL, así que solo chocan las citas que ocupan la hora.
    ocupa_horario = models.GeneratedField(
        expression=models.Case(
            models.When(estado__in=ESTADOS_QUE_OCUPAN, then=models.Value(True)),
            default=models.Value(None),
            output_field=models.BooleanField(null=True),
        ),
        output_field=models.BooleanField(null=True),
        db_persist=True,
        verbose_name='ocupa el horario',
    )

    class Meta:
        verbose_name = 'cita'
        verbose_name_plural = 'citas'
        ordering = ['fecha_hora']
        indexes = [
            # El calendario y "Mi agenda" buscan "las citas de este especialista entre fechas"
            models.Index(fields=['especialista', 'fecha_hora'], name='cita_especialista_idx'),
            models.Index(fields=['paciente', 'fecha_hora'], name='cita_paciente_idx'),
        ]
        constraints = [
            # Segunda protección contra citas dobles, en la propia base de datos.
            # Aunque dos pacientes confirmen en el mismo instante, la base deja
            # guardar solo una cita solicitada/confirmada por especialista y hora...
            models.UniqueConstraint(
                fields=['especialista', 'fecha_hora', 'ocupa_horario'],
                name='cita_unica_por_especialista',
            ),
            # ...y un paciente tampoco puede tener dos a la misma hora.
            models.UniqueConstraint(
                fields=['paciente', 'fecha_hora', 'ocupa_horario'],
                name='cita_unica_por_paciente',
            ),
        ]

    def __str__(self):
        return f'Cita {self.pk} - {self.get_estado_display()}'

    @property
    def fecha_hora_local(self):
        """La fecha y hora en México (para mostrarla o compararla con el calendario)."""
        return timezone.localtime(self.fecha_hora)

    @property
    def ocupa(self):
        return self.estado in self.ESTADOS_QUE_OCUPAN

    def puede_cancelarse(self, ahora):
        """Solicitada o confirmada y todavía no empieza."""
        return self.ocupa and self.fecha_hora > ahora

    def puede_reprogramarse(self, ahora):
        """Igual que cancelar: solicitada o confirmada y todavía no empieza."""
        return self.puede_cancelarse(ahora)

    def puede_responderse(self, ahora):
        """El especialista solo confirma o rechaza una cita solicitada que no ha pasado."""
        return self.estado == self.Estado.SOLICITADA and self.fecha_hora > ahora

    def puede_completarse(self, ahora):
        """Solo una cita confirmada cuya hora ya terminó (empezó hace una hora o más)."""
        return (self.estado == self.Estado.CONFIRMADA
                and self.fecha_hora + DURACION_CITA <= ahora)

    def _cambiar_estado(self, nuevo, se_puede, ahora):
        """Cambia el estado solo si se_puede(cita, ahora) sigue siendo cierto.

        select_for_update "aparta" la fila: si el paciente cancela justo cuando el
        especialista confirma, el segundo espera y ve el estado ya cambiado.
        Devuelve False (sin cambiar nada) si ya no se podía.
        """
        with transaction.atomic():
            actual = Cita.objects.select_for_update().get(pk=self.pk)
            if not se_puede(actual, ahora):
                return False
            actual.estado = nuevo
            actual.save(update_fields=['estado'])
        self.estado = nuevo
        return True

    def confirmar(self, ahora):
        return self._cambiar_estado(self.Estado.CONFIRMADA, Cita.puede_responderse, ahora)

    def rechazar(self, ahora):
        return self._cambiar_estado(self.Estado.RECHAZADA, Cita.puede_responderse, ahora)

    def cancelar(self, ahora):
        return self._cambiar_estado(self.Estado.CANCELADA, Cita.puede_cancelarse, ahora)

    def completar(self, ahora):
        return self._cambiar_estado(self.Estado.COMPLETADA, Cita.puede_completarse, ahora)


# ===== Reseñas (RF-10, RF-11, RF-13) =====

NOMBRE_ANONIMO = 'Paciente de Physio'


class MotivoOcultar(models.TextChoices):
    """Lista cerrada de motivos para ocultar una reseña o un comentario (RF-13).

    Una reseña NUNCA se oculta por ser negativa: solo por uno de estos motivos.
    """
    OFENSIVO = 'ofensivo', 'Lenguaje ofensivo'
    DATOS_PERSONALES = 'datos_personales', 'Datos personales'
    SPAM_FALSA = 'spam_falsa', 'Spam o reseña falsa'
    ILEGAL = 'ilegal', 'Contenido ilegal'


# Motivos con los que la calificación de una reseña oculta SIGUE contando en el
# promedio: la opinión del paciente era real, solo se retira el texto. Con
# "spam o reseña falsa" no cuenta, porque esa calificación no es real.
MOTIVOS_QUE_CUENTAN = (MotivoOcultar.OFENSIVO, MotivoOcultar.DATOS_PERSONALES,
                       MotivoOcultar.ILEGAL)


class ModeracionMixin(models.Model):
    """Campos y reglas para ocultar con motivo. Lo usan Resena y ComentarioResena.

    visible = False siempre lleva un motivo de la lista (lo revisa la base de
    datos). oculta_por y oculta_en dicen quién la ocultó y cuándo.
    Para cambiarlo usa ocultar() y mostrar(): llenan y borran los tres campos juntos.
    """

    visible = models.BooleanField('visible', default=True)
    motivo_oculta = models.CharField(
        'motivo para ocultar', max_length=20, choices=MotivoOcultar.choices, blank=True,
        help_text='Obligatorio para ocultar. Nunca se oculta algo solo por ser negativo.')
    oculta_por = models.ForeignKey(
        Usuario, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
        verbose_name='ocultado por')
    oculta_en = models.DateTimeField('ocultado en', null=True, blank=True)

    class Meta:
        abstract = True

    def clean(self):
        super().clean()
        if not self.visible and not self.motivo_oculta:
            raise ValidationError({'motivo_oculta': 'Elige el motivo para ocultarlo.'})

    def ocultar(self, motivo, admin):
        """Oculta con un motivo de la lista. Devuelve False si el motivo no es válido."""
        if motivo not in MotivoOcultar.values:
            return False
        self.visible = False
        self.motivo_oculta = motivo
        self.oculta_por = admin
        self.oculta_en = timezone.now()
        self.save(update_fields=['visible', 'motivo_oculta', 'oculta_por', 'oculta_en'])
        return True

    def mostrar(self):
        """Lo vuelve a mostrar y borra el motivo (queda en el historial del admin)."""
        self.visible = True
        self.motivo_oculta = ''
        self.oculta_por = None
        self.oculta_en = None
        self.save(update_fields=['visible', 'motivo_oculta', 'oculta_por', 'oculta_en'])


def restriccion_motivo(nombre):
    """En la base de datos: si está oculto, el motivo no puede estar vacío."""
    return models.CheckConstraint(
        condition=models.Q(visible=True) | ~models.Q(motivo_oculta=''), name=nombre)


def nombre_abreviado(usuario):
    """'Ana López García' -> 'Ana L.' (solo nombre e inicial del apellido).

    Es lo único que se muestra en público del paciente que escribe una reseña
    o un comentario: nunca su apellido completo, usuario ni correo.
    """
    nombre = ' '.join((usuario.first_name or '').split()) or 'Paciente'
    apellido = (usuario.last_name or '').strip()
    return f'{nombre} {apellido[0].upper()}.' if apellido else nombre


class Resena(ModeracionMixin):
    """Calificación que deja un paciente sobre una cita completada (RF-10).

    Nombres de la tabla de la Fase 3 -> campos de aquí:
      idResena     -> id (lo crea Django)   citaID     -> cita
      calificacion -> calificacion          comentario -> comentario
      fecha        -> fecha                 visible    -> visible
    Agregados en esta rama (anotarlos en la Fase 3): anonima, motivo_oculta,
    oculta_por y oculta_en.
    Reglas:
    - Una reseña por cita (OneToOneField = único en la base de datos).
    - Solo la escribe el paciente de esa cita y solo si está completada
      (lo revisa la vista CalificarCitaView).
    - anonima: en público (y para el especialista) sale "Paciente de Physio".
      El administrador sí ve quién es en el panel.
    - Ocultar (RF-13) lo hace solo el administrador, con un motivo de la lista.
      La reseña oculta sigue en el perfil como "Reseña ocultada por moderación:
      <motivo>", sin texto ni nombre. Su calificación cuenta en el promedio,
      salvo con el motivo "spam o reseña falsa" (ver MOTIVOS_QUE_CUENTAN).
    El especialista calificado es cita.especialista.
    """

    MAX_COMENTARIO = 500

    # Si se borra la cita (al eliminar la cuenta del paciente o del especialista),
    # se borra su reseña.
    cita = models.OneToOneField(Cita, on_delete=models.CASCADE, related_name='resena')
    calificacion = models.PositiveSmallIntegerField(
        'calificación', validators=[MinValueValidator(1), MaxValueValidator(5)])
    comentario = models.TextField('comentario', max_length=MAX_COMENTARIO, blank=True)
    anonima = models.BooleanField(
        'publicada sin nombre', default=False,
        help_text='En público sale "Paciente de Physio". El especialista tampoco ve el nombre.')
    fecha = models.DateTimeField('fecha', auto_now_add=True)

    class Meta:
        verbose_name = 'reseña'
        verbose_name_plural = 'reseñas'
        ordering = ['-fecha', '-pk']
        constraints = [
            # Segunda protección, en la propia base de datos: de 1 a 5 estrellas
            models.CheckConstraint(
                condition=models.Q(calificacion__gte=1, calificacion__lte=5),
                name='resena_calificacion_1_a_5',
            ),
            restriccion_motivo('resena_oculta_con_motivo'),
        ]

    def __str__(self):
        return f'Reseña {self.pk} ({self.calificacion} de 5)'

    @property
    def nombre_autor(self):
        """Lo que se muestra en público y al especialista. Nunca el nombre completo."""
        return NOMBRE_ANONIMO if self.anonima else nombre_abreviado(self.cita.paciente)

    @property
    def cuenta_en_promedio(self):
        return self.visible or self.motivo_oculta in MOTIVOS_QUE_CUENTAN


class ComentarioResena(ModeracionMixin):
    """Comentario de un paciente debajo de una reseña (RF-11).

    Nombres de la tabla de la Fase 3 -> campos de aquí:
      idComentario -> id (lo crea Django)   resenaID   -> resena
      pacienteID   -> paciente              comentario -> comentario
      fecha        -> fecha                 visible    -> visible
    Agregados en esta rama: motivo_oculta, oculta_por y oculta_en.
    Reglas:
    - Solo comenta un paciente con una cita completada con el mismo especialista
      de la reseña, y que no sea el autor (lo revisa la vista comentar_resena).
    - Un comentario por paciente por reseña (restricción única de abajo).
    - Ocultar lo hace solo el administrador, con motivo (RF-13). Se muestra
      "Comentario ocultado por moderación: <motivo>", sin texto ni nombre.
    """

    MAX_COMENTARIO = 300

    resena = models.ForeignKey(Resena, on_delete=models.CASCADE, related_name='comentarios')
    # Si se borra la cuenta del paciente, se borran sus comentarios
    paciente = models.ForeignKey(
        Usuario, on_delete=models.CASCADE, related_name='comentarios_resenas',
        limit_choices_to={'rol': Usuario.Rol.PACIENTE},
    )
    comentario = models.TextField('comentario', max_length=MAX_COMENTARIO)
    fecha = models.DateTimeField('fecha', auto_now_add=True)

    class Meta:
        verbose_name = 'comentario de reseña'
        verbose_name_plural = 'comentarios de reseñas'
        ordering = ['fecha', 'pk']
        constraints = [
            # Límite: un comentario por paciente en cada reseña
            models.UniqueConstraint(
                fields=['resena', 'paciente'], name='un_comentario_por_paciente'),
            restriccion_motivo('comentario_oculto_con_motivo'),
        ]

    def __str__(self):
        return f'Comentario {self.pk} de la reseña {self.resena_id}'

    @property
    def nombre_autor(self):
        return nombre_abreviado(self.paciente)


# ===== Chat (RF-09) =====

class Conversacion(models.Model):
    """Chat entre UN paciente y UN especialista (RF-09).

    Nombres de la tabla de la Fase 3 -> campos de aquí:
      idConversacion -> id (lo crea Django)   pacienteID     -> paciente
      especialistaID -> especialista          fechaCreacion  -> fecha_creacion
    Reglas (las revisa usuarios/chat.py):
    - Una sola conversación por pareja paciente-especialista (restricción única).
    - Solo la crea el paciente, con su primer mensaje, y solo con un especialista
      verificado. El especialista únicamente responde las que ya existen.
    - Solo los dos participantes la ven. El Administrador la consulta en el
      panel (solo lectura) para moderar; eso no marca nada como leído.
    Si se borra la cuenta del paciente o del especialista, se borra con sus mensajes.
    """

    paciente = models.ForeignKey(
        Usuario, on_delete=models.CASCADE, related_name='conversaciones_como_paciente',
        limit_choices_to={'rol': Usuario.Rol.PACIENTE},
    )
    especialista = models.ForeignKey(
        Usuario, on_delete=models.CASCADE, related_name='conversaciones_como_especialista',
        limit_choices_to={'rol': Usuario.Rol.DOCTOR},
    )
    fecha_creacion = models.DateTimeField('fecha de creación', auto_now_add=True)

    class Meta:
        verbose_name = 'conversación'
        verbose_name_plural = 'conversaciones'
        ordering = ['-fecha_creacion']
        constraints = [
            # Segunda protección, en la propia base de datos: aunque el paciente
            # mande dos mensajes al mismo tiempo, solo existe UNA conversación.
            models.UniqueConstraint(
                fields=['paciente', 'especialista'], name='conversacion_unica_por_pareja'),
        ]

    def __str__(self):
        return f'Conversación {self.pk}'

    def participa(self, usuario):
        """True si el usuario es el paciente o el especialista de esta conversación."""
        return usuario.pk in (self.paciente_id, self.especialista_id)

    def otro(self, usuario):
        """La otra persona de la conversación (para el paciente, el especialista)."""
        return self.especialista if usuario.pk == self.paciente_id else self.paciente


class Mensaje(models.Model):
    """Un mensaje de una conversación (RF-09).

    Nombres de la tabla de la Fase 3 -> campos de aquí:
      idMensaje -> id (lo crea Django)   conversacionID -> conversacion
      remitenteID -> remitente           texto          -> texto
      fechaHora -> fecha_hora            leido          -> leido
    leido: True cuando el OTRO participante abrió la conversación. Que el
    Administrador lo consulte en el panel no lo cambia.
    """

    MAX_TEXTO = 1000

    conversacion = models.ForeignKey(
        Conversacion, on_delete=models.CASCADE, related_name='mensajes')
    remitente = models.ForeignKey(
        Usuario, on_delete=models.CASCADE, related_name='mensajes_enviados')
    texto = models.TextField('texto', max_length=MAX_TEXTO)
    fecha_hora = models.DateTimeField('fecha y hora', auto_now_add=True)
    leido = models.BooleanField('leído', default=False)

    class Meta:
        verbose_name = 'mensaje'
        verbose_name_plural = 'mensajes'
        ordering = ['fecha_hora', 'pk']
        indexes = [
            # "Los mensajes de esta conversación después del número N" (chat.js)
            models.Index(fields=['conversacion', 'id'], name='mensaje_conversacion_idx'),
            # El límite por minuto cuenta los mensajes recientes de cada remitente
            models.Index(fields=['remitente', 'fecha_hora'], name='mensaje_remitente_idx'),
        ]
        constraints = [
            # Segunda protección: nunca se guarda un mensaje vacío
            models.CheckConstraint(condition=~models.Q(texto=''), name='mensaje_no_vacio'),
        ]

    def __str__(self):
        return f'Mensaje {self.pk} de la conversación {self.conversacion_id}'


@receiver(post_delete, sender=PerfilEspecialista)
def borrar_foto_del_disco(sender, instance, **kwargs):
    """Al borrar el perfil (o la cuenta del especialista) también se borra su foto."""
    foto = instance.foto
    transaction.on_commit(lambda: borrar_archivo(foto))


@receiver(post_delete, sender=SolicitudVerificacion)
def borrar_documentos_del_disco(sender, instance, **kwargs):
    """Al borrar una solicitud (sola, desde el admin, o al eliminar la cuenta del
    especialista) también se borran sus dos fotos del disco.

    on_commit: se borran hasta que la base de datos confirma el borrado. Así, si
    algo falla y la base se deshace, las fotos siguen ahí.
    """
    titulo, cedula = instance.ruta_titulo, instance.ruta_cedula
    transaction.on_commit(lambda: (borrar_archivo(titulo), borrar_archivo(cedula)))


# ===== Ayuda: incidencias (reportes a Soporte) =====

class Incidencia(models.Model):
    """Un reporte que alguien manda desde Ayuda (con o sin sesión).

    Nombres de la tabla de la Fase 3 -> campos de aquí:
      idIncidencia   -> id (lo crea Django)     folio           -> folio
      reportanteID   -> reportante              correoContacto  -> correo_contacto
      usuarioReportadoID -> usuario_reportado   atendidaPorID   -> atendida_por
      tipo           -> tipo                    descripcion     -> descripcion
      estado         -> estado                  fechaCreacion   -> fecha_creacion
      fechaCierre    -> fecha_cierre
    Agregados en esta rama (anotarlos en la Fase 3): nota (historial de notas de
    Soporte y del administrador) y el modelo ImagenIncidencia (hasta 3 imágenes).
    Agregados para "Reportar usuario" (RF-18, anotarlos en la Fase 3): motivo_reporte,
    origen_reporte y conversacion. Solo se llenan en las de tipo "reporte de usuario"
    (ver usuarios/reportes.py). También escalada_por (quién la escaló, para avisarle
    cuando el administrador la resuelve; ver usuarios/notificaciones.py).

    Flujo del estado:
      abierta -> en atención -> resuelta        (lo hace Soporte)
      abierta / en atención -> escalada          (botón "Escalar al administrador")
      escalada -> la atiende el administrador en el panel interno.
    Para cambiar el estado usa cambiar_estado(): revisa las reglas, anota quién
    la atiende y llena fecha_cierre al resolverla.
    """

    class Tipo(models.TextChoices):
        FALLO = 'fallo', 'Fallo de la aplicación'
        CUENTA = 'cuenta', 'Cuenta'
        REPORTE_USUARIO = 'reporte_usuario', 'Reporte de usuario'
        OTRO = 'otro', 'Otro'

    class Estado(models.TextChoices):
        ABIERTA = 'abierta', 'Abierta'
        EN_ATENCION = 'en_atencion', 'En atención'
        ESCALADA = 'escalada', 'Escalada'
        RESUELTA = 'resuelta', 'Resuelta'

    class MotivoReporte(models.TextChoices):
        """Lista cerrada de motivos para reportar a un usuario (RF-18)."""
        ACOSO = 'acoso', 'Acoso u ofensas'
        INAPROPIADO = 'inapropiado', 'Comportamiento inapropiado'
        PERFIL_FALSO = 'perfil_falso', 'Información falsa en el perfil'
        SPAM = 'spam', 'Spam o estafa'
        OTRO = 'otro', 'Otro'

    class OrigenReporte(models.TextChoices):
        """Desde dónde se reportó al usuario."""
        CHAT = 'chat', 'Chat'
        PERFIL = 'perfil', 'Perfil público'

    # Estados en los que Soporte todavía puede hacer algo con ella
    ESTADOS_PARA_SOPORTE = (Estado.ABIERTA, Estado.EN_ATENCION)
    MAX_DESCRIPCION = 500

    # El folio se arma con el número de la incidencia al guardarla (ver save()).
    # null=True: mientras se guarda por primera vez está vacío, y en un índice
    # único la base permite varios NULL (dos envíos al mismo tiempo no chocan).
    folio = models.CharField('folio', max_length=20, unique=True, null=True, editable=False)
    # Quién la mandó. Vacío si fue sin sesión. Si se borra su cuenta, el reporte se queda.
    reportante = models.ForeignKey(
        Usuario, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='incidencias_reportadas', verbose_name='reportante')
    correo_contacto = models.EmailField('correo de contacto')
    # A quién se reporta (solo en las de tipo "reporte de usuario"). La persona
    # reportada no recibe aviso ni ve la incidencia.
    usuario_reportado = models.ForeignKey(
        Usuario, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='incidencias_en_contra', verbose_name='usuario reportado')
    motivo_reporte = models.CharField(
        'motivo del reporte', max_length=20, choices=MotivoReporte.choices, blank=True,
        editable=False)
    origen_reporte = models.CharField(
        'reportado desde', max_length=10, choices=OrigenReporte.choices, blank=True,
        editable=False)
    # Si se reportó desde un chat: esa conversación, para que el ADMINISTRADOR la
    # revise en su consulta silenciosa (Soporte nunca ve el contenido del chat).
    # Si la conversación se borra (al eliminar una cuenta), el reporte se queda.
    conversacion = models.ForeignKey(
        Conversacion, on_delete=models.SET_NULL, null=True, blank=True, editable=False,
        related_name='reportes', verbose_name='conversación reportada')
    # Vacío hasta que Soporte (o el administrador) la toma.
    atendida_por = models.ForeignKey(
        Usuario, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='incidencias_atendidas', verbose_name='atendida por')
    # Quién la escaló al administrador (se llena al pasar a "escalada"). atendida_por
    # cambia con cada paso, así que sin este campo no se sabría a quién avisar cuando
    # el administrador la resuelva (notificaciones.incidencia_resuelta).
    escalada_por = models.ForeignKey(
        Usuario, on_delete=models.SET_NULL, null=True, blank=True, editable=False,
        related_name='incidencias_escaladas', verbose_name='escalada por')
    tipo = models.CharField('tipo', max_length=20, choices=Tipo.choices)
    descripcion = models.TextField('descripción', max_length=MAX_DESCRIPCION)
    estado = models.CharField(
        'estado', max_length=12, choices=Estado.choices, default=Estado.ABIERTA)
    nota = models.TextField('notas de Soporte', blank=True, editable=False)
    fecha_creacion = models.DateTimeField('fecha de creación', auto_now_add=True)
    fecha_cierre = models.DateTimeField('fecha de cierre', null=True, blank=True, editable=False)

    class Meta:
        verbose_name = 'incidencia'
        verbose_name_plural = 'incidencias'
        ordering = ['-fecha_creacion']
        indexes = [
            models.Index(fields=['estado'], name='incidencia_estado_idx'),
            # El panel de Soporte filtra por tipo ("Reportes de usuario")
            models.Index(fields=['tipo'], name='incidencia_tipo_idx'),
        ]

    def __str__(self):
        return self.folio or 'Incidencia nueva'

    def save(self, *args, **kwargs):
        """Al guardarla por primera vez le pone su folio: INC-2026-000123.

        El número es el id que le da la base de datos, así nunca se repite.
        """
        nueva = self.pk is None
        with transaction.atomic():
            super().save(*args, **kwargs)
            if nueva and not self.folio:
                anio = timezone.localtime(self.fecha_creacion).year
                self.folio = f'INC-{anio}-{self.pk:06d}'
                Incidencia.objects.filter(pk=self.pk).update(folio=self.folio)

    @property
    def la_puede_atender_soporte(self):
        return self.estado in self.ESTADOS_PARA_SOPORTE

    @staticmethod
    def linea_de_nota(usuario, estado, texto):
        """'[25/11/2026 10:30] soporte1 (En atención): Ya revisé el error.'"""
        fecha = timezone.localtime().strftime('%d/%m/%Y %H:%M')
        etiqueta = Incidencia.Estado(estado).label
        linea = f'[{fecha}] {usuario.username} ({etiqueta})'
        return f'{linea}: {texto}' if texto else linea

    def cambiar_estado(self, nuevo, usuario, texto='', solo_si_soporte=True):
        """Cambia el estado, anota quién la atiende y agrega la nota al historial.

        solo_si_soporte=True (lo que usa el panel de Soporte): solo funciona si la
        incidencia está abierta o en atención. Una escalada o resuelta ya no la
        cambia Soporte. Devuelve False (sin cambiar nada) si no se puede.
        select_for_update "aparta" la fila: si dos personas la cambian al mismo
        tiempo, la segunda espera y ve el estado nuevo.
        """
        with transaction.atomic():
            actual = Incidencia.objects.select_for_update().get(pk=self.pk)
            if solo_si_soporte and not actual.la_puede_atender_soporte:
                return False
            estado_anterior = actual.estado
            if nuevo != self.Estado.RESUELTA:
                actual.fecha_cierre = None
            elif actual.estado != self.Estado.RESUELTA:
                actual.fecha_cierre = timezone.now()  # se cierra ahora (si ya estaba, no cambia)
            if nuevo == self.Estado.ESCALADA and estado_anterior != self.Estado.ESCALADA:
                actual.escalada_por = usuario  # a quien se avisa si la resuelven
            actual.estado = nuevo
            actual.atendida_por = usuario
            linea = self.linea_de_nota(usuario, nuevo, texto.strip())
            actual.nota = f'{actual.nota}\n{linea}' if actual.nota else linea
            actual.save(update_fields=['estado', 'atendida_por', 'escalada_por',
                                       'fecha_cierre', 'nota'])
            # Solo al PASAR a resuelta: guardar otra nota en una ya resuelta no avisa otra vez.
            # El import va aquí adentro porque notificaciones.py importa este archivo.
            if nuevo == self.Estado.RESUELTA and estado_anterior != self.Estado.RESUELTA:
                from . import notificaciones
                notificaciones.incidencia_resuelta(actual, estado_anterior)
        for campo in ('estado', 'atendida_por', 'escalada_por', 'fecha_cierre', 'nota'):
            setattr(self, campo, getattr(actual, campo))
        return True


class ImagenIncidencia(models.Model):
    """Una imagen de una incidencia (máximo 3 por incidencia, lo revisa el formulario).

    También es la evidencia de un reporte de usuario (usuarios/reportes.py).
    Se guarda CIFRADA en la carpeta PRIVADA con nombre aleatorio (AlmacenCifrado en
    usuarios/almacen.py) y solo la ven Soporte y el administrador con la vista
    imagen_incidencia, que la descifra en memoria. Las de antes de este cambio se cifran
    con "python manage.py cifrar_documentos".
    """

    MAX_POR_INCIDENCIA = 3

    incidencia = models.ForeignKey(
        Incidencia, on_delete=models.CASCADE, related_name='imagenes')
    archivo = models.FileField(
        'imagen', storage=almacen_cifrado, upload_to=ruta_incidencia, max_length=255)

    class Meta:
        verbose_name = 'imagen de incidencia'
        verbose_name_plural = 'imágenes de incidencias'
        ordering = ['pk']

    def __str__(self):
        return f'Imagen {self.pk} de {self.incidencia}'


@receiver(post_delete, sender=ImagenIncidencia)
def borrar_imagen_incidencia_del_disco(sender, instance, **kwargs):
    """Al borrar la imagen (o su incidencia) también se borra el archivo del disco."""
    archivo = instance.archivo
    transaction.on_commit(lambda: borrar_archivo(archivo))


# ===== Alertas por palabras marcadas en el chat =====

class AlertaChat(models.Model):
    """Un mensaje de chat coincidió con la lista de palabras marcadas (usuarios/palabras_marcadas.py).

    Solo la ve el Administrador, en el panel, con un enlace a la conversación. Los usuarios
    nunca ven la marca y el mensaje se envía normal. NO guarda el texto del mensaje: solo
    la entrada de la lista que coincidió (lo que escribió quien armó la lista).
    Por conversación hay UNA alerta sin revisar a la vez: si llegan más mensajes marcados
    antes de revisarla, solo sube `coincidencias`. Al marcarla como revisada, el siguiente
    mensaje marcado crea una alerta nueva.
    Se crea solo con palabras_marcadas.registrar(); en el panel no se crea ni se edita.
    Se borra con su conversación.
    """

    conversacion = models.ForeignKey(
        Conversacion, on_delete=models.CASCADE, editable=False, related_name='alertas',
        verbose_name='conversación')
    # El primer mensaje marcado. Si se borra, la alerta se queda.
    mensaje = models.ForeignKey(
        Mensaje, on_delete=models.SET_NULL, null=True, blank=True, editable=False,
        related_name='+', verbose_name='primer mensaje marcado')
    palabra = models.CharField('palabra o frase de la lista', max_length=100, editable=False)
    coincidencias = models.PositiveIntegerField('mensajes marcados', default=1, editable=False)
    fecha = models.DateTimeField('primera coincidencia', auto_now_add=True)
    ultima_en = models.DateTimeField('última coincidencia', default=timezone.now, editable=False)
    revisada = models.BooleanField('revisada', default=False, editable=False)
    revisada_por = models.ForeignKey(
        Usuario, on_delete=models.SET_NULL, null=True, blank=True, editable=False,
        related_name='+', verbose_name='revisada por')
    revisada_en = models.DateTimeField('revisada en', null=True, blank=True, editable=False)

    class Meta:
        verbose_name = 'alerta de chat'
        verbose_name_plural = 'alertas de chat'
        ordering = ['-fecha', '-pk']
        indexes = [models.Index(fields=['conversacion', 'revisada'],
                                name='alertachat_conv_idx')]

    def __str__(self):
        return f'Alerta de la conversación {self.conversacion_id}'

    def marcar_revisada(self, admin):
        """Marca la alerta como revisada (quién y cuándo) y deja leídos sus avisos de
        "Novedades". Devuelve False si ya estaba revisada. Aparta la fila: si dos
        administradores la marcan a la vez, el segundo ve que ya está."""
        with transaction.atomic():
            actual = AlertaChat.objects.select_for_update().get(pk=self.pk)
            if actual.revisada:
                return False
            actual.revisada = True
            actual.revisada_por = admin
            actual.revisada_en = timezone.now()
            actual.save(update_fields=['revisada', 'revisada_por', 'revisada_en'])
            Notificacion.objects.filter(alerta=actual).update(leida=True)
        for campo in ('revisada', 'revisada_por', 'revisada_en'):
            setattr(self, campo, getattr(actual, campo))
        return True


# ===== Acciones del administrador sobre un reporte de usuario (RF-18) =====

class AccionModeracion(models.Model):
    """Lo que el administrador decidió sobre una cuenta a partir de un reporte escalado.

    Guarda qué se hizo, el motivo (el mismo que se le envía por correo a la persona
    afectada), quién lo decidió y cuándo. Ocultar el perfil y suspender la cuenta se
    pueden revertir desde el panel (revertida_por y revertida_en). Quitar la foto no:
    el archivo se borra del disco. Nunca guarda quién reportó.
    Se crea solo con usuarios/moderacion.py; en el panel solo se consulta.
    Si se borra la incidencia o la cuenta, el registro se queda sin esa referencia.
    """

    class Accion(models.TextChoices):
        OCULTAR_PERFIL = 'ocultar_perfil', 'Ocultar perfil'
        SUSPENDER = 'suspender', 'Suspender cuenta'
        QUITAR_FOTO = 'quitar_foto', 'Quitar foto'
        NADA = 'nada', 'No hacer nada'

    MAX_MOTIVO = 300
    # Las que se pueden deshacer desde el panel
    REVERSIBLES = (Accion.OCULTAR_PERFIL, Accion.SUSPENDER)

    incidencia = models.ForeignKey(
        Incidencia, on_delete=models.SET_NULL, null=True, blank=True, editable=False,
        related_name='acciones', verbose_name='incidencia')
    afectado = models.ForeignKey(
        Usuario, on_delete=models.SET_NULL, null=True, blank=True, editable=False,
        related_name='acciones_de_moderacion', verbose_name='persona afectada')
    accion = models.CharField('acción', max_length=15, choices=Accion.choices, editable=False)
    motivo = models.CharField('motivo', max_length=MAX_MOTIVO, editable=False)
    realizada_por = models.ForeignKey(
        Usuario, on_delete=models.SET_NULL, null=True, blank=True, editable=False,
        related_name='+', verbose_name='decidida por')
    fecha = models.DateTimeField('fecha', auto_now_add=True)
    # Al suspender: cuántas citas futuras se cancelaron
    citas_canceladas = models.PositiveSmallIntegerField(
        'citas canceladas', default=0, editable=False)
    revertida_por = models.ForeignKey(
        Usuario, on_delete=models.SET_NULL, null=True, blank=True, editable=False,
        related_name='+', verbose_name='revertida por')
    revertida_en = models.DateTimeField('revertida en', null=True, blank=True, editable=False)

    class Meta:
        verbose_name = 'acción de moderación'
        verbose_name_plural = 'acciones de moderación'
        ordering = ['-fecha', '-pk']

    def __str__(self):
        return f'{self.get_accion_display()} ({self.pk})'

    @property
    def se_puede_revertir(self):
        return self.accion in self.REVERSIBLES and self.revertida_en is None


# ===== Registro de auditoría del administrador (RNF-11) =====

class RegistroAuditoriaQuerySet(models.QuerySet):
    """Un registro de auditoría se inserta y ya: la aplicación no lo cambia ni lo borra."""

    def update(self, **campos):
        raise NotImplementedError('El registro de auditoría no se puede modificar.')

    def delete(self):
        raise NotImplementedError('El registro de auditoría no se puede borrar.')


class RegistroAuditoria(models.Model):
    """Bitácora de lo que hace el administrador en el panel: quién, qué, sobre qué y cuándo.

    Nombres de la tabla de la Fase 3 -> campos de aquí:
      idRegistro -> id (lo crea Django)   adminID    -> admin
      accion     -> accion                tipoObjeto -> tipo_objeto
      objetoID   -> objeto_id             fechaHora  -> fecha_hora
    Agregado: admin_usuario (el nombre de usuario de quien actuó, por si después se borra
    su cuenta: admin pasa a nulo, pero el registro se queda).

    SOLO INSERCIÓN desde la aplicación: save() sobre un registro que ya existe, delete()
    y los update()/delete() en bloque dan error, y en el panel solo se consulta. (Quien
    entre directo a la base de datos sí podría cambiarlo: eso se cuida con los permisos
    de MariaDB, no con Django.)
    NUNCA guarda el texto de un mensaje, la descripción de un reporte, el motivo escrito
    ni datos de salud: solo qué se hizo y el número del objeto. Se crea solo con
    usuarios/auditoria.py (registrar), dentro de la misma transacción que la acción.
    """

    class Accion(models.TextChoices):
        CONSULTAR_CHAT = 'consultar_chat', 'Consultar chat'
        OCULTAR = 'ocultar', 'Ocultar'
        MOSTRAR = 'mostrar', 'Mostrar otra vez'
        BORRAR = 'borrar', 'Borrar'
        APROBAR = 'aprobar', 'Aprobar'
        RECHAZAR = 'rechazar', 'Rechazar'
        VOLVER_A_PENDIENTE = 'volver_a_pendiente', 'Volver a pendiente'
        OCULTAR_PERFIL = 'ocultar_perfil', 'Ocultar perfil'
        SUSPENDER = 'suspender', 'Suspender cuenta'
        QUITAR_FOTO = 'quitar_foto', 'Quitar foto'
        NO_HACER_NADA = 'no_hacer_nada', 'Cerrar reporte sin cambios'
        REVERTIR_OCULTAR_PERFIL = 'revertir_ocultar_perfil', 'Revertir: ocultar perfil'
        REVERTIR_SUSPENSION = 'revertir_suspension', 'Revertir: suspender cuenta'

    admin = models.ForeignKey(
        Usuario, on_delete=models.SET_NULL, null=True, blank=True, editable=False,
        related_name='+', verbose_name='administrador')
    admin_usuario = models.CharField(
        'usuario del administrador', max_length=150, blank=True, editable=False)
    accion = models.CharField('acción', max_length=30, choices=Accion.choices, editable=False)
    # El tipo de objeto es el nombre del modelo ('solicitudverificacion', 'resena',
    # 'comentarioresena', 'conversacion', 'usuario', 'incidencia'...). Sin llave foránea:
    # si el objeto se borra, el registro se queda con su número.
    tipo_objeto = models.CharField('tipo de objeto', max_length=40, editable=False)
    objeto_id = models.PositiveBigIntegerField('número del objeto', editable=False)
    fecha_hora = models.DateTimeField('fecha y hora', auto_now_add=True)

    objects = RegistroAuditoriaQuerySet.as_manager()

    class Meta:
        verbose_name = 'registro de auditoría'
        verbose_name_plural = 'registros de auditoría'
        ordering = ['-fecha_hora', '-pk']
        indexes = [
            models.Index(fields=['tipo_objeto', 'objeto_id'], name='auditoria_objeto_idx'),
            models.Index(fields=['accion'], name='auditoria_accion_idx'),
        ]

    def __str__(self):
        return f'{self.get_accion_display()}: {self.tipo_objeto} {self.objeto_id}'

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise NotImplementedError('El registro de auditoría no se puede modificar.')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise NotImplementedError('El registro de auditoría no se puede borrar.')


# ===== Notificaciones (RF-12) =====

class Notificacion(models.Model):
    """Aviso dentro de la app para UNA persona (la campana del menú).

    Nombres de la tabla de la Fase 3 -> campos de aquí:
      idNotificacion -> id (lo crea Django)   usuarioID     -> usuario
      tipo           -> tipo                  mensaje       -> mensaje
      leida          -> leida                 fechaCreacion -> fecha_creacion
    Agregados en esta rama (anotarlos en la Fase 3): cita, conversacion, codigo,
    solicitud e incidencia. Dicen de qué trata el aviso, para armar el enlace
    (notificaciones.enlace_de) y para no repetir avisos del chat. Son opcionales y
    en CASCADE: si se borra lo que mencionan (por ejemplo, al eliminar una cuenta),
    su aviso se borra también y no queda el nombre de la otra persona.
    Los de tipo TIPOS_DEL_PANEL son para el Administrador y se ven en la portada
    del panel interno ("Novedades"), no en la app.
    Las crea SOLO usuarios/notificaciones.py, nunca un formulario. El mensaje
    nunca lleva datos de salud ni el texto del chat.
    """

    class Tipo(models.TextChoices):
        CITA_SOLICITADA = 'cita_solicitada', 'Cita solicitada'
        CITA_CONFIRMADA = 'cita_confirmada', 'Cita confirmada'
        CITA_RECHAZADA = 'cita_rechazada', 'Cita rechazada'
        CITA_CANCELADA = 'cita_cancelada', 'Cita cancelada'
        CITA_REPROGRAMADA = 'cita_reprogramada', 'Cita reprogramada'
        CITA_COMPLETADA = 'cita_completada', 'Cita completada'
        MENSAJE = 'mensaje', 'Mensaje nuevo'
        VERIFICACION_APROBADA = 'verificacion_aprobada', 'Verificación aprobada'
        VERIFICACION_RECHAZADA = 'verificacion_rechazada', 'Verificación rechazada'
        # El Administrador quitó la foto de perfil desde el panel (con el motivo)
        FOTO_RETIRADA = 'foto_retirada', 'Foto de perfil retirada'
        CODIGO = 'codigo', 'Código de descuento'
        # Solo para el Administrador: se ven en la portada del panel ("Novedades")
        SOLICITUD_VERIFICACION = 'solicitud_verificacion', 'Solicitud de verificación nueva'
        INCIDENCIA_ESCALADA = 'incidencia_escalada', 'Incidencia escalada'
        REPORTE_ESCALADO = 'reporte_escalado', 'Reporte de usuario escalado'
        # De incidencias, en la campana de la app: a Soporte y a quien envió la incidencia
        INCIDENCIA_NUEVA = 'incidencia_nueva', 'Incidencia nueva'
        ESCALADA_RESUELTA = 'escalada_resuelta', 'Incidencia escalada resuelta'
        INCIDENCIA_RESUELTA = 'incidencia_resuelta', 'Incidencia resuelta'
        # Solo para el Administrador (portada del panel): palabras marcadas en un chat
        ALERTA_CHAT = 'alerta_chat', 'Alerta de chat'

    # Los avisos del panel interno (Administrador)
    TIPOS_DEL_PANEL = (Tipo.SOLICITUD_VERIFICACION, Tipo.INCIDENCIA_ESCALADA,
                       Tipo.REPORTE_ESCALADO, Tipo.ALERTA_CHAT)

    MAX_MENSAJE = 400

    # Si se borra la cuenta, se borran sus notificaciones
    usuario = models.ForeignKey(
        Usuario, on_delete=models.CASCADE, related_name='notificaciones',
        verbose_name='para')
    tipo = models.CharField('tipo', max_length=25, choices=Tipo.choices)
    mensaje = models.CharField('mensaje', max_length=MAX_MENSAJE)
    leida = models.BooleanField('leída', default=False)
    fecha_creacion = models.DateTimeField('fecha de creación', auto_now_add=True)
    cita = models.ForeignKey(
        Cita, on_delete=models.CASCADE, null=True, blank=True, related_name='+')
    conversacion = models.ForeignKey(
        Conversacion, on_delete=models.CASCADE, null=True, blank=True, related_name='+',
        verbose_name='conversación')
    codigo = models.ForeignKey(
        CodigoDescuento, on_delete=models.CASCADE, null=True, blank=True, related_name='+',
        verbose_name='código de descuento')
    # Avisos del panel: la solicitud o la incidencia de la que hablan
    solicitud = models.ForeignKey(
        SolicitudVerificacion, on_delete=models.CASCADE, null=True, blank=True,
        related_name='+', verbose_name='solicitud de verificación')
    incidencia = models.ForeignKey(
        Incidencia, on_delete=models.CASCADE, null=True, blank=True, related_name='+')
    # Aviso del panel por palabras marcadas en un chat
    alerta = models.ForeignKey(
        AlertaChat, on_delete=models.CASCADE, null=True, blank=True, related_name='+',
        verbose_name='alerta de chat')

    class Meta:
        verbose_name = 'notificación'
        verbose_name_plural = 'notificaciones'
        ordering = ['-fecha_creacion', '-pk']
        indexes = [
            # La campana cuenta "las no leídas de esta persona" en cada página
            models.Index(fields=['usuario', 'leida'], name='notificacion_usuario_idx'),
        ]

    def __str__(self):
        return f'{self.get_tipo_display()} para {self.usuario}'


# ===== Doble factor del administrador (usuarios/doble_factor.py) =====

class DobleFactor(models.Model):
    """La app de autenticación (TOTP) de una cuenta de staff. Pacientes y especialistas no
    tienen. Una sola por cuenta.

    secreto_cifrado: la semilla de los códigos de 6 dígitos, CIFRADA con DOCUMENTOS_CLAVE
    (igual que los documentos): quien lea la base de datos no puede generar códigos.
    ultimo_paso: el último periodo de 30 segundos ya usado. Un código solo sirve una vez,
    aunque alguien lo vea por encima del hombro y lo escriba rápido.
    No se muestra en el panel: se quita con "python manage.py quitar_doble_factor".
    """

    usuario = models.OneToOneField(
        Usuario, on_delete=models.CASCADE, related_name='doble_factor')
    secreto_cifrado = models.TextField('secreto cifrado')
    ultimo_paso = models.BigIntegerField('último periodo usado', default=0)
    activado_en = models.DateTimeField('activado en', default=timezone.now)

    class Meta:
        verbose_name = 'doble factor'
        verbose_name_plural = 'doble factor'

    def __str__(self):
        return f'Doble factor de la cuenta {self.usuario_id}'


class CodigoRespaldo(models.Model):
    """Un código de un solo uso para entrar si se pierde el celular.

    Solo se guarda su huella SHA-256 (el código se muestra UNA vez al activarlo). Son
    aleatorios de 10 caracteres, así que no hace falta un hash lento como el de las
    contraseñas. Al usarlo se llena usado_en y ya no sirve.
    """

    usuario = models.ForeignKey(
        Usuario, on_delete=models.CASCADE, related_name='codigos_respaldo')
    huella = models.CharField('huella', max_length=64)
    usado_en = models.DateTimeField('usado en', null=True, blank=True)

    class Meta:
        verbose_name = 'código de respaldo'
        verbose_name_plural = 'códigos de respaldo'
        constraints = [
            models.UniqueConstraint(fields=['usuario', 'huella'], name='codigo_respaldo_unico'),
        ]

    def __str__(self):
        return f'Código de respaldo {self.pk} de la cuenta {self.usuario_id}'
