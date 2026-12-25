#!/usr/bin/env python3
"""Punto de entrada mínimo; solo arranca bot.py sin duplicar lógica.

Hospedadores que esperan un main.py lo usan para ejecutar bot.main().
"""
from __future__ import annotations

import sys

import bot


def main() -> None:
    if bot.read_saved_token() is None and not sys.stdin.isatty():
        print("No hay token guardado y este servidor no tiene consola interactiva.")
        print(f"Crea {bot.TOKEN_FILE.name} junto a este archivo con el token dentro,")
        print("o ejecuta el bot una vez desde una terminal para guardarlo.")
        raise SystemExit(1)

    bot.main()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nBot detenido.")
