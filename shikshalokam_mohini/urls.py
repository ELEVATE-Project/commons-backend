"""
URL configuration for shikshalokam_mohini project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.0/topics/http/urls/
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
import os
from django.contrib import admin
from django.urls import path, include, re_path
from django.conf import settings
from django.conf.urls.static import static
from django.views.static import serve as serve_static
from rest_framework.documentation import include_docs_urls
from shikshalokam.views import health_views
from chatbot.views import aws_views


admin.site.site_header = 'Mohini Admin Panel'


urlpatterns = [
    path('admin/', admin.site.urls),
    path('health/', health_views.health_check, name='health_check'),
    path('docs/', include_docs_urls(title='API Documentation')),
    path('api/shikshalokam/', include('shikshalokam.urls')),
    re_path(r'^api/storage/upload-local/(?P<object_key>.+)$', aws_views.upload_media_local, name='upload_media_local'),
    path("", include("chatbot.urls", namespace="chatbot")),
]

# Serve media files in development
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

# Serve local static assets (e.g. support/SOP documents) directly from disk,
# independent of STORAGE_CLOUD_PROVIDER/collectstatic, since no reverse proxy
# or whitenoise is configured in front of this service.
# Note: settings.BASE_DIR resolves one directory too high relative to this
# project's actual root (it's computed with an extra dirname() call), so the
# project root is derived from this file's own location instead.
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
urlpatterns += [
    re_path(
        r'^static/(?P<path>.*)$',
        serve_static,
        {'document_root': os.path.join(_PROJECT_ROOT, 'static')},
    ),
]
