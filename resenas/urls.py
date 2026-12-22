from django.urls import path

from . import views

urlpatterns = [
    path('', views.lista_resenas, name='lista_resenas'),
    path('<int:pk>/alternar/', views.resena_alternar, name='resena_alternar'),
]
