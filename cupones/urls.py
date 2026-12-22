from django.urls import path

from . import views

urlpatterns = [
    path('canjear/', views.canjear_cupon, name='canjear_cupon'),
]
