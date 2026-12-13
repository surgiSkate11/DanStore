"""Fase 2 · T1: configuración por empresa, límites por plan, consumo y guía (todo apagado por defecto)."""
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.utils import timezone

from empresas.models import Empresa, Plan, SuscripcionEmpresa

from . import cuota, guia
from .models import ConfigAsistente, ConsumoIA, LimiteAsistentePlan, RespuestaGuardada


def crear_empresa(slug, plan=None, vencida=False):
    empresa = Empresa.objects.create(nombre=slug.title(), slug=slug)
    ahora = timezone.now()
    SuscripcionEmpresa.objects.create(
        empresa=empresa, plan=plan, fecha_inicio=ahora - timedelta(days=40),
        fecha_vencimiento=ahora + (timedelta(days=-1) if vencida else timedelta(days=30)),
    )
    return empresa


class InterruptorTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.plan_pro = Plan.objects.create(nombre='Pro')
        LimiteAsistentePlan.objects.create(
            plan=cls.plan_pro, incluye_asistente=True, tokens_dia=10_000, tokens_mes=100_000,
            costo_mes_usd=Decimal('2.00'), conversaciones_mes=500,
        )
        cls.plan_basico = Plan.objects.create(nombre='Básico')
        cls.empresa = crear_empresa('tienda-a', plan=cls.plan_pro)

    def test_la_configuracion_nueva_nace_apagada(self):
        config = ConfigAsistente.de_empresa(self.empresa)
        self.assertFalse(config.habilitado)
        with override_settings(ASISTENTE_ACTIVO=True):
            self.assertFalse(config.esta_activo())

    def test_sin_el_interruptor_global_no_se_activa_aunque_la_empresa_lo_habilite(self):
        config = ConfigAsistente.de_empresa(self.empresa)
        config.habilitado = True
        config.save()
        with override_settings(ASISTENTE_ACTIVO=False):
            self.assertFalse(config.esta_activo())
        with override_settings(ASISTENTE_ACTIVO=True):
            self.assertTrue(config.esta_activo())

    @override_settings(ASISTENTE_ACTIVO=True)
    def test_por_plan_solo_si_el_plan_lo_incluye(self):
        empresa = crear_empresa('tienda-b', plan=self.plan_basico)
        config = ConfigAsistente.de_empresa(empresa)
        config.habilitado = True
        config.save()
        self.assertFalse(config.esta_activo())

    @override_settings(ASISTENTE_ACTIVO=True)
    def test_como_adicional_funciona_aunque_el_plan_no_lo_incluya(self):
        empresa = crear_empresa('tienda-c', plan=self.plan_basico)
        config = ConfigAsistente.de_empresa(empresa)
        config.habilitado = True
        config.origen = 'adicional'
        config.tokens_dia, config.tokens_mes, config.costo_mes_usd = 500, 5_000, Decimal('1.00')
        config.save()
        self.assertTrue(config.esta_activo())
        self.assertEqual(config.limites()['tokens_dia'], 500)

    @override_settings(ASISTENTE_ACTIVO=True)
    def test_con_la_suscripcion_vencida_no_se_activa(self):
        empresa = crear_empresa('tienda-d', plan=self.plan_pro, vencida=True)
        config = ConfigAsistente.de_empresa(empresa)
        config.habilitado = True
        config.save()
        self.assertFalse(config.esta_activo())

    def test_los_limites_salen_del_plan(self):
        limites = ConfigAsistente.de_empresa(self.empresa).limites()
        self.assertEqual(limites['tokens_dia'], 10_000)
        self.assertEqual(limites['tokens_mes'], 100_000)
        self.assertEqual(limites['costo_mes_usd'], Decimal('2.00'))

    def test_sin_limites_cargados_todo_es_cero(self):
        empresa = crear_empresa('tienda-e', plan=self.plan_basico)
        limites = ConfigAsistente.de_empresa(empresa).limites()
        self.assertEqual(limites, {'tokens_dia': 0, 'tokens_mes': 0, 'costo_mes_usd': Decimal('0'),
                                   'conversaciones_mes': 0})


class CuotaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        plan = Plan.objects.create(nombre='Pro')
        LimiteAsistentePlan.objects.create(
            plan=plan, incluye_asistente=True, tokens_dia=1_000, tokens_mes=1_500, costo_mes_usd=Decimal('5'),
        )
        cls.empresa_a = crear_empresa('tienda-a', plan=plan)
        cls.empresa_b = crear_empresa('tienda-b', plan=plan)

    @override_settings(IA_PRECIO_ENTRADA_MTOK='0.25', IA_PRECIO_SALIDA_MTOK='1.50')
    def test_registrar_consumo_calcula_el_costo_con_la_tarifa(self):
        consumo = cuota.registrar_consumo(
            self.empresa_a, proveedor='falso', modelo='m', tokens_entrada=1_000_000, tokens_salida=100_000,
            duracion_ms=10, resultado='ok',
        )
        self.assertEqual(consumo.costo_usd, Decimal('0.400000'))

    def test_el_consumo_de_otra_empresa_no_cuenta(self):
        cuota.registrar_consumo(self.empresa_b, proveedor='f', modelo='m', tokens_entrada=900,
                                tokens_salida=100, duracion_ms=1, resultado='ok')
        self.assertEqual(cuota.consumo_hoy(self.empresa_a)['tokens'], 0)
        self.assertEqual(cuota.consumo_hoy(self.empresa_b)['tokens'], 1_000)

    def test_llegar_al_limite_diario_corta_la_ia(self):
        config = ConfigAsistente.de_empresa(self.empresa_a)
        self.assertTrue(cuota.puede_usar_ia(config))
        cuota.registrar_consumo(self.empresa_a, proveedor='f', modelo='m', tokens_entrada=999,
                                tokens_salida=0, duracion_ms=1, resultado='ok')
        self.assertTrue(cuota.puede_usar_ia(config))
        cuota.registrar_consumo(self.empresa_a, proveedor='f', modelo='m', tokens_entrada=1,
                                tokens_salida=0, duracion_ms=1, resultado='ok')
        self.assertFalse(cuota.puede_usar_ia(config))

    def test_el_limite_mensual_cuenta_dias_anteriores_del_mes(self):
        config = ConfigAsistente.de_empresa(self.empresa_a)
        consumo = cuota.registrar_consumo(self.empresa_a, proveedor='f', modelo='m', tokens_entrada=1_500,
                                          tokens_salida=0, duracion_ms=1, resultado='ok')
        ahora = timezone.localtime()
        if ahora.day > 1:  # el consumo es de este mes pero no de hoy
            ConsumoIA.objects.filter(pk=consumo.pk).update(creado_en=ahora - timedelta(days=1))
        self.assertFalse(cuota.puede_usar_ia(config))

    def test_sin_limites_no_hay_ia(self):
        empresa = crear_empresa('tienda-c', plan=Plan.objects.create(nombre='Básico'))
        self.assertFalse(cuota.puede_usar_ia(ConfigAsistente.de_empresa(empresa)))

    def test_la_ia_apagada_por_el_dueno_no_se_usa(self):
        config = ConfigAsistente.de_empresa(self.empresa_a)
        config.usar_ia = False
        self.assertFalse(cuota.puede_usar_ia(config))


class RespuestaGuardadaTests(TestCase):
    def test_el_titulo_de_un_boton_del_menu_no_pasa_de_20_caracteres(self):
        empresa = Empresa.objects.create(nombre='A', slug='a')
        r = RespuestaGuardada(empresa=empresa, titulo='x' * 21, respuesta='hola', en_menu=True)
        with self.assertRaises(ValidationError):
            r.full_clean()
        r.titulo = 'x' * 20
        r.full_clean()

    def test_coincide_por_palabras_clave_sin_tildes_ni_mayusculas(self):
        empresa = Empresa.objects.create(nombre='A', slug='a')
        r = RespuestaGuardada.objects.create(empresa=empresa, titulo='Horario', respuesta='9 a 18',
                                             palabras_clave='horario, abren, atención')
        self.assertTrue(r.coincide('¿A qué hora ABREN?'))
        self.assertTrue(r.coincide('horario de ATENCION'))
        self.assertFalse(r.coincide('precio de la camisa'))


class GuiaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.empresa = Empresa.objects.create(nombre='Tienda A', slug='tienda-a')
        cls.otra = Empresa.objects.create(nombre='Tienda B', slug='tienda-b')

    def respuestas(self, **extra):
        datos = {
            'modo': 'consultas', 'tono': 'cercano', 'horario': 'Lunes a sábado de 9:00 a 18:00',
            'entregas': ['retiro', 'domicilio'], 'pagos': ['transferencia', 'efectivo'],
            'derivar_a': '+593 99 123 4567',
        }
        datos.update(extra)
        return datos

    def test_todas_las_preguntas_tienen_opciones_comunes_o_son_texto(self):
        for pregunta in guia.PREGUNTAS:
            self.assertIn(pregunta['tipo'], {'opcion', 'varias', 'texto'})
            if pregunta['tipo'] != 'texto':
                self.assertGreaterEqual(len(pregunta['opciones']), 2)

    def test_aplicar_la_guia_carga_la_config_y_las_respuestas_pero_no_activa(self):
        config = guia.aplicar_guia(self.empresa, self.respuestas())
        self.assertFalse(config.habilitado)
        self.assertEqual(config.tono, 'cercano')
        self.assertEqual(config.numero_derivacion, '593991234567')
        titulos = set(RespuestaGuardada.objects.filter(empresa=self.empresa).values_list('titulo', flat=True))
        self.assertTrue({'Horario', 'Entregas', 'Formas de pago'} <= titulos)
        horario = RespuestaGuardada.objects.get(empresa=self.empresa, titulo='Horario')
        self.assertIn('Lunes a sábado de 9:00 a 18:00', horario.respuesta)
        self.assertFalse(RespuestaGuardada.objects.filter(empresa=self.otra).exists())

    def test_aplicar_la_guia_dos_veces_no_duplica_y_respeta_lo_editado(self):
        guia.aplicar_guia(self.empresa, self.respuestas())
        RespuestaGuardada.objects.filter(empresa=self.empresa, titulo='Horario').update(respuesta='Editado')
        guia.aplicar_guia(self.empresa, self.respuestas(tono='formal'))
        self.assertEqual(RespuestaGuardada.objects.filter(empresa=self.empresa, titulo='Horario').count(), 1)
        self.assertEqual(RespuestaGuardada.objects.get(empresa=self.empresa, titulo='Horario').respuesta,
                         'Editado')
        self.assertEqual(ConfigAsistente.objects.get(empresa=self.empresa).tono, 'formal')

    def test_una_opcion_invalida_no_guarda_nada(self):
        with self.assertRaises(ValidationError) as ctx:
            guia.aplicar_guia(self.empresa, self.respuestas(tono='grosero'))
        self.assertIn('tono', ctx.exception.message_dict)
        self.assertFalse(ConfigAsistente.objects.filter(empresa=self.empresa).exists())
        self.assertFalse(RespuestaGuardada.objects.filter(empresa=self.empresa).exists())

    def test_un_numero_de_derivacion_invalido_no_guarda_nada(self):
        with self.assertRaises(ValidationError):
            guia.aplicar_guia(self.empresa, self.respuestas(derivar_a='abc'))
        self.assertFalse(RespuestaGuardada.objects.filter(empresa=self.empresa).exists())


class AdminSoloSuperusuarioTests(TestCase):
    def test_un_staff_sin_superusuario_no_ve_los_modelos_del_asistente(self):
        from django.contrib import admin as django_admin
        from django.contrib.auth.models import User
        from django.test import RequestFactory

        staff = User.objects.create_user('staff', None, 'Clave-prueba-123', is_staff=True)
        root = User.objects.create_superuser('root', 'r@example.com', 'Clave-prueba-123')
        for modelo in (ConfigAsistente, RespuestaGuardada, ConsumoIA, LimiteAsistentePlan):
            modelo_admin = django_admin.site._registry[modelo]
            pedido = RequestFactory().get('/')
            pedido.user = staff
            self.assertFalse(modelo_admin.has_module_permission(pedido))
            self.assertFalse(modelo_admin.has_view_permission(pedido))
            pedido.user = root
            self.assertTrue(modelo_admin.has_view_permission(pedido))
