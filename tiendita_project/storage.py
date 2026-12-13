"""Almacenamiento de medios en Cloudinary con tiempo límite (diagnóstico 10.6).

django-cloudinary-storage 0.3.0 sube con urllib3 sin `timeout` (espera sin
límite) y consulta con `requests` también sin `timeout`. Una petición
colgada bloquea al worker de gunicorn hasta que este lo mata. Esta clase
repite esos métodos con un tiempo límite y deja el resto igual.
"""
import os

import cloudinary.uploader
import requests
from cloudinary_storage.storage import MediaCloudinaryStorage as _MediaCloudinaryStorage
from django.core.files.base import ContentFile
from django.utils.deconstruct import deconstructible

TIMEOUT_CLOUDINARY = 15


@deconstructible
class MediaCloudinaryStorage(_MediaCloudinaryStorage):

    def _upload(self, name, content):
        options = {
            'use_filename': True,
            'resource_type': self._get_resource_type(name),
            'tags': self.TAG,
            'timeout': TIMEOUT_CLOUDINARY,
        }
        folder = os.path.dirname(name)
        if folder:
            options['folder'] = folder
        return cloudinary.uploader.upload(content, **options)

    def _open(self, name, mode='rb'):
        response = requests.get(self._get_url(name), timeout=TIMEOUT_CLOUDINARY)
        if response.status_code == 404:
            raise IOError
        response.raise_for_status()
        file = ContentFile(response.content)
        file.name = name
        file.mode = mode
        return file

    def exists(self, name):
        response = requests.head(self._get_url(name), timeout=TIMEOUT_CLOUDINARY)
        if response.status_code == 404:
            return False
        response.raise_for_status()
        return True

    def size(self, name):
        response = requests.head(self._get_url(name), timeout=TIMEOUT_CLOUDINARY)
        if response.status_code == 200:
            return int(response.headers['content-length'])
        return None
