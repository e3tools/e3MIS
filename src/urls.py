"""
URL configuration for src project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/4.2/topics/http/urls/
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
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import path, include
from django.conf.urls.i18n import i18n_patterns
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView
from .views import set_language

urlpatterns = [
    path('set-language/',
         set_language,
         name='set_language'),
    # Field monitoring API for the field app and the supervision dashboard. Outside i18n_patterns:
    # the apps call /api/v1/… without a language prefix. Photos are never public media; they go
    # through /api/v1/visits/<id>/photo/, which checks who is asking.
    path('api/v1/forms/', include('trackableobjects.field_api.urls')),
    path('api/v1/', include('fieldmonitoring.api_urls')),
    path('api/schema/', SpectacularAPIView.as_view(), name='schema'),
    path('api/docs/', SpectacularSwaggerView.as_view(url_name='schema'), name='docs'),
]

urlpatterns += i18n_patterns(
    path('admin/', admin.site.urls),
    path('api/v1/', include('api.urls')),
    path('', include('authorization.urls')),
    path('administrative-levels/', include('administrativelevels.urls')),
    path('subprojects/', include('subprojects.urls')),
    path('trackable-objects/', include('trackableobjects.urls')),
    path('', include('events.urls')),
    path('data/', include('datahub.urls')),
    path('cdd/', include('cdd.urls')),

)

urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
