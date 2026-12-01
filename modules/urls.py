from django.urls import path

from . import views, worker_views

urlpatterns = [
    path("", views.index, name="voice_cloner_home"),
    path("worker-health/", views.worker_health, name="voice_cloner_worker_health"),
    path("workers/pairing/", worker_views.create_pairing_code, name="voice_cloner_pairing_code"),
    path("workers/status/", worker_views.worker_status, name="voice_cloner_worker_status"),
    path("workers/devices/<uuid:device_id>/revoke/", worker_views.revoke_device, name="voice_cloner_revoke_worker"),
    path("workers/jobs/<uuid:job_id>/status/", worker_views.job_status, name="voice_cloner_job_status"),
    path("api/worker/pair/", worker_views.pair_agent, name="voice_cloner_worker_pair_api"),
    path("api/worker/jobs/claim/", worker_views.claim_job, name="voice_cloner_worker_claim_api"),
    path("api/worker/heartbeat/", worker_views.worker_heartbeat, name="voice_cloner_worker_heartbeat_api"),
    path("api/worker/jobs/<uuid:job_id>/complete/", worker_views.complete_job, name="voice_cloner_worker_complete_api"),
    path("api/worker/jobs/<uuid:job_id>/fail/", worker_views.fail_job, name="voice_cloner_worker_fail_api"),
    path("audio/<str:kind>/", views.audio_file, name="voice_cloner_audio"),
]
