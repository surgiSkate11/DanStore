"""Referidos R3 (S11): sección «Referidos» de la ficha del cliente, siempre con la cuenta de ESTA empresa."""
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from clientes.cuentas import crear_cuenta
from clientes.models import Cliente, CuentaCliente
from cupones import servicio as cupones
from cupones.models import Cupon
from empresas.testing import crear_empresa_con_dueno, plan_con_modulos
from referidos import servicio
from referidos.configuracion import cambiar_estado, guardar_configuracion
from referidos.models import Referido
from referidos.tests_r1b import CLAVE, cedula_valida
from usuarios.models import ModuloSaaS, RolEmpresa, UserProfile


class Base(TestCase):
    def setUp(self):
        self.empresa, self.dueno = crear_empresa_con_dueno('fic-a')
        self.otra, self.dueno_otra = crear_empresa_con_dueno('fic-b')
        self.contador = 0
        self.cedula = cedula_valida('050000000')
        self.cuenta_principal = self.cuenta('Ana Principal', self.empresa, cedula=self.cedula)
        self.cuenta_otra = self.cuenta('Ana Principal', self.otra, cedula=self.cedula)
        self.cliente = Cliente.objects.create(nombre='Ana Principal', ruc_cedula=self.cedula)
        self.cliente.empresas.add(self.empresa, self.otra)
        self.client.force_login(self.dueno)

    def cuenta(self, nombre, empresa, cedula=None):
        self.contador += 1
        return crear_cuenta(empresa, nombre, f'09955{self.contador:05d}', f'f{self.contador}-{empresa.slug}@example.com',
                            CLAVE, cedula=cedula or cedula_valida(f'05{self.contador:07d}'))

    def programa(self, **parametros):
        guardar_configuracion(self.empresa, [
            {'nombre': 'Bronce', 'evento': 'verificacion', 'cantidad': 4, 'tipo_premio': 'descuento_fijo',
             'valor': '5', 'vigencia_dias': 30, 'repetible': False, 'limite_mes': 0, 'productos': []},
            {'nombre': 'Plata', 'evento': 'primera_compra', 'cantidad': 2, 'tipo_premio': 'descuento_fijo',
             'valor': '8', 'vigencia_dias': 30, 'repetible': False, 'limite_mes': 0, 'productos': []}],
            parametros={'referidos_por_dia': 50, 'dias_liberacion': 0, **parametros})
        cambiar_estado(self.empresa, 'activar')

    def referir(self, referidor, nombre='Beto Referido', estado='valido', verificado=False, empresa=None):
        empresa = empresa or self.empresa
        referido = Referido.objects.create(
            empresa=empresa, referidor=referidor, referido=self.cuenta(nombre, empresa), origen='invitacion',
            estado=estado, verificado_en=timezone.now() - timedelta(days=3) if verificado else None)
        return referido

    def ficha(self):
        return self.client.get(reverse('detalle_cliente', args=[self.cliente.pk]))

    def empleado(self, nombre, permisos):
        cargo = RolEmpresa.objects.create(empresa=self.empresa, nombre=f'Cargo {nombre}', permisos_detallados=permisos)
        for codigo in permisos:
            cargo.modulos_permitidos.add(ModuloSaaS.objects.get_or_create(codigo=codigo, defaults={'nombre': codigo})[0])
        usuario = User.objects.create_user(nombre, password=CLAVE)
        UserProfile.objects.update_or_create(user=usuario, defaults={'empresa': self.empresa, 'rol': 'employee',
                                                                      'cargo': cargo})
        return usuario


