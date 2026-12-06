"""Rutas principales del proyecto."""
from decouple import config
from django.contrib import admin
from django.urls import include, path

# El panel vive en la ruta del .env, no en /admin/. Debe terminar en "/".
ADMIN_URL = config('ADMIN_URL', default='panel-interno/')

urlpatterns = [
    path(ADMIN_URL, admin.site.urls),
    path('', include('usuarios.urls')),
]

# 400 y 500 necesitan su propia vista para recibir NOMBRE_APP y LOGO_APP (se dibujan sin sesión).
handler400 = 'usuarios.views.error_400'
handler500 = 'usuarios.views.error_500'
