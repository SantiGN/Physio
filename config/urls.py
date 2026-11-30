"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from decouple import config
from django.contrib import admin
from django.urls import include, path

# La ruta del panel de administración sale del .env para que no sea la típica /admin/.
# Debe terminar en "/" (por ejemplo: panel-interno/).
ADMIN_URL = config('ADMIN_URL', default='panel-interno/')

urlpatterns = [
    path(ADMIN_URL, admin.site.urls),
    path('', include('usuarios.urls')),
]

# Las páginas 403 y 404 usan templates/403.html y templates/404.html automáticamente.
# La 400 y la 500 necesitan su propia vista para recibir NOMBRE_APP y LOGO_APP
# (Django las dibuja sin sesión).
handler400 = 'usuarios.views.error_400'
handler500 = 'usuarios.views.error_500'
