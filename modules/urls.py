from django.urls import path

from . import views

urlpatterns = [
    path("", views.index, name="voice_cloner_home"),
    path("worker-health/", views.worker_health, name="voice_cloner_worker_health"),
    path("audio/<str:kind>/", views.audio_file, name="voice_cloner_audio"),
]
