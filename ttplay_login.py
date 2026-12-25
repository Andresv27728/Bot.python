#!/usr/bin/env python3
"""Llave de acceso rápida al módulo de /ttplay.

Este archivo se queda por compatibilidad con comandos externos que lo
importan por nombre. Desde ahora todo el comportamiento vive en bot.py;
este archivo reexporta lo justo para que no falle `import ttplay_login`
en código existente.
"""
from __future__ import annotations

import bot

# El inicio de sesión interactivo por consola vuelve a estar dentro de
# bot.py como bot.login_interactive; este módulo expone el mismo nombre
# para no romper imports externos.
login_interactive = bot.login_interactive
TTPlayError = bot.TTPlayError
__all__ = ["login_interactive", "TTPlayError"]
