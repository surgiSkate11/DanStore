from django.test import TestCase
from django.urls import reverse

from empresas.testing import crear_empresa_con_dueno


class DashboardConOnboardingPendienteTests(TestCase):
    """El tour guiado se quitó: apuntaba a la URL 'completar_onboarding', que ya no existe."""

    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('tienda-a')
        self.dueno.profile.onboarding_completado = False
        self.dueno.profile.save(update_fields=['onboarding_completado'])
        self.client.force_login(self.dueno)

    def test_dashboard_carga_sin_error_y_sin_tour(self):
        resp = self.client.get(reverse('dashboard_tenant'))

        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, 'Shepherd')
        self.assertNotContains(resp, 'shepherd.js')

    def test_el_router_sigue_mandando_al_onboarding(self):
        resp = self.client.get(reverse('dashboard_router'))

        self.assertRedirects(resp, reverse('onboarding'), fetch_redirect_response=False)