class FichaReferidosTests(Base):
    def test_muestra_quien_lo_refirio(self):
        referidor = self.cuenta('Rita Referidora', self.empresa)
        self.referir(referidor, nombre='Otro')  # no es de esta ficha
        Referido.objects.create(empresa=self.empresa, referidor=referidor, referido=self.cuenta_principal,
                                origen='caja', estado='en_revision', motivo='Mismo dispositivo que el referidor.')
        respuesta = self.ficha()
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'Referidos')
        self.assertContains(respuesta, 'Lo refirió')
        self.assertContains(respuesta, 'Rita Referidora')
        self.assertContains(respuesta, 'En revisión')
        self.assertEqual(respuesta.context['referidos_ficha']['referido_por'].referidor, referidor)

    def test_sin_referidor_lo_dice(self):
        self.assertContains(self.ficha(), 'Nadie lo refirió.')

    def test_lista_a_quienes_refirio_con_su_estado_y_hechos(self):
        self.referir(self.cuenta_principal, 'Beto Valido', verificado=True)
        self.referir(self.cuenta_principal, 'Rosa Rechazada', estado='rechazado')
        respuesta = self.ficha()
        self.assertContains(respuesta, 'Beto Valido')
        self.assertContains(respuesta, 'Rosa Rechazada')
        self.assertContains(respuesta, 'Rechazado')
        self.assertContains(respuesta, 'Válido')
        self.assertEqual(len(respuesta.context['referidos_ficha']['hechos']), 2)

    def test_sin_referidos_hechos_lo_dice(self):
        self.assertContains(self.ficha(), 'Todavía no refirió a nadie.')

    def test_muestra_el_progreso_por_nivel_con_los_premios_ya_ganados(self):
        self.programa()
        self.referir(self.cuenta_principal, 'Uno', verificado=True)
        self.referir(self.cuenta_principal, 'Dos', verificado=True)
        self.referir(self.cuenta_principal, 'Tres', estado='en_revision', verificado=True)  # no cuenta
        niveles = {n['nombre']: n for n in self.ficha().context['referidos_ficha']['niveles']}
        self.assertEqual((niveles['Bronce']['contados'], niveles['Bronce']['meta'], niveles['Bronce']['porcentaje']),
                         (2, 4, 50))
        self.assertEqual((niveles['Plata']['contados'], niveles['Plata']['porcentaje']), (0, 0))
        self.assertContains(self.ficha(), 'Bronce')
        self.assertContains(self.ficha(), '2 de 4')

    def test_un_nivel_ganado_se_marca_completo(self):
        self.programa()
        for i in range(4):
            self.referir(self.cuenta_principal, f'Ref {i}', verificado=True)
        servicio.evaluar(self.cuenta_principal)
        niveles = {n['nombre']: n for n in self.ficha().context['referidos_ficha']['niveles']}
        self.assertEqual((niveles['Bronce']['ganados'], niveles['Bronce']['porcentaje']), (1, 100))
        self.assertEqual(niveles['Plata']['ganados'], 0)

    def test_un_premio_con_huella_de_otra_forma_no_rompe_la_ficha(self):
        self.programa()
        cupones.emitir(self.empresa, self.cuenta_principal, origen='referido', descripcion='Premio raro',
                       tipo='descuento_fijo', valor=Decimal('1'), origen_id=f'referido:{self.cuenta_principal.pk}:raro')
        self.assertEqual(self.ficha().status_code, 200)

    def test_lista_sus_premios_de_referidos_con_estado_y_sin_codigos(self):
        premio, _ = cupones.emitir(self.empresa, self.cuenta_principal, origen='referido', descripcion='Premio Bronce',
                                   tipo='descuento_fijo', valor=Decimal('5'))
        cupones.emitir(self.empresa, self.cuenta_principal, origen='manual', descripcion='Cortesía manual',
                       tipo='descuento_fijo', valor=Decimal('2'))
        respuesta = self.ficha()
        self.assertEqual([c.descripcion for c in respuesta.context['referidos_ficha']['premios']], ['Premio Bronce'])
        self.assertContains(respuesta, 'Premio Bronce')
        self.assertNotContains(respuesta, premio.token)
        self.assertNotContains(respuesta, premio.codigo_corto)

    def test_nunca_mezcla_datos_de_la_otra_empresa_aunque_comparta_la_cedula(self):
        referidor_otra = self.cuenta('Olga Ajena', self.otra)
        Referido.objects.create(empresa=self.otra, referidor=referidor_otra, referido=self.cuenta_otra, origen='caja')
        self.referir(self.cuenta_otra, 'Hijo Ajeno', empresa=self.otra)
        cupones.emitir(self.otra, self.cuenta_otra, origen='referido', descripcion='Premio ajeno',
                       tipo='descuento_fijo', valor=Decimal('9'))
        respuesta = self.ficha()
        for texto in ('Olga Ajena', 'Hijo Ajeno', 'Premio ajeno'):
            self.assertNotContains(respuesta, texto)
        datos = respuesta.context['referidos_ficha']
        self.assertIsNone(datos['referido_por'])
        self.assertEqual((list(datos['hechos']), list(datos['premios'])), ([], []))

    def test_el_dueno_de_la_otra_empresa_ve_solo_lo_suyo(self):
        referidor_otra = self.cuenta('Olga Ajena', self.otra)
        Referido.objects.create(empresa=self.otra, referidor=referidor_otra, referido=self.cuenta_otra, origen='caja')
        self.referir(self.cuenta_principal, 'Beto Valido')
        self.client.force_login(self.dueno_otra)
        respuesta = self.ficha()
        self.assertContains(respuesta, 'Olga Ajena')
        self.assertNotContains(respuesta, 'Beto Valido')

    def test_sin_cuenta_de_la_tienda_no_hay_seccion(self):
        sin_cuenta = Cliente.objects.create(nombre='Sin Cuenta', ruc_cedula='1700000002')
        sin_cuenta.empresas.add(self.empresa)
        respuesta = self.client.get(reverse('detalle_cliente', args=[sin_cuenta.pk]))
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotIn('referidos_ficha', respuesta.context)
        self.assertNotContains(respuesta, 'id="referidos"')


class FichaPermisosTests(Base):
    def test_sin_el_modulo_referidos_en_el_plan_no_aparece_ni_rompe(self):
        plan = plan_con_modulos('ventas', 'clientes', nombre='Sin referidos ficha')
        empresa, dueno = crear_empresa_con_dueno('fic-sin', plan=plan)
        cuenta = self.cuenta('Cli Sin', empresa, cedula=cedula_valida('060000000'))
        cliente = Cliente.objects.create(nombre='Cli Sin', ruc_cedula=cuenta.cedula)
        cliente.empresas.add(empresa)
        self.client.force_login(dueno)
        respuesta = self.client.get(reverse('detalle_cliente', args=[cliente.pk]))
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, 'id="referidos"')

    def test_un_empleado_de_clientes_sin_permiso_de_referidos_no_ve_la_seccion(self):
        self.referir(self.cuenta_principal, 'Beto Visible')
        self.client.force_login(self.empleado('soloclientes', {'clientes': ['ver']}))
        respuesta = self.ficha()
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, 'Beto Visible')
        self.client.force_login(self.empleado('conreferidos', {'clientes': ['ver'], 'referidos': ['ver']}))
        self.assertContains(self.ficha(), 'Beto Visible')

    def test_la_ficha_sigue_mostrando_cupones_y_estadisticas(self):
        respuesta = self.ficha()
        self.assertContains(respuesta, 'id="cupones"')
        self.assertContains(respuesta, 'Total Gastado')
        self.assertTrue(CuentaCliente.objects.filter(pk=self.cuenta_principal.pk).exists())
        self.assertFalse(Cupon.objects.exists())
