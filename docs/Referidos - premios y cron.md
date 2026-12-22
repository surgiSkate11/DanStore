# Referidos — proceso de premios (`procesar_premios`)

Comando: `python manage.py procesar_premios [--empresa <slug>]`. Es **idempotente**: se puede correr las veces que haga falta.

Qué hace, por cada empresa activa con el módulo `referidos`:

1. **Vencimientos**: marca `vencido` los cupones disponibles cuya fecha ya pasó (se audita como `cupon_vencido`).
2. **Liberación**: evalúa a los referidores con referidos válidos cuyo plazo de verificación (`dias_liberacion`) ya pasó y emite los premios que corresponden (también los que esperaban por el tope mensual).
3. **Recordatorios**: como máximo **2 por premio** de referidos, solo a cuentas activas con el correo verificado. El primero sale cuando queda la mitad de la vigencia y el segundo cuando queda una quinta parte, con 12 horas de espera entre ambos; cada corrida manda a lo sumo uno por premio. Si el correo falla, no se gasta el recordatorio y se reintenta en la próxima corrida. Usa la plantilla de correo `recordatorio_premio` (el superadmin edita su texto en «Plantillas de correo»; sin texto guardado se usa el de fábrica). El botón apunta a «Mi cuenta» solo si hay una dirección https en `CSRF_TRUSTED_ORIGINS`.

## Respaldo perezoso (mientras siga en Render)

Sin cron, el sistema corre el mismo proceso cuando el dueño abre **Referidos**, a lo sumo **una vez por hora y por empresa** (clave de caché `referidos:procesar:<id de la empresa>`). Un fallo del proceso nunca rompe la pantalla. La caché es por proceso, así que con varios workers puede correr algo más de una vez por hora: no es un problema porque es idempotente.

## Cron futuro en Hostinger

Cuando el sistema pase a Hostinger, crear una tarea programada (hPanel → Avanzado → Cron Jobs) cada hora:

```
15 * * * * cd /RUTA/AL/PROYECTO && /RUTA/AL/ENTORNO/bin/python manage.py procesar_premios >> /RUTA/AL/PROYECTO/procesar_premios.log 2>&1
```

Cambiar `/RUTA/AL/PROYECTO` y `/RUTA/AL/ENTORNO` por las rutas reales del hosting. La salida muestra, por empresa, los premios liberados, los recordatorios y los vencidos. Con el cron activo, el respaldo perezoso puede quedarse: no duplica nada.
