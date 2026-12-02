"""Límites anti-spam en un solo lugar.

Hay dos tipos:

1. Por IP, con la caché (Entrar, Crear cuenta, Recuperar contraseña, Ayuda):
   supero_el_limite(). Cada envío del formulario suma 1 al contador de esa IP; el
   contador se borra solo al terminar la ventana de tiempo. Solo se guarda la IP y un
   número, nunca lo que se escribió.

2. Por cuenta (chat, reseñas, comentarios, reportes, incidencias y solicitudes de
   verificación): se CUENTA en la base de datos lo que la persona ya guardó en la
   ventana de tiempo (cuantos_recientes()). Así el límite sobrevive a un reinicio del
   servidor y no depende de la IP: cambiar de red no sirve para saltárselo.
   Cada función que guarda revisa el límite dentro de su transacción, después de
   "apartar" la cuenta con select_for_update: si llegan muchos envíos a la vez, se
   revisan uno por uno y ninguno se cuela.

Si cambias un número, cambia solo aquí: los avisos lo toman de estas constantes.

Nota: la caché por defecto de Django vive en la memoria del proceso. Con runserver y
con waitress (un solo proceso con varios hilos) el límite por IP es exacto; si algún día
se usan varios procesos, hay que cambiar a una caché compartida.
"""
from datetime import timedelta

from django.core.cache import cache
from django.utils import timezone

from .ip import obtener_ip

MINUTO = 60
HORA = 60 * MINUTO
DIA = 24 * HORA

# ===== Por cuenta (anti-spam) =====

# Chat: mensajes que una persona puede enviar (en todas sus conversaciones)
MENSAJES_POR_MINUTO = 30
MENSAJES_POR_DIA = 500

# Reseñas (calificar citas completadas) en 24 horas
RESENAS_POR_DIA = 5

# Comentarios a reseñas en una hora
COMENTARIOS_POR_HORA = 10

# Reportes de usuario (RF-18) en el mismo día (hora de México; ver reportes.py)
REPORTES_POR_DIA = 5

# Incidencias de Ayuda enviadas CON sesión, en 24 horas. Sin sesión se aplica el
# límite por IP (INCIDENCIAS_POR_HORA_POR_IP), que también cuenta para quien tiene sesión.
INCIDENCIAS_POR_DIA = 5

# Envíos de título y cédula (RF-04) en 24 horas. Además, nunca hay dos en revisión a la vez.
SOLICITUDES_VERIFICACION_POR_DIA = 3

# ===== Por IP (caché) =====

# Ayuda: incidencias, "Olvidé mi usuario" y seguimiento, cada uno con su contador
INCIDENCIAS_POR_HORA_POR_IP = 5

# Recuperar contraseña: además del límite por IP (RECUPERAR_MAX_POR_HORA en settings),
# máximo esta cantidad de correos a la MISMA dirección por hora. Así nadie usa la app
# para llenar de correos a otra persona, aunque cambie de IP.
RECUPERAR_POR_CORREO_POR_HORA = 3

# Todas las páginas: peticiones por IP en un minuto (los CSS y JS no cuentan). Una persona
# navegando, aun con el chat abierto (40 consultas por minuto), queda muy por debajo.
# Al pasarse: 429 "Demasiadas peticiones" durante el resto del minuto.
PETICIONES_POR_MINUTO_POR_IP = 240

# Entrar: intentos FALLIDOS con el mismo usuario en una hora, sumando TODAS las IP.
# axes bloquea usuario + IP tras 5 fallos; esto frena a quien prueba contraseñas contra
# una misma cuenta desde muchas IP. Al pasarse, Entrar responde "demasiados intentos" para
# ese usuario durante el resto de la hora (Recuperar contraseña sigue funcionando).
ENTRAR_FALLOS_POR_USUARIO_POR_HORA = 20

# ===== Avisos amables (se muestran tal cual) =====

AVISO_MENSAJES_MINUTO = ('Enviaste muchos mensajes en poco tiempo. Espera un minuto e '
                         'intenta de nuevo.')
AVISO_MENSAJES_DIA = ('Llegaste al máximo de mensajes por hoy. Podrás seguir escribiendo '
                      'más tarde. Si es urgente, llama al consultorio.')
AVISO_RESENAS = ('Ya publicaste varias reseñas hoy. Podrás calificar esta cita más tarde: '
                 'no se pierde.')
AVISO_COMENTARIOS = ('Publicaste muchos comentarios en poco tiempo. Espera un rato e '
                     'intenta de nuevo.')
AVISO_REPORTES = (f'Ya enviaste {REPORTES_POR_DIA} reportes hoy. Si es urgente, '
                  'escríbenos desde Ayuda.')
AVISO_INCIDENCIAS = ('Ya nos enviaste varios reportes hoy. Los estamos revisando: puedes ver '
                     'su estado en Mis reportes. Intenta de nuevo mañana si necesitas algo más.')
AVISO_SOLICITUDES_VERIFICACION = ('Ya enviaste tus documentos varias veces hoy. Espera a '
                                  'mañana para volver a enviarlos.')


def desde_hace(segundos):
    """La fecha y hora de hace `segundos` (inicio de la ventana de tiempo)."""
    return timezone.now() - timedelta(seconds=segundos)


def cuantos_recientes(consulta, campo_fecha, segundos):
    """Cuántas filas de `consulta` tienen `campo_fecha` dentro de los últimos `segundos`."""
    return consulta.filter(**{f'{campo_fecha}__gt': desde_hace(segundos)}).count()


def supero_el_limite(request, nombre, maximo, segundos):
    """Suma un envío al contador de esta IP. True si ya pasó de `maximo`."""
    return supero_el_limite_clave(f'{nombre}:{obtener_ip(request)}', maximo, segundos)


def contador(clave):
    """Valor actual de un contador (0 si no existe o ya venció). No suma nada."""
    return cache.get(f'limite:{clave}', 0)


def sumar(clave, segundos):
    """Suma 1 a un contador (lo crea con vencimiento la primera vez). Devuelve el valor."""
    clave = f'limite:{clave}'
    cache.add(clave, 0, timeout=segundos)
    try:
        return cache.incr(clave)
    except ValueError:
        cache.add(clave, 1, timeout=segundos)
        return 1


def supero_el_limite_clave(clave, maximo, segundos):
    """Igual que supero_el_limite, con una clave propia (por ejemplo, la huella de un correo)."""
    return sumar(clave, segundos) > maximo
