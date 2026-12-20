"""Diagnóstico 10.6: el almacenamiento de Cloudinary tiene tiempo límite."""
from unittest import mock

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import storages
from django.test import SimpleTestCase

TIMEOUT_CLOUDINARY = 15


class TimeoutCloudinaryTests(SimpleTestCase):
    def setUp(self):
        self.storage = storages.create_storage(settings.STORAGES['default'])

    def test_la_subida_tiene_timeout(self):
        # Sin salir a internet ni depender de credenciales (en el CI no hay api_key de Cloudinary).
        respuesta = {'public_id': 'productos/foto', 'version': 1, 'format': 'png'}
        with mock.patch('cloudinary.uploader.upload', return_value=respuesta) as subir, \
                mock.patch('requests.head', return_value=mock.Mock(status_code=404)):
            nombre = self.storage.save('productos/foto.png', ContentFile(b'png'))
        self.assertEqual(nombre, 'productos/foto')
        self.assertEqual(subir.call_args.kwargs['timeout'], TIMEOUT_CLOUDINARY)

    def test_las_consultas_tienen_timeout(self):
        with mock.patch('requests.head', return_value=mock.Mock(status_code=404)) as head:
            self.assertFalse(self.storage.exists('productos/foto.png'))
        self.assertEqual(head.call_args.kwargs['timeout'], TIMEOUT_CLOUDINARY)

        with mock.patch('requests.get', return_value=mock.Mock(status_code=200, content=b'png')) as get:
            self.assertEqual(self.storage.open('productos/foto.png').read(), b'png')
        self.assertEqual(get.call_args.kwargs['timeout'], TIMEOUT_CLOUDINARY)
