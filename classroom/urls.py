from django.urls import path
from . import views

urlpatterns = [
    path('', views.index, name='index'),
    path('favicon.ico', views.favicon, name='favicon'),
    path('room/<str:room_name>/', views.room, name='room'),
    path('api/room/<str:room_name>/join/', views.api_join, name='api_join'),
    path('api/room/<str:room_name>/state/', views.api_state, name='api_state'),
    path('api/room/<str:room_name>/action/', views.api_action, name='api_action'),
    path('api/room/<str:room_name>/screen-frame/', views.api_screen_frame, name='api_screen_frame'),
    path('api/room/<str:room_name>/audio-chunk/', views.api_audio_chunk, name='api_audio_chunk'),
    path('api/room/<str:room_name>/voice-frame/', views.api_voice_frame, name='api_voice_frame'),
]
