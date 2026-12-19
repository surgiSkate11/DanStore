"""Cabeceras de seguridad que Django y django-csp no envían solos (Sprint 1, T6)."""
from django.conf import settings


class CabecerasSeguridadMiddleware:
    """Agrega Permissions-Policy y ajusta frame-ancestors para vistas SAMEORIGIN.

    Debe ir DESPUÉS de csp.middleware.CSPMiddleware en MIDDLEWARE: en la
    respuesta se ejecuta antes que él y le deja el ajuste que ese middleware
    lee al escribir la cabecera.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)

        permisos = getattr(settings, 'PERMISSIONS_POLICY', '')
        if permisos and 'Permissions-Policy' not in response:
            response['Permissions-Policy'] = permisos

        # tienda_publica y factura_pdf usan @xframe_options_sameorigin porque se
        # muestran en un iframe del mismo sitio (vista previa de la tienda,
        # impresión de la factura). Con frame-ancestors 'none' el navegador las
        # bloquearía (frame-ancestors manda sobre X-Frame-Options), así que a
        # esas respuestas se les permite el mismo origen y solo ese.
        if response.get('X-Frame-Options', '').upper() == 'SAMEORIGIN':
            ajuste = {'frame-ancestors': ["'self'"]}
            response._csp_replace = ajuste
            response._csp_replace_ro = ajuste

        return response


class ReferenciaPeticionMiddleware:
    """Da a cada petición un código corto (request.referencia) para rastrear errores.

    El código se muestra en las páginas de error, va en la cabecera X-Referencia,
    en el registro del error y como etiqueta en Sentry: el usuario lo dicta y se
    encuentra el error exacto.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        import uuid
        request.referencia = uuid.uuid4().hex[:8].upper()
        try:
            import sentry_sdk
            sentry_sdk.set_tag('referencia', request.referencia)
        except Exception:  # Sentry es opcional: sin él la app sigue igual.
            pass
        response = self.get_response(request)
        response['X-Referencia'] = request.referencia
        return response
