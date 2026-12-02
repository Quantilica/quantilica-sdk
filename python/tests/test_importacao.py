"""Teste mínimo: o módulo importa pelo namespace e a versão é a declarada."""

import importlib.metadata

import quantilica.api
from quantilica.api import Quantilica, __version__


def test_importa_pelo_namespace():
    assert Quantilica is quantilica.api.Quantilica


def test_versao_declarada():
    assert __version__ == importlib.metadata.version("quantilica-sdk")
