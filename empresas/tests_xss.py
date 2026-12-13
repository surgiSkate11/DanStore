from django.test import TestCase
from django.urls import reverse

from empresas.testing import crear_empresa_con_dueno
from usuarios.models import RolEmpresa


class XssPermisosRolTests(TestCase):
    """Los permisos de un rol se incrustan como JSON sin poder cerrar el <script>."""

    def test_permisos_con_script_no_se_ejecutan(self):
        empresa, dueno = crear_empresa_con_dueno('panaderia')
        rol = RolEmpresa.objects.create(
            empresa=empresa, nombre='Cajero',
            permisos_detallados={'</script><script>alert(1)</script>': ['ver']},
        )
        self.client.force_login(dueno)
        respuesta = self.client.get(reverse('lista_roles'))
        self.assertEqual(respuesta.status_code, 200)
        html = respuesta.content.decode()
        self.assertNotIn('<script>alert(1)', html)
        self.assertIn(f'<script id="perms_{rol.pk}" type="application/json">', html)
