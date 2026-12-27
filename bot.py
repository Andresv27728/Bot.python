#!/usr/bin/env python3
"""Bot de Telegram en un solo archivo.

La primera vez que se ejecuta pide el token por consola y lo guarda en
token.txt (junto a este archivo). En arranques posteriores lo lee solo.

Además se actualiza solo: descarga bot.py desde GitHub, y si hay una
versión nueva la escribe y se reinicia.

Casi todos los comandos usan APIs públicas gratuitas que no piden key
(Open-Meteo, CoinGecko, exchangerate-api, ip-api, Google DNS, RDAP,
Wikipedia, MyMemory, USGS, PokeAPI, Dog CEO, Cataas, JokeAPI, GitHub,
TinyURL, api.qrserver.com) o hacen scraping ligero de RSS y YouTube.

Unos pocos aprovechan claves gratuitas de APIs: el diccionario KEYS de
abajo ya trae las claves públicas de demostración (NASA DEMO_KEY, Twelve
Data "demo", TheMealDB/TheCocktailDB "1"), así que funcionan sin que
hagas nada. Para /gif y /pelicula solo hay que pegar una clave gratis
(ver /claves); el bot sigue funcionando igual sin ellas.

Uso:
    pip install "python-telegram-bot>=21"
    python bot.py
"""

from __future__ import annotations

import ast
import asyncio
import base64
import hashlib
import hmac
import html
import io
import json
import operator
import os
import random
import re
import importlib.util
from collections import deque
from dataclasses import dataclass, field
from importlib import metadata
from typing import Any
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, unquote, unquote_plus, urlencode, urlsplit
from urllib.request import HTTPCookieProcessor, Request, build_opener, urlopen
from xml.etree import ElementTree

import telegram
from telegram import (
    Bot,
    BotCommand,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InlineQueryResultArticle,
    InlineQueryResultPhoto,
    InputFile,
    InputMediaPhoto,
    InputMediaVideo,
    InputTextMessageContent,
    LinkPreviewOptions,
    Update,
)
from telegram.error import InvalidToken, NetworkError, RetryAfter, TelegramError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    InlineQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)


SELF_PATH = Path(__file__).resolve()
TOKEN_FILE = SELF_PATH.with_name("token.txt")
TOKEN_PATTERN = re.compile(r"^\d{5,}:[A-Za-z0-9_-]{30,}$")

VERSION = "3.60"
START_TIME = time.time()
LAST_UPDATE_CHECK = START_TIME

# --------------------------------------------------------------------------
# Claves de APIs. Todas son gratis y opcionales: las que vienen puestas son
# claves públicas de demostración y el bot funciona sin tocar nada. Si quieres
# más cuota o más símbolos, crea tu clave gratis y pégala aquí entre comillas.
# --------------------------------------------------------------------------
KEYS: dict[str, str] = {
    "nasa": "DEMO_KEY",  # api.nasa.gov (DEMO_KEY: 30 peticiones/hora)
    "twelvedata": "demo",  # twelvedata.com ("demo": AAPL, BTC/USD, EUR/USD)
    "giphy": "",  # developers.giphy.com (necesaria para /gif)
    "omdb": "",  # omdbapi.com (necesaria para /pelicula)
    "sportsdb": "123",  # thesportsdb.com (clave de prueba pública y gratuita)
    "yosoyyo": "yosoyyo_free",  # api-yosoyyo-api-ofc.onrender.com (clave gratis)
}

# (clave, nombre, dónde conseguirla, nota)
KEY_INFO: list[tuple[str, str, str, str]] = [
    ("nasa", "NASA", "https://api.nasa.gov", "DEMO_KEY ya funciona; la clave gratis sube el límite"),
    (
        "twelvedata",
        "Twelve Data (acciones y divisas)",
        "https://twelvedata.com/pricing",
        "con \"demo\" solo AAPL, BTC/USD y EUR/USD",
    ),
    ("giphy", "Giphy (GIFs)", "https://developers.giphy.com/dashboard/", "gratis; necesaria para /gif"),
    ("omdb", "OMDb (películas)", "https://www.omdbapi.com/apikey.aspx", "gratis por correo; necesaria para /pelicula"),
    (
        "sportsdb",
        "TheSportsDB (deportes)",
        "https://www.thesportsdb.com/pricing",
        "la clave de prueba pública «123» ya viene puesta; sirve para /deporte",
    ),
    (
        "yosoyyo",
        "YOSOYYO API (YouTube, redes, imágenes e IA)",
        "https://api-yosoyyo-api-ofc.onrender.com",
        "la clave gratis «yosoyyo_free» ya viene puesta; 100 peticiones al día",
    ),
]

# Auto-actualización desde el repositorio original
UPDATE_URL = "https://raw.githubusercontent.com/Andresv27728/Bot.python/main/bot.py"
UPDATE_INTERVAL_SECONDS = 10 * 60

# HTTP
HTTP_TIMEOUT = 15
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
# Wikipedia y MusicBrainz piden un User-Agent propio con forma de contacto:
# con el de un navegador genérico responden 429 o 503 por «automatizado».
BOT_UA = f"BotPython/{VERSION} (https://github.com/Andresv27728/Bot.python)"

# (comando, argumentos para la ayuda, descripción para el menú de Telegram)
COMMANDS: list[tuple[str, str, str]] = [
    ("start", "", "mensaje de bienvenida"),
    ("menu", " [categoría]", "menú interactivo por categorías"),
    ("help", " [todo]", "menú por categorías o lista completa"),
    ("ping", "", "comprueba que sigo vivo"),
    ("info", "", "tus datos de Telegram"),
    ("buscar", " <texto>", "encuentra un comando por nombre o tema"),
    ("salud", "", "estado de las APIs y de la caché"),
    ("recordar", " [tiempo] <texto>", "te aviso en X tiempo (10m, 2h, 09:30)"),
    ("convertir", " <formato>", "convierte el archivo al que respondes"),
    ("separar", "", "separa voz y música de un audio o vídeo"),
    ("denoise", "", "reduce el ruido de un audio o vídeo con IA"),
    ("resumen", " <url>", "resume un enlace en 5 puntos, sin claves"),
    ("estado", "", "estado y versión del bot"),
    ("version", "", "compara tu versión con la de GitHub"),
    ("calc", " <operación>", "calculadora (ej. 2+2*3)"),
    ("clima", " <ciudad>", "clima y pronóstico de 3 días"),
    ("noticias", "", "titulares de BBC Mundo y El País"),
    ("wiki", " <tema>", "resumen de Wikipedia"),
    ("traducir", " <idioma> <texto>", "traduce desde español"),
    ("cripto", " <moneda>", "precio de una criptomoneda"),
    ("divisa", " <cantidad> <de> <a>", "convierte divisas (ej. 100 USD EUR)"),
    ("sismos", "", "últimos sismos de magnitud 2.5+"),
    ("pokemon", " <nombre>", "datos de un Pokémon"),
    ("perro", "", "foto de un perro"),
    ("gato", "", "foto de un gato"),
    ("chiste", "", "un chiste malo"),
    ("github", " <usuario>", "perfil de GitHub"),
    ("ip", " <ip o dominio>", "geolocaliza una IP"),
    ("dns", " <dominio> [tipo]", "consulta DNS (A, MX, TXT…)"),
    ("whois", " <dominio>", "registro y caducidad de un dominio"),
    ("yt", " <búsqueda>", "busca vídeos en YouTube"),
    ("qr", " <texto>", "genera un código QR"),
    ("acortar", " <url>", "acorta una URL"),
    ("dado", " [caras]", "lanza un dado"),
    ("moneda", "", "lanza una moneda al aire"),
    ("nasa", " [tema]", "foto del día o imágenes de la NASA"),
    ("receta", " [plato]", "receta con ingredientes e instrucciones"),
    ("trago", " [nombre]", "cóctel con ingredientes y preparación"),
    ("serie", " <título>", "busca una serie de televisión"),
    ("anime", " <título>", "busca un anime"),
    ("libro", " <título>", "busca un libro en Open Library"),
    ("aire", " <ciudad>", "calidad del aire de una ciudad"),
    ("pais", " <nombre>", "datos de un país"),
    ("stack", " <búsqueda>", "preguntas de Stack Overflow"),
    ("radio", " <nombre>", "emisoras de radio en línea"),
    ("mc", " <servidor>", "estado de un servidor de Minecraft"),
    ("carta", " [cantidad]", "saca cartas de la baraja"),
    ("trivia", "", "pregunta de trivia con opciones"),
    ("wayback", " <url>", "copia antigua de una página en Internet Archive"),
    ("publicar", " <texto>", "publica un texto largo en telegra.ph"),
    ("sol", " <ciudad>", "amanecer y atardecer de una ciudad"),
    ("accion", " <símbolo>", "precio de una acción o divisa (Twelve Data)"),
    ("gif", " <búsqueda>", "busca un GIF (necesita clave de Giphy)"),
    ("pelicula", " <título>", "busca una película (necesita clave de OMDb)"),
    ("claves", "", "estado de las claves de APIs"),
    ("iss", "", "dónde está la Estación Espacial Internacional"),
    ("arte", " <búsqueda>", "obras de arte del museo de Chicago"),
    ("poema", " [autor]", "poema al azar, traducido y publicado en telegra.ph"),
    ("consejo", "", "un consejo al azar, en inglés y español"),
    ("nombre", " <nombre>", "edad, género y país probables de un nombre"),
    ("feriados", " <código país> [año]", "feriados oficiales (ej. /feriados CO)"),
    ("cerveza", " <nombre>", "cervecerías de Open Brewery DB"),
    ("producto", " <código de barras>", "info nutricional de un producto"),
    ("musica", " <artista>", "ficha de un artista en MusicBrainz"),
    ("letra", " <artista> - <canción>", "letra de una canción"),
    ("color", " <hex>", "datos de un color (ej. /color 24b1e0)"),
    ("aburrido", "", "una actividad al azar para no aburrirte"),
    ("zorro", "", "foto de un zorro"),
    ("dato", "", "dato curioso al azar"),
    ("tcg", " <carta>", "carta Pokémon de TCGdex"),
    ("f1", "", "resultados de la última carrera de F1"),
    ("mar", " <ciudad>", "oleaje y periodo de olas"),
    ("http", " <código>", "gato con el significado de un código HTTP"),
    ("universidad", " <país>", "universidades de un país"),
    ("deporte", " <equipo>", "ficha de un equipo (TheSportsDB)"),
    ("covid", " [país]", "datos de COVID-19 de un país o del mundo"),
    ("app", " <búsqueda>", "busca apps en la App Store"),
    ("mp3", " <enlace|búsqueda>", "audio con portada y todos sus datos"),
    ("mp4", " [calidad] <enlace|búsqueda>", "vídeo con su ficha completa (360p, 720p…)"),
    ("spotify", " <búsqueda>", "busca canciones en Spotify"),
    ("spotifydl", " <enlace>", "descarga una canción de Spotify"),
    ("ytmusic", " <búsqueda>", "busca música en YouTube Music"),
    ("pinterest", " <búsqueda>", "imágenes de Pinterest"),
    ("instagram", " <enlace>", "descarga foto o vídeo de Instagram"),
    ("facebook", " <enlace>", "descarga un vídeo de Facebook"),
    ("tiktok", " <enlace|búsqueda>", "descarga o busca vídeos de TikTok"),
    ("ttplay", " <canción o búsqueda>", "reproduce una canción en una llamada de voz del grupo"),
    ("vincular", " <número>", "vincula tu cuenta de Telegram para /ttplay (solo chat privado; el código se escribe en la consola del servidor)"),
    ("credenciales", " [cancelar]", "guarda api_id y api_hash para /ttplay (solo chat privado)"),
    ("fbstalk", " <enlace>", "info de un vídeo o perfil de Facebook"),
    (
        "mediafire",
        " <enlace> [número|all]",
        "descarga un archivo o una carpeta de MediaFire",
    ),
    ("terabox", " <enlace> [número]", "descarga un archivo de TeraBox"),
    ("oploverz", " <anime> [ep12]", "busca un anime en Oploverz y te manda el archivo"),
    ("tourl", " <url>", "sube un archivo y devuelve enlaces"),
    ("captura", " <url>", "captura de pantalla de una web"),
    ("descargar", " <enlace> [número|todo]", "descarga de redes, webs y carpetas de Drive"),
    ("reddit", " <enlace>", "descarga el vídeo de un post de Reddit"),
    ("discord", " <enlace>", "descarga un archivo de Discord"),
    ("x", " <enlace>", "descarga el vídeo de un tuit de X (Twitter)"),
    ("threads", " <enlace>", "descarga un vídeo de Threads"),
    ("vimeo", " <enlace>", "descarga un vídeo de Vimeo"),
    ("twitch", " <enlace>", "descarga un clip o vídeo de Twitch"),
    ("soundcloud", " <enlace>", "descarga una canción de SoundCloud"),
    ("dailymotion", " <enlace>", "descarga un vídeo de Dailymotion"),
    ("rumble", " <enlace>", "descarga un vídeo de Rumble"),
    ("bilibili", " <enlace>", "descarga un vídeo de Bilibili"),
    ("ia", " <pregunta>", "pregúntale a la IA DeepSeek"),
    ("humanizar", " [estilo] <texto>", "reescribe un texto para que suene humano"),
    ("deepai", " <pregunta>", "chatea con la IA de DeepAI"),
    ("tts", " <texto>", "convierte un texto en voz"),
    ("brat", " <texto>", "imagen con el estilo brat"),
    ("bratvid", " <texto>", "vídeo con el estilo brat"),
    ("banner", " <texto>", "banner de bienvenida"),
    ("qwindows", " <texto>", "meme de Windows Media Player con tu texto"),
    ("cumple", " <nombre> <edad> <fecha>", "tarjeta de cumpleaños"),
    ("nivel", " <nombre> <nivel> <xp> <máx>", "tarjeta de nivel"),
    ("apistatus", "", "consumo de la API de YOSOYYO"),
    (
        "antilink",
        " [on|off|acción eliminar|advertir|kick|perdonar]",
        "frena los enlaces del grupo (borrar, avisar o expulsar)",
    ),
    ("echo", " <texto>", "repito tu texto"),
    ("rpg", "", "tu perfil de la economía RPG"),
    ("diario", "", "tu recompensa diaria con racha"),
    ("trabajar", "", "gana monedas cada media hora"),
    ("aventura", "", "pelea contra un enemigo y gana botín"),
    ("gacha", " [1-10]", "saca personajes anime al azar"),
    ("waifus", " [página]", "tu colección de personajes"),
    ("waifu", " <nombre>", "ficha de un personaje tuyo"),
    ("tienda", "", "objetos de la tienda RPG"),
    ("comprar", " <objeto> [cantidad]", "compra en la tienda"),
    ("inventario", "", "tus objetos y cuántos tienes"),
    ("usar", " <objeto>", "usa un objeto del inventario"),
    ("entrenar", " <personaje>", "sube de nivel un personaje"),
    ("duelo", " <@usuario|ID> [apuesta]", "duelo con otro jugador"),
    ("banco", " <depositar|retirar> <cantidad|todo>", "guarda o saca monedas"),
    ("pagar", " <@usuario|ID> <cantidad>", "transfiere monedas"),
    ("apostar", " <cantidad> [cara|cruz]", "cara o cruz por monedas"),
    ("casar", " <@usuario|ID>", "cásate (necesitas un anillo)"),
    ("divorciar", "", "rompe tu compromiso"),
    ("pareja", "", "quién es tu pareja"),
    ("regalar", " <personaje> <@usuario|ID>", "regala un personaje"),
    ("vender", " <personaje>", "vende un personaje por monedas"),
    ("logros", "", "tus logros del RPG"),
    ("top", " [dinero|nivel|waifus]", "ranking del RPG"),
    ("pescar", "", "pesca peces y tesoros del agua"),
    ("minar", "", "pica minerales en la mina"),
    ("talar", "", "tala madera y resina"),
    ("cocinar", " [receta]", "cocina con tus ingredientes"),
    ("forjar", " <espada|armadura>", "forja equipo con hierro y carbón"),
    ("alquimia", " <pocion|bebida|amuleto>", "prepara pociones y amuletos"),
    ("mascota", " [adoptar|alimentar] [tipo]", "tus mascotas de combate"),
    ("mimos", " <personaje>", "sube el afecto de un personaje"),
    ("mision", " [reclamar]", "misiones diarias con recompensa"),
    ("jefe", "", "pelea contra un jefe cada hora"),
    ("arena", "", "combate de arena cada media hora"),
    ("expedicion", "", "mazmorra de 4 rondas con botín"),
    ("tragaperras", " <apuesta>", "tragaperras de 3 símbolos"),
    ("loteria", "", "boleto de lotería instantánea"),
    ("robar", " <@usuario|ID>", "roba monedas con riesgo"),
    ("mendigar", "", "pide limosna cada 15 minutos"),
    ("crimen", "", "un crimen arriesgado cada 45 minutos"),
    ("clan", " [crear|unirse|salir|aportar|top]", "clanes con banco y nivel"),
    ("semanal", "", "recompensa semanal"),
]

# Telegram solo acepta 100 comandos en el menú nativo. Los que quedan fuera de
# esa lista siguen funcionando igual y aparecen en /menu y en /help.
NATIVE_MENU_LIMIT = 100
NATIVE_MENU_SKIP = {
    "echo",
    "aburrido",
    "consejo",
    # Los atajos de descarga no caben en el menú nativo (100 como mucho), pero
    # siguen funcionando escritos y salen en /menu y en /help.
    "reddit",
    "discord",
    "x",
    "threads",
    "vimeo",
    "twitch",
    "soundcloud",
    "dailymotion",
    "rumble",
    "bilibili",
    "ttplay",
    "vincular",
    "credenciales",
    "apistatus",
    "separar",
    "denoise",
    # El RPG tiene 23 comandos y el menú solo admite 100 en total: los cinco
    # principales van en el menú nativo y el resto vive en /menu y /help.
    "trabajar",
    "aventura",
    "waifu",
    "comprar",
    "inventario",
    "usar",
    "entrenar",
    "duelo",
    "banco",
    "pagar",
    "apostar",
    "casar",
    "divorciar",
    "pareja",
    "regalar",
    "vender",
    "logros",
    "top",
    # Para dejarles sitio en el menú nativo, fuera los generadores de imágenes
    # menos usados (siguen funcionando y salen en /menu).
    "qwindows",
    "cumple",
    "nivel",
    "banner",
    "bratvid",
    # La segunda tanda del RPG tampoco cabe en el menú nativo (100 en total):
    # funciona igual y sale en /menu y /help.
    "pescar",
    "minar",
    "talar",
    "cocinar",
    "forjar",
    "alquimia",
    "mascota",
    "mimos",
    "mision",
    "jefe",
    "arena",
    "expedicion",
    "tragaperras",
    "loteria",
    "robar",
    "mendigar",
    "crimen",
    "clan",
    "semanal",
}

# --------------------------------------------------------------------------
def _token_file_key_lines(raw: str) -> list[str]:
    """Líneas clave=valor de token.txt (TTPLAY_API_ID, TTPLAY_API_HASH…)."""
    kept: list[str] = []
    for line in raw.splitlines():
        text = line.strip()
        if text and not text.startswith("#") and "=" in text:
            kept.append(line)
    return kept


def read_saved_token() -> str | None:
    """Devuelve el token guardado, o None si no existe o está vacío.

    token.txt puede guardar además TTPLAY_API_ID y TTPLAY_API_HASH (líneas
    con «=»); el token es la línea sin «=».
    """
    try:
        raw = TOKEN_FILE.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as exc:
        print(f"No se pudo leer {TOKEN_FILE.name}: {exc}")
        return None
    for line in raw.splitlines():
        text = line.strip()
        if not text or text.startswith("#") or "=" in text:
            continue
        return text
    return None


def ask_for_token() -> str:
    """Pide el token por consola hasta recibir uno con formato válido."""
    print(f"No hay un token guardado en {TOKEN_FILE.name}.")
    print("Abre Telegram, habla con @BotFather, crea tu bot con /newbot y copia el token.")
    while True:
        try:
            token = input("Pega el token del bot: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nCancelado.")
            raise SystemExit(1)
        if TOKEN_PATTERN.match(token):
            return token
        print("Ese token no tiene el formato esperado (ej. 123456789:AAF...). Prueba otra vez.")


def save_token(token: str) -> None:
    """Guarda el token en token.txt sin borrar las credenciales de /ttplay."""
    try:
        raw = TOKEN_FILE.read_text(encoding="utf-8")
    except OSError:
        raw = ""
    kept = _token_file_key_lines(raw)
    try:
        TOKEN_FILE.write_text(
            "\n".join([token] + kept) + "\n", encoding="utf-8"
        )
        try:
            TOKEN_FILE.chmod(0o600)
        except OSError:
            pass
    except OSError as exc:
        print(f"No pude guardar {TOKEN_FILE.name}: {exc}")
        return
    print(f"Token guardado en {TOKEN_FILE}.")


def load_or_ask_token() -> str:
    """Lee el token guardado; si no sirve, lo pide y lo guarda."""
    token = read_saved_token()
    if token and TOKEN_PATTERN.match(token):
        return token
    token = ask_for_token()
    save_token(token)
    return token


def forget_token() -> None:
    """Borra el token guardado; conserva las credenciales de /ttplay."""
    try:
        raw = TOKEN_FILE.read_text(encoding="utf-8")
    except FileNotFoundError:
        print(f"No había {TOKEN_FILE.name}.")
        return
    except OSError as exc:
        print(f"No se pudo leer {TOKEN_FILE.name}: {exc}")
        return
    kept = _token_file_key_lines(raw)
    try:
        if kept:
            TOKEN_FILE.write_text("\n".join(kept) + "\n", encoding="utf-8")
            try:
                TOKEN_FILE.chmod(0o600)
            except OSError:
                pass
        else:
            TOKEN_FILE.unlink()
    except OSError as exc:
        print(f"No se pudo actualizar {TOKEN_FILE.name}: {exc}")
        return
    print(f"Se eliminó el token de {TOKEN_FILE.name}.")


# --------------------------------------------------------------------------
# Utilidades HTTP
# --------------------------------------------------------------------------
class CommandError(Exception):
    """Error cuyo mensaje se le muestra tal cual al usuario."""


def _build_url(url: str, params: dict | None) -> str:
    if not params:
        return url
    clean = {key: value for key, value in params.items() if value is not None}
    if not clean:
        return url
    separator = "&" if "?" in url else "?"
    return f"{url}{separator}{urlencode(clean)}"


def _http_get(url: str, accept: str, ua: str | None = None) -> bytes:
    request = Request(
        url,
        headers={
            "User-Agent": ua or USER_AGENT,
            "Accept": accept,
            "Accept-Language": "es,en;q=0.8",
        },
    )
    with urlopen(request, timeout=HTTP_TIMEOUT) as response:
        return response.read()


async def http_json(
    url: str, params: dict | None = None, ua: str | None = None
) -> object:
    raw = await asyncio.to_thread(
        _http_get, _build_url(url, params), "application/json", ua
    )
    return json.loads(raw.decode("utf-8", "replace"))


async def http_text(
    url: str, params: dict | None = None, ua: str | None = None
) -> str:
    raw = await asyncio.to_thread(
        _http_get,
        _build_url(url, params),
        "application/json, text/html;q=0.9, */*;q=0.8",
        ua,
    )
    return raw.decode("utf-8", "replace")


def _http_post(url: str, payload: dict) -> bytes:
    body = json.dumps(payload).encode("utf-8")
    request = Request(
        url,
        data=body,
        method="POST",
        headers={
            "User-Agent": USER_AGENT,
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    with urlopen(request, timeout=HTTP_TIMEOUT) as response:
        return response.read()


async def http_post_json(url: str, payload: dict) -> object:
    raw = await asyncio.to_thread(_http_post, url, payload)
    return json.loads(raw.decode("utf-8", "replace"))


def fold(text: str) -> str:
    """Minúsculas y sin tildes, para comparar nombres."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    return decomposed.encode("ascii", "ignore").decode("ascii").lower().strip()


def strip_html(text: str | None) -> str:
    """Quita etiquetas HTML y espacios repetidos (sinpsosis de APIs)."""
    clean = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", html.unescape(clean)).strip()


def truncate(text: str, limit: int = 3900) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def money(value: float) -> str:
    if abs(value) >= 1000:
        return f"{value:,.0f}"
    if abs(value) >= 1:
        return f"{value:,.2f}"
    return f"{value:,.6f}"


# --------------------------------------------------------------------------
# Estado persistente (recordatorios, preferencias y uso de comandos)
# --------------------------------------------------------------------------
DATA_FILE = SELF_PATH.with_name("bot_data.json")

# Tu ID de Telegram para recibir avisos cuando una API falle (míralo en /info).
OWNER_ID: int | None = None

_DATA: dict = {
    "reminders": [],
    "usage": {},
    "prefs": {},
    "antilink": {},
    "rpg": {"users": {}},
}
_DATA_DIRTY = False


def load_data() -> None:
    try:
        parsed = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, ValueError):
        return
    if not isinstance(parsed, dict):
        return
    for key in ("reminders", "usage", "prefs", "antilink", "rpg"):
        if isinstance(parsed.get(key), type(_DATA[key])):
            _DATA[key] = parsed[key]


def save_data(force: bool = False) -> None:
    global _DATA_DIRTY
    if not _DATA_DIRTY and not force:
        return
    try:
        DATA_FILE.write_text(
            json.dumps(_DATA, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        _DATA_DIRTY = False
    except OSError as exc:
        print(f"No pude guardar {DATA_FILE.name}: {exc}")


def bump_usage(command: str) -> None:
    global _DATA_DIRTY
    _DATA["usage"][command] = int(_DATA["usage"].get(command, 0)) + 1
    _DATA_DIRTY = True


# --------------------------------------------------------------------------
# Caché con caducidad (ahorra latencia y cupo de las APIs)
# --------------------------------------------------------------------------
_CACHE: dict[str, tuple[float, object]] = {}
_CACHE_STATS = {"hits": 0, "misses": 0}
_CACHE_MAX = 400


async def cached(key: str, ttl: int, factory) -> object:
    """Devuelve el valor cacheado o lo calcula con factory() y lo guarda."""
    entry = _CACHE.get(key)
    now = time.time()
    if entry and entry[0] > now:
        _CACHE_STATS["hits"] += 1
        return entry[1]
    _CACHE_STATS["misses"] += 1
    value = await factory()
    if value:
        if len(_CACHE) > _CACHE_MAX:
            for stale in [k for k, (exp, _) in _CACHE.items() if exp <= now][:100]:
                _CACHE.pop(stale, None)
        _CACHE[key] = (now + ttl, value)
    return value


# --------------------------------------------------------------------------
# Salud de los proveedores (circuit breaker)
# --------------------------------------------------------------------------
_PROVIDERS: dict[str, dict] = {}
_ALERTS: list[str] = []
PROVIDER_FAILS_TO_OPEN = 3
PROVIDER_OPEN_SECONDS = 600


def _provider(name: str, label: str) -> dict:
    return _PROVIDERS.setdefault(
        name,
        {
            "label": label,
            "fails": 0,
            "open_until": 0.0,
            "last_ok": 0.0,
            "last_error": "",
            "alerted": False,
        },
    )


def check_provider(name: str) -> None:
    """Si el proveedor está en cuarentena, no lo intentamos siquiera."""
    state = _PROVIDERS.get(name)
    if not state:
        return
    wait = state["open_until"] - time.time()
    if wait > 0:
        raise CommandError(
            f"⏳ {state['label']} está fallando ahora mismo. "
            f"Lo reintento en {int(wait) + 1} s (detalles en /salud)."
        )


def provider_ok(name: str, label: str) -> None:
    state = _provider(name, label)
    state["fails"] = 0
    state["open_until"] = 0.0
    state["last_ok"] = time.time()
    state["alerted"] = False


def provider_fail(name: str, label: str, error: object) -> None:
    state = _provider(name, label)
    state["fails"] += 1
    state["last_error"] = str(error)[:140]
    if state["fails"] >= PROVIDER_FAILS_TO_OPEN:
        state["open_until"] = time.time() + PROVIDER_OPEN_SECONDS
        if not state["alerted"]:
            state["alerted"] = True
            _ALERTS.append(
                f"⚠️ {label} lleva {state['fails']} fallos seguidos y queda "
                f"{PROVIDER_OPEN_SECONDS // 60} min en cuarentena.\nÚltimo: {state['last_error']}"
            )


# --------------------------------------------------------------------------
# Fechas de los recordatorios
# --------------------------------------------------------------------------
_DURATION_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400}


def pretty_duration(seconds: float) -> str:
    total = int(max(0, seconds))
    days, rest = divmod(total, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, secs = divmod(rest, 60)
    parts = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if minutes:
        parts.append(f"{minutes}m")
    if secs and not days:
        parts.append(f"{secs}s")
    return " ".join(parts) or "0s"


def parse_when(text: str) -> tuple[float | None, str]:
    """«10m comprar pan» o «09:30 despertar» → (segundos, texto)."""
    match = re.match(r"^\s*((?:\d+[smhd]\s*)+|\d{1,2}:\d{2})\s+(.+)$", text, re.I)
    if not match:
        return None, text.strip()
    stamp, rest = match.group(1), match.group(2).strip()
    clock = re.fullmatch(r"(\d{1,2}):(\d{2})", stamp)
    if clock:
        hour, minute = int(clock.group(1)), int(clock.group(2))
        if hour > 23 or minute > 59:
            return None, text.strip()
        now = datetime.now()
        target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if target <= now:
            target += timedelta(days=1)
        return (target - now).total_seconds(), rest
    total = 0
    for amount, unit in re.findall(r"(\d+)([smhd])", stamp.lower()):
        total += int(amount) * _DURATION_UNITS[unit]
    if total <= 0:
        return None, text.strip()
    return float(total), rest


def require_args(context: ContextTypes.DEFAULT_TYPE, usage: str) -> str:
    text = " ".join(context.args).strip() if context.args else ""
    if not text:
        raise CommandError(f"Uso: {usage}")
    return text


# --------------------------------------------------------------------------
# Menú interactivo por categorías
# (clave, emoji, nombre corto del botón, título, comandos)
# --------------------------------------------------------------------------
CATEGORIES: list[tuple[str, str, str, str, tuple[str, ...]]] = [
    (
        "descargas",
        "🎬",
        "Descargas y redes",
        "Descargas y redes sociales",
        (
            "mp3", "mp4", "ytmusic", "yt", "spotify", "spotifydl", "pinterest",
            "instagram", "facebook", "tiktok", "fbstalk", "mediafire", "terabox",
            "oploverz", "tourl", "captura", "descargar", "reddit", "discord",
            "x", "threads", "vimeo", "twitch", "soundcloud", "dailymotion",
            "rumble", "bilibili",
        ),
    ),
    (
        "mundo",
        "🌍",
        "Mundo y clima",
        "Mundo, clima y datos",
        (
            "clima", "noticias", "wiki", "traducir", "pais", "aire", "sol", "mar",
            "sismos", "feriados", "covid", "universidad", "deporte", "f1", "iss",
            "nombre",
        ),
    ),
    ("dinero", "💰", "Dinero", "Dinero y mercados", ("cripto", "divisa", "accion")),
    (
        "tech",
        "🖥",
        "Tecnología",
        "Tecnología y web",
        (
            "ip", "dns", "whois", "github", "stack", "mc", "http", "app",
            "producto", "qr", "acortar", "wayback", "color",
        ),
    ),
    (
        "musica",
        "🎵",
        "Música",
        "Música y audio",
        (
            "musica", "letra", "radio", "tts", "separar", "denoise",
            "ttplay", "vincular", "credenciales",
        ),
    ),
    (
        "imagenes",
        "🎨",
        "Imágenes",
        "Imágenes y generadores",
        (
            "brat", "bratvid", "banner", "qwindows", "nivel", "cumple", "nasa",
            "arte", "gif", "perro", "gato", "zorro", "convertir",
        ),
    ),
    (
        "ocio",
        "📚",
        "Cultura y ocio",
        "Cultura y ocio",
        (
            "receta", "trago", "serie", "anime", "libro", "pelicula", "cerveza",
            "poema", "chiste", "dato", "consejo", "aburrido",
        ),
    ),
    (
        "juegos",
        "🎲",
        "Juegos y azar",
        "Juegos y azar",
        ("dado", "moneda", "carta", "trivia", "pokemon", "tcg"),
    ),
    (
        "rpg",
        "⚔️",
        "RPG y waifus",
        "Economía RPG, gacha y waifus",
        (
            "rpg", "diario", "trabajar", "aventura", "gacha", "waifus", "waifu",
            "tienda", "comprar", "inventario", "usar", "entrenar", "duelo",
            "banco", "pagar", "apostar", "casar", "divorciar", "pareja",
            "regalar", "vender", "logros", "top",
            "pescar", "minar", "talar", "cocinar", "forjar", "alquimia",
            "mascota", "mimos", "mision", "jefe", "arena", "expedicion",
            "tragaperras", "loteria", "robar", "mendigar", "crimen",
            "clan", "semanal",
        ),
    ),
    (
        "ia",
        "🤖",
        "IA y herramientas",
        "IA y herramientas",
        ("ia", "deepai", "humanizar", "calc", "claves", "apistatus", "publicar", "resumen"),
    ),
    (
        "moderacion",
        "🛡",
        "Moderación",
        "Moderación de grupos",
        ("antilink",),
    ),
    (
        "bot",
        "⚙️",
        "El bot",
        "El bot",
        ("menu", "start", "help", "ping", "info", "estado", "version", "echo",
            "buscar", "salud", "recordar"),
    ),
]


def _needs_arguments(spec: str) -> bool:
    """True si el comando tiene algún argumento obligatorio (<...>)."""
    return any(part.startswith("<") for part in spec.split())


# Comandos que funcionan sin argumentos: se pueden lanzar desde un botón.
RUNNABLE = {
    command
    for command, args, _ in COMMANDS
    if not _needs_arguments(args) and command not in ("start", "help", "menu", "echo")
}
# /recordar sin argumentos lista los pendientes, así que también sirve de botón.
RUNNABLE.add("recordar")


def _command_line(name: str) -> str:
    """Línea de ayuda de un comando, con sus argumentos."""
    for command, args, description in COMMANDS:
        if command == name:
            return f"/{command}{args} — {description}"
    return f"/{name}"


def build_menu_keyboard() -> InlineKeyboardMarkup:
    """Botones de categorías, de dos en dos, más el comando al azar."""
    rows: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for key, emoji, short, _, commands in CATEGORIES:
        row.append(
            InlineKeyboardButton(f"{emoji} {short} ({len(commands)})", callback_data=f"m:c:{key}")
        )
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([InlineKeyboardButton("🎲 Comando al azar", callback_data="m:r")])
    return InlineKeyboardMarkup(rows)


def category_keyboard(key: str) -> InlineKeyboardMarkup:
    """Volver, al azar y un botón ▶️ por cada comando que no pide datos."""
    commands = next((cmds for cat_key, _, _, _, cmds in CATEGORIES if cat_key == key), ())
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton("⬅️ Menú", callback_data="m:h"),
            InlineKeyboardButton("🎲 Al azar", callback_data="m:r"),
        ]
    ]
    row: list[InlineKeyboardButton] = []
    for name in commands:
        if name not in RUNNABLE:
            continue
        row.append(InlineKeyboardButton(f"▶️ /{name}", callback_data=f"m:x:{name}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return InlineKeyboardMarkup(rows)


def menu_text() -> str:
    total = sum(len(commands) for *_, commands in CATEGORIES)
    lines = [
        "🧭 MENÚ DEL BOT",
        f"v{VERSION} · {total} comandos en {len(CATEGORIES)} categorías",
        "",
        "Toca una categoría para ver sus comandos con ejemplos.",
        "La 🎲 te sugiere uno al azar.",
        "",
    ]
    for _, emoji, _, title, commands in CATEGORIES:
        lines.append(f"{emoji} {title} · {len(commands)}")
    lines += ["", "/menu <categoría> abre una directamente.", "/help todo muestra la lista seguida."]
    return truncate("\n".join(lines))


def category_text(key: str) -> str:
    for cat_key, emoji, _, title, commands in CATEGORIES:
        if cat_key != key:
            continue
        lines = [f"{emoji} {title.upper()} · {len(commands)} comandos", ""]
        lines.extend(_command_line(name) for name in commands)
        if any(name in RUNNABLE for name in commands):
            lines += ["", "▶️ Toca un botón para ejecutarlo aquí mismo."]
        return truncate("\n".join(lines))
    return "No encontré esa categoría. Abre /menu para ver las que hay."


async def cmd_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    args = " ".join(context.args).strip().lower() if context.args else ""
    if args:
        for key, _, _, title, _ in CATEGORIES:
            if args in (key, title.lower()) or title.lower().startswith(args):
                await update.effective_message.reply_text(
                    category_text(key), reply_markup=category_keyboard(key)
                )
                return
        raise CommandError(f"No conozco la categoría «{args}». Abre /menu para verlas.")
    await update.effective_message.reply_text(menu_text(), reply_markup=build_menu_keyboard())


async def on_menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Navegación del menú: categorías, volver y comando al azar."""
    query = update.callback_query
    if query is None:
        return
    data = query.data or ""
    if data == "m:r":
        options = [command for _, _, _, _, commands in CATEGORIES for command in commands]
        options = [command for command in options if command not in ("start", "help", "menu")]
        await query.answer(f"🎲 {_command_line(random.choice(options))}", show_alert=True)
        return
    if data.startswith("m:x:"):
        command = data[4:]
        handler = HANDLERS.get(command)
        if command not in RUNNABLE or handler is None:
            await query.answer(
                f"/{command} necesita datos: escríbelo con sus argumentos.", show_alert=True
            )
            return
        await query.answer(f"▶️ Ejecutando /{command}…")
        message = update.effective_message
        context.args = []
        try:
            await handler(update, context)
        except CommandError as exc:
            await message.reply_text(f"⚠️ {exc}")
        except Exception as exc:  # cualquier fallo raro se avisa en el chat
            await message.reply_text(f"⚠️ /{command} falló: {exc}")
        return
    await query.answer()
    if data.startswith("m:c:"):
        key = data[4:]
        text, markup = category_text(key), category_keyboard(key)
    else:
        text, markup = menu_text(), build_menu_keyboard()
    try:
        await query.edit_message_text(text, reply_markup=markup)
    except TelegramError:
        pass


# --------------------------------------------------------------------------
# Comandos básicos
# --------------------------------------------------------------------------
async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    name = user.first_name if user and user.first_name else "amigo"
    await update.effective_message.reply_text(
        f"¡Hola, {name}! 👋\n\n{menu_text()}",
        reply_markup=build_menu_keyboard(),
    )


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    args = " ".join(context.args).strip().lower() if context.args else ""
    if args not in ("todo", "lista", "all"):
        await update.effective_message.reply_text(
            menu_text(), reply_markup=build_menu_keyboard()
        )
        return
    lines = ["Comandos disponibles:"]
    for command, args, description in COMMANDS:
        lines.append(f"/{command}{args} — {description}")
    # Telegram limita cada mensaje a 4096 caracteres: lo parto por líneas.
    chunk = ""
    for line in lines:
        if len(chunk) + len(line) + 1 > 3900:
            await update.effective_message.reply_text(chunk)
            chunk = ""
        chunk = f"{chunk}\n{line}" if chunk else line
    if chunk:
        await update.effective_message.reply_text(chunk)


async def cmd_ping(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    started = time.perf_counter()
    sent = await update.effective_message.reply_text("🏓 …")
    latency = (time.perf_counter() - started) * 1000
    lines = [
        "🏓 pong",
        f"⚡ Latencia: {latency:.0f} ms",
        f"⏱ Activo desde hace {uptime_text()}",
    ]
    try:
        await sent.edit_text("\n".join(lines))
    except TelegramError:
        await update.effective_message.reply_text("\n".join(lines))


async def cmd_echo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = " ".join(context.args).strip() if context.args else ""
    if not text:
        await update.effective_message.reply_text("Uso: /echo <texto>")
        return
    await update.effective_message.reply_text(text)


async def cmd_info(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    chat = update.effective_chat
    username = f"@{user.username}" if user and user.username else "sin username"
    await update.effective_message.reply_text(
        f"user_id: {user.id if user else 'desconocido'}\n"
        f"username: {username}\n"
        f"chat_id: {chat.id if chat else 'desconocido'}\n"
        f"tipo de chat: {chat.type if chat else 'desconocido'}"
    )


def uptime_text() -> str:
    """Tiempo que lleva el bot encendido, en formato legible."""
    seconds = int(time.time() - START_TIME)
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, secs = divmod(rest, 60)
    if days:
        return f"{days}d {hours}h {minutes}m {secs}s"
    return f"{hours}h {minutes}m {secs}s"


def next_check_in() -> int:
    """Segundos que faltan para el próximo chequeo automático de GitHub."""
    remaining = LAST_UPDATE_CHECK + UPDATE_INTERVAL_SECONDS - time.time()
    return max(0, int(remaining))


def human_seconds(seconds: int) -> str:
    minutes, secs = divmod(max(0, seconds), 60)
    if minutes:
        return f"{minutes} min {secs} s"
    return f"{secs} s"


def _version_tuple(value: str) -> tuple[int, ...]:
    """"3.10" se convierte en (3, 10) para poder comparar versiones."""
    numbers = re.findall(r"\d+", value)
    return tuple(int(number) for number in numbers) if numbers else (0,)


def _remote_version_info() -> tuple[str | None, bool]:
    """Versión publicada en GitHub y si el archivo es idéntico al de aquí."""
    source = fetch_latest_source()
    if source is None:
        return None, False
    match = re.search(r'^VERSION\s*=\s*"([^"]+)"', source, re.MULTILINE)
    remote = match.group(1) if match else None
    try:
        local = SELF_PATH.read_text(encoding="utf-8")
    except OSError:
        return remote, False
    return remote, source == local


async def cmd_version(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    remote, identical = await asyncio.to_thread(_remote_version_info)
    if not remote:
        raise CommandError(
            "No pude leer la versión de GitHub.\n"
            f"Tu versión local es v{VERSION}.\n{UPDATE_URL}"
        )
    local = _version_tuple(VERSION)
    latest = _version_tuple(remote)
    newer = latest > local
    if newer:
        headline = f"⬆️ Hay una versión nueva: v{remote}. Tú tienes v{VERSION}."
        advice = "Toca ⬆️ Actualizar ahora para instalarla en este momento."
    elif latest < local:
        headline = f"🧪 Vas por delante: v{VERSION} > v{remote} de GitHub."
        advice = "GitHub todavía no tiene ese cambio subido."
    else:
        headline = f"✅ Estás actualizado: v{VERSION} es la última."
        advice = f"Auto-update activo cada {UPDATE_INTERVAL_SECONDS // 60} min."
    lines = [
        "🔎 VERSIÓN DEL BOT",
        "",
        headline,
        f"Local: v{VERSION} · GitHub: v{remote}",
        f"Archivo igual al de GitHub: {'sí' if identical else 'no'}",
        f"Comandos: {len(COMMANDS)}",
        "",
        advice,
        f"⏳ Próximo auto-update en {human_seconds(next_check_in())}",
        f"Origen: {UPDATE_URL}",
    ]
    markup = None
    if newer:
        markup = InlineKeyboardMarkup(
            [[InlineKeyboardButton("⬆️ Actualizar ahora", callback_data="upd:now")]]
        )
    await update.effective_message.reply_text("\n".join(lines), reply_markup=markup)


async def cmd_estado(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(
        f"🤖 Bot v{VERSION}\n"
        f"⏱ Encendido desde hace {uptime_text()}\n"
        f"🧩 Comandos: {len(COMMANDS)}\n"
        f"🐍 Python {sys.version.split()[0]}\n"
        f"📦 python-telegram-bot {telegram.__version__}\n"
        f"🔄 Auto-update cada {UPDATE_INTERVAL_SECONDS // 60} min\n"
        f"🗄 Caché: {len(_CACHE)} entradas\n\n"
        f"{usage_report()}"
    )


# --------------------------------------------------------------------------
# Calculadora (sin eval)
# --------------------------------------------------------------------------
_BINARY_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY_OPS = {ast.UAdd: operator.pos, ast.USub: operator.neg}


def _eval_node(node: ast.AST) -> float:
    if isinstance(node, ast.Constant) and not isinstance(node.value, bool):
        if isinstance(node.value, (int, float)):
            return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY_OPS:
        left = _eval_node(node.left)
        right = _eval_node(node.right)
        if isinstance(node.op, ast.Pow) and (abs(right) > 100 or abs(left) > 1e6):
            raise CommandError("Esa potencia es demasiado grande.")
        return _BINARY_OPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_eval_node(node.operand))
    raise CommandError("Solo permito números y operaciones: + - * / // % ** y paréntesis.")


async def cmd_calc(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    expression = require_args(context, "/calc <operación>   ej. /calc (2+3)*4")
    if len(expression) > 200:
        raise CommandError("La operación es demasiado larga.")
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError:
        raise CommandError("No entendí la operación. Usa números y + - * / // % ** y paréntesis.")
    try:
        result = _eval_node(tree.body)
    except ZeroDivisionError:
        raise CommandError("No se puede dividir entre cero.")
    if isinstance(result, float) and result.is_integer():
        result = int(result)
    formatted = f"{result:,.6g}" if isinstance(result, float) else f"{result:,}"
    await update.effective_message.reply_text(f"{expression} = {formatted}")


# --------------------------------------------------------------------------
# Clima (Open-Meteo, sin key)
# --------------------------------------------------------------------------
WMO_CODES = {
    0: "despejado ☀️",
    1: "mayormente despejado 🌤",
    2: "parcialmente nublado ⛅",
    3: "nublado ☁️",
    45: "niebla 🌫",
    48: "niebla con escarcha 🌫",
    51: "llovizna ligera 🌦",
    53: "llovizna 🌦",
    55: "llovizna fuerte 🌧",
    56: "llovizna helada 🌧",
    57: "llovizna helada fuerte 🌧",
    61: "lluvia ligera 🌦",
    63: "lluvia 🌧",
    65: "lluvia fuerte 🌧",
    66: "lluvia helada 🌧",
    67: "lluvia helada fuerte 🌧",
    71: "nieve ligera 🌨",
    73: "nieve 🌨",
    75: "nieve fuerte ❄️",
    77: "granos de nieve ❄️",
    80: "chubascos ligeros 🌦",
    81: "chubascos 🌧",
    82: "chubascos fuertes ⛈",
    85: "chubascos de nieve 🌨",
    86: "chubascos de nieve fuertes ❄️",
    95: "tormenta ⛈",
    96: "tormenta con granizo ⛈",
    99: "tormenta fuerte con granizo ⛈",
}


def weather_label(code: int | float | None) -> str:
    return WMO_CODES.get(int(code or 0), f"código {code}")


async def geocode(city: str) -> dict:
    """Busca una ciudad en Open-Meteo y devuelve el primer resultado."""
    geo = await http_json(
        "https://geocoding-api.open-meteo.com/v1/search",
        {"name": city, "count": 1, "language": "es", "format": "json"},
    )
    results = (geo or {}).get("results") or []
    if not results:
        raise CommandError(f"No encontré la ciudad «{city}». Prueba con otro nombre.")
    return results[0]


async def weather_report(city: str) -> str:
    place = await geocode(city)
    latitude = place["latitude"]
    longitude = place["longitude"]

    data = await http_json(
        "https://api.open-meteo.com/v1/forecast",
        {
            "latitude": latitude,
            "longitude": longitude,
            "current": "temperature_2m,apparent_temperature,relative_humidity_2m,"
            "precipitation,weather_code,wind_speed_10m",
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
            "timezone": "auto",
            "forecast_days": 3,
        },
    )
    current = (data or {}).get("current") or {}
    daily = (data or {}).get("daily") or {}

    location = ", ".join(
        part for part in (place.get("name"), place.get("admin1"), place.get("country")) if part
    )
    lines = [
        f"🌍 {location}",
        f"🌡 Ahora: {current.get('temperature_2m')} °C "
        f"(sensación {current.get('apparent_temperature')} °C)",
        f"🌤 {weather_label(current.get('weather_code'))}",
        f"💧 Humedad: {current.get('relative_humidity_2m')}%  •  "
        f"🌬 Viento: {current.get('wind_speed_10m')} km/h  •  "
        f"🌧 Precipitación: {current.get('precipitation')} mm",
    ]
    days = daily.get("time") or []
    maximums = daily.get("temperature_2m_max") or []
    minimums = daily.get("temperature_2m_min") or []
    rains = daily.get("precipitation_probability_max") or []
    if days:
        lines.append("\n📅 Próximos días:")
        for index, day in enumerate(days[:3]):
            label = "hoy" if index == 0 else day[5:]
            high = maximums[index] if index < len(maximums) else "?"
            low = minimums[index] if index < len(minimums) else "?"
            rain = rains[index] if index < len(rains) else "?"
            lines.append(f"• {label}: {high} / {low} °C — lluvia {rain}%")
    return "\n".join(lines)


async def cmd_clima(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    city = require_args(context, "/clima <ciudad>   ej. /clima Bogotá")
    report = await cached(f"clima:{fold(city)}", 600, lambda: weather_report(city))
    await update.effective_message.reply_text(truncate(str(report)))


# --------------------------------------------------------------------------
# Noticias (scraping de RSS)
# --------------------------------------------------------------------------
NEWS_FEEDS = [
    ("BBC Mundo", "https://feeds.bbci.co.uk/mundo/rss.xml"),
    ("El País", "https://feeds.elpais.com/mrss-s/pages/ep/site/elpais.com/portada"),
]


def parse_feed(xml_text: str, limit: int = 4) -> list[tuple[str, str]]:
    try:
        root = ElementTree.fromstring(xml_text)
    except ElementTree.ParseError:
        return []
    items: list[tuple[str, str]] = []
    for node in root.iter():
        tag = node.tag.split("}")[-1]
        if tag not in ("item", "entry"):
            continue
        title = ""
        link = ""
        for child in node:
            child_tag = child.tag.split("}")[-1]
            if child_tag == "title" and not title:
                title = html.unescape((child.text or "").strip())
            elif child_tag == "link" and not link:
                link = (child.text or "").strip() or (child.get("href") or "").strip()
        if title and link:
            items.append((title, link))
        if len(items) >= limit:
            break
    return items


async def news_report() -> str:
    responses = await asyncio.gather(
        *(http_text(url) for _, url in NEWS_FEEDS), return_exceptions=True
    )
    blocks = []
    for (source, _), response in zip(NEWS_FEEDS, responses):
        if isinstance(response, BaseException):
            continue
        items = parse_feed(response)
        if items:
            lines = [f"📰 {source}"]
            lines.extend(f"• {title}\n  {link}" for title, link in items)
            blocks.append("\n".join(lines))
    if not blocks:
        raise CommandError("No pude leer los periódicos ahora mismo. Inténtalo en un rato.")
    return "\n\n".join(blocks)


async def cmd_noticias(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(truncate(await news_report()))


# --------------------------------------------------------------------------
# Wikipedia
# --------------------------------------------------------------------------
async def wiki_api(url: str, params: dict | None = None) -> object:
    """Petición a Wikipedia con el User-Agent que pide y reintentos si limita."""
    for intento in range(3):
        try:
            return await http_json(url, params, ua=BOT_UA)
        except HTTPError as exc:
            if intento == 2 or getattr(exc, "code", None) not in (429, 503):
                raise
            await asyncio.sleep(1.5 * (intento + 1))
    return {}


async def wiki_summary(title: str) -> tuple[str, str]:
    """Extracto y enlace de un artículo; si la API REST falla usa la de acción."""
    page = quote(title.replace(" ", "_"), safe="")
    link = f"https://es.wikipedia.org/wiki/{page}"
    try:
        summary = await wiki_api(
            f"https://es.wikipedia.org/api/rest_v1/page/summary/{page}"
        )
    except (HTTPError, URLError, TimeoutError, OSError, ValueError):
        summary = {}
    summary = summary if isinstance(summary, dict) else {}
    link = (
        ((summary.get("content_urls") or {}).get("desktop") or {})
    ).get("page") or link
    extract = str(summary.get("extract") or "").strip()
    if extract:
        return extract, link
    try:
        data = await wiki_api(
            "https://es.wikipedia.org/w/api.php",
            {
                "action": "query",
                "prop": "extracts",
                "exintro": 1,
                "explaintext": 1,
                "redirects": 1,
                "titles": title,
                "format": "json",
            },
        )
    except (HTTPError, URLError, TimeoutError, OSError, ValueError):
        return "", link
    pages = ((data or {}).get("query") or {}).get("pages") or {}
    for entry in pages.values():
        extract = str(entry.get("extract") or "").strip()
        if extract:
            return extract, link
    return "", link


async def wiki_report(query: str) -> str:
    try:
        search = await wiki_api(
            "https://es.wikipedia.org/w/api.php",
            {
                "action": "query",
                "list": "search",
                "srsearch": query,
                "format": "json",
                "srlimit": 1,
            },
        )
    except (HTTPError, URLError, TimeoutError, OSError, ValueError):
        search = {}
    hits = (((search or {}).get("query") or {}).get("search")) or []
    if not hits:
        raise CommandError(f"No encontré nada sobre «{query}» en Wikipedia.")
    title = hits[0]["title"]
    extract, link = await wiki_summary(title)
    return f"📚 {title}\n\n{truncate(extract or f'Artículo: {title}', 1500)}\n\n🔗 {link}"


async def cmd_wiki(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = require_args(context, "/wiki <tema>   ej. /wiki Python")
    report = await cached(f"wiki:{fold(query)}", 1800, lambda: wiki_report(query))
    await update.effective_message.reply_text(truncate(str(report)))


# --------------------------------------------------------------------------
# Traducción (MyMemory, sin key)
# --------------------------------------------------------------------------
def normalise_language(value: str) -> str:
    return value.strip().lower().replace("_", "-").split("-")[0][:3]


async def translate(text: str, source: str, target: str) -> str:
    if len(text) > 480:
        raise CommandError("El texto es muy largo: mándame menos de 480 caracteres.")
    data = await http_json(
        "https://api.mymemory.translated.net/get",
        {"q": text, "langpair": f"{source}|{target}"},
    )
    status = (data or {}).get("responseStatus")
    translated = ((data or {}).get("responseData") or {}).get("translatedText") or ""
    if str(status) != "200" or not translated:
        detail = (data or {}).get("responseDetails") or "el servicio no devolvió traducción"
        raise CommandError(f"No pude traducir: {detail}")
    return html.unescape(translated)


async def cmd_traducir(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    args = context.args or []
    if len(args) < 2:
        raise CommandError(
            "Uso: /traducir <idioma> <texto>\n"
            "Ej: /traducir en hola mundo\n"
            "También: /traducir es>en texto en inglés"
        )
    target = args[0].lower().replace(">", "|")
    text = " ".join(args[1:]).strip()
    if "|" in target:
        source, _, target = target.partition("|")
    else:
        source = "es"
    source = normalise_language(source)
    target = normalise_language(target)
    if not source or not target:
        raise CommandError("Dime el idioma con dos letras: en, es, fr, de, pt…")
    translated = await translate(text, source, target)
    await update.effective_message.reply_text(
        truncate(f"🌐 {source} → {target}\n\n{translated}")
    )


# --------------------------------------------------------------------------
# Criptomonedas (CoinGecko, sin key)
# --------------------------------------------------------------------------
async def crypto_report(query: str) -> str:
    search = await http_json("https://api.coingecko.com/api/v3/search", {"query": query})
    coins = (search or {}).get("coins") or []
    if not coins:
        raise CommandError(f"No encontré la criptomoneda «{query}».")
    coin = coins[0]
    coin_id = coin["id"]
    prices = await http_json(
        "https://api.coingecko.com/api/v3/simple/price",
        {
            "ids": coin_id,
            "vs_currencies": "usd,eur",
            "include_24hr_change": "true",
            "include_last_updated_at": "true",
        },
    )
    data = (prices or {}).get(coin_id) or {}
    if not data:
        raise CommandError("CoinGecko no devolvió el precio ahora mismo.")
    change = data.get("usd_24h_change")
    arrow = "📈" if (change or 0) >= 0 else "📉"
    updated = data.get("last_updated_at")
    stamp = ""
    if isinstance(updated, (int, float)):
        stamp = datetime.fromtimestamp(updated, tz=timezone.utc).strftime("%d/%m %H:%M UTC")
    return (
        f"🪙 {coin.get('name')} ({str(coin.get('symbol') or '').upper()})\n"
        f"💵 ${money(data.get('usd', 0))}\n"
        f"💶 €{money(data.get('eur', 0))}\n"
        f"{arrow} 24 h: {change:+.2f}%\n"
        f"🕒 {stamp}"
    )


async def cmd_cripto(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = require_args(context, "/cripto <moneda>   ej. /cripto bitcoin")
    await update.effective_message.reply_text(truncate(await crypto_report(query)))


# --------------------------------------------------------------------------
# Divisas (exchangerate-api, sin key)
# --------------------------------------------------------------------------
async def exchange_report(amount: float, source: str, target: str) -> str:
    source = source.upper()
    target = target.upper()
    data = await http_json(f"https://open.er-api.com/v6/latest/{quote(source, safe='')}")
    if (data or {}).get("result") != "success":
        raise CommandError(f"No conozco la moneda «{source}». Usa códigos como USD, EUR, COP…")
    rates = (data or {}).get("rates") or {}
    if target not in rates:
        raise CommandError(f"No conozco la moneda «{target}». Usa códigos como USD, EUR, COP…")
    rate = rates[target]
    converted = amount * rate
    return (
        f"💱 {amount:,.2f} {source} = {converted:,.2f} {target}\n"
        f"1 {source} = {rate:,.4f} {target}\n"
        f"Actualizado: {(data or {}).get('time_last_update_utc', '')}"
    )


async def cmd_divisa(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    args = list(context.args or [])
    if len(args) < 2:
        raise CommandError("Uso: /divisa <cantidad> <de> <a>   ej. /divisa 100 USD EUR")
    amount = 1.0
    if re.fullmatch(r"\d+([.,]\d+)?", args[0]):
        amount = float(args.pop(0).replace(",", "."))
    if len(args) < 2:
        raise CommandError("Me faltan las monedas: /divisa 100 USD EUR")
    await update.effective_message.reply_text(
        truncate(await exchange_report(amount, args[0], args[1]))
    )


# --------------------------------------------------------------------------
# Sismos (USGS, sin key)
# --------------------------------------------------------------------------
async def earthquakes_report() -> str:
    data = await http_json(
        "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/2.5_day.geojson"
    )
    features = (data or {}).get("features") or []
    if not features:
        return "🌎 No hay sismos de magnitud 2.5 o más en las últimas 24 horas."
    ranked = sorted(
        features, key=lambda item: (item.get("properties") or {}).get("mag") or 0, reverse=True
    )[:5]
    lines = ["🌎 Sismos más fuertes (24 h, magnitud 2.5+):"]
    for item in ranked:
        props = item.get("properties") or {}
        moment = props.get("time")
        stamp = (
            datetime.fromtimestamp(moment / 1000, tz=timezone.utc).strftime("%d/%m %H:%M UTC")
            if isinstance(moment, (int, float))
            else "?"
        )
        lines.append(
            f"• M{props.get('mag')} — {props.get('place') or 'sin lugar'}\n  {stamp}"
        )
    return "\n".join(lines)


async def cmd_sismos(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(truncate(await earthquakes_report()))


# --------------------------------------------------------------------------
# Pokémon (PokeAPI, sin key)
# --------------------------------------------------------------------------
async def pokemon_report(name: str) -> tuple[str, str | None]:
    try:
        data = await http_json(
            "https://pokeapi.co/api/v2/pokemon/"
            + quote(name.strip().lower().replace(" ", "-"), safe="")
        )
    except HTTPError as exc:
        if exc.code == 404:
            raise CommandError(f"No encontré el Pokémon «{name}». Revisa cómo se escribe.")
        raise CommandError(f"PokeAPI respondió HTTP {exc.code}. Prueba otra vez en un rato.")
    except (URLError, TimeoutError, OSError) as exc:
        raise CommandError(f"No pude contactar con PokeAPI: {exc}")
    if not isinstance(data, dict) or "name" not in data:
        raise CommandError(f"No encontré el Pokémon «{name}».")
    types = ", ".join(
        entry.get("type", {}).get("name", "?") for entry in data.get("types") or []
    )
    stats = {entry["stat"]["name"]: entry["base_stat"] for entry in data.get("stats") or []}
    height = (data.get("height") or 0) / 10
    weight = (data.get("weight") or 0) / 10
    lines = [
        f"⚡ #{data.get('id')} {str(data.get('name')).replace('-', ' ').title()}",
        f"🧬 Tipo: {types or '?'}",
        f"📏 {height:.1f} m  •  ⚖️ {weight:.1f} kg",
        f"❤️ PS {stats.get('hp', '?')}  •  ⚔️ ATQ {stats.get('attack', '?')}  •  "
        f"🛡 DEF {stats.get('defense', '?')}  •  💨 VEL {stats.get('speed', '?')}",
    ]
    sprites = data.get("sprites") or {}
    artwork = (sprites.get("other") or {}).get("official-artwork") or {}
    image = artwork.get("front_default") or sprites.get("front_default")
    return "\n".join(lines), (str(image) if image else None)


async def cmd_pokemon(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    name = require_args(context, "/pokemon <nombre>   ej. /pokemon pikachu")
    report, image = await pokemon_report(name)
    message = update.effective_message
    if image:
        try:
            await message.reply_photo(photo=image, caption=truncate(report, 1000))
            return
        except TelegramError:
            pass
    await message.reply_text(truncate(report))


# --------------------------------------------------------------------------
# Fotos: perros y gatos
# --------------------------------------------------------------------------
async def cmd_perro(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    data = await http_json("https://dog.ceo/api/breeds/image/random")
    image = (data or {}).get("message")
    if not image:
        raise CommandError("El servicio de perros no respondió. Prueba otra vez.")
    await update.effective_message.reply_photo(photo=image, caption="🐶")


async def cmd_gato(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    image = f"https://cataas.com/cat?width=600&t={random.randint(1, 10**9)}"
    await update.effective_message.reply_photo(photo=image, caption="🐱")


# --------------------------------------------------------------------------
# Chistes (JokeAPI, sin key)
# --------------------------------------------------------------------------
async def joke_report() -> str:
    data = await http_json(
        "https://v2.jokeapi.dev/joke/Any",
        {"lang": "es", "blacklistFlags": "nsfw,racist,sexist"},
    )
    if not isinstance(data, dict) or data.get("error"):
        data = await http_json(
            "https://v2.jokeapi.dev/joke/Any",
            {"lang": "en", "blacklistFlags": "nsfw,racist,sexist"},
        )
    if not isinstance(data, dict) or data.get("error"):
        raise CommandError("No encontré chistes ahora mismo.")
    if data.get("type") == "twopart":
        return f"😂 {data.get('setup')}\n\n{data.get('delivery')}"
    return f"😂 {data.get('joke')}"


async def cmd_chiste(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(truncate(await joke_report()))


# --------------------------------------------------------------------------
# GitHub (API pública sin token, 60 peticiones/hora)
# --------------------------------------------------------------------------
async def github_report(username: str) -> str:
    user = await http_json(f"https://api.github.com/users/{quote(username.strip(), safe='')}")
    if not isinstance(user, dict) or not user.get("login"):
        raise CommandError(f"No encontré el usuario «{username}» en GitHub.")
    repos = await http_json(
        f"https://api.github.com/users/{quote(user['login'], safe='')}/repos",
        {"sort": "updated", "per_page": 3},
    )
    lines = [f"🐙 {user.get('name') or user['login']} (@{user['login']})"]
    if user.get("bio"):
        lines.append(f"📝 {user['bio']}")
    lines.append(
        f"📦 {user.get('public_repos', 0)} repos  •  👥 {user.get('followers', 0)} seguidores  •  "
        f"➡️ {user.get('following', 0)} siguiendo"
    )
    if user.get("location"):
        lines.append(f"📍 {user['location']}")
    if user.get("created_at"):
        lines.append(f"📅 En GitHub desde {str(user['created_at'])[:10]}")
    if isinstance(repos, list) and repos:
        lines.append("\n🕒 Repos actualizados:")
        for repo in repos[:3]:
            star = repo.get("stargazers_count", 0)
            lines.append(f"• {repo.get('name')} ⭐{star}\n  {repo.get('html_url')}")
    lines.append(f"\n🔗 {user.get('html_url')}")
    return "\n".join(lines)


async def cmd_github(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    username = require_args(context, "/github <usuario>   ej. /github torvalds")
    await update.effective_message.reply_text(truncate(await github_report(username)))


# --------------------------------------------------------------------------
# IP, DNS y WHOIS
# --------------------------------------------------------------------------
async def ip_report(query: str) -> str:
    data = await http_json(
        f"http://ip-api.com/json/{quote(query, safe='')}",
        {
            "fields": "status,message,country,regionName,city,isp,org,as,query,timezone,lat,lon",
            "lang": "es",
        },
    )
    if not isinstance(data, dict) or data.get("status") != "success":
        message = (data or {}).get("message") if isinstance(data, dict) else None
        raise CommandError(f"No pude consultar esa IP: {message or 'dirección no válida'}.")
    lines = [
        f"🌐 IP: {data.get('query')}",
        f"📍 {', '.join(filter(None, (data.get('city'), data.get('regionName'), data.get('country'))))}",
        f"🏢 {data.get('isp') or data.get('org') or '?'}",
        f"🕒 Zona horaria: {data.get('timezone')}",
    ]
    if data.get("as"):
        lines.append(f"🔗 {data['as']}")
    if data.get("lat") is not None:
        lines.append(
            f"🗺 https://www.openstreetmap.org/?mlat={data['lat']}&mlon={data['lon']}"
            f"#map=10/{data['lat']}/{data['lon']}"
        )
    return "\n".join(lines)


async def cmd_ip(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = " ".join(context.args).strip() if context.args else ""
    if query:
        query = query.replace("https://", "").replace("http://", "").strip("/")
    await update.effective_message.reply_text(truncate(await ip_report(query)))


DNS_STATUS = {0: "NOERROR", 1: "FORMERR", 2: "SERVFAIL", 3: "NXDOMAIN", 5: "REFUSED"}
DNS_TYPES = {"A", "AAAA", "MX", "TXT", "NS", "CNAME", "SOA", "PTR", "SRV", "CAA"}


async def dns_report(domain: str, record_type: str) -> str:
    record_type = record_type.upper()
    if record_type not in DNS_TYPES:
        raise CommandError(f"Tipo no soportado. Usa: {', '.join(sorted(DNS_TYPES))}.")
    data = await http_json(
        "https://dns.google/resolve", {"name": domain, "type": record_type}
    )
    if not isinstance(data, dict):
        raise CommandError("El resolutor DNS no devolvió datos.")
    status = DNS_STATUS.get(data.get("Status"), f"error {data.get('Status')}")
    answers = data.get("Answer") or []
    lines = [f"🧭 {domain} — registro {record_type}", f"Estado: {status}"]
    if not answers:
        lines.append("Sin registros de ese tipo.")
    for answer in answers[:12]:
        lines.append(f"• {answer.get('data')}  (TTL {answer.get('TTL')})")
    return "\n".join(lines)


async def cmd_dns(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    args = list(context.args or [])
    if not args:
        raise CommandError("Uso: /dns <dominio> [tipo]   ej. /dns github.com MX")
    domain = args[0]
    record_type = args[1] if len(args) > 1 else "A"
    await update.effective_message.reply_text(truncate(await dns_report(domain, record_type)))


def clean_domain(value: str) -> str:
    domain = value.strip().lower()
    domain = re.sub(r"^[a-z]+://", "", domain)
    domain = domain.split("/")[0].split("@")[-1].split(":")[0]
    return domain.removeprefix("www.")


async def whois_report(domain: str) -> str:
    data = await http_json(f"https://rdap.org/domain/{quote(domain, safe='')}")
    if not isinstance(data, dict) or not (data.get("ldhName") or data.get("handle")):
        raise CommandError(
            f"No hay datos RDAP para «{domain}». Prueba con el dominio sin http ni rutas."
        )
    lines = [f"🔎 {data.get('ldhName') or domain}"]
    events = {event.get("eventAction"): str(event.get("eventDate"))[:10] for event in data.get("events") or []}
    for label, key in (
        ("Creado", "registration"),
        ("Caduca", "expiration"),
        ("Actualizado", "last changed"),
    ):
        if events.get(key):
            lines.append(f"📅 {label}: {events[key]}")
    nameservers = [
        (server.get("ldhName") or "").lower() for server in data.get("nameservers") or []
    ]
    nameservers = [server for server in nameservers if server]
    if nameservers:
        lines.append("🌐 Nameservers: " + ", ".join(nameservers[:6]))
    statuses = data.get("status") or []
    if statuses:
        lines.append("⚙️ Estado: " + ", ".join(str(status) for status in statuses[:4]))
    entities = data.get("entities") or []
    if entities:
        roles = sorted(
            {
                role
                for entity in entities
                for role in entity.get("roles") or []
                if role not in ("registrar", "abuse")
            }
        )
        if roles:
            lines.append("👤 Roles: " + ", ".join(roles[:6]))
    lines.append(f"🔗 https://rdap.org/domain/{domain}")
    return "\n".join(lines)


async def cmd_whois(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    domain = clean_domain(require_args(context, "/whois <dominio>   ej. /whois github.com"))
    await update.effective_message.reply_text(truncate(await whois_report(domain)))


# --------------------------------------------------------------------------
# YouTube (scraping de la página de resultados)
# --------------------------------------------------------------------------
def extract_json_object(text: str, marker: str) -> dict | None:
    index = text.find(marker)
    if index < 0:
        return None
    start = text.find("{", index)
    if start < 0:
        return None
    depth = 0
    in_string = False
    escaped = False
    for position in range(start, len(text)):
        char = text[position]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(text[start : position + 1])
                except json.JSONDecodeError:
                    return None
    return None


def collect_videos(node: object, found: list[tuple[str, str, str, str]], limit: int = 5) -> None:
    if len(found) >= limit:
        return
    if isinstance(node, dict):
        renderer = node.get("videoRenderer")
        if isinstance(renderer, dict):
            video_id = renderer.get("videoId")
            runs = (renderer.get("title") or {}).get("runs") or []
            title = "".join(run.get("text", "") for run in runs).strip()
            if video_id and title and all(item[0] != video_id for item in found):
                channel_runs = (renderer.get("ownerText") or {}).get("runs") or []
                channel = channel_runs[0].get("text", "") if channel_runs else ""
                length = (renderer.get("lengthText") or {}).get("simpleText", "")
                views = (renderer.get("viewCountText") or {}).get("simpleText", "")
                found.append((video_id, title, channel, f"{length} · {views}".strip(" ·")))
        for value in node.values():
            collect_videos(value, found, limit)
    elif isinstance(node, list):
        for value in node:
            collect_videos(value, found, limit)


async def youtube_report(query: str) -> str:
    page = await http_text(
        "https://www.youtube.com/results", {"search_query": query, "hl": "es"}
    )
    data = extract_json_object(page, "ytInitialData")
    videos: list[tuple[str, str, str, str]] = []
    if data:
        collect_videos(data, videos)
    if not videos:
        raise CommandError("YouTube no devolvió resultados. Prueba con otra búsqueda.")
    lines = [f"▶️ Resultados para «{query}»:"]
    for video_id, title, channel, extra in videos:
        lines.append(f"• {title}\n  {channel}  {extra}\n  https://youtu.be/{video_id}")
    return "\n".join(lines)


async def cmd_yt(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = require_args(context, "/yt <búsqueda>   ej. /yt música para estudiar")
    await update.effective_message.reply_text(truncate(await youtube_report(query)))


# --------------------------------------------------------------------------
# QR, acortador, dados y moneda
# --------------------------------------------------------------------------
async def cmd_qr(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    content = require_args(context, "/qr <texto o enlace>")
    image = (
        "https://quickchart.io/qr?size=500&margin=2&text=" + quote(content, safe="")
    )
    await update.effective_message.reply_photo(photo=image, caption="📱 Tu QR")


async def cmd_acortar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    url = require_args(context, "/acortar <url>   ej. /acortar https://example.com")
    if not re.match(r"^https?://", url, re.IGNORECASE):
        raise CommandError("Mándame una URL completa que empiece por http:// o https://")
    short = (await http_text(
        "https://tinyurl.com/api-create.php", {"url": url}
    )).strip()
    if not short.startswith("http"):
        raise CommandError("El acortador no aceptó esa URL. Prueba con otra.")
    await update.effective_message.reply_text(f"🔗 {short}")


async def cmd_dado(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    faces = 6
    if context.args:
        try:
            faces = int(context.args[0])
        except ValueError:
            raise CommandError("Uso: /dado [caras]   ej. /dado 20")
    if not 2 <= faces <= 1000:
        raise CommandError("El dado tiene que tener entre 2 y 1000 caras.")
    await update.effective_message.reply_text(f"🎲 {random.randint(1, faces)} (de {faces})")


async def cmd_moneda(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(random.choice(["🪙 Cara", "🪙 Cruz"]))


# --------------------------------------------------------------------------
# NASA (DEMO_KEY / images-api) y CDN de imágenes
# --------------------------------------------------------------------------
async def nasa_report(topic: str | None) -> tuple[str, str | None]:
    """Devuelve (texto, imagen). Sin tema: foto astronómica del día."""
    if topic:
        data = await http_json(
            "https://images-api.nasa.gov/search",
            {"q": topic, "media_type": "image", "page_size": 3},
        )
        items = ((data or {}).get("collection") or {}).get("items") or []
        if not items:
            raise CommandError(f"La NASA no tiene imágenes de «{topic}». Prueba otra palabra.")
        lines = [f"🚀 NASA — imágenes de «{topic}»", ""]
        image: str | None = None
        for item in items[:3]:
            info = (item.get("data") or [{}])[0]
            title = info.get("title") or "Sin título"
            date = (info.get("date_created") or "")[:10]
            nasa_id = info.get("nasa_id") or ""
            lines.append(f"• {title} ({date})")
            if nasa_id:
                lines.append(f"  https://images.nasa.gov/details/{nasa_id}")
            if image is None:
                links = item.get("links") or []
                if links:
                    image = links[0].get("href")
        return "\n".join(lines), image

    # La foto de hoy a veces falla en la API, así que pido la de ayer.
    day = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d")
    data = await http_json(
        "https://api.nasa.gov/planetary/apod",
        {"api_key": KEYS.get("nasa") or "DEMO_KEY", "date": day},
    )
    if not isinstance(data, dict) or not data.get("title"):
        raise CommandError("La NASA no respondió bien ahora mismo. Prueba en un rato.")
    if data.get("media_type") != "image" or "To view this video" in str(
        data.get("explanation") or ""
    ):
        # Algunos días la foto del día es un vídeo: muestro imágenes de NASA.
        return await nasa_report("astronomy")
    lines = [
        f"🚀 {data.get('title')} ({data.get('date')})",
        "",
        truncate(strip_html(data.get("explanation")), 900),
    ]
    if data.get("copyright"):
        lines.append(f"\n📸 {data['copyright']}")
    link = data.get("hdurl") or data.get("url")
    if link:
        lines.append(f"\n🔗 {link}")
    image = data.get("url") if data.get("media_type") == "image" else None
    return "\n".join(lines), image


async def cmd_nasa(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    topic = " ".join(context.args).strip() if context.args else ""
    text, image = await nasa_report(topic or None)
    if image:
        await update.effective_message.reply_photo(photo=image, caption=truncate(text, 1000))
    else:
        await update.effective_message.reply_text(truncate(text))


# --------------------------------------------------------------------------
# Recetas y cócteles (TheMealDB / TheCocktailDB, clave pública "1")
# --------------------------------------------------------------------------
async def meal_report(query: str | None) -> tuple[str, str | None]:
    if query:
        data = await http_json(
            "https://www.themealdb.com/api/json/v1/1/search.php", {"s": query}
        )
    else:
        data = await http_json("https://www.themealdb.com/api/json/v1/1/random.php")
    meals = (data.get("meals") or []) if isinstance(data, dict) else []
    if not meals:
        raise CommandError(
            f"No encontré recetas de «{query}». Prueba con un plato o ingrediente en inglés "
            "(chicken, rice, pasta…)."
        )
    meal = meals[0]
    ingredients = []
    for index in range(1, 21):
        name = (meal.get(f"strIngredient{index}") or "").strip()
        measure = (meal.get(f"strMeasure{index}") or "").strip()
        if name:
            ingredients.append(" ".join(part for part in (measure, name) if part))
    lines = [
        f"🍲 {meal.get('strMeal')}",
        f"🏷 {meal.get('strCategory') or '?'}  •  "
        f"🌎 {meal.get('strArea') or meal.get('strCountry') or '?'}",
        "",
        "🧺 Ingredientes:",
        *[f"• {item}" for item in ingredients[:15]],
        "",
        "👩‍🍳 Preparación:",
        truncate(strip_html(meal.get("strInstructions")), 1200),
    ]
    source = meal.get("strSource") or meal.get("strYoutube")
    if source:
        lines.append(f"\n🔗 {source}")
    else:
        lines.append(f"\n🔗 https://www.themealdb.com/meal/{meal.get('idMeal')}")
    return "\n".join(lines), meal.get("strMealThumb")


async def cmd_receta(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = " ".join(context.args).strip() if context.args else ""
    text, image = await meal_report(query or None)
    if image:
        await update.effective_message.reply_photo(photo=image, caption=truncate(text, 1000))
    else:
        await update.effective_message.reply_text(truncate(text))


async def drink_report(query: str | None) -> tuple[str, str | None]:
    if query:
        data = await http_json(
            "https://www.thecocktaildb.com/api/json/v1/1/search.php", {"s": query}
        )
    else:
        data = await http_json("https://www.thecocktaildb.com/api/json/v1/1/random.php")
    drinks = (data.get("drinks") or []) if isinstance(data, dict) else []
    if not drinks:
        raise CommandError(f"No encontré cócteles de «{query}». Prueba con otro nombre.")
    drink = drinks[0]
    ingredients = []
    for index in range(1, 16):
        name = (drink.get(f"strIngredient{index}") or "").strip()
        measure = (drink.get(f"strMeasure{index}") or "").strip()
        if name:
            ingredients.append(" ".join(part for part in (measure, name) if part))
    lines = [
        f"🍹 {drink.get('strDrink')}",
        f"🏷 {drink.get('strCategory') or '?'}  •  🍸 {drink.get('strAlcoholic') or '?'}  •  "
        f"🥃 {drink.get('strGlass') or '?'}",
        "",
        "🧺 Ingredientes:",
        *[f"• {item}" for item in ingredients[:12]],
        "",
        "👨‍🍳 Preparación:",
        truncate(strip_html(drink.get("strInstructions")), 1000),
    ]
    return "\n".join(lines), drink.get("strDrinkThumb")


async def cmd_trago(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = " ".join(context.args).strip() if context.args else ""
    text, image = await drink_report(query or None)
    if image:
        await update.effective_message.reply_photo(photo=image, caption=truncate(text, 1000))
    else:
        await update.effective_message.reply_text(truncate(text))


# --------------------------------------------------------------------------
# Series (TVMaze) y anime (AniList, GraphQL)
# --------------------------------------------------------------------------
async def series_report(title: str) -> tuple[str, str | None]:
    results = await http_json("https://api.tvmaze.com/search/shows", {"q": title})
    if not isinstance(results, list) or not results:
        raise CommandError(f"No encontré la serie «{title}».")
    show = results[0].get("show") or {}
    network = (
        (show.get("network") or {}).get("name")
        or (show.get("webChannel") or {}).get("name")
        or "?"
    )
    rating = (show.get("rating") or {}).get("average")
    lines = [
        f"📺 {show.get('name')}",
        f"🏷 {', '.join(show.get('genres') or []) or 'sin género'}  •  📡 {network}",
        f"📅 {show.get('premiered') or '?'} → {show.get('ended') or 'en emisión'}  •  "
        f"⭐ {rating or '?'}/10",
        f"📆 Estado: {show.get('status') or '?'}",
        "",
        truncate(strip_html(show.get("summary")) or "Sin sinopsis.", 900),
        f"\n🔗 {show.get('url') or ''}",
    ]
    image = (show.get("image") or {}).get("medium")
    return "\n".join(lines), image


async def cmd_serie(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    title = require_args(context, "/serie <título>   ej. /serie dark")
    text, image = await series_report(title)
    if image:
        await update.effective_message.reply_photo(photo=image, caption=truncate(text, 1000))
    else:
        await update.effective_message.reply_text(truncate(text))


ANILIST_QUERY = """
query ($search: String) {
  Media(search: $search, type: ANIME) {
    title { romaji english }
    format status episodes averageScore genres
    description(asHtml: false)
    siteUrl
    coverImage { large }
  }
}
"""


async def anime_report(title: str) -> tuple[str, str | None]:
    data = await http_post_json(
        "https://graphql.anilist.co",
        {"query": ANILIST_QUERY, "variables": {"search": title}},
    )
    media = ((data or {}).get("data") or {}).get("Media") if isinstance(data, dict) else None
    if not media:
        raise CommandError(f"No encontré el anime «{title}».")
    names = media.get("title") or {}
    heading = names.get("romaji") or title
    if names.get("english"):
        heading += f" ({names['english']})"
    lines = [
        f"🍥 {heading}",
        f"📺 {media.get('format') or '?'}  •  📆 {media.get('status') or '?'}  •  "
        f"🎞 {media.get('episodes') or '?'} episodios",
        f"⭐ {media.get('averageScore') or '?'}/100  •  "
        f"🏷 {', '.join(media.get('genres') or []) or '?'}",
        "",
        truncate(strip_html(media.get("description")) or "Sin sinopsis.", 900),
        f"\n🔗 {media.get('siteUrl')}",
    ]
    return "\n".join(lines), (media.get("coverImage") or {}).get("large")


async def cmd_anime(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    title = require_args(context, "/anime <título>   ej. /anime one piece")
    text, image = await anime_report(title)
    if image:
        await update.effective_message.reply_photo(photo=image, caption=truncate(text, 1000))
    else:
        await update.effective_message.reply_text(truncate(text))


# --------------------------------------------------------------------------
# Libros (Open Library), aire (Open-Meteo) y países
# --------------------------------------------------------------------------
async def book_report(title: str) -> tuple[str, str | None]:
    data = await http_json("https://openlibrary.org/search.json", {"q": title, "limit": 1})
    docs = (data.get("docs") or []) if isinstance(data, dict) else []
    if not docs:
        raise CommandError(f"No encontré el libro «{title}» en Open Library.")
    book = docs[0]
    authors = ", ".join((book.get("author_name") or [])[:3]) or "autor desconocido"
    pages = book.get("number_of_pages_median")
    lines = [
        f"📖 {book.get('title')}",
        f"✍️ {authors}",
        f"📅 {book.get('first_publish_year') or '?'}  •  📄 {pages or '?'} páginas",
        f"\n🔗 https://openlibrary.org{book.get('key')}",
    ]
    cover = None
    if book.get("cover_i"):
        cover = f"https://covers.openlibrary.org/b/id/{book['cover_i']}-L.jpg"
    return "\n".join(lines), cover


async def cmd_libro(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    title = require_args(context, "/libro <título>   ej. /libro cien años de soledad")
    text, image = await book_report(title)
    if image:
        await update.effective_message.reply_photo(photo=image, caption=truncate(text, 1000))
    else:
        await update.effective_message.reply_text(truncate(text))


def aqi_label(value: object) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "sin dato"
    if number <= 20:
        return "buena 🟢"
    if number <= 40:
        return "aceptable 🟡"
    if number <= 60:
        return "moderada 🟠"
    if number <= 80:
        return "mala 🔴"
    if number <= 100:
        return "muy mala 🟣"
    return "peligrosa ⚫"


async def air_report(city: str) -> str:
    place = await geocode(city)
    data = await http_json(
        "https://air-quality-api.open-meteo.com/v1/air-quality",
        {
            "latitude": place["latitude"],
            "longitude": place["longitude"],
            "current": "pm2_5,pm10,ozone,nitrogen_dioxide,european_aqi,us_aqi",
            "timezone": "auto",
        },
    )
    current = (data or {}).get("current") or {}
    if not current:
        raise CommandError(f"No hay datos de calidad del aire para «{city}».")
    location = ", ".join(
        part for part in (place.get("name"), place.get("country")) if part
    )
    return "\n".join(
        [
            f"🌬 Calidad del aire en {location}",
            f"🇪🇺 Índice europeo: {current.get('european_aqi')} — "
            f"{aqi_label(current.get('european_aqi'))}",
            f"🇺🇸 Índice de EE. UU.: {current.get('us_aqi')}",
            f"😷 PM2.5: {current.get('pm2_5')} µg/m³  •  PM10: {current.get('pm10')} µg/m³",
            f"🧪 Ozono: {current.get('ozone')} µg/m³  •  "
            f"NO₂: {current.get('nitrogen_dioxide')} µg/m³",
            f"🕒 Medido: {current.get('time')}",
        ]
    )


async def cmd_aire(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    city = require_args(context, "/aire <ciudad>   ej. /aire Medellín")
    await update.effective_message.reply_text(truncate(await air_report(city)))


async def paises_lista() -> object:
    """Lista de países; se cachea un día y se reintenta si el servicio limita."""
    for intento in range(3):
        try:
            return await http_json(
                "https://countriesnow.space/api/v0.1/countries/info",
                {"returns": "capital,currency,flag"},
            )
        except HTTPError as exc:
            if intento == 2 or getattr(exc, "code", None) not in (429, 503):
                raise
            await asyncio.sleep(1.5 * (intento + 1))
    return {}


async def country_report(name: str) -> str:
    data = await cached("paises:info", 86400, paises_lista)
    rows = (data.get("data") or []) if isinstance(data, dict) else []
    if not rows:
        raise CommandError(
            "La lista de países no respondió ahora mismo. Prueba otra vez en un minuto."
        )

    def buscar(texto: str) -> dict | None:
        clave = fold(texto)
        if not clave:
            return None
        return next(
            (row for row in rows if fold(str(row.get("name"))) == clave), None
        ) or next(
            (row for row in rows if clave in fold(str(row.get("name")))), None
        )

    match = buscar(name)
    ingles = ""
    if match is None:
        # La lista viene en inglés: «Japón», «España» o «Alemania» se traducen.
        try:
            ingles = await translate(name, "es", "en")
        except (CommandError, HTTPError, URLError, TimeoutError, OSError, ValueError):
            ingles = ""
        match = buscar(ingles) if ingles else None
    if match is None:
        raise CommandError(
            f"No encontré el país «{name}». Prueba con otro nombre, "
            "ej. /pais Colombia, /pais Japón, /pais Estados Unidos."
        )
    titulo = str(match.get("name") or name)
    cabecera = f"🌍 {titulo}"
    if ingles and fold(ingles) != fold(name):
        cabecera = f"🌍 {name.strip().title()} ({titulo})"
    lines = [
        cabecera,
        f"🏛 Capital: {match.get('capital') or '?'}",
        f"💵 Moneda: {match.get('currency') or '?'}",
    ]
    extract = ""
    for candidato in (name.strip(), titulo):
        if not candidato:
            continue
        extract, _ = await wiki_summary(candidato)
        if extract:
            break
    if extract:
        lines.extend(["", truncate(extract, 800)])
    if match.get("flag"):
        lines.append(f"\n🏳 {match['flag']}")
    return "\n".join(lines)


async def cmd_pais(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    name = require_args(context, "/pais <nombre>   ej. /pais Colombia")
    await update.effective_message.reply_text(truncate(await country_report(name)))


# --------------------------------------------------------------------------
# Stack Overflow, radio, Minecraft, baraja y trivia
# --------------------------------------------------------------------------
async def stack_report(query: str) -> str:
    data = await http_json(
        "https://api.stackexchange.com/2.3/search/advanced",
        {
            "order": "desc",
            "sort": "relevance",
            "q": query,
            "site": "stackoverflow",
            "pagesize": 3,
            "filter": "default",
        },
    )
    items = (data.get("items") or []) if isinstance(data, dict) else []
    if not items:
        raise CommandError(f"No encontré preguntas de «{query}» en Stack Overflow.")
    lines = [f"💻 Stack Overflow — «{query}»", ""]
    for item in items[:3]:
        lines.append(f"• {html.unescape(item.get('title') or '')}")
        lines.append(
            f"  👍 {item.get('score', 0)}  •  ✅ {item.get('answer_count', 0)} respuestas  •  "
            f"👀 {item.get('view_count', 0)} visitas"
        )
        lines.append(f"  {item.get('link')}")
    return "\n".join(lines)


async def cmd_stack(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = require_args(context, "/stack <búsqueda>   ej. /stack telegram bot python")
    await update.effective_message.reply_text(truncate(await stack_report(query)))


async def radio_report(query: str) -> str:
    data = await http_json(
        "https://de1.api.radio-browser.info/json/stations/search",
        {
            "name": query,
            "limit": 3,
            "hidebroken": "true",
            "order": "clickcount",
            "reverse": "true",
        },
    )
    stations = data if isinstance(data, list) else []
    if not stations:
        raise CommandError(f"No encontré emisoras de «{query}».")
    lines = [f"📻 Emisoras para «{query}»", ""]
    for station in stations[:3]:
        lines.append(f"• {str(station.get('name') or '').strip()}")
        details = [
            station.get("country"),
            f"{station.get('bitrate') or '?'} kbps",
            station.get("codec"),
        ]
        lines.append("  " + " • ".join(str(part) for part in details if part))
        stream = station.get("url_resolved") or station.get("url")
        if stream:
            lines.append(f"  {stream}")
        if station.get("homepage"):
            lines.append(f"  {station['homepage']}")
    return "\n".join(lines)


async def cmd_radio(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = require_args(context, "/radio <nombre>   ej. /radio salsa")
    await update.effective_message.reply_text(truncate(await radio_report(query)))


async def minecraft_report(host: str) -> str:
    data = await http_json(
        f"https://api.mcsrvstat.us/3/{quote(host.strip(), safe='')}"
    )
    if not isinstance(data, dict):
        raise CommandError("El servicio de Minecraft no respondió. Prueba otra vez.")
    if not data.get("online"):
        raise CommandError(f"El servidor «{host}» está apagado, no existe o no responde.")
    players = data.get("players") or {}
    version = data.get("version") or "?"
    if isinstance(version, dict):
        version = version.get("name") or "?"
    motd = " ".join((data.get("motd") or {}).get("clean") or [])
    lines = [
        f"⛏ {host} — en línea 🟢",
        f"👥 Jugadores: {players.get('online', 0)}/{players.get('max', 0)}",
        f"🧩 Versión: {version}",
    ]
    if motd:
        lines.append(f"💬 {motd}")
    names = players.get("list") or []
    if names:
        lines.append("🙋 " + ", ".join(str(name) for name in names[:10]))
    return "\n".join(lines)


async def cmd_mc(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    host = require_args(context, "/mc <servidor>   ej. /mc mc.hypixel.net")
    await update.effective_message.reply_text(truncate(await minecraft_report(host)))


CARD_SUITS = {"HEARTS": "♥️", "DIAMONDS": "♦️", "CLUBS": "♣️", "SPADES": "♠️"}
CARD_VALUES = {"JACK": "J", "QUEEN": "Q", "KING": "K", "ACE": "A"}


async def cards_report(count: int) -> tuple[str, str | None]:
    data = await http_json(
        "https://deckofcardsapi.com/api/deck/new/draw/", {"count": count}
    )
    cards = (data.get("cards") or []) if isinstance(data, dict) else []
    if not cards:
        raise CommandError("La baraja no respondió. Prueba otra vez.")
    shown = []
    for card in cards:
        suit = CARD_SUITS.get(card.get("suit"), "")
        value = CARD_VALUES.get(card.get("value"), card.get("value"))
        shown.append(f"{suit} {value}")
    return "🃏 " + "   ".join(shown), cards[0].get("image")


async def cmd_carta(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    count = 1
    if context.args:
        try:
            count = int(context.args[0])
        except ValueError:
            raise CommandError("Uso: /carta [cantidad]   ej. /carta 3")
    if not 1 <= count <= 10:
        raise CommandError("Puedo sacar entre 1 y 10 cartas.")
    text, image = await cards_report(count)
    if image:
        await update.effective_message.reply_photo(photo=image, caption=text)
    else:
        await update.effective_message.reply_text(text)


async def trivia_report() -> str:
    data = await http_json(
        "https://opentdb.com/api.php",
        {"amount": 1, "type": "multiple", "encode": "url3986"},
    )
    results = (data.get("results") or []) if isinstance(data, dict) else []
    if not results:
        raise CommandError("No pude sacar una pregunta. Prueba otra vez en un momento.")
    item = results[0]
    question = unquote_plus(item.get("question") or "")
    correct = unquote_plus(item.get("correct_answer") or "")
    options = [unquote_plus(option) for option in item.get("incorrect_answers") or []]
    options.append(correct)
    random.shuffle(options)
    letters = "ABCDEF"
    lines = [f"❓ {question}", ""]
    for index, option in enumerate(options):
        lines.append(f"{letters[index]}. {option}")
    lines.append("")
    lines.append(
        f"🏷 {unquote_plus(item.get('category') or '?')}  •  "
        f"🎚 {unquote_plus(item.get('difficulty') or '?')}"
    )
    lines.append(f"✅ Respuesta: {correct}")
    return "\n".join(lines)


async def cmd_trivia(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(truncate(await trivia_report()))


# --------------------------------------------------------------------------
# Internet Archive, Telegraph y sol
# --------------------------------------------------------------------------
async def wayback_report(url: str) -> str:
    data = await http_json("https://archive.org/wayback/available", {"url": url})
    snapshot = ((data or {}).get("archived_snapshots") or {}).get("closest") or {}
    if not snapshot.get("available"):
        raise CommandError(
            "Internet Archive no tiene copia de esa página.\n"
            f"Puedes guardarla a mano en https://web.archive.org/save/{url}"
        )
    stamp = str(snapshot.get("timestamp") or "")
    when = "fecha desconocida"
    if len(stamp) >= 12:
        when = f"{stamp[0:4]}-{stamp[4:6]}-{stamp[6:8]} {stamp[8:10]}:{stamp[10:12]}"
    return f"🕰 Copia más cercana: {when}\n🔗 {snapshot.get('url')}"


async def cmd_wayback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    url = require_args(context, "/wayback <url>   ej. /wayback google.com")
    await update.effective_message.reply_text(truncate(await wayback_report(url)))


async def publish_report(
    title: str, body_text: str, author_name: str = "Bot"
) -> str:
    account = await http_post_json(
        "https://api.telegra.ph/createAccount",
        {"short_name": "botpy", "author_name": "Bot"},
    )
    token = ((account or {}).get("result") or {}).get("access_token")
    if not token:
        raise CommandError("Telegraph no me dejó publicar ahora mismo.")
    paragraphs = [line.strip() for line in body_text.splitlines() if line.strip()]
    if not paragraphs:
        raise CommandError("No hay texto para publicar.")
    content = [{"tag": "p", "children": [line]} for line in paragraphs[:120]]
    page = await http_post_json(
        "https://api.telegra.ph/createPage",
        {
            "access_token": token,
            "title": title[:256],
            "author_name": author_name[:128] or "Bot",
            "content": content,
        },
    )
    result = (page or {}).get("result") or {}
    if not result.get("url"):
        error = (page or {}).get("error") or "error desconocido"
        raise CommandError(f"Telegraph rechazó la publicación: {error}")
    return f"📝 Publicado: {result['url']}"


async def cmd_publicar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    raw = require_args(
        context, "/publicar [título |] <texto>   ej. /publicar Mis notas | Hola mundo"
    )
    if len(raw) > 6000:
        raise CommandError("El texto es muy largo: mándame menos de 6000 caracteres.")
    if "|" in raw:
        title, body_text = raw.split("|", 1)
    else:
        title, body_text = "Publicación del bot", raw
    await update.effective_message.reply_text(truncate(await publish_report(title.strip(), body_text)))


async def sun_report(city: str) -> str:
    place = await geocode(city)
    data = await http_json(
        "https://api.open-meteo.com/v1/forecast",
        {
            "latitude": place["latitude"],
            "longitude": place["longitude"],
            "daily": "sunrise,sunset,daylight_duration",
            "timezone": "auto",
            "forecast_days": 1,
        },
    )
    daily = (data or {}).get("daily") or {}
    sunrise = (daily.get("sunrise") or [None])[0]
    sunset = (daily.get("sunset") or [None])[0]
    if not sunrise or not sunset:
        raise CommandError(f"No hay datos de sol para «{city}».")
    duration = (daily.get("daylight_duration") or [0])[0]
    hours, minutes = divmod(int(duration or 0) // 60, 60)
    location = ", ".join(
        part for part in (place.get("name"), place.get("country")) if part
    )
    return "\n".join(
        [
            f"🌅 {location}",
            f"☀️ Amanecer: {str(sunrise)[11:16]}",
            f"🌇 Atardecer: {str(sunset)[11:16]}",
            f"⏳ Duración del día: {hours} h {minutes} min",
        ]
    )


async def cmd_sol(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    city = require_args(context, "/sol <ciudad>   ej. /sol Bogotá")
    await update.effective_message.reply_text(truncate(await sun_report(city)))


# --------------------------------------------------------------------------
# Acciones (Twelve Data) y claves de APIs
# --------------------------------------------------------------------------
async def stock_report(symbol: str) -> str:
    key = KEYS.get("twelvedata") or "demo"
    try:
        data = await http_json(
            "https://api.twelvedata.com/quote", {"symbol": symbol.upper(), "apikey": key}
        )
    except HTTPError as exc:
        # Twelve Data responde 401 con el motivo en el cuerpo.
        raw = await asyncio.to_thread(exc.read)
        try:
            data = json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            data = {"message": f"Twelve Data respondió {exc.code}."}
    if not isinstance(data, dict) or data.get("code") or data.get("status") == "error":
        message = (data or {}).get("message") if isinstance(data, dict) else None
        hint = ""
        if str((data or {}).get("code")) == "401":
            hint = (
                "\n\nCon la clave \"demo\" solo funcionan AAPL, BTC/USD y EUR/USD. "
                "Pide tu clave gratis en https://twelvedata.com/pricing y pégala en "
                "KEYS['twelvedata'] al inicio de bot.py (ver /claves)."
            )
        raise CommandError((message or f"No encontré el símbolo «{symbol}».") + hint)
    try:
        change = float(data.get("change") or 0)
    except (TypeError, ValueError):
        change = 0.0
    arrow = "📈" if change >= 0 else "📉"
    close = data.get("close") or 0
    try:
        price = money(float(close))
    except (TypeError, ValueError):
        price = str(close)
    market = "mercado abierto 🟢" if data.get("is_market_open") else "mercado cerrado 🔴"
    return "\n".join(
        [
            f"{arrow} {data.get('name') or symbol.upper()} ({data.get('symbol')})",
            f"🏦 {data.get('exchange') or '?'}  •  💵 {data.get('currency') or '?'}",
            f"💰 Precio: {price}",
            f"🔁 Cambio: {data.get('change')} ({data.get('percent_change')}%)",
            f"📊 Abrió {data.get('open')}  •  ⬆️ {data.get('high')}  •  "
            f"⬇️ {data.get('low')}",
            f"🕒 {data.get('datetime') or ''}  •  {market}",
        ]
    )


async def cmd_accion(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    symbol = require_args(context, "/accion <símbolo>   ej. /accion AAPL")
    await update.effective_message.reply_text(truncate(await stock_report(symbol)))


def mask_key(value: str) -> str:
    if not value:
        return "vacía"
    if len(value) <= 8:
        return value[:2] + "…"
    return f"{value[:4]}…{value[-4:]}"


async def cmd_claves(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    lines = ["🔑 Claves de APIs", ""]
    for name, label, url, note in KEY_INFO:
        current = KEYS.get(name, "")
        state = f"puesta ({mask_key(current)})" if current else "vacía"
        lines.append(f"• {label}: {state}")
        lines.append(f"  {note}")
        lines.append(f"  {url}")
    lines.append("")
    lines.append(
        "Pégalas en el diccionario KEYS al inicio de bot.py y reinicia el bot. "
        "Todas tienen plan gratis y el bot funciona sin ellas."
    )
    await update.effective_message.reply_text(truncate("\n".join(lines)))


# --------------------------------------------------------------------------
# GIF y películas (necesitan clave propia y gratis)
# --------------------------------------------------------------------------
async def gif_report(query: str) -> str:
    key = KEYS.get("giphy", "")
    if not key:
        raise CommandError(
            "Para /gif necesito una clave gratis de Giphy.\n"
            "Créala en https://developers.giphy.com/dashboard/ y pégala en "
            "KEYS['giphy'] al inicio de bot.py. (Ver /claves)"
        )
    data = await http_json(
        "https://api.giphy.com/v1/gifs/search",
        {"api_key": key, "q": query, "limit": 1, "rating": "g", "lang": "es"},
    )
    hits = (data.get("data") or []) if isinstance(data, dict) else []
    if not hits:
        raise CommandError(f"No encontré GIFs de «{query}». Prueba con otra palabra.")
    gif = hits[0]
    media = (gif.get("images") or {}).get("fixed_height") or {}
    url = media.get("url") or gif.get("url")
    if not url:
        raise CommandError("Giphy no devolvió el GIF.")
    return html.unescape(gif.get("title") or query), url


async def cmd_gif(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = require_args(context, "/gif <búsqueda>   ej. /gif gato bailando")
    caption, url = await gif_report(query)
    await update.effective_message.reply_animation(animation=url, caption=truncate(caption, 200))


async def movie_report(title: str) -> tuple[str, str | None]:
    key = KEYS.get("omdb", "")
    if not key:
        raise CommandError(
            "Para /pelicula necesito una clave gratis de OMDb.\n"
            "Pídela en https://www.omdbapi.com/apikey.aspx y pégala en "
            "KEYS['omdb'] al inicio de bot.py. (Ver /claves)"
        )
    data = await http_json(
        "https://www.omdbapi.com/", {"apikey": key, "t": title, "plot": "short"}
    )
    if not isinstance(data, dict) or data.get("Response") == "False":
        error = (data or {}).get("Error") if isinstance(data, dict) else None
        raise CommandError(f"No encontré la película «{title}». {error or ''}".strip())
    lines = [
        f"🎬 {data.get('Title')} ({data.get('Year')})",
        f"🏷 {data.get('Genre')}  •  ⏱ {data.get('Runtime')}  •  "
        f"⭐ {data.get('imdbRating')}/10",
        f"🎥 Director: {data.get('Director')}",
        f"👥 {data.get('Actors')}",
        "",
        truncate(data.get("Plot") or "Sin sinopsis.", 700),
        f"\n🔗 https://www.imdb.com/title/{data.get('imdbID')}/",
    ]
    poster = data.get("Poster")
    image = poster if poster and poster != "N/A" else None
    return "\n".join(lines), image


async def cmd_pelicula(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    title = require_args(context, "/pelicula <título>   ej. /pelicula matrix")
    text, image = await movie_report(title)
    if image:
        await update.effective_message.reply_photo(photo=image, caption=truncate(text, 1000))
    else:
        await update.effective_message.reply_text(truncate(text))


# --------------------------------------------------------------------------
# Segunda tanda de APIs (públicas, gratis y en su mayoría sin clave)
# --------------------------------------------------------------------------
async def iss_report() -> str:
    data = await http_json("https://api.wheretheiss.at/v1/satellites/25544")
    if not isinstance(data, dict) or data.get("latitude") is None:
        raise CommandError("No pude localizar la ISS ahora mismo.")
    lat = float(data["latitude"])
    lon = float(data["longitude"])
    visibility = {
        "daylight": "a la luz del día ☀️",
        "eclipsed": "en la sombra de la Tierra 🌑",
    }.get(str(data.get("visibility")), str(data.get("visibility") or "?"))
    return "\n".join(
        [
            "🛰 Estación Espacial Internacional",
            f"📍 Latitud {lat:.3f}  •  Longitud {lon:.3f}",
            f"🚀 Altitud {float(data.get('altitude') or 0):,.0f} km  •  "
            f"⚡ {float(data.get('velocity') or 0):,.0f} km/h",
            f"🌗 Ahora mismo: {visibility}",
            f"🗺 https://www.openstreetmap.org/?mlat={lat:.3f}&mlon={lon:.3f}"
            f"#map=3/{lat:.3f}/{lon:.3f}",
        ]
    )


async def cmd_iss(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(truncate(await iss_report()))


async def art_report(query: str) -> tuple[str, str | None]:
    data = await http_json(
        "https://api.artic.edu/api/v1/artworks/search",
        {
            "q": query,
            "limit": 1,
            "fields": "title,artist_display,date_display,medium_display,image_id,department_title",
        },
    )
    hits = (data.get("data") or []) if isinstance(data, dict) else []
    if not hits:
        raise CommandError(f"No encontré obras de «{query}» en el museo de Chicago.")
    item = hits[0]
    lines = [
        f"🖼 {html.unescape(str(item.get('title') or 'Sin título'))}",
        f"🎨 {html.unescape(str(item.get('artist_display') or 'Autor desconocido'))}",
        f"📅 {item.get('date_display') or '?'}  •  "
        f"🏛 {item.get('department_title') or '?'}",
        f"🧱 {item.get('medium_display') or ''}".strip(),
    ]
    image_id = item.get("image_id")
    image = (
        f"https://www.artic.edu/iiif/2/{image_id}/full/843,/0/default.jpg"
        if image_id
        else None
    )
    return "\n".join(line for line in lines if line), image


async def cmd_arte(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = require_args(context, "/arte <búsqueda>   ej. /arte girasoles")
    text, image = await art_report(query)
    if image:
        await update.effective_message.reply_photo(
            photo=image, caption=truncate(text, 900)
        )
    else:
        await update.effective_message.reply_text(truncate(text))


POEMAS: list[tuple[str, str, tuple[str, ...]]] = [
    (
        "Rima XXI",
        "Gustavo Adolfo Bécquer",
        (
            "¿Qué es poesía?, dices mientras clavas",
            "en mi pupila tu pupila azul.",
            "¡Qué es poesía! ¿Y tú me lo preguntas?",
            "Poesía... eres tú.",
        ),
    ),
    (
        "Rima XXIII",
        "Gustavo Adolfo Bécquer",
        (
            "Por una mirada, un mundo;",
            "por una sonrisa, un cielo;",
            "por un beso... yo no sé",
            "qué te diera por un beso.",
        ),
    ),
    (
        "Rima LIII",
        "Gustavo Adolfo Bécquer",
        (
            "Volverán las oscuras golondrinas",
            "en tu balcón sus nidos a colgar,",
            "y otra vez con el ala a sus cristales",
            "jugando llamarán.",
            "",
            "Pero aquellas que el vuelo refrenaban",
            "tu hermosura y mi dicha a contemplar,",
            "aquellas que aprendieron nuestros nombres...",
            "ésas... ¡no volverán!",
            "",
            "Volverán las tupidas madreselvas",
            "de tu jardín las tapias a escalar,",
            "y otra vez a la tarde aún más hermosas",
            "sus flores se abrirán.",
        ),
    ),
    (
        "Proverbios y cantares XXIX",
        "Antonio Machado",
        (
            "Caminante, son tus huellas",
            "el camino y nada más;",
            "caminante, no hay camino,",
            "se hace camino al andar.",
            "Al andar se hace el camino,",
            "y al volver la vista atrás",
            "se ve la senda que nunca",
            "se ha de volver a pisar.",
            "Caminante no hay camino",
            "sino estelas en la mar.",
        ),
    ),
    (
        "La plaza tiene una torre",
        "Antonio Machado",
        (
            "La plaza tiene una torre,",
            "la torre tiene un balcón,",
            "el balcón tiene una dama,",
            "la dama una blanca flor.",
            "Ha pasado un caballero",
            "—¡quién sabe por qué pasó!—",
            "y se ha llevado la plaza,",
            "con su torre y su balcón,",
            "con su balcón y su dama,",
            "su dama y su blanca flor.",
        ),
    ),
    (
        "Pegasos, lindos pegasos",
        "Antonio Machado",
        (
            "Pegasos, lindos pegasos,",
            "caballitos de madera.",
            "Yo conocí siendo niño",
            "la alegría de dar vueltas",
            "sobre un corcel colorado",
            "en una noche de fiesta.",
            "En el aire polvoriento",
            "chispeaban las candelas,",
            "y la noche azul ardía",
            "toda sembrada de estrellas.",
            "¡Alegrías infantiles",
            "que cuestan una moneda de cobre,",
            "lindos pegasos,",
            "caballitos de madera!",
        ),
    ),
    (
        "Canción del pirata (fragmento)",
        "José de Espronceda",
        (
            "Con diez cañones por banda,",
            "viento en popa a toda vela,",
            "no corta el mar, sino vuela",
            "un velero bergantín;",
            "bajel pirata que llaman,",
            "por su bravura, el Temido,",
            "en todo mar conocido",
            "del uno al otro confín.",
            "",
            "La luna en el mar riela,",
            "en la lona gime el viento,",
            "y alza en blando movimiento",
            "olas de plata y azul;",
            "y va el capitán pirata,",
            "cantando alegre en la popa,",
            "Asia a un lado, al otro Europa,",
            "y allá a su frente Estambul.",
        ),
    ),
    (
        "Un soneto me manda hacer Violante",
        "Lope de Vega",
        (
            "Un soneto me manda hacer Violante,",
            "que en mi vida me he visto en tanto aprieto;",
            "catorce versos dicen que es soneto;",
            "burla burlando van los tres delante.",
            "Yo pensé que no hallara consonante",
            "y estoy a la mitad de otro cuarteto;",
            "mas si me veo en el primer terceto,",
            "no hay cosa en los cuartetos que me espante.",
            "Por el primer terceto voy entrando,",
            "y aún parece que entré con pie derecho,",
            "pues fin con este verso le voy dando.",
            "Ya estoy en el segundo, y aún sospecho",
            "que voy los trece versos acabando;",
            "contad si son catorce, y está hecho.",
        ),
    ),
    (
        "Hombres necios que acusáis",
        "Sor Juana Inés de la Cruz",
        (
            "Hombres necios que acusáis",
            "a la mujer sin razón,",
            "sin ver que sois la ocasión",
            "de lo mismo que culpáis;",
            "",
            "si con ansia sin igual",
            "solicitáis su desdén,",
            "¿por qué queréis que obren bien",
            "si las incitáis al mal?",
        ),
    ),
    (
        "Amor constante más allá de la muerte",
        "Francisco de Quevedo",
        (
            "Cerrar podrá mis ojos la postrera",
            "sombra que me llevare el blanco día,",
            "y podrá desatar esta alma mía",
            "hora a su afán ansioso lisonjera;",
            "mas no, de esotra parte, en la ribera,",
            "dejará la memoria, en donde ardía:",
            "nadar sabe mi llama la agua fría,",
            "y perder el respeto a ley severa.",
            "Alma a quien todo un dios prisión ha sido,",
            "venas que humor a tanto fuego han dado,",
            "médulas que han gloriosamente ardido,",
            "su cuerpo dejará, no su cuidado;",
            "serán ceniza, mas tendrá sentido;",
            "polvo serán, mas polvo enamorado.",
        ),
    ),
    (
        "Versos sencillos I",
        "José Martí",
        (
            "Yo soy un hombre sincero",
            "de donde crece la palma,",
            "y antes de morirme quiero",
            "echar mis versos del alma.",
            "",
            "Yo vengo de todas partes,",
            "y hacia todas partes voy:",
            "arte soy entre las artes,",
            "en los montes, monte soy.",
            "",
            "Yo sé los nombres extraños",
            "de las yerbas y las flores,",
            "y de mortales engaños,",
            "y de sublimes dolores.",
        ),
    ),
    (
        "Sonatina (fragmento)",
        "Rubén Darío",
        (
            "La princesa está triste... ¿Qué tendrá la princesa?",
            "Los suspiros se escapan de su boca de fresa,",
            "que ha perdido la risa, que ha perdido el color.",
            "La princesa está pálida en su silla de oro,",
            "está mudo el teclado de su clave sonoro;",
            "y en un vaso, olvidada, se desmaya una flor.",
        ),
    ),
    (
        "Romance sonámbulo (fragmento)",
        "Federico García Lorca",
        (
            "Verde que te quiero verde.",
            "Verde viento. Verdes ramas.",
            "El barco sobre la mar",
            "y el caballo en la montaña.",
            "",
            "Con la sombra en la cintura",
            "ella sueña en su baranda,",
            "verde carne, pelo verde,",
            "con ojos de fría plata.",
        ),
    ),
    (
        "Negra sombra (trad. de Juan Ramón Jiménez)",
        "Rosalía de Castro",
        (
            "Cuando pienso que te fuiste,",
            "negra sombra que me asombras,",
            "al pie de mi cabecera,",
            "tornas haciéndome mofa.",
            "Si imagino que te has ido,",
            "en el mismo sol te asomas,",
            "y eres la estrella que brilla",
            "y eres el viento que sopla.",
            "Si cantan, tú eres quien canta;",
            "si lloran, tú eres quien llora;",
            "y eres murmullo del río",
            "y eres la noche y la aurora.",
            "En todo estás y eres todo",
            "para mí, en mí misma moras,",
            "ni me abandonarás nunca,",
            "sombra que siempre me asombras.",
        ),
    ),
    (
        "Ándeme yo caliente (fragmento)",
        "Luis de Góngora",
        (
            "Ándeme yo caliente",
            "y ríase la gente.",
            "Traten otros del gobierno",
            "del mundo y sus monarquías,",
            "mientras gobiernan mis días",
            "mantequillas y pan tierno,",
            "y las mañanas de invierno",
            "naranjada y aguardiente,",
            "y ríase la gente.",
        ),
    ),
    (
        "Elegía a Ramón Sijé (fragmento)",
        "Miguel Hernández",
        (
            "Yo quiero ser llorando el hortelano",
            "de la tierra que ocupas y estercolas,",
            "compañero del alma, tan temprano.",
            "",
            "Alimentando lluvias, caracolas",
            "y órganos mi dolor sin instrumento,",
            "a las desalentadas amapolas",
            "",
            "daré tu corazón por alimento.",
            "Tanto dolor se agrupa en mi costado,",
            "que por doler me duele hasta el aliento.",
            "",
            "Un manotazo duro, un golpe helado,",
            "un hachazo invisible y homicida,",
            "un empujón brutal te ha derribado.",
            "",
            "No hay extensión más grande que mi herida,",
            "lloro mi desventura y sus conjuntos",
            "y siento más tu muerte que mi vida.",
        ),
    ),
    (
        "Nocturno III, «Una noche» (fragmento)",
        "José Asunción Silva",
        (
            "Una noche,",
            "una noche toda llena de perfumes, de murmullos y de música de alas,",
            "una noche",
            "en que ardían en la sombra nupcial y húmeda las luciérnagas fantásticas,",
            "a mi lado, lentamente, contra mí ceñida, toda,",
            "muda y pálida",
            "como si un presentimiento de amarguras infinitas",
            "hasta el fondo más secreto de tus fibras te agitara,",
            "por la senda que atraviesa la llanura florecida",
            "caminabas,",
            "y la luna llena",
            "por los cielos azulosos, infinitos y profundos esparcía su luz blanca,",
            "y tu sombra,",
            "fina y lánguida,",
            "y mi sombra,",
            "por los rayos de la luna proyectada,",
            "sobre las arenas tristes",
            "de la senda se juntaban.",
            "Y eran una,",
            "y eran una,",
            "¡y eran una sola sombra larga!",
            "¡y eran una sola sombra larga!",
            "¡y eran una sola sombra larga!",
        ),
    ),
    (
        "Los heraldos negros",
        "César Vallejo",
        (
            "Hay golpes en la vida, tan fuertes... ¡Yo no sé!",
            "Golpes como del odio de Dios; como si ante ellos,",
            "la resaca de todo lo sufrido",
            "se empozara en el alma... ¡Yo no sé!",
            "",
            "Son pocos; pero son... Abren zanjas oscuras",
            "en el rostro más fiero y en el lomo más fuerte.",
            "Serán tal vez los potros de bárbaros atilas;",
            "o los heraldos negros que nos manda la Muerte.",
            "",
            "Son las caídas hondas de los Cristos del alma",
            "de alguna fe adorable que el Destino blasfema.",
            "Esos golpes sangrientos son las crepitaciones",
            "de algún pan que en la puerta del horno se nos quema.",
            "",
            "Y el hombre... Pobre... ¡pobre! Vuelve los ojos, como",
            "cuando por sobre el hombro nos llama una palmada;",
            "vuelve los ojos locos, y todo lo vivido",
            "se empoza, como charco de culpa, en la mirada.",
            "",
            "Hay golpes en la vida, tan fuertes... ¡Yo no sé!",
        ),
    ),
]


def _poem_fold(text: str) -> str:
    return text.lower().translate(
        str.maketrans("áéíóúüàèìòùñç", "aeiouuaeiounc")
    )


# --------------------------------------------------------------------------
# Poemas de la web: se rastrean varias páginas de poesía (en inglés, francés y
# español) y todo lo que no venga ya en español se traduce con Google.
# --------------------------------------------------------------------------
POEMA_MAX = 2400
TRADUCTOR_URL = "https://translate.googleapis.com/translate_a/single"
POETRYDB_URL = "https://poetrydb.org"
POEMHUNTER_URL = "https://www.poemhunter.com"
ALMA_URL = "https://www.poemas-del-alma.com"
FRANCESA_URL = "https://www.poesie-francaise.fr"

IDIOMAS = {
    "en": "inglés",
    "fr": "francés",
    "es": "español",
    "de": "alemán",
    "it": "italiano",
    "pt": "portugués",
    "nl": "neerlandés",
    "ru": "ruso",
    "la": "latín",
    "ca": "catalán",
    "gl": "gallego",
}

# Solo autores de dominio público en las páginas en español y francés.
ALMA_AUTORES = {
    "gustavo-adolfo-becquer": "Gustavo Adolfo Bécquer",
    "antonio-machado": "Antonio Machado",
    "francisco-de-quevedo": "Francisco de Quevedo",
    "luis-de-gongora": "Luis de Góngora",
    "lope-de-vega": "Lope de Vega",
    "garcilaso-de-la-vega": "Garcilaso de la Vega",
    "miguel-de-unamuno": "Miguel de Unamuno",
    "ruben-dario": "Rubén Darío",
    "sor-juana-ines-de-la-cruz": "Sor Juana Inés de la Cruz",
    "jose-marti": "José Martí",
    "juan-ramon-jimenez": "Juan Ramón Jiménez",
}

FRANCESA_AUTORES = {
    "victor-hugo": "Victor Hugo",
    "charles-baudelaire": "Charles Baudelaire",
    "paul-verlaine": "Paul Verlaine",
    "arthur-rimbaud": "Arthur Rimbaud",
    "alfred-de-musset": "Alfred de Musset",
    "alphonse-de-lamartine": "Alphonse de Lamartine",
    "theophile-gautier": "Théophile Gautier",
}


def _poem_clean(raw: str) -> str:
    """Texto de poema desde HTML: conserva los saltos de línea, quita etiquetas."""
    clean = re.sub(r"<br\s*/?>", "\n", raw or "", flags=re.I)
    clean = re.sub(r"</p\s*>", "\n", clean, flags=re.I)
    clean = html.unescape(re.sub(r"<[^>]+>", "", clean))
    clean = clean.replace("\r\n", "\n").replace("\r", "\n")
    lines: list[str] = []
    for line in clean.split("\n"):
        line = line.strip()
        if not line and (not lines or not lines[-1]):
            continue
        lines.append(line)
    return "\n".join(lines).strip()


def _chunk_text(text: str, limit: int = 1600) -> list[str]:
    """Parte un texto en trozos que quepan en una llamada al traductor."""
    chunks: list[str] = []
    current = ""
    for line in text.splitlines(keepends=True):
        while len(line) > limit:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(line[:limit])
            line = line[limit:]
        if len(current) + len(line) > limit and current:
            chunks.append(current)
            current = ""
        current += line
    if current:
        chunks.append(current)
    return chunks or [text]


async def traducir_largo(
    text: str, source: str = "auto", target: str = "es"
) -> tuple[str, str]:
    """Traduce textos largos por bloques (Google). Devuelve (texto, idioma)."""
    piezas: list[str] = []
    detected = source
    for chunk in _chunk_text(text):
        data = await http_json(
            TRADUCTOR_URL,
            {"client": "gtx", "sl": source, "tl": target, "dt": "t", "q": chunk},
        )
        if not isinstance(data, list) or not data or not isinstance(data[0], list):
            raise CommandError("El traductor no devolvió nada.")
        piece = "".join(
            str(part[0]) for part in data[0] if isinstance(part, list) and part
        )
        if chunk.endswith("\n") and piece and not piece.endswith("\n"):
            piece += "\n"
        piezas.append(piece)
        if source == "auto" and len(data) > 2 and isinstance(data[2], str):
            detected = data[2]
    translated = "".join(piezas).strip()
    if not translated:
        raise CommandError("El traductor devolvió un poema vacío.")
    return translated, detected


async def _poema_poetrydb(autor: str | None = None) -> dict:
    url = (
        f"{POETRYDB_URL}/author/{quote(autor)}" if autor else f"{POETRYDB_URL}/random/1"
    )
    data = await http_json(url)
    poemas = [
        item
        for item in (data if isinstance(data, list) else [])
        if isinstance(item, dict) and item.get("lines")
    ]
    if not poemas:
        raise CommandError(f"PoetryDB no tiene poemas de «{autor}».")
    cortos = [
        item
        for item in poemas
        if 60 <= sum(len(str(line)) + 1 for line in item["lines"]) <= 3500
    ]
    if cortos:
        poemas = cortos
    item = random.choice(poemas)
    return {
        "title": strip_html(str(item.get("title") or "Sin título")),
        "author": strip_html(str(item.get("author") or "Anónimo")),
        "text": "\n".join(str(line) for line in item.get("lines") or []).strip(),
        "lang": "en",
        "source": "PoetryDB",
    }


async def _poema_poemhunter() -> dict:
    index = await http_text(f"{POEMHUNTER_URL}/poem/random/")
    links = sorted(set(re.findall(r'href="(/poem/[a-z0-9-]+/)"', index)))
    if not links:
        raise CommandError("PoemHunter no me dio enlaces de poemas.")
    page = await http_text(POEMHUNTER_URL + random.choice(links))
    for blob in re.findall(
        r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', page, re.S
    ):
        try:
            data = json.loads(blob)
        except ValueError:
            continue
        items = data.get("@graph") if isinstance(data, dict) else None
        if not isinstance(items, list):
            items = [data]
        for item in items:
            if not isinstance(item, dict):
                continue
            body = _poem_clean(str(item.get("text") or ""))
            title = strip_html(str(item.get("name") or ""))
            if body and title:
                author = (item.get("author") or {}).get("name") or "Anónimo"
                lang = str(item.get("inLanguage") or "en")[:2]
                return {
                    "title": title,
                    "author": strip_html(str(author)),
                    "text": body,
                    "lang": lang,
                    "source": "poemhunter.com",
                }
    raise CommandError("No pude leer el poema en PoemHunter.")


async def _poema_alma(slug: str | None = None) -> dict:
    slug = slug or random.choice(list(ALMA_AUTORES))
    index = await http_text(f"{ALMA_URL}/{slug}.htm")
    links = sorted(
        {
            link
            for link in re.findall(r'href="([a-z0-9][a-z0-9-]*\.htm)"', index)
            if link[:-4] != slug
        }
    )
    if not links:
        raise CommandError("Poemas del Alma no me dio enlaces de poemas.")
    page = await http_text(f"{ALMA_URL}/{random.choice(links)}")
    body = re.search(r'id="contentfont">\s*(<p>.*?</p>)', page, re.S)
    title = re.search(r"<h1[^>]*>(.*?)</h1>", page, re.S)
    text = _poem_clean(body.group(1)) if body else ""
    if not text:
        raise CommandError("No pude leer el poema en Poemas del Alma.")
    return {
        "title": strip_html(title.group(1)) if title else "Sin título",
        "author": ALMA_AUTORES.get(slug, "Anónimo"),
        "text": text,
        "lang": "es",
        "source": "poemas-del-alma.com",
    }


async def _poema_frances(slug: str | None = None) -> dict:
    slug = slug or random.choice(list(FRANCESA_AUTORES))
    index = await http_text(f"{FRANCESA_URL}/poemes-{slug}/")
    links = sorted(
        set(
            re.findall(
                rf'href="({FRANCESA_URL}/{slug}/poeme-[^"]+\.php)"', index
            )
        )
    )
    if not links:
        raise CommandError("Poésie Française no me dio enlaces de poemas.")
    page = await http_text(random.choice(links))
    article = re.search(r"<article[^>]*>(.*?)</article>", page, re.S)
    block = article.group(1) if article else page
    title = re.search(r"<h2[^>]*>(.*?)</h2>", block, re.S)
    author = re.search(r"<h3[^>]*>(.*?)</h3>", block, re.S)
    body = re.search(r"<p[^>]*>(.*?)</p>", block, re.S)
    text = _poem_clean(body.group(1)) if body else ""
    if not text:
        raise CommandError("No pude leer el poema en Poésie Française.")
    title_text = strip_html(title.group(1)).replace("Titre :", "").strip()
    author_text = strip_html(author.group(1)).replace("Poète :", "").strip()
    author_text = re.sub(r"\s*\(\d{3,4}-\d{3,4}\)\s*$", "", author_text).strip()
    return {
        "title": title_text or "Sin título",
        "author": author_text or FRANCESA_AUTORES.get(slug, "Anónimo"),
        "text": text,
        "lang": "fr",
        "source": "poesie-francaise.fr",
    }


async def _poema_web() -> dict:
    fuentes = [_poema_poetrydb, _poema_poemhunter, _poema_alma, _poema_frances]
    random.shuffle(fuentes)
    for fuente in fuentes:
        try:
            return await fuente()
        except (CommandError, ValueError, OSError):
            continue
    raise CommandError("No pude traer ningún poema de la web. Prueba otra vez.")


async def _poema_de_autor(autor: str) -> dict:
    wanted = fold(autor)
    locales = [
        poem
        for poem in POEMAS
        if wanted in fold(poem[0]) or wanted in fold(poem[1])
    ]
    if locales:
        title, poet, lines = random.choice(locales)
        return {
            "title": title,
            "author": poet,
            "text": "\n".join(lines),
            "lang": "es",
            "source": "repertorio del bot",
        }
    for slug, name in ALMA_AUTORES.items():
        if wanted in fold(name):
            return await _poema_alma(slug)
    for slug, name in FRANCESA_AUTORES.items():
        if wanted in fold(name):
            return await _poema_frances(slug)
    try:
        return await _poema_poetrydb(autor)
    except (CommandError, ValueError, OSError) as exc:
        raise CommandError(
            f"No encontré poemas de «{autor}».\n"
            "Prueba con: Dickinson, Whitman, Poe, Blake, Keats, Baudelaire, "
            "Verlaine, Bécquer, Machado, Quevedo, Góngora, Rubén Darío..."
        ) from exc


async def poem_parts(author: str | None) -> tuple[str, str, str, str]:
    """Título, poeta, nota de origen y texto del poema, listos para publicar."""
    try:
        poema = await (_poema_de_autor(author) if author else _poema_web())
    except (CommandError, ValueError, OSError):
        if author:
            raise
        title, poet, lines = random.choice(POEMAS)
        return (
            title,
            poet,
            "📚 repertorio local (la web no respondió)",
            "\n".join(lines),
        )
    titulo = poema["title"]
    texto = poema["text"]
    idioma = poema["lang"]
    origen = poema["source"]
    if len(texto) > POEMA_MAX:
        texto = texto[:POEMA_MAX].rstrip() + "…"
    if idioma == "es":
        nota = f"🇪🇸 en español · {origen}"
    else:
        try:
            traducido, detectado = await traducir_largo(texto)
            texto = traducido
            if detectado and detectado != "auto":
                idioma = detectado
            nota = f"🌐 traducido del {IDIOMAS.get(idioma, idioma)} · {origen}"
        except (CommandError, ValueError, OSError):
            nota = f"🌐 en {IDIOMAS.get(idioma, idioma)}, sin traducir · {origen}"
        else:
            try:
                titulo = (await traducir_largo(poema["title"]))[0] or titulo
            except (CommandError, ValueError, OSError):
                pass
    return titulo, poema["author"], nota, texto


async def cmd_poema(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    author = " ".join(context.args).strip() if context.args else None
    titulo, poeta, nota, texto = await poem_parts(author)
    await update.effective_message.reply_text(
        truncate(
            await publish_report(titulo, f"{texto}\n\n{nota}", author_name=poeta)
        )
    )


async def advice_report() -> str:
    data = await http_json(
        "https://api.adviceslip.com/advice", {"t": int(time.time())}
    )
    slip = (data.get("slip") or {}) if isinstance(data, dict) else {}
    advice = slip.get("advice")
    if not advice:
        raise CommandError("No pude sacar un consejo. Prueba otra vez.")
    lines = ["💡 Consejo del día", "", f"🇬🇧 {advice}"]
    try:
        spanish = await translate(advice, "en", "es")
    except (CommandError, HTTPError, URLError, ValueError):
        spanish = ""
    if spanish and spanish.strip().lower() != advice.strip().lower():
        lines += ["", f"🇪🇸 {spanish}"]
    return "\n".join(lines)


async def cmd_consejo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(truncate(await advice_report()))


async def name_report(name: str) -> str:
    age, gender, nation = await asyncio.gather(
        http_json("https://api.agify.io/", {"name": name}),
        http_json("https://api.genderize.io/", {"name": name}),
        http_json("https://api.nationalize.io/", {"name": name}),
        return_exceptions=True,
    )
    lines = [f"🧑 Analizando el nombre «{name}»", ""]
    if isinstance(age, dict) and age.get("age"):
        count = age.get("count") or 0
        lines.append(f"🎂 Edad media: {age.get('age')} años ({count:,} personas)")
    if isinstance(gender, dict) and gender.get("gender"):
        percent = float(gender.get("probability") or 0) * 100
        label = "hombre" if gender.get("gender") == "male" else "mujer"
        lines.append(f"🚻 Probablemente {label} ({percent:.0f}%)")
    countries = (nation.get("country") or []) if isinstance(nation, dict) else []
    if countries:
        parts = []
        for item in countries[:3]:
            percent = float(item.get("probability") or 0) * 100
            parts.append(f"{item.get('country_id')} ({percent:.0f}%)")
        lines.append("🌍 Países probables: " + ", ".join(parts))
    if len(lines) <= 3:
        raise CommandError("No hay suficientes datos para ese nombre. Prueba con otro.")
    lines += ["", "📊 Datos de agify.io, genderize.io y nationalize.io"]
    return "\n".join(lines)


async def cmd_nombre(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    name = require_args(context, "/nombre <nombre>   ej. /nombre andres")
    await update.effective_message.reply_text(truncate(await name_report(name)))


async def holidays_report(country: str, year: int | None) -> str:
    code = country.strip().upper()
    if not re.fullmatch(r"[A-Z]{2}", code):
        raise CommandError(
            "Dime el país con su código de dos letras: CO, MX, AR, CL, ES, PE…"
        )
    year = year or time.gmtime().tm_year
    if not 1990 <= year <= 2100:
        raise CommandError("El año debe estar entre 1990 y 2100.")
    data = await http_json(
        f"https://date.nager.at/api/v3/PublicHolidays/{year}/{code}"
    )
    if not isinstance(data, list) or not data:
        raise CommandError(f"No hay feriados para «{code}» en {year}.")
    lines = [f"📅 Feriados de {code} en {year}", ""]
    for item in data[:15]:
        lines.append(
            f"• {item.get('date')} — {item.get('localName') or item.get('name')}"
        )
    if len(data) > 15:
        lines.append(f"… y {len(data) - 15} más")
    return "\n".join(lines)


async def cmd_feriados(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    args = context.args or []
    if not args:
        raise CommandError("/feriados <código país> [año]   ej. /feriados CO 2027")
    year = None
    if len(args) > 1:
        try:
            year = int(args[1])
        except ValueError:
            raise CommandError("El año debe ser un número, ej. /feriados CO 2027")
    await update.effective_message.reply_text(
        truncate(await holidays_report(args[0], year))
    )


async def brewery_report(query: str) -> str:
    data = await http_json(
        "https://api.openbrewerydb.org/v1/breweries",
        {"by_name": query, "per_page": 3},
    )
    if not isinstance(data, list) or not data:
        raise CommandError(f"No encontré cervecerías que se llamen «{query}».")
    lines = [f"🍺 Cervecerías: {query}", ""]
    for item in data:
        place = ", ".join(
            str(x)
            for x in [item.get("city"), item.get("state_province"), item.get("country")]
            if x
        )
        lines.append(f"• {item.get('name')} ({item.get('brewery_type') or 'tipo ?'})")
        if place:
            lines.append(f"  📍 {place}")
        if item.get("website_url"):
            lines.append(f"  🔗 {item.get('website_url')}")
    return "\n".join(lines)


async def cmd_cerveza(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = require_args(context, "/cerveza <nombre>   ej. /cerveza heineken")
    await update.effective_message.reply_text(truncate(await brewery_report(query)))


async def product_report(code: str) -> tuple[str, str | None]:
    if not re.fullmatch(r"\d{6,14}", code):
        raise CommandError("Mándame un código de barras numérico (6 a 14 dígitos).")
    data = await http_json(
        f"https://world.openfoodfacts.org/api/v2/product/{code}.json",
        {
            "fields": "product_name,brands,quantity,nutriscore_grade,nova_group,"
            "ingredients_text,image_url"
        },
    )
    product = data.get("product") if isinstance(data, dict) else None
    if not product:
        raise CommandError(f"No encontré el producto con código {code}.")
    lines = [
        f"🛒 {product.get('product_name') or 'Producto sin nombre'}",
        f"🏷 {product.get('brands') or '?'}  •  ⚖️ {product.get('quantity') or '?'}",
        f"🥗 Nutri-Score: {str(product.get('nutriscore_grade') or '?').upper()}  •  "
        f"🏭 NOVA: {product.get('nova_group') or '?'}",
    ]
    ingredients = strip_html(product.get("ingredients_text") or "")
    if ingredients:
        lines += ["", truncate(ingredients, 600)]
    image = product.get("image_url") or None
    return "\n".join(lines), image


async def cmd_producto(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    code = require_args(context, "/producto <código de barras>   ej. /producto 3017624010701")
    text, image = await product_report(code.strip())
    if image:
        await update.effective_message.reply_photo(
            photo=image, caption=truncate(text, 900)
        )
    else:
        await update.effective_message.reply_text(truncate(text))


async def musicbrainz_json(params: dict) -> object:
    """MusicBrainz responde 503 cuando anda saturado: se reintenta con espera."""
    for intento in range(3):
        try:
            return await http_json(
                "https://musicbrainz.org/ws/2/artist/", params, ua=BOT_UA
            )
        except HTTPError as exc:
            if getattr(exc, "code", None) not in (429, 503):
                raise
            if intento == 2:
                raise CommandError(
                    "MusicBrainz está saturado ahora mismo. Prueba otra vez en un minuto."
                ) from exc
            await asyncio.sleep(2 + intento)
    return {}


async def music_report(query: str) -> str:
    data = await musicbrainz_json(
        {"query": f"artist:{query}", "fmt": "json", "limit": 1}
    )
    artists = (data.get("artists") or []) if isinstance(data, dict) else []
    if not artists:
        raise CommandError(f"No encontré al artista «{query}» en MusicBrainz.")
    artist = artists[0]
    span = artist.get("life-span") or {}
    lines = [f"🎵 {artist.get('name')}"]
    if artist.get("type"):
        lines.append(f"🎤 Tipo: {artist.get('type')}")
    if artist.get("country"):
        lines.append(f"🌍 País: {artist.get('country')}")
    if span.get("begin") or span.get("end"):
        lines.append(f"📅 {span.get('begin') or '?'} → {span.get('end') or 'hoy'}")
    if artist.get("disambiguation"):
        lines.append(f"📝 {artist.get('disambiguation')}")
    tags = [t.get("name") for t in (artist.get("tags") or []) if t.get("name")]
    if tags:
        lines.append("🏷 " + ", ".join(str(tag) for tag in tags[:5]))
    lines.append(f"🔗 https://musicbrainz.org/artist/{artist.get('id')}")
    return "\n".join(lines)


async def cmd_musica(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = require_args(context, "/musica <artista>   ej. /musica bad bunny")
    await update.effective_message.reply_text(truncate(await music_report(query)))


async def cmd_letra(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    raw = require_args(
        context, "/letra <artista> - <canción>   ej. /letra shakira - la bicicleta"
    )
    if " - " in raw:
        artist, _, title = raw.partition(" - ")
    elif "|" in raw:
        artist, _, title = raw.partition("|")
    else:
        raise CommandError(
            "Separa el artista y la canción con « - », ej. /letra shakira - la bicicleta"
        )
    artist, title = artist.strip(), title.strip()
    if not artist or not title:
        raise CommandError("Me faltó el artista o la canción.")
    message = update.effective_message
    status = await message.reply_text("🎤 Buscando la letra…")
    try:
        info = await song_metadata(artist, title)
        info.setdefault("artist", artist)
        info["artist"] = info.get("artist") or artist
        info["title"] = info.get("title") or title
        found = await send_lyrics(message, info)
    finally:
        try:
            await status.delete()
        except TelegramError:
            pass
    if not found:
        raise CommandError(
            f"No encontré la letra de «{title}» de {artist}. "
            "Prueba con el nombre exacto, ej. /letra coldplay - yellow"
        )


async def color_report(value: str) -> str:
    hex_value = value.strip().lstrip("#")
    if not re.fullmatch(r"[0-9a-fA-F]{3,8}", hex_value):
        raise CommandError("Mándame un color en hexadecimal, ej. /color 24b1e0")
    data = await http_json("https://www.thecolorapi.com/id", {"hex": hex_value})
    if not isinstance(data, dict) or not data.get("hex"):
        raise CommandError("No pude leer ese color.")
    name = (data.get("name") or {}).get("value") or "?"
    rgb = data.get("rgb") or {}
    hsl = data.get("hsl") or {}
    cmyk = data.get("cmyk") or {}
    return "\n".join(
        [
            f"🎨 {name}",
            f"Hex: {(data.get('hex') or {}).get('value')}",
            f"RGB: {rgb.get('r')}, {rgb.get('g')}, {rgb.get('b')}",
            f"HSL: {hsl.get('h')}°, {hsl.get('s')}%, {hsl.get('l')}%",
            f"CMYK: {cmyk.get('c')}, {cmyk.get('m')}, {cmyk.get('y')}, {cmyk.get('k')}",
            f"🔗 https://www.thecolorapi.com/id?hex={hex_value}",
        ]
    )


async def cmd_color(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    value = require_args(context, "/color <hex>   ej. /color 24b1e0")
    await update.effective_message.reply_text(truncate(await color_report(value)))


async def bored_report() -> str:
    data = await http_json("https://bored-api.appbrewery.com/random")
    if not isinstance(data, dict) or not data.get("activity"):
        raise CommandError("No encontré nada que hacer. Irónico.")
    lines = [
        f"🎲 {data.get('activity')}",
        f"🏷 Tipo: {data.get('type') or '?'}  •  👥 Participantes: "
        f"{data.get('participants') or '?'}",
    ]
    if data.get("price") not in (None, ""):
        lines.append(
            f"💸 Precio: {data.get('price')}/5  •  💪 Esfuerzo: "
            f"{data.get('accessibility')}/5"
        )
    if data.get("duration"):
        lines.append(f"⏱ Duración: {data.get('duration')} {data.get('duration_unit') or ''}".strip())
    return "\n".join(lines) + "\n\n(La idea llega en inglés, pero se entiende.)"


async def cmd_aburrido(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(truncate(await bored_report()))


async def cmd_zorro(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    data = await http_json("https://randomfox.ca/floof/")
    url = data.get("image") if isinstance(data, dict) else None
    if not url:
        raise CommandError("El zorro se escondió. Prueba otra vez.")
    await update.effective_message.reply_photo(photo=url, caption="🦊 Un zorro")


async def fact_report() -> str:
    data = await http_json(
        "https://uselessfacts.jsph.pl/api/v2/facts/random", {"language": "es"}
    )
    text = data.get("text") if isinstance(data, dict) else None
    if not text:
        raise CommandError("No encontré ningún dato. Increíble.")
    lines = ["🤓 Dato curioso", "", text]
    if data.get("source"):
        lines += ["", f"Fuente: {data.get('source')}"]
    return "\n".join(lines) + "\n\n(El dato llega en inglés.)"


async def cmd_dato(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(truncate(await fact_report()))


async def tcg_image(base: object) -> bytes | None:
    """Descarga la imagen de la carta (TCGdex da la URL sin extensión)."""
    if not isinstance(base, str) or not base:
        return None
    candidates = [base] if re.search(r"\.(png|jpe?g|webp)$", base, re.I) else [
        base + "/high.png",
        base + "/low.png",
    ]
    for url in candidates:
        blob = await asyncio.to_thread(_download_media, url)
        if blob:
            return blob
    return None


async def tcg_report(query: str) -> tuple[str, bytes | None]:
    cards = await http_json(
        "https://api.tcgdex.net/v2/es/cards?name="
        f"{quote(query)}&pagination:itemsPerPage=6"
    )
    if not isinstance(cards, list) or not cards:
        raise CommandError(f"No encontré cartas Pokémon de «{query}».")
    ids = [
        str(card.get("id")) for card in cards if isinstance(card, dict) and card.get("id")
    ][:6]
    details = await asyncio.gather(
        *(http_json(f"https://api.tcgdex.net/v2/es/cards/{card_id}") for card_id in ids),
        return_exceptions=True,
    )
    found = [detail for detail in details if isinstance(detail, dict)]
    if not found:
        raise CommandError(f"No pude leer los datos de «{query}» en TCGdex.")
    # Las expansiones nuevas a veces no tienen imagen en español: uso la primera que sí.
    info = next((detail for detail in found if detail.get("image")), found[0])
    lines = [f"🃏 {info.get('name') or query}"]
    if info.get("category"):
        lines.append(
            f"🏷 {info.get('category')}  •  ⭐ {info.get('rarity') or '?'}"
        )
    if info.get("illustrator"):
        lines.append(f"✏️ Ilustra: {info.get('illustrator')}")
    if info.get("hp"):
        lines.append(f"❤️ HP: {info.get('hp')}")
    types = info.get("types") or []
    if types:
        lines.append("⚡ Tipo: " + ", ".join(str(t) for t in types))
    if info.get("description"):
        lines += ["", truncate(str(info.get("description")), 600)]
    image = await tcg_image(info.get("image"))
    return "\n".join(lines), image


async def cmd_tcg(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = require_args(context, "/tcg <carta>   ej. /tcg pikachu")
    report, image = await cached(
        f"tcg:{fold(query)}", 3600, lambda: tcg_report(query)
    )
    message = update.effective_message
    if image:
        try:
            await message.reply_photo(photo=image, caption=truncate(report, 1000))
            return
        except TelegramError:
            pass
    await message.reply_text(truncate(report))


async def f1_report() -> str:
    data = await http_json("https://api.jolpi.ca/ergast/f1/current/last/results.json")
    races = (
        (((data.get("MRData") or {}).get("RaceTable") or {}).get("Races") or [])
        if isinstance(data, dict)
        else []
    )
    if not races:
        raise CommandError("No hay resultados de F1 disponibles ahora.")
    race = races[0]
    results = race.get("Results") or []
    lines = [
        f"🏎 F1 {race.get('season')} · Ronda {race.get('round')}",
        f"🏁 {race.get('raceName')} — {race.get('date')}",
        "",
    ]
    for item in results[:5]:
        driver = item.get("Driver") or {}
        team = (item.get("Constructor") or {}).get("name") or "?"
        name = f"{driver.get('givenName') or ''} {driver.get('familyName') or ''}".strip()
        time_value = (item.get("Time") or {}).get("time") or item.get("status") or ""
        lines.append(f"{item.get('position')}. {name} ({team}) — {time_value}")
    return "\n".join(lines)


async def cmd_f1(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(truncate(await f1_report()))


async def sea_report(city: str) -> str:
    place = await geocode(city)
    data = await http_json(
        "https://marine-api.open-meteo.com/v1/marine",
        {
            "latitude": place["latitude"],
            "longitude": place["longitude"],
            "daily": "wave_height_max,wave_period_max,wave_direction_dominant",
            "timezone": "auto",
            "forecast_days": 3,
        },
    )
    daily = (data.get("daily") or {}) if isinstance(data, dict) else {}
    dates = daily.get("time") or []
    if not dates:
        raise CommandError(
            "No hay datos marinos para ese lugar (quizá está tierra adentro)."
        )
    heights = daily.get("wave_height_max") or []
    periods = daily.get("wave_period_max") or []
    directions = daily.get("wave_direction_dominant") or []
    lines = [f"🌊 Mar en {place.get('name') or city}", ""]
    for index, day in enumerate(dates[:3]):
        height = heights[index] if index < len(heights) else "?"
        period = periods[index] if index < len(periods) else "?"
        direction = directions[index] if index < len(directions) else "?"
        lines.append(
            f"• {day}: olas de {height} m, periodo {period} s, dirección {direction}°"
        )
    return "\n".join(lines)


async def cmd_mar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    city = require_args(context, "/mar <ciudad>   ej. /mar cartagena")
    await update.effective_message.reply_text(truncate(await sea_report(city)))


HTTP_STATUS_TEXT = {
    100: "Continuar",
    200: "OK",
    201: "Creado",
    204: "Sin contenido",
    301: "Movido permanentemente",
    302: "Encontrado",
    304: "No modificado",
    400: "Petición incorrecta",
    401: "No autorizado",
    403: "Prohibido",
    404: "No encontrado",
    405: "Método no permitido",
    409: "Conflicto",
    418: "Soy una tetera",
    422: "Entidad no procesable",
    429: "Demasiadas peticiones",
    500: "Error interno del servidor",
    501: "No implementado",
    502: "Puerta de enlace incorrecta",
    503: "Servicio no disponible",
    504: "Tiempo de espera agotado",
}


async def cmd_http(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    raw = require_args(context, "/http <código>   ej. /http 404")
    try:
        code = int(raw)
    except ValueError:
        raise CommandError("Mándame un código HTTP numérico, ej. 404.")
    if not 100 <= code <= 599:
        raise CommandError("Los códigos HTTP van del 100 al 599.")
    caption = f"🐱 HTTP {code}: {HTTP_STATUS_TEXT.get(code, 'código poco común')}"
    try:
        await update.effective_message.reply_photo(
            photo=f"https://http.cat/{code}.jpg", caption=caption
        )
    except TelegramError:
        await update.effective_message.reply_text(caption)


async def university_report(country: str) -> str:
    data = await http_json(
        "http://universities.hipolabs.com/search", {"country": country}
    )
    items = data if isinstance(data, list) else []
    if not items:
        raise CommandError(
            f"No encontré universidades en «{country}». Prueba con el nombre en "
            "inglés, ej. Colombia."
        )
    lines = [f"🎓 Universidades: {country}", ""]
    for item in items[:8]:
        lines.append(f"• {item.get('name')}")
        domains = item.get("domains") or []
        pages = item.get("web_pages") or []
        if domains:
            lines.append(f"  🔗 {domains[0]}")
        if pages:
            lines.append(f"  🌐 {pages[0]}")
    if len(items) > 8:
        lines.append(f"… y {len(items) - 8} más")
    return "\n".join(lines)


async def cmd_universidad(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    country = require_args(context, "/universidad <país>   ej. /universidad Colombia")
    await update.effective_message.reply_text(truncate(await university_report(country)))


async def sport_report(query: str) -> str:
    key = KEYS.get("sportsdb") or "123"
    data = await http_json(
        f"https://www.thesportsdb.com/api/v1/json/{key}/searchteams.php",
        {"t": query},
    )
    teams = (data.get("teams") or []) if isinstance(data, dict) else []
    if not teams:
        raise CommandError(f"No encontré el equipo «{query}».")
    team = teams[0]
    lines = [
        f"🏟 {team.get('strTeam')}",
        f"⚽ {team.get('strSport') or '?'}  •  🏆 {team.get('strLeague') or '?'}",
    ]
    if team.get("intFormedYear"):
        lines.append(f"📅 Fundado en {team.get('intFormedYear')}")
    if team.get("strStadium"):
        lines.append(f"🏟 Estadio: {team.get('strStadium')}")
    if team.get("strLocation"):
        lines.append(f"📍 {team.get('strLocation')}")
    description = team.get("strDescriptionES") or team.get("strDescriptionEN") or ""
    if description:
        lines += ["", truncate(str(description), 700)]
    if team.get("strWebsite"):
        lines.append(f"\n🔗 {team.get('strWebsite')}")
    return "\n".join(lines)


async def cmd_deporte(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = require_args(context, "/deporte <equipo>   ej. /deporte real madrid")
    await update.effective_message.reply_text(truncate(await sport_report(query)))


async def covid_report(place: str) -> str:
    if fold(place) in ("mundo", "global", "mundial", "world"):
        data = await http_json("https://disease.sh/v3/covid-19/all")
        title = "🌍 Mundo"
    else:
        try:
            data = await http_json(
                f"https://disease.sh/v3/covid-19/countries/{quote(place)}",
                {"strict": "true"},
            )
        except HTTPError as exc:
            if exc.code == 404:
                raise CommandError(f"No encontré datos de «{place}».") from exc
            raise
        country = (data or {}).get("country") if isinstance(data, dict) else None
        title = f"🦠 {country or place}"
    if not isinstance(data, dict):
        raise CommandError("No pude leer los datos de COVID-19.")
    updated = data.get("updated")
    stamp = ""
    if isinstance(updated, (int, float)):
        stamp = datetime.fromtimestamp(updated / 1000, timezone.utc).strftime(
            "%Y-%m-%d %H:%M UTC"
        )
    lines = [
        title,
        f"🧪 Casos: {int(data.get('cases') or 0):,}",
        f"💀 Muertes: {int(data.get('deaths') or 0):,}",
        f"💚 Recuperados: {int(data.get('recovered') or 0):,}",
        f"🤒 Activos: {int(data.get('active') or 0):,}",
    ]
    if stamp:
        lines.append(f"🕒 Actualizado: {stamp}")
    lines.append("\n📊 Fuente: disease.sh")
    return "\n".join(lines)


async def cmd_covid(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    place = " ".join(context.args).strip() if context.args else "mundo"
    await update.effective_message.reply_text(truncate(await covid_report(place)))


async def app_report(query: str) -> str:
    data = await http_json(
        "https://itunes.apple.com/search",
        {"term": query, "media": "software", "limit": 3, "country": "co"},
    )
    items = (data.get("results") or []) if isinstance(data, dict) else []
    if not items:
        raise CommandError(f"No encontré apps de «{query}» en la App Store.")
    lines = [f"📱 Apps: {query}", ""]
    for item in items:
        lines.append(
            f"• {item.get('trackName')} — {item.get('formattedPrice') or '?'}"
        )
        lines.append(f"  👤 {item.get('sellerName') or '?'}")
        rating = item.get("averageUserRating")
        if rating:
            votes = int(item.get("userRatingCount") or 0)
            lines.append(f"  ⭐ {float(rating):.1f} ({votes:,} votos)")
        if item.get("trackViewUrl"):
            lines.append(f"  🔗 {item.get('trackViewUrl')}")
    return "\n".join(lines)


async def cmd_app(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = require_args(context, "/app <búsqueda>   ej. /app whatsapp")
    await update.effective_message.reply_text(truncate(await app_report(query)))


# --------------------------------------------------------------------------
# YOSOYYO API: descargas de YouTube, Spotify, redes sociales, imágenes
# generadas, IA, OCR y voz. Clave gratis "yosoyyo_free" (100 al día).
# --------------------------------------------------------------------------
YOYO_TIMEOUT = 120
YOYO_BASES = (
    "https://api-yosoyyo-api-ofc.onrender.com",
    "https://yosoyyo-api-2.onrender.com",
)
YOYO_MAX_UPLOAD = 45 * 1024 * 1024


def _fetch_url(
    url: str,
    accept: str,
    timeout: int,
    method: str = "GET",
    payload: dict | None = None,
    extra_headers: dict | None = None,
) -> tuple[int, bytes, str]:
    """Petición HTTP con timeout propio que no lanza en errores 4xx/5xx."""
    data = None
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": accept,
        "Accept-Language": "es,en;q=0.8",
    }
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if extra_headers:
        headers.update(extra_headers)
    request = Request(url, data=data, method=method, headers=headers)
    try:
        with urlopen(request, timeout=timeout) as response:
            return response.status, response.read(), response.headers.get("Content-Type", "")
    except HTTPError as exc:
        try:
            body = exc.read()
            content_type = exc.headers.get("Content-Type", "") if exc.headers else ""
            return exc.code, body, content_type
        finally:
            exc.close()


def _yoyo_blocking(
    path: str,
    params: dict | None,
    accept: str,
    method: str,
    payload: dict | None,
    timeout: int,
) -> tuple[bytes, str]:
    """Prueba las dos URLs de la API y devuelve el primer 200 con cuerpo."""
    query = dict(params or {})
    query["apiKey"] = KEYS.get("yosoyyo") or "yosoyyo_free"
    problems: list[str] = []
    details: list[str] = []
    for base in YOYO_BASES:
        url = _build_url(base + path, query)
        try:
            status, body, content_type = _fetch_url(url, accept, timeout, method, payload)
        except (HTTPError, URLError, TimeoutError, OSError) as exc:
            problems.append(f"{base}: {exc}")
            continue
        if status == 200 and body:
            return body, content_type
        try:
            parsed = json.loads(body.decode("utf-8", "replace"))
            if isinstance(parsed, dict):
                details.append(str(parsed.get("message") or parsed.get("error") or ""))
        except ValueError:
            pass
        problems.append(f"{base}: HTTP {status}")
    detail = next((item for item in details if item), "")
    if detail:
        raise CommandError(detail)
    raise CommandError(
        "La API de YOSOYYO no respondió bien. " + (problems[-1] if problems else "sin detalles")
    )


async def yoyo_json(
    path: str,
    params: dict | None = None,
    method: str = "GET",
    payload: dict | None = None,
    timeout: int = YOYO_TIMEOUT,
) -> object:
    check_provider("yosoyyo")
    try:
        result = await _yoyo_json_once(path, params, method, payload, timeout)
    except CommandError:
        raise
    except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
        provider_fail("yosoyyo", "YOSOYYO", exc)
        raise
    provider_ok("yosoyyo", "YOSOYYO")
    return result


async def _yoyo_json_once(
    path: str,
    params: dict | None,
    method: str,
    payload: dict | None,
    timeout: int,
) -> object:
    body, _ = await asyncio.to_thread(
        _yoyo_blocking, path, params, "application/json", method, payload, timeout
    )
    try:
        data = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        raise CommandError("La API de YOSOYYO devolvió una respuesta que no entiendo.")
    if isinstance(data, dict) and data.get("status") is False:
        raise CommandError(str(data.get("message") or "La API rechazó la petición."))
    if isinstance(data, dict) and "result" in data:
        return data["result"] if data["result"] is not None else {}
    return data


async def yoyo_bytes(
    path: str, params: dict | None = None, timeout: int = YOYO_TIMEOUT
) -> bytes:
    body, content_type = await asyncio.to_thread(
        _yoyo_blocking, path, params, "image/*,audio/*,video/*,*/*;q=0.5", "GET", None, timeout
    )
    if content_type.lower().startswith(("image/", "audio/", "video/")):
        return body
    try:
        data = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        data = None
    if isinstance(data, dict) and data.get("status"):
        raise CommandError("La API devolvió datos en vez del archivo. Prueba otra vez.")
    message = data.get("message") if isinstance(data, dict) else None
    raise CommandError(str(message or "La API no devolvió ningún archivo."))


def _download_media(url: str, cancelled=None, progress=None) -> bytes | None:
    """Baja un archivo para subirlo al chat (None si falla, pesa demasiado o lo cancelan).

    Si se pasa `progress`, se llama con (bajado, total) para pintar la barra.
    """
    request = Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Referer": "https://www.youtube.com/",
            "Origin": "https://www.youtube.com",
            "Accept": "*/*",
        },
    )
    chunks: list[bytes] = []
    size = 0
    try:
        with urlopen(request, timeout=120) as response:
            # Por trozos para poder cortar si el usuario cancela y para no
            # reservar memoria de más en un archivo enorme.
            total = _size_bytes(response.headers.get("Content-Length"))
            if progress is not None:
                progress(0, total)
            while True:
                if cancelled is not None and cancelled():
                    return None
                chunk = response.read(256 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > YOYO_MAX_UPLOAD:
                    return None
                chunks.append(chunk)
                if progress is not None:
                    progress(size, total)
    except (HTTPError, URLError, TimeoutError, OSError):
        return None
    return b"".join(chunks)


async def send_media_safely(
    message,
    kind: str,
    url: str,
    filename: str,
    caption: str = "",
    cancelled=None,
    progress=None,
    meta: dict | None = None,
    cover: bytes | None = None,
    thumb: bytes | None = None,
) -> bool:
    """Manda audio, vídeo o documento; si no puede, deja que Telegram lo baje.

    Con `meta` y `cover` el audio sale etiquetado (título, artista, álbum,
    portada) y el vídeo lleva su miniatura.
    """
    blob = await asyncio.to_thread(_download_media, url, cancelled, progress)
    if cancelled is not None and cancelled():
        raise DownloadCancelled("Descarga cancelada ⛔️")
    if progress is not None:
        # Ya está bajado: vuelve la animación mientras Telegram lo recibe.
        progress(0, 0)
    song = meta or {}
    if blob and kind == "audio" and song and filename.lower().endswith(".mp3"):
        # Solo el MP3 lleva ID3; un .m4a se quedaría roto con la etiqueta delante.
        blob = tag_mp3(blob, song, cover)
    thumb_bytes = thumb or cover
    thumbnail = (
        InputFile(io.BytesIO(thumb_bytes), filename="cover.jpg") if thumb_bytes else None
    )
    if blob:
        try:
            if kind == "audio":
                await message.reply_audio(
                    audio=blob,
                    filename=filename,
                    caption=caption[:1000] or None,
                    title=(str(song.get("title") or "") or caption)[:64] or None,
                    performer=str(song.get("artist") or "")[:64] or None,
                    duration=int(song["duration"]) if song.get("duration") else None,
                    thumbnail=thumbnail,
                )
            elif kind == "video":
                await message.reply_video(
                    video=blob,
                    filename=filename,
                    caption=caption[:1000] or None,
                    supports_streaming=True,
                    thumbnail=thumbnail,
                )
            else:
                await message.reply_document(
                    document=blob, filename=filename, caption=caption[:1000] or None
                )
            return True
        except TelegramError:
            pass
    try:
        if kind == "audio":
            await message.reply_audio(
                audio=url,
                caption=caption[:1000] or None,
                title=str(song.get("title") or "")[:64] or caption[:64] or None,
                performer=str(song.get("artist") or "")[:64] or None,
                duration=int(song["duration"]) if song.get("duration") else None,
            )
        elif kind == "video":
            await message.reply_video(
                video=url, caption=caption[:1000] or None, supports_streaming=True
            )
        else:
            await message.reply_document(document=url, caption=caption[:1000] or None)
        return True
    except TelegramError:
        # Si Telegram rechaza los extras, mando el enlace a secas.
        try:
            if kind == "audio":
                await message.reply_audio(audio=url, caption=caption[:1000] or None)
            elif kind == "video":
                await message.reply_video(video=url, caption=caption[:1000] or None)
            else:
                await message.reply_document(document=url, caption=caption[:1000] or None)
            return True
        except TelegramError:
            return False


# --------------------------------------------------------------------------
# Cola de descargas: varias a la vez tumbaban el hosting por memoria
# --------------------------------------------------------------------------
DOWNLOAD_LIMIT = 2  # descargas en marcha a la vez en todo el bot
DOWNLOAD_USER_PENDING = 2  # descargas pendientes por usuario (1 activa + 1 en cola)
DOWNLOAD_PANEL_SECONDS = 2  # cada cuánto refresco la animación de carga
DOWNLOAD_SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

_DL_ACTIVE = 0
_DL_TICK = 0  # contador para mover la animación en cada refresco
_DL_QUEUE: list["DownloadJob"] = []
_DL_JOBS: dict[str, "DownloadJob"] = {}


class DownloadCancelled(CommandError):
    """El usuario pulsó el botón de cancelar."""


class DownloadJob:
    """Una descarga con su hueco en la cola y su mensaje de progreso."""

    def __init__(self, chat_id: int, user_id: int, user_name: str, label: str) -> None:
        self.id = uuid.uuid4().hex[:8]
        self.chat_id = chat_id
        self.user_id = user_id
        self.user_name = user_name
        self.label = label
        self.state = "queued"
        self.cancelled = False
        self.stage = "Preparando la descarga"
        self.created = time.time()
        self.started = 0.0
        self.downloaded = 0
        self.total = 0
        self.download_started = 0.0

    def begin(self) -> None:
        """Vuelve a la animación de carga con la barra a cero."""
        self.downloaded = 0
        self.total = 0
        self.download_started = time.time()

    def track(self, done: int, total: int) -> None:
        """Lo llama la descarga por trozos con lo que lleva y lo que pesa."""
        self.downloaded = max(0, int(done))
        self.total = max(0, int(total))
        if not self.download_started:
            self.download_started = time.time()


async def _dl_acquire(job: DownloadJob) -> bool:
    """Espera un hueco: máximo global y una descarga activa por usuario."""
    global _DL_ACTIVE
    while True:
        if job.cancelled:
            return False
        free = _DL_ACTIVE < DOWNLOAD_LIMIT and not any(
            other.state == "running" and other.user_id == job.user_id
            for other in _DL_JOBS.values()
        )
        if job in _DL_QUEUE:
            if free and _DL_QUEUE[0] is job:
                _DL_QUEUE.remove(job)
                break
        elif free:
            break
        else:
            _DL_QUEUE.append(job)
        await asyncio.sleep(0.7)
    _DL_ACTIVE += 1
    job.state = "running"
    job.started = time.time()
    job.begin()
    return True


def _dl_release(job: DownloadJob) -> None:
    global _DL_ACTIVE
    if job.state == "running":
        _DL_ACTIVE = max(0, _DL_ACTIVE - 1)
    if job in _DL_QUEUE:
        _DL_QUEUE.remove(job)
    if job.state in ("queued", "running"):
        job.state = "cancelled" if job.cancelled else "done"


def _dl_check(job: DownloadJob) -> None:
    if job.cancelled:
        raise DownloadCancelled("Descarga cancelada ⛔️")


def _dl_stopped(job: DownloadJob):
    """Callable para que la descarga por trozos se corte al cancelar."""
    return lambda: job.cancelled


def _dl_user_pending(user_id: int) -> list[DownloadJob]:
    return [
        job
        for job in _DL_JOBS.values()
        if job.user_id == user_id and job.state in ("queued", "running")
    ]


def _dl_spinner() -> str:
    """Un fotograma de la animación de carga, distinto en cada refresco."""
    global _DL_TICK
    _DL_TICK += 1
    return DOWNLOAD_SPINNER[_DL_TICK % len(DOWNLOAD_SPINNER)]


def _dl_panel_text(job: DownloadJob) -> str:
    """Solo la animación de carga: sin datos, sin barra y sin botones."""
    return _dl_spinner()


async def _dl_refresh(job: DownloadJob, panel) -> None:
    while job.state in ("queued", "running"):
        try:
            await panel.edit_text(_dl_panel_text(job))
        except RetryAfter as exc:
            # Telegram pide esperar: respeto su tiempo para no inundar el chat.
            await asyncio.sleep(float(getattr(exc, "retry_after", 5) or 5))
            continue
        except TelegramError:
            pass
        await asyncio.sleep(DOWNLOAD_PANEL_SECONDS)


@asynccontextmanager
async def download_task(update: Update, label: str):
    """Espera turno para descargar mostrando solo la animación de carga."""
    message = update.effective_message
    user = getattr(update, "effective_user", None)
    user_id = int(getattr(user, "id", 0) or 0)
    pending = _dl_user_pending(user_id)
    if len(pending) >= DOWNLOAD_USER_PENDING:
        raise CommandError(
            f"Ya tienes {len(pending)} descargas pendientes. Espera a que terminen "
            "antes de pedir otra."
        )
    job = DownloadJob(
        int(getattr(message, "chat_id", 0) or 0),
        user_id,
        getattr(user, "first_name", "") or "",
        label,
    )
    _DL_JOBS[job.id] = job
    panel = await message.reply_text(_dl_panel_text(job))
    refresh = asyncio.create_task(_dl_refresh(job, panel))
    try:
        if not await _dl_acquire(job):
            raise DownloadCancelled("Descarga cancelada ⛔️")
        yield job
    finally:
        _dl_release(job)
        refresh.cancel()
        _DL_JOBS.pop(job.id, None)
        try:
            if job.cancelled:
                await panel.edit_text("⛔️ Descarga cancelada. No se envió ningún archivo.")
            else:
                await panel.delete()
        except TelegramError:
            pass


# --------------------------------------------------------------------------
# Metadatos musicales y letras sincronizadas
# Varios proveedores y scrapers que se combinan entre sí: iTunes, Deezer,
# MusicBrainz + Cover Art Archive, la ficha de la página de YouTube, LRCLIB
# (letra con tiempos) y lyrics.ovh (letra normal) de respaldo.
# --------------------------------------------------------------------------
META_TIMEOUT = 18
COVER_MAX_BYTES = 3 * 1024 * 1024
MUSIC_TITLE_NOISE = re.compile(
    r"[\(\[]\s*(?:official|oficial|video|videoclip|audio|lyric|letra|hd|hq|4k|8k|"
    r"remaster(?:ed)?|visualizer|mv|m/v|en vivo|live|performance)[^\)\]]*[\)\]]",
    re.I,
)
LRC_TIME = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")
_COVER_CACHE: dict[str, bytes] = {}


def split_song_title(raw: str) -> tuple[str, str]:
    """«Artista - Título (Official Video)» → («Artista», «Título»)."""
    text = MUSIC_TITLE_NOISE.sub(" ", raw or "")
    text = re.sub(r"\s+", " ", text).strip(" -–—|•")
    for separator in (" - ", " – ", " — ", " | ", " • ", " / "):
        if separator in text:
            artist, _, title = text.partition(separator)
            if artist.strip() and title.strip():
                return artist.strip(), title.strip()
    return "", text


def _similar(left: object, right: object) -> float:
    """Cuánto se parecen dos nombres, de 0 a 1 (sin tildes ni mayúsculas)."""
    a, b = fold(str(left or "")), fold(str(right or ""))
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if a in b or b in a:
        return 0.8
    words_a, words_b = set(a.split()), set(b.split())
    if not words_a or not words_b:
        return 0.0
    return len(words_a & words_b) / len(words_a | words_b)


def _as_int(value: object) -> int:
    try:
        return int(float(str(value).strip() or 0))
    except (TypeError, ValueError):
        return 0


def _meta_json(url: str, accept: str = "application/json", headers: dict | None = None) -> object:
    """GET que devuelve JSON ya parseado (lanza si la respuesta no sirve)."""
    status, body, _ = _fetch_url(url, accept, META_TIMEOUT, extra_headers=headers)
    if status != 200 or not body:
        raise CommandError(f"HTTP {status}")
    return json.loads(body.decode("utf-8", "replace"))


async def _meta_call(name: str, label: str, func, *args) -> list[dict]:
    """Llama a un proveedor en un hilo y apunta su salud para /salud."""
    check_provider(name)
    try:
        items = await asyncio.to_thread(func, *args)
    except (CommandError, HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
        provider_fail(name, label, exc)
        return []
    provider_ok(name, label)
    return items if isinstance(items, list) else []


# ---- 1) iTunes Search API (sin clave) ------------------------------------
def _itunes_blocking(term: str) -> list[dict]:
    data = _meta_json(
        _build_url(
            "https://itunes.apple.com/search",
            {"term": term, "entity": "song", "media": "music", "limit": 8},
        )
    )
    found: list[dict] = []
    for item in (data.get("results") if isinstance(data, dict) else []) or []:
        if not isinstance(item, dict) or not item.get("trackName"):
            continue
        artwork = str(item.get("artworkUrl100") or "")
        artwork = re.sub(r"/\d+x\d+bb\.", "/1000x1000bb.", artwork)
        found.append(
            {
                "title": str(item.get("trackName") or ""),
                "artist": str(item.get("artistName") or ""),
                "album": str(item.get("collectionName") or ""),
                "year": str(item.get("releaseDate") or "")[:4],
                "genre": str(item.get("primaryGenreName") or ""),
                "track": _as_int(item.get("trackNumber")),
                "total_tracks": _as_int(item.get("trackCount")),
                "duration": _as_int(item.get("trackTimeMillis")) // 1000,
                "cover_url": artwork if artwork.startswith("http") else "",
                "source": "iTunes",
            }
        )
    return found


# ---- 2) Deezer (sin clave) -----------------------------------------------
def _deezer_blocking(artist: str, title: str) -> list[dict]:
    query = f'track:"{title}"'
    if artist:
        query += f' artist:"{artist}"'
    data = _meta_json(
        _build_url("https://api.deezer.com/search", {"q": query, "limit": 8})
    )
    found: list[dict] = []
    for item in (data.get("data") if isinstance(data, dict) else []) or []:
        if not isinstance(item, dict) or not item.get("title"):
            continue
        album = item.get("album") if isinstance(item.get("album"), dict) else {}
        who = item.get("artist") if isinstance(item.get("artist"), dict) else {}
        found.append(
            {
                "title": str(item.get("title") or ""),
                "artist": str(who.get("name") or ""),
                "album": str(album.get("title") or ""),
                "year": "",
                "genre": "",
                "track": 0,
                "total_tracks": 0,
                "duration": _as_int(item.get("duration")),
                "cover_url": str(album.get("cover_xl") or album.get("cover_big") or ""),
                "album_id": str(album.get("id") or ""),
                "source": "Deezer",
            }
        )
    return found


def _deezer_album_blocking(album_id: str) -> dict:
    data = _meta_json(f"https://api.deezer.com/album/{album_id}")
    if not isinstance(data, dict):
        return {}
    genres = data.get("genres") if isinstance(data.get("genres"), dict) else {}
    names = [
        str(entry.get("name"))
        for entry in (genres.get("data") or [])
        if isinstance(entry, dict) and entry.get("name")
    ]
    return {
        "year": str(data.get("release_date") or "")[:4],
        "genre": ", ".join(names[:2]),
        "total_tracks": _as_int(data.get("nb_tracks")),
        "cover_url": str(data.get("cover_xl") or ""),
        "label": str(data.get("label") or ""),
        "album": str(data.get("title") or ""),
    }


# ---- 3) MusicBrainz + Cover Art Archive ----------------------------------
MUSICBRAINZ_HEADERS = {
    "User-Agent": f"BotPython/{VERSION} (https://github.com/Andresv27728/Bot.python)"
}


def _musicbrainz_blocking(artist: str, title: str) -> list[dict]:
    query = f'recording:"{title}"'
    if artist:
        query += f' AND artist:"{artist}"'
    data = _meta_json(
        _build_url(
            "https://musicbrainz.org/ws/2/recording",
            {"query": query, "fmt": "json", "limit": 8},
        ),
        headers=MUSICBRAINZ_HEADERS,
    )
    found: list[dict] = []
    for item in (data.get("recordings") if isinstance(data, dict) else []) or []:
        if not isinstance(item, dict) or not item.get("title"):
            continue
        credits = item.get("artist-credit") or []
        who = ""
        if credits and isinstance(credits[0], dict):
            who = str((credits[0].get("artist") or {}).get("name") or "")
        releases = [entry for entry in (item.get("releases") or []) if isinstance(entry, dict)]
        release = releases[0] if releases else {}
        groups = release.get("release-group") if isinstance(release.get("release-group"), dict) else {}
        found.append(
            {
                "title": str(item.get("title") or ""),
                "artist": who,
                "album": str(release.get("title") or ""),
                "year": str(release.get("date") or "")[:4],
                "genre": "",
                "track": 0,
                "total_tracks": 0,
                "duration": _as_int(item.get("length")) // 1000,
                "cover_url": "",
                "release_id": str(release.get("id") or ""),
                "kind": str(groups.get("primary-type") or ""),
                "source": "MusicBrainz",
            }
        )
    return found


# ---- Portadas ------------------------------------------------------------
def _cover_blocking(url: str) -> bytes | None:
    try:
        status, body, content_type = _fetch_url(
            url, "image/jpeg,image/png,image/*;q=0.8", META_TIMEOUT
        )
    except (HTTPError, URLError, TimeoutError, OSError):
        return None
    if status != 200 or not body or len(body) > COVER_MAX_BYTES:
        return None
    looks_image = body[:3] == b"\xff\xd8\xff" or body[:8].startswith(b"\x89PNG")
    if not looks_image and not content_type.lower().startswith("image/"):
        return None
    return body


async def song_cover(info: dict) -> bytes | None:
    """Baja la portada: la del proveedor que la tenga o la de Cover Art Archive."""
    urls: list[str] = []
    if info.get("cover_url"):
        urls.append(str(info["cover_url"]))
    if info.get("release_id"):
        urls.append(f"https://coverartarchive.org/release/{info['release_id']}/front-500")
    if not urls:
        return None
    key = fold(f"{info.get('artist')}|{info.get('album') or info.get('title')}")
    if key in _COVER_CACHE:
        return _COVER_CACHE[key]
    for url in urls:
        cover = await asyncio.to_thread(_cover_blocking, url)
        if cover:
            if len(_COVER_CACHE) > 120:
                _COVER_CACHE.clear()
            _COVER_CACHE[key] = cover
            return cover
    return None


def _thumbnail(cover: bytes | None) -> bytes | None:
    """Miniatura cuadrada de 320 px en JPEG (lo que pide Telegram)."""
    if not cover:
        return None
    try:
        from PIL import Image

        with Image.open(io.BytesIO(cover)) as raw:
            image = raw.convert("RGB")
        image.thumbnail((320, 320))
        out = io.BytesIO()
        image.save(out, format="JPEG", quality=85)
        data = out.getvalue()
        return data if len(data) < 200 * 1024 else None
    except Exception:
        return None


# ---- 4) Ficha de YouTube (scraper + oEmbed de respaldo) ------------------
def _json_after(page: str, marker: str) -> dict:
    """Saca el JSON que hay justo después de un marcador del HTML."""
    index = page.find(marker)
    if index < 0:
        return {}
    start = page.find("{", index)
    if start < 0:
        return {}
    try:
        payload, _ = json.JSONDecoder().raw_decode(page[start:])
    except ValueError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _dig(node: object, key: str, depth: int = 0) -> object:
    """Busca una clave a cualquier profundidad dentro del JSON de YouTube."""
    if depth > 10:
        return None
    if isinstance(node, dict):
        if key in node:
            return node[key]
        for value in node.values():
            found = _dig(value, key, depth + 1)
            if found is not None:
                return found
    elif isinstance(node, list):
        for value in node[:40]:
            found = _dig(value, key, depth + 1)
            if found is not None:
                return found
    return None


def _text_of(node: object) -> str:
    """Texto de un nodo de YouTube: simpleText, runs o cadena."""
    if isinstance(node, dict):
        if node.get("simpleText"):
            return str(node["simpleText"]).strip()
        runs = node.get("runs")
        if isinstance(runs, list):
            return "".join(
                str(item.get("text") or "") for item in runs if isinstance(item, dict)
            ).strip()
    if isinstance(node, str):
        return node.strip()
    return ""


SPANISH_MONTHS = {
    "ene": 1, "feb": 2, "mar": 3, "abr": 4, "may": 5, "jun": 6,
    "jul": 7, "ago": 8, "sep": 9, "set": 9, "oct": 10, "nov": 11, "dic": 12,
}


def _spanish_date(text: str) -> str:
    """«30 may 2011» → «2011-05-30»."""
    match = re.search(r"(\d{1,2})\s+([A-Za-zÁÉÍÓÚáéíóú]{3,})\.?\s+(?:de\s+)?(\d{4})", text or "")
    if not match:
        return ""
    month = SPANISH_MONTHS.get(fold(match.group(2))[:3])
    if not month:
        return ""
    return f"{match.group(3)}-{month:02d}-{int(match.group(1)):02d}"


def _stamp(value: object) -> str:
    """Convierte un timestamp (segundos o milisegundos) en fecha legible."""
    number = _as_int(value)
    if not number:
        return ""
    if number > 10 ** 11:
        number //= 1000
    try:
        return datetime.fromtimestamp(number, timezone.utc).strftime("%Y-%m-%d")
    except (OverflowError, OSError, ValueError):
        return ""


def _youtube_details_blocking(video_id: str) -> list[dict]:
    """Scraper de la página del vídeo: player, datos iniciales y microformat."""
    url = f"https://www.youtube.com/watch?v={video_id}&hl=es&gl=ES"
    status, body, _ = _fetch_url(
        url,
        "text/html,application/xhtml+xml",
        META_TIMEOUT,
        extra_headers={"Accept-Language": "es-ES,es;q=0.9"},
    )
    page = body.decode("utf-8", "replace") if body else ""
    if status != 200 or not page:
        raise CommandError(f"HTTP {status}")
    player = _json_after(page, "ytInitialPlayerResponse")
    data = _json_after(page, "ytInitialData")
    video = player.get("videoDetails") if isinstance(player.get("videoDetails"), dict) else {}
    micro = (player.get("microformat") or {}).get("playerMicroformatRenderer") or {}
    primary = _dig(data, "videoPrimaryInfoRenderer") or {}
    secondary = _dig(data, "videoSecondaryInfoRenderer") or {}
    owner = ((secondary.get("owner") or {}).get("videoOwnerRenderer") or {})
    views_block = ((primary.get("viewCount") or {}).get("videoViewCountRenderer") or {})
    views = _as_int(video.get("viewCount")) or _as_int(views_block.get("originalViewCount"))
    if not views:
        digits = re.sub(r"[^0-9]", "", _text_of(views_block.get("viewCount")))
        views = _as_int(digits)
    thumbs = ((video.get("thumbnail") or {}).get("thumbnails") or [])
    best_thumb = ""
    if thumbs and isinstance(thumbs[-1], dict):
        best_thumb = str(thumbs[-1].get("url") or "")
    result = {
        "title": str(video.get("title") or _text_of(primary.get("title")) or ""),
        "channel": str(
            video.get("author")
            or micro.get("ownerChannelName")
            or _text_of(owner.get("title"))
            or ""
        ),
        "duration": _as_int(video.get("lengthSeconds")) or _as_int(micro.get("lengthSeconds")),
        "views": views,
        "published": str(micro.get("publishDate") or micro.get("uploadDate") or "")[:10]
        or _spanish_date(_text_of(primary.get("dateText"))),
        "category": str(micro.get("category") or ""),
        "description": str(video.get("shortDescription") or "")[:400],
        "thumbnail": best_thumb
        or f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
        "video_id": video_id,
        "source": "YouTube",
    }
    if not result["title"]:
        raise CommandError("YouTube no dejó leer la ficha de ese vídeo")
    return [result]


INVIDIOUS_HOSTS = (
    "https://inv.nadeko.net",
    "https://invidious.nerdvpn.de",
    "https://yewtu.be",
)
PIPED_HOSTS = (
    "https://pipedapi.kavin.rocks",
    "https://pipedapi.adminforge.de",
    "https://api.piped.private.coffee",
)


def _invidious_blocking(video_id: str) -> list[dict]:
    """Instancias públicas de Invidious: ficha completa sin tocar YouTube."""
    for host in INVIDIOUS_HOSTS:
        try:
            status, body, _ = _fetch_url(
                f"{host}/api/v1/videos/{video_id}", "application/json", 8
            )
        except (HTTPError, URLError, TimeoutError, OSError):
            continue
        if status != 200 or not body:
            continue
        try:
            data = json.loads(body.decode("utf-8", "replace"))
        except ValueError:
            continue
        if not isinstance(data, dict) or not data.get("title"):
            continue
        thumbs = data.get("videoThumbnails") or []
        thumbnail = ""
        if thumbs:
            best = max(
                (item for item in thumbs if isinstance(item, dict)),
                key=lambda item: _as_int(item.get("width")),
                default={},
            )
            thumbnail = str(best.get("url") or "")
        return [
            {
                "title": str(data.get("title") or ""),
                "channel": str(data.get("author") or ""),
                "duration": _as_int(data.get("lengthSeconds")),
                "views": _as_int(data.get("viewCount")),
                "published": _stamp(data.get("published")),
                "category": str(data.get("genre") or ""),
                "description": str(data.get("description") or "")[:400],
                "thumbnail": thumbnail,
                "video_id": video_id,
                "source": "Invidious",
            }
        ]
    raise CommandError("Ninguna instancia de Invidious respondió")


def _piped_blocking(video_id: str) -> list[dict]:
    """API de Piped (otra puerta a los datos del vídeo)."""
    for host in PIPED_HOSTS:
        try:
            status, body, _ = _fetch_url(
                f"{host}/streams/{video_id}", "application/json", 10
            )
        except (HTTPError, URLError, TimeoutError, OSError):
            continue
        if status != 200 or not body:
            continue
        try:
            data = json.loads(body.decode("utf-8", "replace"))
        except ValueError:
            continue
        if not isinstance(data, dict) or not data.get("title"):
            continue
        return [
            {
                "title": str(data.get("title") or ""),
                "channel": str(data.get("uploader") or data.get("uploaderName") or ""),
                "duration": _as_int(data.get("duration")),
                "views": _as_int(data.get("views")),
                "published": _stamp(data.get("uploaded") or data.get("uploadDate")),
                "category": str(data.get("category") or ""),
                "description": str(data.get("description") or "")[:400],
                "thumbnail": str(data.get("thumbnailUrl") or ""),
                "video_id": video_id,
                "source": "Piped",
            }
        ]
    raise CommandError("Ninguna instancia de Piped respondió")


def _oembed_blocking(video_id: str) -> list[dict]:
    """oEmbed de YouTube y noembed: siempre dan título, canal y miniatura."""
    watch = f"https://www.youtube.com/watch?v={video_id}"
    urls = (
        _build_url("https://www.youtube.com/oembed", {"url": watch, "format": "json"}),
        _build_url("https://noembed.com/embed", {"url": watch}),
    )
    for url in urls:
        try:
            status, body, _ = _fetch_url(url, "application/json", 12)
        except (HTTPError, URLError, TimeoutError, OSError):
            continue
        if status != 200 or not body:
            continue
        try:
            data = json.loads(body.decode("utf-8", "replace"))
        except ValueError:
            continue
        if not isinstance(data, dict) or not data.get("title"):
            continue
        return [
            {
                "title": str(data.get("title") or ""),
                "channel": str(data.get("author_name") or ""),
                "thumbnail": str(data.get("thumbnail_url") or ""),
                "video_id": video_id,
                "source": "oEmbed",
            }
        ]
    raise CommandError("oEmbed no respondió")


async def youtube_details(video_id: str) -> dict:
    """Ficha del vídeo juntando scraper, Invidious, Piped y oEmbed."""
    groups = await asyncio.gather(
        _meta_call("youtube", "YouTube (ficha)", _youtube_details_blocking, video_id),
        _meta_call("invidious", "Invidious", _invidious_blocking, video_id),
        _meta_call("piped", "Piped", _piped_blocking, video_id),
        _meta_call("oembed", "oEmbed", _oembed_blocking, video_id),
        return_exceptions=True,
    )
    info: dict = {}
    sources: list[str] = []
    for group in groups:
        if not isinstance(group, list):
            continue
        for item in group:
            if not isinstance(item, dict):
                continue
            for key, value in item.items():
                if value and not info.get(key):
                    info[key] = value
            if item.get("source"):
                sources.append(str(item["source"]))
    if not info.get("title"):
        return {}
    info.setdefault("thumbnail", f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg")
    info["video_id"] = video_id
    info["providers"] = " · ".join(dict.fromkeys(sources))
    return info


async def video_cover(details: dict) -> bytes | None:
    """Miniatura del vídeo, recortada al tamaño que acepta Telegram."""
    candidates = [
        str(details.get("thumbnail") or ""),
        f"https://i.ytimg.com/vi/{details.get('video_id')}/hqdefault.jpg",
    ]
    for url in candidates:
        if not url.startswith("http"):
            continue
        cover = await asyncio.to_thread(_cover_blocking, url)
        if cover:
            return _thumbnail(cover)
    return None


# ---- Combinar los proveedores -------------------------------------------
async def song_metadata(
    artist: str, title: str, album: str = "", duration: int = 0, job=None
) -> dict:
    """Pregunta a iTunes, Deezer y MusicBrainz y junta lo mejor de cada uno."""
    title = (title or "").strip()
    artist = (artist or "").strip()
    term = f"{artist} {title}".strip() or title
    if not term:
        return {}
    if job is not None:
        job.stage = "Buscando portada, álbum y artista"
    groups = await asyncio.gather(
        _meta_call("itunes", "iTunes", _itunes_blocking, term),
        _meta_call("deezer", "Deezer", _deezer_blocking, artist, title),
        _meta_call("musicbrainz", "MusicBrainz", _musicbrainz_blocking, artist, title),
        return_exceptions=True,
    )
    candidates: list[dict] = []
    for group in groups:
        if isinstance(group, list):
            candidates.extend(item for item in group if isinstance(item, dict))
    best: dict = {}
    best_score = 0.0
    for item in candidates:
        score = 2 * _similar(item.get("title"), title) + _similar(item.get("artist"), artist)
        if duration and item.get("duration"):
            score += 0.5 if abs(_as_int(item["duration"]) - duration) <= 8 else -0.3
        if score > best_score:
            best, best_score = item, score
    if not best:
        return {"title": title, "artist": artist, "album": album, "duration": duration}
    info = {
        "title": str(best.get("title") or title),
        "artist": str(best.get("artist") or artist),
        "album": str(best.get("album") or album),
        "year": str(best.get("year") or ""),
        "genre": str(best.get("genre") or ""),
        "track": _as_int(best.get("track")),
        "total_tracks": _as_int(best.get("total_tracks")),
        "duration": _as_int(best.get("duration")) or duration,
        "cover_url": str(best.get("cover_url") or ""),
        "release_id": str(best.get("release_id") or ""),
        "album_id": str(best.get("album_id") or ""),
    }
    sources = {str(best.get("source") or "")} - {""}
    # Rellenar los huecos con el resto de proveedores.
    for item in candidates:
        if _similar(item.get("title"), info["title"]) < 0.6:
            continue
        for key in (
            "album", "year", "genre", "track", "total_tracks",
            "cover_url", "release_id", "album_id", "duration",
        ):
            if not info.get(key) and item.get(key):
                info[key] = item[key]
                if item.get("source"):
                    sources.add(str(item["source"]))
    if info["album_id"] and (not info["year"] or not info["genre"] or not info["total_tracks"]):
        extra = await _meta_call(
            "deezer", "Deezer", _deezer_album_blocking, str(info["album_id"])
        )
        if extra and isinstance(extra[0], dict):
            for key, value in extra[0].items():
                if value and not info.get(key):
                    info[key] = value
            sources.add("Deezer (álbum)")
    if job is not None:
        job.stage = "Bajando la portada"
    info["cover"] = await song_cover(info)
    info["providers"] = " · ".join(sorted(sources)) or "—"
    return info


# ---- Etiquetas ID3 (título, artista, álbum, año, pista y portada) --------
def _syncsafe(value: int) -> bytes:
    return bytes(
        [(value >> 21) & 0x7F, (value >> 14) & 0x7F, (value >> 7) & 0x7F, value & 0x7F]
    )


def _id3_frame(frame_id: str, payload: bytes) -> bytes:
    return frame_id.encode("ascii") + len(payload).to_bytes(4, "big") + b"\x00\x00" + payload


def _id3_text(frame_id: str, value: str) -> bytes:
    return _id3_frame(frame_id, b"\x01" + value.encode("utf-16"))


def tag_mp3(blob: bytes, info: dict, cover: bytes | None = None) -> bytes:
    """Escribe una etiqueta ID3v2.3 en el MP3 con todos los datos y la portada."""
    if not blob or blob.startswith(b"ID3") or not info:
        return blob
    frames: list[bytes] = []
    title = str(info.get("title") or "").strip()
    artist = str(info.get("artist") or "").strip()
    album = str(info.get("album") or "").strip()
    if title:
        frames.append(_id3_text("TIT2", title))
    if artist:
        frames.append(_id3_text("TPE1", artist))
    if album:
        frames.append(_id3_text("TALB", album))
    if info.get("year"):
        frames.append(_id3_text("TYER", str(info["year"])[:4]))
    if info.get("genre"):
        frames.append(_id3_text("TCON", str(info["genre"])))
    if info.get("track"):
        total = _as_int(info.get("total_tracks"))
        frames.append(
            _id3_text("TRCK", f"{info['track']}/{total}" if total else str(info["track"]))
        )
    if cover:
        mime = b"image/png" if cover[:8].startswith(b"\x89PNG") else b"image/jpeg"
        frames.append(
            _id3_frame("APIC", b"\x00" + mime + b"\x00" + b"\x03" + b"\x00" + cover)
        )
    if not frames:
        return blob
    body = b"".join(frames)
    tag = b"ID3\x03\x00\x00" + _syncsafe(len(body)) + body
    return tag + blob


def song_filename(info: dict, fallback: str = "audio.mp3") -> str:
    title = str(info.get("title") or "").strip()
    if not title:
        return fallback
    name = f"{info.get('artist') or ''} - {title}".strip(" -")
    name = re.sub(r'[\\/:*?"<>|\n\r\t]', " ", name)
    name = re.sub(r"\s+", " ", name).strip()[:90] or title[:90]
    extension = fallback.rsplit(".", 1)[-1] if "." in fallback else "mp3"
    return f"{name}.{extension}"


def song_caption(info: dict, extra: str = "") -> str:
    title = str(info.get("title") or "Audio")
    artist = str(info.get("artist") or "")
    lines = [f"🎵 {title}" + (f" — {artist}" if artist else "")]
    album, year = str(info.get("album") or ""), str(info.get("year") or "")
    if album:
        lines.append(f"💿 {album}" + (f" ({year})" if year else ""))
    elif year:
        lines.append(f"📅 {year}")
    track, total = _as_int(info.get("track")), _as_int(info.get("total_tracks"))
    details = []
    if info.get("genre"):
        details.append(str(info["genre"]))
    if track:
        details.append(f"pista {track}" + (f" de {total}" if total else ""))
    if info.get("duration"):
        details.append(pretty_duration(_as_int(info["duration"])))
    if details:
        lines.append("🎼 " + " · ".join(details))
    if extra:
        lines.append(extra)
    if info.get("cover"):
        lines.append("🖼 Portada incluida en la carátula y en las etiquetas del MP3")
    return "\n".join(lines)


def video_caption(details: dict, resolution: int = 0) -> str:
    title = str(details.get("title") or "Vídeo de YouTube")
    lines = [f"🎬 {title}"]
    if details.get("channel"):
        lines.append(f"👤 {details['channel']}")
    bits = []
    if resolution:
        bits.append(f"{resolution}p")
    if details.get("duration"):
        bits.append(pretty_duration(_as_int(details["duration"])))
    if details.get("views"):
        bits.append(f"{int(details['views']):,} visitas".replace(",", "."))
    if details.get("published"):
        bits.append(f"publicado el {details['published']}")
    if details.get("category"):
        bits.append(str(details["category"]))
    if bits:
        lines.append("📊 " + " · ".join(bits))
    return "\n".join(lines)


# ---- Letras: LRCLIB (con tiempos) y lyrics.ovh de respaldo --------------
def _lrclib_blocking(artist: str, title: str, album: str = "", duration: int = 0) -> list[dict]:
    params: dict = {"track_name": title}
    if artist:
        params["artist_name"] = artist
    if album:
        params["album_name"] = album
    if duration:
        params["duration"] = duration
    try:
        data = _meta_json(_build_url("https://lrclib.net/api/get", params))
        if isinstance(data, dict) and (data.get("syncedLyrics") or data.get("plainLyrics")):
            return [data]
    except (CommandError, HTTPError, URLError, TimeoutError, OSError, ValueError):
        pass
    search: dict = {"q": f"{artist} {title}".strip() or title}
    if artist:
        search["artist_name"] = artist
    search["track_name"] = title
    data = _meta_json(_build_url("https://lrclib.net/api/search", search))
    return [item for item in (data if isinstance(data, list) else []) if isinstance(item, dict)]


def _lyrics_ovh_blocking(artist: str, title: str) -> list[dict]:
    data = _meta_json(
        f"https://api.lyrics.ovh/v1/{quote(artist, safe='')}/{quote(title, safe='')}"
    )
    text = data.get("lyrics") if isinstance(data, dict) else ""
    if not text:
        raise CommandError("La letra no está en lyrics.ovh")
    return [{"plainLyrics": str(text), "syncedLyrics": "", "source": "lyrics.ovh"}]


def parse_lrc(text: str) -> list[tuple[float, str]]:
    """Convierte un LRC en [(segundos, línea)] ordenado, respetando el offset."""
    entries: list[tuple[float, str]] = []
    offset = 0.0
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.lower().startswith("[offset:"):
            numbers = re.findall(r"-?\d+", line)
            offset = _as_int(numbers[0]) / 1000 if numbers else 0.0
            continue
        stamps = LRC_TIME.findall(line)
        if not stamps:
            continue
        content = LRC_TIME.sub("", line).strip()
        if not content:
            continue
        for minutes, seconds, fraction in stamps:
            ms = _as_int(fraction.ljust(3, "0")) if fraction else 0
            entries.append(
                (max(0.0, int(minutes) * 60 + int(seconds) + ms / 1000 + offset), content)
            )
    entries.sort(key=lambda pair: pair[0])
    return entries


async def synced_lyrics(artist: str, title: str, album: str = "", duration: int = 0) -> dict:
    """Letra con tiempos (LRCLIB) o, si no hay, letra normal (lyrics.ovh)."""
    result = {"synced": "", "plain": "", "lines": [], "source": ""}
    items = await _meta_call("lrclib", "LRCLIB (letras)", _lrclib_blocking, artist, title, album, duration)
    if not items:
        items = []
    best = None
    for item in items:
        if item.get("syncedLyrics"):
            if best is None or (
                duration and item.get("duration")
                and abs(_as_int(item["duration"]) - duration) < abs(_as_int(best.get("duration")) - duration)
            ):
                best = item
    if best is None:
        best = next((item for item in items if item.get("plainLyrics")), None)
    if best:
        result["synced"] = str(best.get("syncedLyrics") or "")
        result["plain"] = str(best.get("plainLyrics") or "")
        result["lines"] = parse_lrc(result["synced"]) if result["synced"] else []
        result["source"] = "LRCLIB"
    if not result["synced"] and not result["plain"]:
        extra = await _meta_call(
            "lyricsovh", "lyrics.ovh", _lyrics_ovh_blocking, artist, title
        )
        if extra and isinstance(extra[0], dict):
            result["plain"] = str(extra[0].get("plainLyrics") or "")
            result["source"] = "lyrics.ovh"
    return result


async def send_lyrics(message, info: dict) -> bool:
    """Manda la letra como texto normal: sin archivos .lrc y sin decir de dónde sale."""
    artist = str(info.get("artist") or "")
    title = str(info.get("title") or "")
    if not title:
        return False
    try:
        lyrics = await synced_lyrics(
            artist, title, str(info.get("album") or ""), _as_int(info.get("duration"))
        )
    except CommandError:
        return False
    body = str(lyrics.get("plain") or "").strip()
    if not body and lyrics.get("lines"):
        body = "\n".join(text for _, text in lyrics["lines"]).strip()
    if not body and lyrics.get("synced"):
        body = "\n".join(
            re.sub(r"\[[^\]]*\]", "", line).strip()
            for line in str(lyrics["synced"]).splitlines()
            if line.strip()
        ).strip()
    if not body:
        return False
    header = f"🎤 {title}" + (f" — {artist}" if artist else "")
    try:
        await message.reply_text(truncate(f"{header}\n\n{body}"))
    except TelegramError:
        return False
    return True


async def send_song(
    message,
    url: str,
    artist: str,
    title: str,
    album: str = "",
    duration: int = 0,
    filename: str = "audio.mp3",
    job=None,
    cancelled=None,
    progress=None,
    extra: str = "",
) -> bool:
    """Baja un audio y le pone portada y todos sus datos en las etiquetas internas."""
    info = await song_metadata(artist, title, album, duration, job=job)
    if job is not None:
        job.stage = "Etiquetando el audio con la portada y los datos"
    cover = info.get("cover") if isinstance(info.get("cover"), bytes) else None
    caption = song_caption(info, extra)
    info.pop("cover", None)
    ok = await send_media_safely(
        message,
        "audio",
        url,
        song_filename(info, filename),
        caption,
        cancelled,
        progress,
        info,
        cover,
        _thumbnail(cover),
    )
    return ok


def find_youtube_url(text: str) -> str | None:
    match = re.search(
        r"((?:https?://)?(?:www\.|m\.)?(?:youtube\.com|youtu\.be)/[^\s]+)", text, re.I
    )
    if not match:
        return None
    url = match.group(1)
    return url if url.lower().startswith("http") else "https://" + url


async def youtube_link(target: str) -> str:
    """Devuelve el enlace del vídeo: el que mandó el usuario o el primero de /api/youtube."""
    link = find_youtube_url(target)
    if link:
        return link
    data = await yoyo_json("/api/youtube", {"q": target})
    items = data if isinstance(data, list) else [data] if isinstance(data, dict) else []
    for item in items:
        candidate = item.get("videoUrl") or item.get("url")
        if candidate:
            return str(candidate)
    raise CommandError(f"No encontré ningún vídeo para «{target}».")


def _size_bytes(value: object) -> int:
    digits = re.sub(r"[^0-9]", "", str(value or ""))
    return int(digits) if digits else 0


def _resolution(value: object) -> int:
    match = re.search(r"(\d{3,4})p", str(value or ""))
    return int(match.group(1)) if match else 0


QUALITY_HEIGHTS = (144, 240, 360, 480, 720, 1080, 1440, 2160)


def split_quality(text: str) -> tuple[str, int | None]:
    """Separa una calidad tipo «360» o «720p» del resto (devuelve texto y altura)."""
    tokens = text.split()
    for index, token in enumerate(tokens):
        match = re.fullmatch(r"(\d{3,4})p?", token.strip().lower())
        if not match:
            continue
        height = int(match.group(1))
        if height not in QUALITY_HEIGHTS:
            continue
        rest = " ".join(tokens[:index] + tokens[index + 1 :]).strip()
        if rest:
            return rest, height
    return text, None


def youtube_candidates(
    info: dict, want: str, height: int | None = None
) -> list[dict]:
    """Enlaces ordenados por preferencia: audio m4a/mp3 o MP4 desde 360p."""
    items = info.get("results") or []
    if want == "audio":
        options = [
            item
            for item in items
            if item.get("download") and str(item.get("type", "")).lower() == "audio"
        ]
        preferred = [
            item
            for item in options
            if str(item.get("extension", "")).lower() in ("mp3", "m4a")
        ]
        return preferred + [item for item in options if item not in preferred]
    videos = [
        item
        for item in items
        if item.get("download")
        and str(item.get("type", "")).lower() == "video"
        and str(item.get("extension", "")).lower() == "mp4"
    ]
    if not videos:
        videos = [
            item
            for item in items
            if item.get("download") and str(item.get("type", "")).lower() == "video"
        ]
    videos.sort(
        key=lambda item: (_resolution(item.get("quality")) or 10000, _size_bytes(item.get("fileSize")))
    )
    if height:
        # Calidades que pide el usuario, de la más alta a la más baja, y
        # primero las que caben en la subida de Telegram.
        matching = [
            item
            for item in videos
            if 0 < _resolution(item.get("quality")) <= height
        ]
        if matching:
            matching.sort(key=lambda item: _resolution(item.get("quality")), reverse=True)
            fits = [
                item
                for item in matching
                if not _size_bytes(item.get("fileSize"))
                or _size_bytes(item.get("fileSize")) <= YOYO_MAX_UPLOAD
            ]
            return fits + [item for item in matching if item not in fits]
        return videos
    # Prefiero la calidad más baja que siga viéndose bien (360p o más).
    good = [item for item in videos if _resolution(item.get("quality")) >= 360]
    return good + [item for item in videos if item not in good]


def pick_youtube_media(info: dict, want: str) -> dict | None:
    candidates = youtube_candidates(info, want)
    return candidates[0] if candidates else None


async def youtube_download(update: Update, context: ContextTypes.DEFAULT_TYPE, want: str) -> None:
    usage = (
        "/mp3 <enlace o búsqueda>"
        if want == "audio"
        else "/mp4 [calidad] <enlace o búsqueda>   ej. /mp4 360 https://youtu.be/xxxx"
        "   (calidades: 144, 240, 360, 480, 720, 1080, 1440, 2160)"
    )
    raw = require_args(context, usage)
    target, height = split_quality(raw)
    if want == "audio":
        height = None
    message = update.effective_message
    fmt = "mp3" if want == "audio" else "mp4"
    label = f"{fmt.upper()} · {target[:70]}"
    problems: list[str] = []
    async with download_task(update, label) as job:
        link = await youtube_link(target)
        video_id = youtube_video_id(link) or youtube_video_id(target)
        job.stage = "Leyendo la ficha del vídeo"
        details: dict = {}
        if video_id:
            try:
                details = await youtube_details(video_id)
            except CommandError:
                details = {}
            if not details.get("thumbnail"):
                details["thumbnail"] = f"https://i.ytimg.com/vi/{video_id}/maxresdefault.jpg"
            details["video_id"] = video_id
        video_thumb = await video_cover(details) if details and want == "video" else None

        def audio_parts(source_title: str) -> tuple[str, str, str]:
            artist_guess, title_guess = split_song_title(source_title)
            channel = str(details.get("channel") or "")
            extra = (
                f"▶️ YouTube: {channel}"
                if channel and fold(channel) != fold(artist_guess)
                else ""
            )
            return artist_guess, title_guess, extra

        job.stage = "Pidiendo los enlaces a YOSOYYO"
        try:
            info = await yoyo_json("/api/youtube/v2", {"url": link, "format": fmt})
            if not isinstance(info, dict):
                raise CommandError("La API no devolvió información de ese vídeo.")
            candidates = youtube_candidates(info, want, height)
            if not candidates:
                raise CommandError("No hay enlaces de descarga para ese vídeo. Prueba con otro.")
            full_title = str(details.get("title") or info.get("title") or target)
            job.stage = "Descargando y subiendo el archivo"
            for chosen in candidates[:5]:
                _dl_check(job)
                job.begin()
                extension = str(
                    chosen.get("extension") or ("m4a" if want == "audio" else "mp4")
                )
                resolution = _resolution(chosen.get("quality")) if want == "video" else 0
                if want == "audio":
                    artist_guess, title_guess, extra = audio_parts(full_title)
                    ok = await send_song(
                        message,
                        str(chosen["download"]),
                        artist_guess,
                        title_guess,
                        duration=_as_int(details.get("duration"))
                        or _as_int(info.get("duration")),
                        filename=f"youtube.{extension}",
                        job=job,
                        cancelled=_dl_stopped(job),
                        progress=job.track,
                        extra=extra,
                    )
                else:
                    ok = await send_media_safely(
                        message,
                        "video",
                        str(chosen["download"]),
                        f"youtube.{extension}",
                        video_caption(details or {"title": full_title}, resolution),
                        _dl_stopped(job),
                        job.track,
                        thumb=video_thumb,
                    )
                if ok:
                    return
            problems.append("los enlaces de YOSOYYO no descargaron")
        except DownloadCancelled:
            raise
        except CommandError as exc:
            problems.append(str(exc))
        _dl_check(job)
        if not video_id:
            raise CommandError(problems[-1] if problems else "No pude leer ese enlace.")
        job.stage = "Probando otro proveedor de descarga" + (
            " (este no deja elegir calidad)" if height else ""
        )
        try:
            media = await tubeapi_media(video_id, fmt, cancelled=_dl_stopped(job))
        except DownloadCancelled:
            raise
        except CommandError as exc:
            raise CommandError(
                f"{problems[-1]}\n{exc}" if problems else str(exc)
            )
        job.stage = "Subiendo el archivo a Telegram"
        job.begin()
        media_title = str(media.get("title") or details.get("title") or target)
        if want == "audio":
            artist_guess, title_guess, extra = audio_parts(media_title)
            ok = await send_song(
                message,
                media["url"],
                artist_guess,
                title_guess,
                duration=_as_int(media.get("duration")) or _as_int(details.get("duration")),
                filename="youtube.mp3",
                job=job,
                cancelled=_dl_stopped(job),
                progress=job.track,
                extra=extra,
            )
        else:
            ok = await send_media_safely(
                message,
                "video",
                media["url"],
                "youtube.mp4",
                video_caption(details or {"title": media_title}),
                _dl_stopped(job),
                job.track,
                thumb=video_thumb,
            )
        if ok:
            return
        raise CommandError(
            "No pude subir el archivo, pero este enlace directo sí funciona "
            f"(caduca en unos minutos):\n{media['url']}"
        )


async def cmd_mp3(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await youtube_download(update, context, "audio")


async def cmd_mp4(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await youtube_download(update, context, "video")


# --------------------------------------------------------------------------
# TubeAPI / y2mate.gs: segundo proveedor para bajar audio o vídeo de YouTube
# Adaptado del scraper de Daps (xyrcodex):
# https://gist.github.com/XyrexxArchive/adfa044d8e065e94e725ffe862d450bb
# --------------------------------------------------------------------------
TUBEAPI_KEY = "66d0abdc85f3b52ac9df11d95ebce90a"
TUBEAPI_WORKER = "https://royal-forest-deb8.holy-breeze-fec5.workers.dev/"
TUBEAPI_HEADERS = {"Referer": "https://tubeapi.org/", "Origin": "https://tubeapi.org"}
YT_ID_PATTERN = re.compile(
    r"(?:youtu\.be/|youtube\.com/(?:embed/|live/|shorts/|v/)"
    r"|[?&]v=)([A-Za-z0-9_-]{11})"
)


def youtube_video_id(text: str) -> str | None:
    """Saca el ID de 11 caracteres de un enlace de YouTube."""
    clean = (text or "").strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", clean):
        return clean
    match = YT_ID_PATTERN.search(clean)
    return match.group(1) if match else None


def _tubeapi_json(params: dict, timeout: int = 45, attempts: int = 3) -> dict:
    """GET al worker de TubeAPI con reintentos (a veces devuelve 500 pasajero)."""
    url = _build_url(TUBEAPI_WORKER, params)
    status, body = 0, b""
    data: object = None
    for attempt in range(1, attempts + 1):
        status, body, _ = _fetch_url(
            url, "application/json", timeout, extra_headers=TUBEAPI_HEADERS
        )
        try:
            data = json.loads(body.decode("utf-8", "replace"))
        except ValueError:
            data = None
        if isinstance(data, dict) and status == 200:
            break
        if attempt < attempts:
            time.sleep(1.5)
    if not isinstance(data, dict):
        raise CommandError(f"TubeAPI respondió HTTP {status} y no era JSON.")
    if status != 200 or data.get("status") == "fail":
        detail = data.get("message") or data.get("error") or str(data)[:120]
        raise CommandError(f"TubeAPI falló (HTTP {status}): {detail}")
    return data


def tubeapi_media_blocking(
    video_id: str, fmt: str, poll_seconds: int = 4, max_polls: int = 30, cancelled=None
) -> dict:
    """Pide la conversión y espera hasta que TubeAPI devuelva el archivo final."""
    started = time.time()
    init = _tubeapi_json(
        {
            "v": video_id,
            "f": fmt,
            "e": "i",
            "api_key": TUBEAPI_KEY,
            "_": int(started * 1000),
        }
    )
    status_url = str(init.get("statusUrl") or "")
    if not status_url:
        raise CommandError("TubeAPI no devolvió la URL de progreso.")
    encoded = base64.b64encode(status_url.encode()).decode()
    title = str(init.get("title") or "YouTube")
    duration = int(init.get("duration") or 0)
    for _ in range(max_polls):
        if cancelled is not None and cancelled():
            raise DownloadCancelled("Descarga cancelada ⛔️")
        data = _tubeapi_json(
            {
                "u": encoded,
                "e": "p",
                "api_key": TUBEAPI_KEY,
                "_": int(time.time() * 1000),
            }
        )
        if data.get("status") == "completed" and data.get("downloadUrl"):
            return {
                "url": str(data["downloadUrl"]),
                "title": str(data.get("title") or title),
                "duration": int(data.get("duration") or duration),
                "seconds": int(time.time() - started),
            }
        time.sleep(poll_seconds)
    raise CommandError("TubeAPI tardó demasiado en convertir ese vídeo.")


async def tubeapi_media(video_id: str, fmt: str, cancelled=None) -> dict:
    check_provider("tubeapi")
    try:
        media = await asyncio.to_thread(
            tubeapi_media_blocking, video_id, fmt, 4, 30, cancelled
        )
    except DownloadCancelled:
        raise
    except (CommandError, HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
        provider_fail("tubeapi", "TubeAPI", exc)
        raise
    provider_ok("tubeapi", "TubeAPI")
    return media


async def cmd_spotify(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = require_args(context, "/spotify <búsqueda>   ej. /spotify a thousand years")
    result = await yoyo_json("/api/spotifysearch", {"q": query})
    tracks = (result.get("tracks") or []) if isinstance(result, dict) else []
    if not tracks:
        raise CommandError(f"No encontré canciones de «{query}» en Spotify.")
    lines = [f"🎧 Spotify: {query}", ""]
    for track in tracks[:5]:
        artists = track.get("artists") or []
        names = ", ".join(str(a.get("name")) for a in artists if isinstance(a, dict))
        duration = int(track.get("duration_ms") or 0)
        stamp = f"{duration // 60000}:{duration // 1000 % 60:02d}" if duration else "?"
        lines.append(f"• {track.get('name')} — {names or '?'} ({stamp})")
        if track.get("url"):
            lines.append(f"  🔗 {track.get('url')}")
    await update.effective_message.reply_text(truncate("\n".join(lines)))


async def cmd_spotifydl(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    link = require_args(context, "/spotifydl <enlace de la canción>")
    result = await yoyo_json("/api/spotifydl", {"url": link}, timeout=240)
    download = result.get("dl") if isinstance(result, dict) else None
    if not download:
        raise CommandError(
            "No pude descargar esa canción de Spotify. Prueba con otro enlace."
        )
    title = str(result.get("title") or "Spotify")
    author = str(result.get("author") or "")
    ok = await send_song(
        update.effective_message,
        str(download),
        author,
        title,
        filename="spotify.mp3",
        extra="🟢 Spotify",
    )
    if not ok:
        raise CommandError(f"No pude enviar el audio. Enlace directo:\n{download}")


async def cmd_pinterest(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = require_args(context, "/pinterest <búsqueda>   ej. /pinterest zhao lusi")
    items = await yoyo_json("/api/pinterest", {"q": query, "limite": 6})
    if not isinstance(items, list) or not items:
        raise CommandError(f"No encontré imágenes de «{query}» en Pinterest.")
    message = update.effective_message
    sent = 0
    for item in items[:4]:
        image = item.get("descarga") or item.get("url")
        if not image:
            continue
        caption = f"📌 {item.get('titulo') or query}"
        if item.get("autor"):
            caption += f"\n👤 {item.get('autor')}"
        try:
            await message.reply_photo(photo=image, caption=caption[:1000])
            sent += 1
        except TelegramError:
            continue
    if not sent:
        raise CommandError("Pinterest devolvió resultados, pero no pude enviar las imágenes.")


async def cmd_instagram(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    link = require_args(context, "/instagram <enlace del post>")
    result = await yoyo_json("/api/instagram", {"url": link})
    media = (result.get("media") or []) if isinstance(result, dict) else []
    if not media:
        raise CommandError("No encontré foto o vídeo en ese enlace de Instagram.")
    message = update.effective_message
    title = str(result.get("title") or "Instagram")
    caption = f"📸 {title}"
    if result.get("username"):
        caption += f"\n👤 {result.get('username')}"
    sent = 0
    for item in media[:4]:
        url = item.get("url") if isinstance(item, dict) else None
        if not url:
            continue
        try:
            if str(item.get("type") or "").lower() == "video":
                await message.reply_video(video=url, caption=caption[:1000])
            else:
                await message.reply_photo(photo=url, caption=caption[:1000])
            sent += 1
        except TelegramError:
            continue
    if not sent:
        raise CommandError("Instagram devolvió contenido, pero Telegram no pudo abrirlo.")


async def cmd_facebook(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    link = require_args(context, "/facebook <enlace del vídeo o reel>")
    result = await yoyo_json("/api/facebook", {"url": link})
    if not isinstance(result, dict):
        raise CommandError("Facebook no devolvió datos de ese enlace.")
    links = result.get("links") or {}
    video = (links.get("HD") or links.get("SD")) if isinstance(links, dict) else None
    title = str(result.get("title") or "Facebook")
    if not video:
        raise CommandError("No encontré el vídeo en ese enlace de Facebook.")
    try:
        await update.effective_message.reply_video(video=video, caption=f"🎬 {title}"[:1000])
    except TelegramError:
        raise CommandError(f"No pude enviar el vídeo. Enlace directo:\n{video}")


# --------------------------------------------------------------------------
# TikTok: descargar sin marca de agua o buscar vídeos (tikwm.com)
# Adaptado del comando de Gawr Gura Bot (Node/WhatsApp) a python-telegram-bot.
# --------------------------------------------------------------------------
TIKTOK_API = "https://www.tikwm.com/api"
TIKTOK_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "es-419,es;q=0.9",
    "Referer": "https://www.tikwm.com/",
}
TIKTOK_GAP = 1.25  # su API aguanta más o menos una petición cada 1,25 s
TIKTOK_CACHE_SECONDS = 180
TIKTOK_SEARCH_COUNT = 20
TIKTOK_SEND_RESULTS = 3  # cuántos vídeos de la búsqueda mando
TIKTOK_ALBUM_BYTES = 60 * 1024 * 1024  # tope de todo el álbum en memoria
TIKTOK_URL = re.compile(
    r"^(?:https?://)?(?:www\.|vm\.|vt\.|m\.)?(?:tiktok\.com|douyin\.com)/", re.I
)

_TIKTOK_LOCK = asyncio.Lock()
_TIKTOK_LAST_CALL = 0.0
_TIKTOK_CACHE: dict[str, tuple[float, dict]] = {}


def _tiktok_cache_get(key: str) -> dict | None:
    hit = _TIKTOK_CACHE.get(key)
    if not hit:
        return None
    stamp, value = hit
    if time.time() - stamp > TIKTOK_CACHE_SECONDS:
        _TIKTOK_CACHE.pop(key, None)
        return None
    return value


def _tiktok_cache_put(key: str, value: dict) -> None:
    _TIKTOK_CACHE[key] = (time.time(), value)
    while len(_TIKTOK_CACHE) > 50:
        _TIKTOK_CACHE.pop(next(iter(_TIKTOK_CACHE)))


def _tiktok_clean(item: dict) -> dict:
    """Deja la respuesta de tikwm en algo cómodo de usar."""
    author = item.get("author") if isinstance(item.get("author"), dict) else {}
    music = item.get("music_info") if isinstance(item.get("music_info"), dict) else {}
    images = item.get("images") if isinstance(item.get("images"), list) else []
    video_id = str(item.get("id") or item.get("video_id") or "")
    unique = str(author.get("unique_id") or "")
    link = (
        f"https://www.tiktok.com/@{unique}/video/{video_id}"
        if unique and video_id
        else ""
    )
    return {
        "id": video_id,
        "title": re.sub(r"\s+", " ", str(item.get("title") or "")).strip(),
        "duration": _as_int(item.get("duration")),
        "video": str(item.get("play") or item.get("video") or ""),
        "images": [str(image) for image in images if image],
        "audio": str(item.get("music") or music.get("play") or ""),
        "cover": str(item.get("cover") or ""),
        "plays": _as_int(item.get("play_count")),
        "url": link,
        "author": str(author.get("nickname") or ""),
        "unique": unique,
    }


def _tiktok_get(url: str, xhr: bool = False) -> dict:
    """GET a tikwm que devuelve el JSON ya comprobado (lanza CommandError)."""
    headers = dict(TIKTOK_HEADERS)
    if xhr:
        headers["X-Requested-With"] = "XMLHttpRequest"
    status, body, _ = _fetch_url(
        url, "application/json, text/plain, */*", 30, extra_headers=headers
    )
    if status != 200:
        raise CommandError(f"TikTok respondió HTTP {status}.")
    try:
        data = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        raise CommandError("TikTok devolvió una respuesta que no entiendo.")
    if not isinstance(data, dict):
        raise CommandError("TikTok devolvió una respuesta que no entiendo.")
    if data.get("code") != 0:
        raise CommandError(str(data.get("msg") or "TikTok no aceptó esa petición."))
    return data


def _tiktok_is_limit(error: object) -> bool:
    return bool(re.search(r"api limit|rate limit|too many", str(error), re.I))


async def _tiktok_wait() -> None:
    """Respeta el hueco entre peticiones que pide la API de tikwm."""
    global _TIKTOK_LAST_CALL
    async with _TIKTOK_LOCK:
        wait = _TIKTOK_LAST_CALL + TIKTOK_GAP - time.time()
        if wait > 0:
            await asyncio.sleep(wait)
        _TIKTOK_LAST_CALL = time.time()


async def _tiktok_call(url: str, xhr: bool = False) -> dict:
    """Una llamada con su ritmo, su reintento si hay límite y su salud apuntada."""
    check_provider("tiktok")
    data: dict = {}
    for attempt in range(2):
        await _tiktok_wait()
        try:
            data = await asyncio.to_thread(_tiktok_get, url, xhr)
            break
        except CommandError as exc:
            if attempt == 0 and _tiktok_is_limit(exc):
                await asyncio.sleep(TIKTOK_GAP + 0.25)
                continue
            provider_fail("tiktok", "TikTok", exc)
            raise
        except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
            provider_fail("tiktok", "TikTok", exc)
            raise CommandError(f"No pude contactar con TikTok: {exc}")
    provider_ok("tiktok", "TikTok")
    return data


async def tiktok_video(link: str) -> dict:
    """Ficha del vídeo (sin marca de agua) a partir de su enlace."""
    link = link.strip()
    key = f"v|{link}"
    cached = _tiktok_cache_get(key)
    if cached is not None:
        return cached
    if not re.match(r"^https?://", link, re.I):
        link = "https://" + link.lstrip("/")
    data = await _tiktok_call(_build_url(f"{TIKTOK_API}/", {"url": link, "hd": "1"}))
    item = data.get("data")
    if not isinstance(item, dict) or not item:
        raise CommandError("Ese vídeo no existe, es privado o lo borraron.")
    if item.get("status") == "pending" or str(item.get("video_id") or "") == "0":
        raise CommandError("El vídeo aún se está procesando; inténtalo otra vez.")
    clean = _tiktok_clean(item)
    _tiktok_cache_put(key, clean)
    return clean


async def tiktok_search(keywords: str) -> list[dict]:
    """Busca vídeos en TikTok y devuelve las fichas ya limpias."""
    count = max(1, min(50, TIKTOK_SEARCH_COUNT))
    key = f"s|{keywords.strip().lower()}|{count}"
    cached = _tiktok_cache_get(key)
    if cached is not None:
        return cached.get("videos") or []
    data = await _tiktok_call(
        _build_url(
            f"{TIKTOK_API}/feed/search/",
            {
                "keywords": keywords.strip(),
                "count": str(count),
                "cursor": "0",
                "web": "1",
                "hd": "1",
            },
        ),
        xhr=True,
    )
    payload = data.get("data") if isinstance(data.get("data"), dict) else {}
    videos = [
        _tiktok_clean(video)
        for video in payload.get("videos") or []
        if isinstance(video, dict)
    ]
    videos = [v for v in videos if v["video"] or v["url"] or v["images"]]
    _tiktok_cache_put(key, {"videos": videos})
    return videos


def tiktok_caption(item: dict) -> str:
    lines = [f"🎬 {item['title'] or 'Vídeo de TikTok'}"]
    who = item["author"] or item["unique"]
    if item["unique"]:
        who = (
            f"{who} (@{item['unique']})"
            if who and who != item["unique"]
            else f"@{item['unique']}"
        )
    if who:
        lines.append(f"👤 {who}")
    bits = []
    if item["duration"]:
        bits.append(pretty_duration(item["duration"]))
    if item["plays"]:
        bits.append(f"{item['plays']:,} reproducciones".replace(",", "."))
    if bits:
        lines.append("📊 " + " · ".join(bits))
    return truncate("\n".join(lines), 1000)


async def tiktok_send(message, item: dict, job: "DownloadJob") -> bool:
    """Manda el vídeo o el carrusel de fotos de un resultado de TikTok."""
    caption = tiktok_caption(item)
    if item["images"]:
        fotos = item["images"][:10]
        try:
            if len(fotos) == 1:
                await message.reply_photo(photo=fotos[0], caption=caption)
            else:
                await message.reply_media_group(
                    media=[
                        InputMediaPhoto(media=foto, caption=caption if index == 0 else None)
                        for index, foto in enumerate(fotos)
                    ]
                )
            return True
        except TelegramError:
            return False
    if not re.match(r"^https?://", item["video"] or "", re.I):
        return False
    filename = f"tiktok_{item['id'] or uuid.uuid4().hex[:8]}.mp4"
    return await send_media_safely(
        message,
        "video",
        item["video"],
        filename,
        caption,
        _dl_stopped(job),
        job.track,
    )


def _tiktok_filename(item: dict) -> str:
    return f"tiktok_{item['id'] or uuid.uuid4().hex[:8]}.mp4"


async def tiktok_send_album(message, items: list[dict], job: "DownloadJob") -> int:
    """Manda los resultados de la búsqueda como un solo álbum de golpe.

    Si al final solo queda un vídeo se manda suelto (un álbum necesita 2).
    """
    videos: list[tuple[dict, bytes]] = []
    total = 0
    for item in items:
        _dl_check(job)
        if item["images"] or not re.match(r"^https?://", item["video"] or "", re.I):
            continue
        job.begin()
        blob = await asyncio.to_thread(
            _download_media, item["video"], _dl_stopped(job), job.track
        )
        _dl_check(job)
        if not blob:
            continue
        if videos and total + len(blob) > TIKTOK_ALBUM_BYTES:
            break
        videos.append((item, blob))
        total += len(blob)
    if not videos:
        return 0
    if len(videos) == 1:
        item, blob = videos[0]
        try:
            await message.reply_video(
                video=blob,
                filename=_tiktok_filename(item),
                caption=tiktok_caption(item)[:1000],
                supports_streaming=True,
            )
            return 1
        except TelegramError:
            return 0

    try:
        await message.reply_media_group(
            media=[
                InputMediaVideo(
                    media=blob,
                    filename=_tiktok_filename(item),
                    caption=tiktok_caption(item)[:1000],
                    supports_streaming=True,
                )
                for item, blob in videos
            ]
        )
        return len(videos)
    except TelegramError:
        return 0


async def cmd_tiktok(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    raw = require_args(
        context,
        "/tiktok <enlace o búsqueda>   ej. /tiktok https://vm.tiktok.com/xxxx "
        "o /tiktok gatos graciosos",
    )
    message = update.effective_message
    if TIKTOK_URL.match(raw.strip()):
        async with download_task(update, "TikTok · vídeo") as job:
            item = await tiktok_video(raw)
            _dl_check(job)
            job.stage = "Descargando y subiendo el vídeo"
            if not await tiktok_send(message, item, job):
                if not item["video"]:
                    raise CommandError("No encontré el vídeo en ese enlace de TikTok.")
                raise CommandError(
                    "No pude subir el vídeo, pero este enlace directo sí funciona:\n"
                    + item["video"]
                )
        return
    async with download_task(update, f"TikTok · {raw[:60]}") as job:
        videos = await tiktok_search(raw)
        if not videos:
            raise CommandError(f"No encontré vídeos de «{raw}» en TikTok.")
        job.stage = "Descargando los vídeos"
        resultados: list[dict] = []
        sent = 0
        for item in videos[:TIKTOK_SEND_RESULTS]:
            _dl_check(job)
            if not re.match(r"^https?://", item["video"] or "", re.I) and item["url"]:
                try:
                    item = await tiktok_video(item["url"])
                except CommandError:
                    continue
            if item["images"]:
                # Los carruseles de fotos van en su propio álbum.
                if await tiktok_send(message, item, job):
                    sent += 1
                continue
            resultados.append(item)
        sent += await tiktok_send_album(message, resultados, job)
        if not sent:
            raise CommandError(
                f"Encontré {len(videos)} vídeos de «{raw}», pero no pude bajar ninguno."
            )


# --- Núcleo ttplay (CASE): config, sesión, Kurigram/PyTgCalls, managers y backend ---
MIN_PYTHON = (3, 10)


PY_TGCALLS_VERSION = "3.0.1"


DISCONNECT_DELAY_SECONDS = 10.0


LEAVE_GROUP_DELAY_SECONDS = 60.0


LINK_ATTEMPT_TIMEOUT_SECONDS = 300.0


SESSION_STRING_ENV = "TTPLAY_SESSION_STRING"


SESSION_STRING_SUFFIX = ".string"


BOT_CREDENTIALS_FILE_NAME = "token.txt"


APPS_URL = "https://my.telegram.org/apps"


CREDENTIALS_ATTEMPT_TIMEOUT_SECONDS = 300.0


API_ID_PATTERN = re.compile(r"^\d{1,15}$")


API_HASH_PATTERN = re.compile(r"^[0-9a-fA-F]{32}$")


PHONE_PATTERN = re.compile(r"^\+?\d{6,16}$")


AUDIO_URL_PATTERN = re.compile(r"^https?://", re.I)


INVITE_LINK_PATTERN = re.compile(
    r"(?:t\.me/)?(?:\+|joinchat/)([A-Za-z0-9_-]+)"
)


class TTPlayError(Exception):
    """Error que se muestra tal cual en el chat."""


def _short_error(exc: object, limit: int = 120) -> str:
    text = str(exc) or exc.__class__.__name__
    return text if len(text) <= limit else text[: limit - 1] + "…"


@dataclass(frozen=True)
class TTCallConfig:
    api_id: int | None
    api_hash: str = field(repr=False)
    session_base: Path
    session_string: str = field(default="", repr=False)

    @property
    def session_file(self) -> Path:
        """Archivo SQLite de Kurigram (sesión antigua; solo compatibilidad)."""
        text = str(self.session_base)
        return Path(text if text.endswith(".session") else text + ".session")

    @property
    def session_string_file(self) -> Path:
        """Archivo local donde /vincular guarda la StringSession (0600)."""
        text = str(self.session_base)
        if text.endswith(".session"):
            text = text[: -len(".session")]
        return Path(text + SESSION_STRING_SUFFIX)

    @property
    def stored_session_string(self) -> str:
        """StringSession vigente: primero la de /vincular, luego la del entorno."""
        try:
            text = self.session_string_file.read_text(encoding="utf-8").strip()
        except OSError:
            text = ""
        return text or self.session_string

    @property
    def has_credentials(self) -> bool:
        return bool(self.api_id and self.api_hash)

    @property
    def has_session(self) -> bool:
        return bool(self.stored_session_string) or self.session_file.exists()


def bot_credentials_file(base_dir: str | Path | None = None) -> Path:
    """Archivo local del bot (token.txt): guarda el token y las claves de /ttplay."""
    base = Path(base_dir) if base_dir is not None else Path(__file__).resolve().parent
    return base / BOT_CREDENTIALS_FILE_NAME


def read_bot_credentials(path: str | Path) -> dict[str, str]:
    """Lee TTPLAY_API_ID y TTPLAY_API_HASH de token.txt; ignora el resto."""
    try:
        raw = Path(path).read_text(encoding="utf-8")
    except OSError:
        return {}
    values: dict[str, str] = {}
    for line in raw.splitlines():
        text = line.strip()
        if not text or text.startswith("#") or "=" not in text:
            continue
        key, value = text.split("=", 1)
        key = key.strip().upper()
        if key in ("TTPLAY_API_ID", "TTPLAY_API_HASH"):
            values[key] = value.strip().strip('"').strip("'")
    return values


def save_bot_credentials(
    path: str | Path, *, api_id: int | str, api_hash: str
) -> Path:
    """Guarda api_id y api_hash en token.txt sin tocar el token existente."""
    clean_id = str(api_id).strip()
    clean_hash = str(api_hash).strip()
    target = Path(path)
    try:
        current = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        current = ""
    except OSError as exc:
        raise TTPlayError(
            "No pude leer el archivo local de credenciales del bot."
        ) from exc
    kept: list[str] = []
    for line in current.splitlines():
        text = line.strip()
        if text and not text.startswith("#") and "=" in text:
            key = text.split("=", 1)[0].strip().upper()
            if key in ("TTPLAY_API_ID", "TTPLAY_API_HASH"):
                continue
        kept.append(line)
    while kept and not kept[-1].strip():
        kept.pop()
    kept.append(f"TTPLAY_API_ID={clean_id}")
    kept.append(f"TTPLAY_API_HASH={clean_hash}")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise TTPlayError(
            "No pude guardar las credenciales en el archivo local del bot."
        ) from exc
    tmp = target.with_name(f".{target.name}.tmp")
    try:
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write("\n".join(kept) + "\n")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, target)
    except OSError as exc:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise TTPlayError(
            "No pude guardar las credenciales en el archivo local del bot."
        ) from exc
    restrict_session_permissions(target)
    return target


def missing_credentials_message() -> str:
    """Mensaje común cuando faltan api_id y api_hash (nunca muestra valores)."""
    return (
        "Faltan TTPLAY_API_ID y TTPLAY_API_HASH. Envía /credenciales en el chat "
        f"privado con el bot (las claves se crean en {APPS_URL}) o define esas "
        "variables de entorno."
    )


def load_config(
    *,
    environ: dict[str, str] | None = None,
    base_dir: str | Path | None = None,
    credentials_file: str | Path | None = None,
) -> TTCallConfig:
    """Lee la configuración de /ttplay, /vincular y /credenciales.

    TTPLAY_API_ID y TTPLAY_API_HASH salen primero de token.txt (el archivo
    local del bot); si no están ahí, se usan las variables de entorno.
    """
    env = os.environ if environ is None else environ
    cred_path = (
        Path(credentials_file)
        if credentials_file is not None
        else bot_credentials_file(base_dir)
    )
    stored = read_bot_credentials(cred_path)

    def _parse_api_id(*candidates):
        for candidate in candidates:
            text = str(candidate or "").strip()
            if not text:
                continue
            try:
                return int(text)
            except ValueError:
                continue
        return None

    api_id = _parse_api_id(stored.get("TTPLAY_API_ID"), env.get("TTPLAY_API_ID"))
    api_hash = str(
        stored.get("TTPLAY_API_HASH") or env.get("TTPLAY_API_HASH") or ""
    ).strip()
    raw_session = str(env.get("TTPLAY_SESSION") or "").strip()
    session_string = str(env.get(SESSION_STRING_ENV) or "").strip()
    base = Path(base_dir) if base_dir is not None else Path(__file__).resolve().parent
    session_base = (
        Path(raw_session).expanduser() if raw_session else base / "ttplay_session"
    )
    return TTCallConfig(
        api_id=api_id,
        api_hash=api_hash,
        session_base=session_base,
        session_string=session_string,
    )


def restrict_session_permissions(path: Path) -> None:
    """Deja el archivo de sesión solo para su dueño (0600)."""
    try:
        if path.exists():
            path.chmod(0o600)
    except OSError:
        pass


def save_session_string(config: TTCallConfig, value: str) -> Path:
    """Guarda la StringSession en local con permisos 0600 y escritura atómica."""
    clean = str(value or "").strip()
    if not clean:
        raise TTPlayError("La sesión de Telegram está vacía; no la guardé.")
    path = config.session_string_file
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise TTPlayError(
            f"No pude guardar la sesión: {_short_error(exc)}"
        ) from exc
    tmp = path.with_name(f".{path.name}.tmp")
    try:
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(clean + "\n")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, path)
    except OSError as exc:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise TTPlayError(
            f"No pude guardar la sesión: {_short_error(exc)}"
        ) from exc
    restrict_session_permissions(path)
    return path


def _kurigram_client(config: TTCallConfig, *, session_string: str | None = None):
    """Crea el cliente Kurigram con la StringSession configurada."""
    from pyrogram import Client

    session_base = Path(config.session_base)
    name = session_base.name
    if name.endswith(".session"):
        name = name[: -len(".session")]
    string = (
        config.stored_session_string
        if session_string is None
        else str(session_string or "").strip()
    )
    if string:
        # Con session_string, Kurigram usa un SQLite en memoria: no toca disco.
        return Client(
            name,
            api_id=config.api_id,
            api_hash=config.api_hash,
            session_string=string,
            workdir=session_base.parent,
        )
    if config.session_file.exists():
        # Sesión SQLite antigua de Kurigram: se migra al iniciar sesión.
        return Client(
            name,
            api_id=config.api_id,
            api_hash=config.api_hash,
            workdir=session_base.parent,
        )
    # Sin sesión guardada: cliente en memoria para no crear un SQLite nuevo.
    return Client(
        name,
        api_id=config.api_id,
        api_hash=config.api_hash,
        in_memory=True,
        workdir=session_base.parent,
    )


async def _export_session_string(client: Any) -> str:
    """Exporta la StringSession de un cliente Kurigram ya autorizado."""
    export = getattr(client, "export_session_string", None)
    if export is None:
        return ""
    return str(await export() or "").strip()


async def _close_client(client: Any) -> None:
    """Cierra un cliente Kurigram esté conectado o inicializado."""
    if client is None:
        return
    try:
        if getattr(client, "is_initialized", False):
            stop = getattr(client, "stop", None)
            if stop is not None:
                await stop()
                return
        await client.disconnect()
    except Exception:
        try:
            await client.disconnect()
        except Exception:
            pass


async def _refresh_dialogs(client: Any) -> None:
    """Recorre los diálogos de Kurigram para refrescar los chats conocidos."""
    getter = getattr(client, "get_dialogs", None)
    if getter is None:
        return
    result = getter()
    if hasattr(result, "__aiter__"):
        async for _ in result:
            pass
    else:
        await result


def authorize_request(chat_type: str) -> None:
    """Cualquier miembro puede usar /ttplay, pero solo en grupos."""
    if str(chat_type or "").lower() not in ("group", "supergroup"):
        raise TTPlayError("Este comando solo funciona en grupos.")


def dependency_blockers(
    *,
    python_version: tuple[int, ...],
    tgcalls_version: str | None,
    has_kurigram: bool,
    has_ffmpeg: bool,
    has_credentials: bool,
    has_session: bool,
) -> list[str]:
    """Lista de bloqueos claros; si hay alguno, no se improvisa."""
    blockers: list[str] = []
    if tuple(python_version)[:2] < MIN_PYTHON:
        current = ".".join(str(part) for part in tuple(python_version)[:2])
        wanted = ".".join(str(part) for part in MIN_PYTHON)
        blockers.append(
            f"Hace falta Python {wanted} o superior (este entorno usa {current})."
        )
    if not has_kurigram or not tgcalls_version:
        blockers.append(
            "Falta instalar py-tgcalls==3.0.1 y kurigram==2.2.28 "
            "(mira requirements.txt)."
        )
    elif tgcalls_version != PY_TGCALLS_VERSION:
        blockers.append(
            f"py-tgcalls instalado es {tgcalls_version}; esta implementación "
            f"usa la versión estable {PY_TGCALLS_VERSION}, sin preliminares."
        )
    if not has_ffmpeg:
        blockers.append(
            "Falta ffmpeg en el servidor; PyTgCalls lo necesita para el audio."
        )
    if not has_credentials:
        blockers.append(missing_credentials_message())
    if not has_session:
        blockers.append(
            "No hay cuenta vinculada; abre el chat privado con el bot y envía "
            "/vincular <número>, ejecuta python ttplay_login.py en una consola "
            f"privada o define {SESSION_STRING_ENV}."
        )
    return blockers


def runtime_blockers(
    config: TTCallConfig,
    *,
    python_version: tuple[int, ...] | None = None,
    find_module=None,
    version_getter=None,
    find_ffmpeg=None,
) -> list[str]:
    """Comprueba Python, py-tgcalls 3.0.1, ffmpeg, credenciales y sesión."""
    version_info = sys.version_info
    py = (
        tuple(python_version)
        if python_version is not None
        else (version_info.major, version_info.minor)
    )
    finder = find_module or importlib.util.find_spec
    version_lookup = version_getter or metadata.version
    has_pyrogram = finder("pyrogram") is not None
    kurigram_version = None
    if has_pyrogram:
        try:
            kurigram_version = version_lookup("kurigram")
        except Exception:
            kurigram_version = None
    has_kurigram = bool(has_pyrogram and kurigram_version)
    has_pytgcalls = finder("pytgcalls") is not None
    tgcalls_version = None
    if has_pytgcalls:
        try:
            tgcalls_version = version_lookup("py-tgcalls")
        except Exception:
            tgcalls_version = None
    has_ffmpeg = bool((find_ffmpeg or shutil.which)("ffmpeg"))
    return dependency_blockers(
        python_version=py,
        tgcalls_version=tgcalls_version,
        has_kurigram=has_kurigram,
        has_ffmpeg=has_ffmpeg,
        has_credentials=config.has_credentials,
        has_session=config.has_session,
    )


def _status_name(value: Any) -> str:
    """Normaliza estados de PTB y de Kurigram (texto o enum)."""
    if value is None:
        return ""
    name = getattr(value, "name", None)
    text = str(name if name is not None else value)
    return text.rsplit(".", 1)[-1].strip().lower()


def bot_can_invite(member: Any) -> bool:
    """Si el bot puede crear enlaces de invitación en ese grupo."""
    status = _status_name(getattr(member, "status", None))
    if status in ("creator", "owner"):
        return True
    if status == "administrator":
        return bool(getattr(member, "can_invite_users", False))
    return False


def bot_can_promote(member: Any) -> bool:
    """Si el bot puede promocionar a otro usuario a administrador.

    En la Bot API el bot promueve con ``can_promote_members``; el dueño
    del grupo siempre puede. Esto decide si el bot intenta darle a la
    cuenta personal el permiso de llamadas antes de rendirse.
    """
    status = _status_name(getattr(member, "status", None))
    if status in ("creator", "owner"):
        return True
    if status == "administrator":
        return bool(getattr(member, "can_promote_members", False))
    return False


def member_is_in_chat(member: Any) -> bool:
    status = _status_name(getattr(member, "status", None))
    if status in ("creator", "owner", "administrator", "member"):
        return True
    if status == "restricted":
        return bool(getattr(member, "is_member", False))
    return False


def account_can_manage_call(permissions: Any) -> bool:
    """Derecho MTProto manage_call de la cuenta personal (no el del bot).

    Acepta ChatMember de Kurigram: el dueño siempre puede; un administrador
    necesita can_manage_video_chats (que corresponde a manage_call).
    """
    if permissions is None:
        return False
    if hasattr(permissions, "manage_call"):
        return bool(permissions.manage_call)
    status = _status_name(getattr(permissions, "status", None))
    if status in ("owner", "creator"):
        return True
    if status in ("left", "banned", "kicked"):
        return False
    privileges = getattr(permissions, "privileges", None)
    return bool(getattr(privileges, "can_manage_video_chats", False))


def invite_hash_from_link(link: str) -> str | None:
    match = INVITE_LINK_PATTERN.search(str(link or ""))
    return match.group(1) if match else None


async def _import_invite(client: Any, invite_hash: str) -> None:
    try:
        await client.join_chat(f"https://t.me/+{invite_hash}")
    except Exception as exc:
        name = exc.__class__.__name__
        if name == "UserAlreadyParticipant":
            return
        if name == "InviteHashExpired":
            raise TTPlayError(
                "El enlace de invitación caducó; inténtalo otra vez."
            ) from exc
        if name == "InviteHashInvalid":
            raise TTPlayError(
                "El enlace de invitación del bot no es válido."
            ) from exc
        raise TTPlayError(
            f"No pude unir la cuenta personal al grupo: {_short_error(exc)}"
        ) from exc


async def _read_permissions(
    client: Any, chat_id: int, account_id: int, refresh_fn=None
) -> Any:
    try:
        return await client.get_chat_member(chat_id, account_id)
    except Exception:
        if refresh_fn is None:
            raise
        # La sesión puede no conocer aún el grupo: refrescar diálogos y probar.
        await refresh_fn()
        return await client.get_chat_member(chat_id, account_id)


async def ensure_account_ready(
    client: Any,
    bot: Any,
    chat_id: int,
    account_id: int,
    *,
    join_fn=None,
    refresh_fn=None,
) -> Any:
    """Deja a la cuenta personal en el grupo y comprueba manage_call.

    Si no está en el grupo, el bot puede invitarla con createChatInviteLink
    solo si tiene can_invite_users; si no, se pide al owner que la agregue
    manualmente. Si está en el grupo pero le falta manage_call y el bot
    puede promocionar (can_promote_members o dueño), el bot mismo la hace
    administradora con can_manage_video_chats y vuelve a comprobar. Solo
    si el bot no puede promocionar se pide hacerlo a mano.
    """
    join = join_fn or (lambda invite_hash: _import_invite(client, invite_hash))
    in_group: bool | None = None
    member = None
    if bot is not None:
        try:
            member = await bot.get_chat_member(chat_id, account_id)
        except Exception:
            member = None
        if member is not None:
            in_group = member_is_in_chat(member)

    if in_group is False:
        if bot is None:
            raise TTPlayError(
                "La cuenta personal no está en el grupo. Pide al owner que "
                "la agregue manualmente."
            )
        try:
            bot_me = await bot.get_me()
            bot_member = await bot.get_chat_member(
                chat_id, int(getattr(bot_me, "id", 0) or 0)
            )
        except Exception as exc:
            raise TTPlayError(
                "No pude comprobar los permisos del bot en el grupo: "
                f"{_short_error(exc)}"
            ) from exc
        if not bot_can_invite(bot_member):
            raise TTPlayError(
                "La cuenta personal no está en el grupo y el bot no tiene el "
                "permiso can_invite_users. Pide al owner que agregue la "
                "cuenta personal manualmente."
            )
        try:
            link = await bot.create_chat_invite_link(
                chat_id, member_limit=1, name="ttplay"
            )
        except Exception as exc:
            raise TTPlayError(
                f"No pude crear un enlace de invitación: {_short_error(exc)}"
            ) from exc
        link_url = str(getattr(link, "invite_link", "") or "")
        invite_hash = invite_hash_from_link(link_url)
        if not invite_hash:
            raise TTPlayError(
                "El bot creó el enlace de invitación, pero no pude leer el código."
            )
        try:
            await join(invite_hash)
        except TTPlayError:
            try:
                await bot.revoke_chat_invite_link(chat_id, link_url)
            except Exception:
                pass
            raise

    try:
        permissions = await _read_permissions(
            client, chat_id, account_id, refresh_fn
        )
    except Exception as exc:
        if in_group is False:
            raise TTPlayError(
                "La cuenta personal sigue sin estar en el grupo después de la "
                "invitación. Pide al owner que la agregue manualmente."
            ) from exc
        raise TTPlayError(
            "No pude comprobar los permisos de la cuenta personal en el "
            f"grupo: {_short_error(exc)}"
        ) from exc
    status = _status_name(getattr(permissions, "status", None))
    if permissions is None or status in ("left", "banned", "kicked"):
        raise TTPlayError(
            "La cuenta personal no aparece en el grupo. Pide al owner que la "
            "agregue manualmente."
        )
    if not account_can_manage_call(permissions):
        # El bot intenta darle el permiso él mismo: la hace administradora
        # con can_manage_video_chats (= manage_call en MTProto) y
        # re-verifica. Si el bot tiene can_promote_members (o es el dueño)
        # Telegram acepta; si no, rechaza y el mensaje dice el motivo
        # exacto. No se depende de una lectura previa del permiso del bot:
        # si esa lectura falla, se intenta promocionar igual.
        promoted = False
        promote_note = ""
        if bot is None:
            promote_note = "el bot no está disponible para promocionarla"
        else:
            may_promote = True
            try:
                bot_me = await bot.get_me()
                bot_member = await bot.get_chat_member(
                    chat_id, int(getattr(bot_me, "id", 0) or 0)
                )
                may_promote = bot_can_promote(bot_member)
            except Exception as exc:
                promote_note = (
                    "no pude comprobar mi propio permiso "
                    f"({_short_error(exc)})"
                )
            if may_promote:
                try:
                    await bot.promote_chat_member(
                        chat_id,
                        int(account_id),
                        can_manage_video_chats=True,
                    )
                    promoted = True
                except Exception as exc:
                    promote_note = (
                        "intenté darle el permiso y Telegram lo rechazó "
                        f"({_short_error(exc)}); si el bot es administrador "
                        "le falta «Añadir nuevos administradores» "
                        "(can_promote_members)"
                    )
            elif not promote_note:
                promote_note = (
                    "el bot no tiene can_promote_members en este grupo"
                )
        if promoted:
            try:
                permissions = await _read_permissions(
                    client, chat_id, account_id, refresh_fn
                )
            except Exception as exc:
                raise TTPlayError(
                    "Le di el permiso de llamadas a la cuenta personal, "
                    "pero no pude re-verificarlo: "
                    f"{_short_error(exc)}. Prueba /ttplay otra vez."
                ) from exc
            if account_can_manage_call(permissions):
                return permissions
            raise TTPlayError(
                "Le di «Gestionar llamadas» a la cuenta personal, pero "
                "Telegram aún no lo refleja. Espera unos segundos y "
                "prueba /ttplay otra vez."
            )
        raise TTPlayError(
            "La cuenta personal no tiene el permiso MTProto manage_call en "
            "este grupo y no pude dárselo yo: "
            f"{promote_note}. Pide al owner que la haga administradora "
            "con «Gestionar llamadas» de forma manual."
        )
    return permissions


@dataclass
class Track:
    title: str
    artist: str = ""
    audio_url: str = ""
    source: str = ""
    page_url: str = ""
    temp_dir: str | None = None
    # Enlaces alternativos (mismo orden que /mp3) y respaldo por video_id:
    # un enlace de YOSOYYO puede caducar o fallar al descargarlo, y con un
    # solo enlace la llamada se quedaba sin audio ("No pude descargar...").
    audio_urls: tuple[str, ...] = ()
    video_id: str = ""

    def display(self) -> str:
        return f"{self.artist} - {self.title}" if self.artist else self.title


async def resolve_track(query: str, *, resolve_fn) -> Track:
    """Convierte la búsqueda en un Track con el resolvedor de audio del bot."""
    text = " ".join(str(query or "").split())
    if not text:
        raise TTPlayError("Uso: /ttplay <canción o búsqueda>")
    if resolve_fn is None:
        raise TTPlayError("No hay un resolvedor de audio configurado para /ttplay.")
    try:
        data = await resolve_fn(text)
    except TTPlayError:
        raise
    except Exception as exc:
        raise TTPlayError(f"No pude buscar «{text}»: {_short_error(exc)}") from exc
    if not isinstance(data, dict):
        raise TTPlayError(f"No encontré audio para «{text}».")
    audio = str(data.get("audio_url") or "").strip()
    if not AUDIO_URL_PATTERN.match(audio):
        raise TTPlayError(f"No encontré audio para «{text}».")
    # Candidatos alternativos que trae el resolvedor (hasta 5, como /mp3).
    raw_candidates = data.get("audio_urls") or ()
    candidates: list[str] = []
    if isinstance(raw_candidates, (list, tuple)):
        for item in raw_candidates:
            url = str(item or "").strip()
            if url and AUDIO_URL_PATTERN.match(url) and url not in candidates:
                candidates.append(url)
    if audio not in candidates:
        candidates.insert(0, audio)
    title = str(data.get("title") or "").strip() or text
    artist = str(data.get("artist") or "").strip()
    return Track(
        title=title,
        artist=artist,
        audio_url=audio,
        source=str(data.get("source") or ""),
        page_url=str(data.get("page_url") or ""),
        audio_urls=tuple(candidates[:5]),
        video_id=str(data.get("video_id") or "").strip(),
    )


@dataclass
class EnqueueResult:
    position: int
    starting_call: bool
    reusing_call: bool
    queue_size: int


@dataclass
class _GroupSession:
    chat_id: int
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    queue: deque[Track] = field(default_factory=deque)
    worker: asyncio.Task | None = None
    disconnect_timer: asyncio.Task | None = None
    leave_timer: asyncio.Task | None = None
    finished: asyncio.Event = field(default_factory=asyncio.Event)
    current: Track | None = None
    playing: bool = False
    call_active: bool = False
    # Generación de la canción en curso: un StreamEnded tardío de la
    # canción anterior no debe saltarse la siguiente de la cola.
    generation: int = 0


class CallPlaybackManager:
    """Una cola y un lock por grupo; solo audio en la llamada.

    Cuando la cola queda vacía tras un StreamEnded, espera 10 s y desconecta
    la llamada. Mantiene la cuenta en el grupo hasta 60 s desde el fin de la
    última canción; otra solicitud dentro de esa ventana cancela la salida y
    reutiliza la cuenta. Si no llega otra, la cuenta MTProto sale del grupo.
    """

    def __init__(
        self,
        backend: Any,
        fetch_audio,
        *,
        disconnect_delay: float = DISCONNECT_DELAY_SECONDS,
        leave_delay: float = LEAVE_GROUP_DELAY_SECONDS,
        temp_dir: str | Path | None = None,
        notify=None,
        fetch_fallback=None,
    ):
        self.backend = backend
        self.fetch_audio = fetch_audio
        # Respaldo opcional por video_id (TubeAPI, como en /mp3) si todos
        # los enlaces de YOSOYYO fallan al descargar.
        self.fetch_fallback = fetch_fallback
        self.disconnect_delay = float(disconnect_delay)
        self.leave_delay = float(leave_delay)
        self._temp_root = Path(temp_dir) if temp_dir is not None else None
        self._notify_fn = notify
        self._sessions: dict[int, _GroupSession] = {}

    def _session(self, chat_id: int) -> _GroupSession:
        session = self._sessions.get(chat_id)
        if session is None:
            session = _GroupSession(chat_id)
            self._sessions[chat_id] = session
        return session

    async def _notify(self, chat_id: int, text: str) -> None:
        if self._notify_fn is None:
            return
        try:
            await self._notify_fn(chat_id, text)
        except Exception:
            pass

    def _cancel_timers(self, session: _GroupSession) -> None:
        for attr in ("disconnect_timer", "leave_timer"):
            task = getattr(session, attr)
            if task is not None and not task.done():
                task.cancel()
            setattr(session, attr, None)

    def _schedule_after_empty(self, session: _GroupSession) -> None:
        self._cancel_timers(session)
        session.disconnect_timer = asyncio.create_task(
            self._disconnect_after(session)
        )
        session.leave_timer = asyncio.create_task(self._leave_group_after(session))

    def _cleanup_track(self, track: Track) -> None:
        if track.temp_dir:
            shutil.rmtree(track.temp_dir, ignore_errors=True)
            track.temp_dir = None

    async def _materialize(self, track: Track) -> Path:
        # Un solo enlace puede caducar o fallar (403/timeout/peso): se prueban
        # los candidatos en orden, igual que /mp3 prueba hasta 5.
        urls: list[str] = []
        for url in (track.audio_urls or ()) + (track.audio_url,):
            url = str(url or "").strip()
            if url and url not in urls:
                urls.append(url)
        blob = None
        for url in urls:
            try:
                blob = await self.fetch_audio(url)
            except Exception:
                blob = None
            if blob:
                break
        if not blob and self.fetch_fallback is not None and track.video_id:
            try:
                blob = await self.fetch_fallback(track.video_id)
            except Exception:
                blob = None
        if not blob:
            raise TTPlayError("No pude descargar el audio; prueba con otra canción.")
        folder = Path(tempfile.mkdtemp(prefix="ttplay-", dir=self._temp_root))
        track.temp_dir = str(folder)
        path = folder / "audio.mp3"
        path.write_bytes(blob)
        return path

    async def enqueue(
        self, chat_id: int, track: Track, *, announce=None
    ) -> EnqueueResult:
        """Añade una canción; serializa por grupo con su lock."""
        chat_id = int(chat_id)
        session = self._session(chat_id)
        async with session.lock:
            running = session.worker is not None and not session.worker.done()
            if not running:
                # Si la cuenta ya no está o falta manage_call, falla antes de
                # tocar los temporizadores de salida.
                await self.backend.ensure_ready(chat_id)
                starting_call = not session.call_active
                reusing_call = session.call_active
                if announce is not None and starting_call:
                    await announce()
                self._cancel_timers(session)
                session.queue.append(track)
                session.finished.clear()
                session.worker = asyncio.create_task(self._playback_loop(session))
                return EnqueueResult(
                    position=1,
                    starting_call=starting_call,
                    reusing_call=reusing_call,
                    queue_size=len(session.queue),
                )
            ahead = (1 if session.current is not None else 0) + len(session.queue)
            session.queue.append(track)
            return EnqueueResult(
                position=ahead + 1,
                starting_call=False,
                reusing_call=True,
                queue_size=len(session.queue),
            )

    async def _playback_loop(self, session: _GroupSession) -> None:
        try:
            while True:
                async with session.lock:
                    if not session.queue:
                        session.worker = None
                        session.current = None
                        self._schedule_after_empty(session)
                        return
                    track = session.queue.popleft()
                    session.current = track
                    session.finished.clear()
                    session.generation += 1
                    generation = session.generation
                    call_already_active = session.call_active
                    had_previous = generation > 1
                    queued_after = len(session.queue)
                try:
                    path = await self._materialize(track)
                    await self.backend.play_audio(session.chat_id, path)
                    session.call_active = True
                    session.playing = True
                    if call_already_active or had_previous:
                        # Siguiente de la cola: misma llamada, sin colgar
                        # ni volver a llamar (y si la anterior falló, esta
                        # sigue en cola sin cortar la llamada); se avisa.
                        await self._notify(
                            session.chat_id,
                            f"▶️ Siguiente en la llamada: {track.display()}",
                        )
                    if queued_after:
                        await self._notify(
                            session.chat_id,
                            f"📋 En cola quedan {queued_after} canción(es).",
                        )
                    await self._wait_finished(session, generation)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    await self._notify(
                        session.chat_id,
                        f"⚠️ No pude reproducir «{track.display()}»: "
                        f"{_short_error(exc)}",
                    )
                    # Si falló una canción pero hay más en cola, la llamada
                    # sigue abierta y el bucle pasa a la siguiente sin
                    # colgar ni volver a llamar. Los temporizadores de
                    # salida solo se arman cuando la cola queda vacía.
                    async with session.lock:
                        if session.current is track:
                            session.current = None
                        if session.queue and session.call_active:
                            session.generation += 1
                            session.finished.clear()
                finally:
                    session.playing = False
                    async with session.lock:
                        if session.current is track:
                            session.current = None
                    self._cleanup_track(track)
        except asyncio.CancelledError:
            raise

    async def _wait_finished(self, session: _GroupSession, generation: int) -> None:
        """Espera el fin de ESTA canción; ignora señales de la anterior."""
        while True:
            await session.finished.wait()
            async with session.lock:
                if session.generation != generation:
                    return
                if session.finished.is_set():
                    return

    async def handle_stream_ended(self, chat_id: int) -> None:
        """Aviso del evento StreamEnded (solo audio) de PyTgCalls."""
        session = self._sessions.get(int(chat_id))
        # Solo cuenta si hay una canción sonando de verdad: un StreamEnded
        # tardío (de la canción anterior o de un intento fallido) no debe
        # saltarse la siguiente canción de la cola.
        if session is not None and session.playing and session.current is not None:
            session.finished.set()

    async def _disconnect_after(self, session: _GroupSession) -> None:
        try:
            await asyncio.sleep(self.disconnect_delay)
        except asyncio.CancelledError:
            return
        async with session.lock:
            current_task = asyncio.current_task()
            if session.disconnect_timer is current_task:
                session.disconnect_timer = None
            if (
                session.queue
                or session.current is not None
                or session.worker is not None
            ):
                return
            if session.call_active:
                try:
                    await self.backend.leave_call(session.chat_id)
                except Exception as exc:
                    await self._notify(
                        session.chat_id,
                        f"⚠️ No pude cerrar la llamada: {_short_error(exc)}",
                    )
                session.call_active = False

    async def _leave_group_after(self, session: _GroupSession) -> None:
        try:
            await asyncio.sleep(self.leave_delay)
        except asyncio.CancelledError:
            return
        async with session.lock:
            current_task = asyncio.current_task()
            if session.leave_timer is current_task:
                session.leave_timer = None
            if (
                session.queue
                or session.current is not None
                or session.worker is not None
            ):
                return
            if session.call_active:
                try:
                    await self.backend.leave_call(session.chat_id)
                except Exception as exc:
                    await self._notify(
                        session.chat_id,
                        f"⚠️ No pude cerrar la llamada: {_short_error(exc)}",
                    )
                session.call_active = False
            try:
                await self.backend.leave_group(session.chat_id)
            except Exception as exc:
                await self._notify(
                    session.chat_id,
                    f"⚠️ No pude salir del grupo con la cuenta personal: "
                    f"{_short_error(exc)}",
                )
            if not session.queue and session.worker is None:
                self._sessions.pop(session.chat_id, None)

    async def shutdown(self) -> None:
        """Cancela trabajos, cierra llamadas y limpia los medios temporales."""
        tasks: list[asyncio.Task] = []
        active_calls: list[int] = []
        for session in list(self._sessions.values()):
            self._cancel_timers(session)
            if session.worker is not None and not session.worker.done():
                session.worker.cancel()
                tasks.append(session.worker)
            if session.call_active:
                active_calls.append(session.chat_id)
            if session.current is not None:
                self._cleanup_track(session.current)
            for track in session.queue:
                self._cleanup_track(track)
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        for chat_id in active_calls:
            try:
                await self.backend.leave_call(chat_id)
            except Exception:
                pass
        close = getattr(self.backend, "close", None)
        if callable(close):
            try:
                await close()
            except Exception:
                pass
        self._sessions.clear()


def normalize_phone(raw: str) -> str:
    """Deja el número en formato +digitos; lanza TTPlayError si no sirve."""
    text = re.sub(r"[\s\-().]", "", str(raw or ""))
    if not text:
        return ""
    if not PHONE_PATTERN.fullmatch(text):
        raise TTPlayError(
            "Número no válido. Uso: /vincular <número>   ej. /vincular +34600111222"
        )
    return text


def _auth_error_message(exc: object, *, stage: str = "code") -> str:
    """Mensaje claro de Kurigram sin incluir nunca el código ni la contraseña."""
    name = exc.__class__.__name__
    if name == "FloodWait":
        seconds = getattr(exc, "seconds", None)
        if seconds is None:
            seconds = getattr(exc, "value", None)
        try:
            seconds = int(seconds)
        except (TypeError, ValueError):
            seconds = 0
        if seconds > 0:
            return (
                f"⏳ Telegram pidió esperar {seconds} segundos antes de intentar "
                "de nuevo. Vuelve a probar más tarde con /vincular <número>."
            )
        return (
            "⏳ Telegram pidió esperar antes de intentar de nuevo. "
            "Vuelve a probar más tarde con /vincular <número>."
        )
    if name in ("PhoneNumberInvalid", "PhoneNumberUnoccupied"):
        return "Ese número no es válido para Telegram."
    if name == "PhoneNumberBanned":
        return "Telegram bloqueó ese número."
    if name in ("PhoneCodeInvalid", "PhoneCodeEmpty"):
        return "El código no es válido. Inicia otra vez con /vincular <número>."
    if name == "PhoneCodeExpired":
        return "El código caducó. Inicia otra vez con /vincular <número>."
    if name in ("PasswordHashInvalid", "PasswordEmpty"):
        return (
            "La contraseña de dos pasos es incorrecta. "
            "Inicia otra vez con /vincular <número>."
        )
    if name in (
        "AuthKeyUnregistered",
        "SessionRevoked",
        "UserDeactivatedBan",
        "UserDeactivated",
    ):
        return "No pude iniciar sesión porque la cuenta no está disponible en Telegram."
    if stage == "password":
        return f"No pude comprobar la contraseña de dos pasos ({name})."
    return f"No pude iniciar sesión en Telegram ({name})."


@dataclass
class _LinkAttempt:
    user_id: int
    chat_id: int
    phone: str
    stage: str
    expires_at: float
    client: Any
    phone_code_hash: str = ""
    timer: asyncio.Task | None = None
    console_task: asyncio.Task | None = None


class LinkManager:
    """Vincula la cuenta MTProto con /vincular, solo por chat privado.

    Hay un solo intento activo a la vez. El código de confirmación y la
    contraseña de dos pasos se escriben solo en la consola del servidor
    donde corre el bot (nunca por el chat de Telegram: Telegram lo detecta
    y puede bloquear la cuenta). Nunca se guardan, imprimen ni repiten:
    solo pasan a Kurigram.
    """

    def __init__(
        self,
        config: TTCallConfig,
        *,
        client_factory=None,
        timeout: float = LINK_ATTEMPT_TIMEOUT_SECONDS,
        clock=None,
        on_timeout=None,
        console_input=None,
        console_print=None,
    ):
        self.config = config
        self._client_factory = client_factory
        self._timeout = float(timeout)
        self._clock = clock or time.monotonic
        self._on_timeout = on_timeout
        # Lectura/escritura de la consola del servidor. Por defecto stdin/
        # stdout del proceso; en pruebas se inyectan dobles sin tocar la
        # consola real. El código NUNCA se pide ni se acepta por el chat.
        self._console_input = console_input or input
        self._console_print = console_print or print
        self._lock = asyncio.Lock()
        self._attempt: _LinkAttempt | None = None

    def _now(self) -> float:
        return float(self._clock())

    def _console_prompt(self, attempt: _LinkAttempt) -> str:
        if attempt.stage == "password":
            return (
                "[vincular] Escribe la contrasena de dos pasos en esta "
                "consola y pulsa Enter (no la pongas en el chat): "
            )
        return (
            "[vincular] Escribe el codigo de confirmacion de Telegram "
            "en esta consola y pulsa Enter (no lo pongas en el chat): "
        )

    def _print_console_help(self, attempt: _LinkAttempt) -> None:
        try:
            self._console_print(
                f"[vincular] Codigo enviado al numero {attempt.phone}. "
                "Escribelo SOLO en esta consola del servidor, no en el "
                "chat de Telegram (Telegram lo detecta y puede bloquear "
                f"la cuenta). El intento caduca en {self._expiry_text()}; "
                "para cancelar, envia /vincular cancelar en el chat.",
                flush=True,
            )
        except Exception:
            pass

    def _expiry_text(self) -> str:
        minutes = max(1, int(round(self._timeout / 60.0)))
        return f"{minutes} minuto" + ("s" if minutes != 1 else "")

    def _new_client(self):
        if not self.config.has_credentials:
            raise TTPlayError(missing_credentials_message())
        if self._client_factory is not None:
            return self._client_factory()
        try:
            return _kurigram_client(self.config)
        except ImportError as exc:
            raise TTPlayError(
                "Falta Kurigram: instala kurigram==2.2.28 (mira requirements.txt)."
            ) from exc

    @staticmethod
    def _account_label(me: Any) -> str:
        if me is None:
            return "cuenta de Telegram"
        name = " ".join(
            part
            for part in (
                str(getattr(me, "first_name", "") or "").strip(),
                str(getattr(me, "last_name", "") or "").strip(),
            )
            if part
        )
        uid = getattr(me, "id", None)
        if name and uid:
            return f"{name} (ID {uid})"
        if name:
            return name
        if uid:
            return f"ID {uid}"
        return "cuenta de Telegram"

    @staticmethod
    async def _disconnect(client: Any) -> None:
        await _close_client(client)

    async def _finish(self, attempt: _LinkAttempt) -> None:
        if self._attempt is attempt:
            self._attempt = None
        timer = attempt.timer
        attempt.timer = None
        if timer is not None and not timer.done() and timer is not asyncio.current_task():
            timer.cancel()
        console_task = attempt.console_task
        attempt.console_task = None
        if (
            console_task is not None
            and not console_task.done()
            and console_task is not asyncio.current_task()
        ):
            console_task.cancel()
        client, attempt.client = attempt.client, None
        await self._disconnect(client)
        restrict_session_permissions(self.config.session_file)
        restrict_session_permissions(self.config.session_string_file)

    async def _persist(self, client: Any) -> bool:
        """Guarda la StringSession exportada; nunca la imprime ni la repite."""
        try:
            exported = await _export_session_string(client)
            if not exported:
                return False
            save_session_string(self.config, exported)
        except Exception:
            return False
        return True

    def has_pending(self, user_id: int, chat_id: int) -> bool:
        attempt = self._attempt
        return (
            attempt is not None
            and attempt.user_id == int(user_id)
            and attempt.chat_id == int(chat_id)
        )

    def _schedule_expiry(self, attempt: _LinkAttempt) -> None:
        old = attempt.timer
        if old is not None and not old.done() and old is not asyncio.current_task():
            old.cancel()
        attempt.timer = asyncio.create_task(self._expire_after(attempt))

    async def _expire_after(self, attempt: _LinkAttempt) -> None:
        try:
            await asyncio.sleep(self._timeout)
        except asyncio.CancelledError:
            return
        async with self._lock:
            if self._attempt is not attempt:
                return
            chat_id = attempt.chat_id
            await self._finish(attempt)
        callback = self._on_timeout
        if callback is not None:
            try:
                await callback(
                    chat_id,
                    "⌛ El intento de vinculación caducó. "
                    "Inicia otra vez con /vincular <número>.",
                )
            except Exception:
                pass

    async def _notify_chat(self, attempt: _LinkAttempt, text: str) -> None:
        callback = self._on_timeout
        if callback is None:
            return
        try:
            await callback(attempt.chat_id, text)
        except Exception:
            pass

    async def _read_console_secret(self, attempt: _LinkAttempt) -> str:
        prompt = self._console_prompt(attempt)
        try:
            value = await asyncio.to_thread(self._console_input, prompt)
        except EOFError:
            return ""
        except Exception:
            return ""
        return str(value or "")

    async def _console_loop(self, attempt: _LinkAttempt) -> None:
        """Espera el código/2FA solo en la consola y completa el login."""
        try:
            secret = await self._read_console_secret(attempt)
        except asyncio.CancelledError:
            return
        async with self._lock:
            if self._attempt is not attempt or attempt.client is None:
                return
            if self._now() >= attempt.expires_at:
                await self._finish(attempt)
                await self._notify_chat(
                    attempt,
                    "⌛ El intento caducó. Inicia otra vez con /vincular <número>.",
                )
                return
            if not secret.strip():
                await self._finish(attempt)
                await self._notify_chat(
                    attempt,
                    "No llegó ningún código por la consola. "
                    "Inicia otra vez con /vincular <número>.",
                )
                return
            if attempt.stage == "code":
                code = re.sub(r"\s+", "", secret)
                if not re.fullmatch(r"\d{4,10}", code):
                    await self._finish(attempt)
                    await self._notify_chat(
                        attempt,
                        "El código de la consola debe ser solo números. "
                        "Inicia otra vez con /vincular <número>.",
                    )
                    return
                try:
                    await attempt.client.sign_in(
                        attempt.phone, attempt.phone_code_hash, code
                    )
                except Exception as exc:
                    if exc.__class__.__name__ == "SessionPasswordNeeded":
                        attempt.stage = "password"
                        self._print_console_help(attempt)
                        asyncio.create_task(self._console_loop(attempt))
                        await self._notify_chat(
                            attempt,
                            "🔐 Esta cuenta tiene contraseña de dos pasos. "
                            "Escríbela solo en la consola del servidor "
                            "(no la pongas en este chat). "
                            f"El intento caduca en {self._expiry_text()}. "
                            "Para cancelar: /vincular cancelar",
                        )
                        return
                    await self._finish(attempt)
                    await self._notify_chat(
                        attempt, _auth_error_message(exc, stage="code")
                    )
                    return
            else:
                try:
                    await attempt.client.check_password(secret)
                except Exception as exc:
                    await self._finish(attempt)
                    await self._notify_chat(
                        attempt, _auth_error_message(exc, stage="password")
                    )
                    return
            reply = await self._complete(attempt)
            await self._notify_chat(attempt, reply)

    async def start(self, user_id: int, chat_id: int, phone: str) -> str:
        """Pide el código a Kurigram y abre un intento nuevo."""
        async with self._lock:
            current = self._attempt
            if current is not None:
                if self._now() >= current.expires_at:
                    await self._finish(current)
                else:
                    raise TTPlayError(
                        "Ya hay un intento de vinculación activo. Espera a que "
                        "caduque o envía /vincular cancelar."
                    )
            clean = normalize_phone(phone)
            if not clean:
                raise TTPlayError(
                    "Uso: /vincular <número>   ej. /vincular +34600111222"
                )
            client = self._new_client()
            try:
                authorized = bool(await client.connect())
                if authorized:
                    try:
                        me = await client.get_me()
                    except Exception:
                        me = None
                    if not self.config.stored_session_string:
                        # Sesión SQLite antigua: pásala a StringSession.
                        await self._persist(client)
                    await self._disconnect(client)
                    restrict_session_permissions(self.config.session_file)
                    restrict_session_permissions(self.config.session_string_file)
                    return (
                        "✅ La cuenta ya está vinculada: "
                        f"{self._account_label(me)}."
                    )
                sent = await client.send_code(clean)
            except TTPlayError:
                await self._disconnect(client)
                raise
            except Exception as exc:
                await self._disconnect(client)
                raise TTPlayError(
                    _auth_error_message(exc, stage="request")
                ) from exc
            attempt = _LinkAttempt(
                user_id=int(user_id),
                chat_id=int(chat_id),
                phone=clean,
                stage="code",
                expires_at=self._now() + self._timeout,
                client=client,
                phone_code_hash=str(getattr(sent, "phone_code_hash", "") or ""),
            )
            self._attempt = attempt
            self._schedule_expiry(attempt)
            self._print_console_help(attempt)
            attempt.console_task = asyncio.create_task(
                self._console_loop(attempt)
            )
            return (
                f"📲 Envié un código de Telegram al número {clean}. "
                "Escribe ese código SOLO en la consola del servidor donde "
                "corre el bot (verás el prompt [vincular] en la consola), "
                "no lo pongas en este chat: Telegram lo detecta y puede "
                "bloquear la cuenta. "
                f"El intento caduca en {self._expiry_text()}. "
                "Para cancelar: /vincular cancelar"
            )

    async def _complete(self, attempt: _LinkAttempt) -> str:
        client = attempt.client
        try:
            me = await client.get_me()
        except Exception:
            me = None
        if me is None or not getattr(me, "id", None):
            await self._finish(attempt)
            return (
                "No pude completar el inicio de sesión. "
                "Inicia otra vez con /vincular <número>."
            )
        label = self._account_label(me)
        persisted = await self._persist(client)
        await self._finish(attempt)
        if not persisted:
            return (
                "⚠️ Inicié sesión, pero no pude guardar la StringSession en el "
                "servidor. Inicia otra vez con /vincular <número>."
            )
        return (
            f"✅ Cuenta vinculada: {label}. "
            "Ya puedes usar /ttplay en los grupos."
        )

    async def handle_message(
        self, user_id: int, chat_id: int, text: str
    ) -> str | None:
        """Rechaza cualquier secreto enviado por el chat, sin procesarlo.

        El código y la contraseña 2FA solo se aceptan en la consola del
        servidor (ver _console_loop). Si algo llega por el chat durante el
        intento, no se pasa a Kurigram, no se guarda ni se repite; solo se
        avisa de que se escriba en la consola. El intento sigue vivo hasta
        que caduque, se cancele o llegue el valor por consola.
        """
        async with self._lock:
            attempt = self._attempt
            if (
                attempt is None
                or attempt.user_id != int(user_id)
                or attempt.chat_id != int(chat_id)
                or attempt.client is None
            ):
                return None
            if self._now() >= attempt.expires_at:
                await self._finish(attempt)
                return "⌛ El intento caducó. Inicia otra vez con /vincular <número>."
            stage_word = (
                "la contraseña de dos pasos"
                if attempt.stage == "password"
                else "el código"
            )
            return (
                f"No pongas {stage_word} en este chat: Telegram lo detecta "
                "y puede bloquear la cuenta. Lo borré sin procesarlo. "
                "Escríbelo SOLO en la consola del servidor donde corre el "
                "bot (prompt [vincular] en la consola). "
                f"El intento caduca en {self._expiry_text()}. "
                "Para cancelar: /vincular cancelar"
            )

    async def cancel(self, user_id: int, chat_id: int) -> str:
        async with self._lock:
            attempt = self._attempt
            if attempt is None:
                return "No hay ningún intento de vinculación activo."
            if attempt.user_id != int(user_id) or attempt.chat_id != int(chat_id):
                return "Solo quien inició la vinculación puede cancelarla."
            await self._finish(attempt)
            return "❌ Vinculación cancelada."

    async def close(self) -> None:
        """Cierra un intento pendiente al apagar el bot."""
        async with self._lock:
            attempt = self._attempt
            if attempt is not None:
                await self._finish(attempt)


@dataclass
class _CredentialsAttempt:
    user_id: int
    chat_id: int
    stage: str
    expires_at: float
    api_id: str = ""
    timer: asyncio.Task | None = None


class CredentialsManager:
    """/credenciales guiado en chat privado: api_id y luego api_hash.

    Hay un solo intento activo a la vez. Cada valor que llega se guarda solo
    en memoria hasta completar el flujo; nunca se repite ni se registra.
    """

    def __init__(
        self,
        token_file: str | Path,
        *,
        timeout: float = CREDENTIALS_ATTEMPT_TIMEOUT_SECONDS,
        clock=None,
        on_timeout=None,
    ):
        self.token_file = Path(token_file)
        self._timeout = float(timeout)
        self._clock = clock or time.monotonic
        self._on_timeout = on_timeout
        self._lock = asyncio.Lock()
        self._attempt: _CredentialsAttempt | None = None

    def _now(self) -> float:
        return float(self._clock())

    def _expiry_text(self) -> str:
        minutes = max(1, int(round(self._timeout / 60.0)))
        return f"{minutes} minuto" + ("s" if minutes != 1 else "")

    def has_pending(self, user_id: int, chat_id: int) -> bool:
        attempt = self._attempt
        return (
            attempt is not None
            and attempt.user_id == int(user_id)
            and attempt.chat_id == int(chat_id)
        )

    def _cancel_timer(self, attempt: _CredentialsAttempt) -> None:
        timer = attempt.timer
        attempt.timer = None
        if (
            timer is not None
            and not timer.done()
            and timer is not asyncio.current_task()
        ):
            timer.cancel()

    async def _finish(self, attempt: _CredentialsAttempt) -> None:
        if self._attempt is attempt:
            self._attempt = None
        self._cancel_timer(attempt)

    def _schedule_expiry(self, attempt: _CredentialsAttempt) -> None:
        self._cancel_timer(attempt)
        attempt.timer = asyncio.create_task(self._expire_after(attempt))

    async def _expire_after(self, attempt: _CredentialsAttempt) -> None:
        try:
            await asyncio.sleep(self._timeout)
        except asyncio.CancelledError:
            return
        async with self._lock:
            if self._attempt is not attempt:
                return
            chat_id = attempt.chat_id
            await self._finish(attempt)
        callback = self._on_timeout
        if callback is not None:
            try:
                await callback(
                    chat_id,
                    "⌛ El intento de /credenciales caducó. "
                    "Inicia otra vez con /credenciales.",
                )
            except Exception:
                pass

    async def start(self, user_id: int, chat_id: int) -> str:
        """Abre el flujo: link, explicación y petición del api_id."""
        async with self._lock:
            current = self._attempt
            if current is not None:
                if self._now() >= current.expires_at:
                    await self._finish(current)
                else:
                    raise TTPlayError(
                        "Ya hay un intento de credenciales activo. Espera a que "
                        "caduque o envía /credenciales cancelar."
                    )
            attempt = _CredentialsAttempt(
                user_id=int(user_id),
                chat_id=int(chat_id),
                stage="api_id",
                expires_at=self._now() + self._timeout,
            )
            self._attempt = attempt
            self._schedule_expiry(attempt)
            return (
                f"🔑 El api_id y el api_hash se crean aquí: {APPS_URL}\n"
                "Entra con tu cuenta de Telegram, abre «API development tools» y "
                "crea una app para verlos.\n"
                "Te los pediré uno por uno en este chat y borraré tus mensajes al "
                "recibirlos.\n"
                f"Envíame primero el api_id (solo números). Caduca en "
                f"{self._expiry_text()}. Para cancelar: /credenciales cancelar"
            )

    async def handle_message(
        self, user_id: int, chat_id: int, text: str
    ) -> str | None:
        """Recibe api_id o api_hash sin repetirlos ni registrarlos."""
        async with self._lock:
            attempt = self._attempt
            if (
                attempt is None
                or attempt.user_id != int(user_id)
                or attempt.chat_id != int(chat_id)
            ):
                return None
            if self._now() >= attempt.expires_at:
                await self._finish(attempt)
                return (
                    "⌛ El intento de /credenciales caducó. "
                    "Inicia otra vez con /credenciales."
                )
            value = re.sub(r"\s+", "", str(text or ""))
            if not value:
                if attempt.stage == "api_id":
                    return "Envía el api_id (solo números)."
                return "Envía el api_hash (32 caracteres hexadecimales)."
            if attempt.stage == "api_id":
                if not API_ID_PATTERN.fullmatch(value) or int(value) <= 0:
                    return (
                        "El api_id debe ser solo números. Pégamelo otra vez "
                        "o envía /credenciales cancelar."
                    )
                attempt.api_id = str(int(value))
                attempt.stage = "api_hash"
                return (
                    "Ahora envíame el api_hash (32 caracteres hexadecimales, "
                    "solo números y letras de la a a la f). "
                    "Para cancelar: /credenciales cancelar"
                )
            if not API_HASH_PATTERN.fullmatch(value):
                return (
                    "El api_hash debe tener 32 caracteres hexadecimales "
                    "(0-9 y a-f). Pégamelo otra vez o envía "
                    "/credenciales cancelar."
                )
            api_id = attempt.api_id
            api_hash = value
            await self._finish(attempt)
            try:
                save_bot_credentials(
                    self.token_file, api_id=api_id, api_hash=api_hash
                )
            except TTPlayError:
                return (
                    "⚠️ No pude guardar las credenciales en el servidor. "
                    "Inicia otra vez con /credenciales."
                )
            return (
                "✅ Credenciales guardadas. Ya puedes usar /vincular y /ttplay "
                "en los grupos."
            )

    async def cancel(self, user_id: int, chat_id: int) -> str:
        async with self._lock:
            attempt = self._attempt
            if attempt is None:
                return "No hay ningún intento de credenciales activo."
            if attempt.user_id != int(user_id) or attempt.chat_id != int(chat_id):
                return "Solo quien inició /credenciales puede cancelarlo."
            await self._finish(attempt)
            return "❌ Intento de credenciales cancelado."

    async def close(self) -> None:
        """Limpia un intento pendiente al apagar el bot."""
        async with self._lock:
            attempt = self._attempt
            if attempt is not None:
                await self._finish(attempt)


class MTProtoBackend:
    """Sesión personal (Kurigram) y PyTgCalls para crear o reutilizar llamadas."""

    def __init__(self, config: TTCallConfig, bot: Any = None, *, on_stream_ended=None):
        self.config = config
        self.bot = bot
        self.on_stream_ended = on_stream_ended
        self._client = None
        self._calls = None
        self._account_id = 0
        self._start_lock = asyncio.Lock()

    async def ensure_started(self) -> None:
        if self._calls is not None:
            return
        async with self._start_lock:
            if self._calls is not None:
                return
            blockers = runtime_blockers(self.config)
            if blockers:
                raise TTPlayError(
                    "Bloqueo para /ttplay: " + " ".join(blockers)
                )
            try:
                from pyrogram import Client  # noqa: F401
                from pytgcalls import PyTgCalls
            except ImportError as exc:
                raise TTPlayError(
                    "Falta Kurigram o PyTgCalls: instala requirements.txt."
                ) from exc

            client = _kurigram_client(self.config)
            try:
                # connect() devuelve si la sesión ya está autorizada; así
                # nunca se entra en el prompt interactivo del bot.
                authorized = bool(await client.connect())
                if not authorized:
                    raise TTPlayError(
                        "La sesión MTProto no está iniciada o venció. "
                        "Abre el chat privado con el bot y envía /vincular <número>."
                    )
                me = await client.get_me()
                if me is None or not getattr(me, "id", None):
                    raise TTPlayError(
                        "No pude leer la cuenta personal de la sesión MTProto."
                    )
                if not self.config.stored_session_string:
                    # Sesión SQLite antigua: migrar a StringSession una vez.
                    try:
                        exported = await _export_session_string(client)
                        if exported:
                            save_session_string(self.config, exported)
                    except Exception:
                        pass
                await _close_client(client)
                # Sesión ya autorizada: start() no pide código ni contraseña.
                client = _kurigram_client(self.config)
                await client.start()
                calls = PyTgCalls(client)
                await calls.start()
            except Exception:
                await _close_client(client)
                raise
            self._register_stream_end(calls)
            self._client = client
            self._calls = calls
            self._account_id = int(me.id)
            restrict_session_permissions(self.config.session_file)
            restrict_session_permissions(self.config.session_string_file)

    def _register_stream_end(self, calls: Any) -> None:
        from pytgcalls import filters
        from pytgcalls.types import StreamEnded

        async def handler(_calls, update) -> None:
            stream_type = getattr(update, "stream_type", None)
            if stream_type is None or not (stream_type & StreamEnded.Type.AUDIO):
                return
            callback = self.on_stream_ended
            if callback is not None:
                await callback(int(update.chat_id))

        calls.on_update(filters.stream_end(StreamEnded.Type.AUDIO))(handler)

    async def ensure_ready(self, chat_id: int) -> Any:
        await self.ensure_started()

        async def refresh_dialogs() -> None:
            await _refresh_dialogs(self._client)

        return await ensure_account_ready(
            self._client,
            self.bot,
            int(chat_id),
            self._account_id,
            refresh_fn=refresh_dialogs,
        )

    async def play_audio(self, chat_id: int, path: str | Path) -> None:
        await self.ensure_started()
        from pytgcalls.types import GroupCallConfig, MediaStream

        # Solo audio: se ignora el vídeo, así que la cámara queda apagada.
        stream = MediaStream(str(path), video_flags=MediaStream.Flags.IGNORE)
        try:
            await self._calls.play(
                int(chat_id), stream, GroupCallConfig(auto_start=True)
            )
        except Exception as exc:
            raise TTPlayError(
                f"PyTgCalls no pudo reproducir en la llamada: {_short_error(exc)}"
            ) from exc

    async def leave_call(self, chat_id: int) -> None:
        calls = self._calls
        if calls is None:
            return
        try:
            await calls.leave_call(int(chat_id))
        except Exception as exc:
            name = exc.__class__.__name__
            if "NotInCall" in name or "NoActiveGroupCall" in name:
                return
            raise TTPlayError(
                f"PyTgCalls no pudo salir de la llamada: {_short_error(exc)}"
            ) from exc

    async def close(self) -> None:
        """Cierra la sesión MTProto al apagar el bot (sin salir de grupos)."""
        self._calls = None
        client, self._client = self._client, None
        self._account_id = 0
        await _close_client(client)

    async def leave_group(self, chat_id: int) -> None:
        client = self._client
        if client is None:
            return
        target = int(chat_id)
        try:
            await client.leave_chat(target)
        except Exception as first:
            refresh = getattr(client, "get_dialogs", None)
            if refresh is None:
                raise TTPlayError(
                    "No pude salir del grupo con la cuenta personal: "
                    f"{_short_error(first)}"
                ) from first
            try:
                # La sesión puede no conocer aún el grupo: refrescar y salir.
                await _refresh_dialogs(client)
                await client.leave_chat(target)
            except Exception as exc:
                raise TTPlayError(
                    "No pude salir del grupo con la cuenta personal: "
                    f"{_short_error(exc)}"
                ) from exc


async def login_interactive(
    *, environ: dict[str, str] | None = None
) -> int:
    """Inicia sesión una vez; Kurigram pregunta en esta consola, no en el bot."""
    config = load_config(environ=environ)
    if tuple(sys.version_info[:2]) < MIN_PYTHON:
        raise TTPlayError(
            "Hace falta Python 3.10 o superior para iniciar la sesión."
        )
    if not config.has_credentials:
        raise TTPlayError(missing_credentials_message())
    try:
        client = _kurigram_client(config)
    except ImportError as exc:
        raise TTPlayError(
            "Falta Kurigram: instala kurigram==2.2.28 (mira requirements.txt)."
        ) from exc
    # El teléfono, el código y la contraseña de dos pasos (si existe) se
    # escriben aquí, en la consola privada. Nunca se piden por el chat del bot.
    me = None
    exported = ""
    try:
        await client.start()
        me = await client.get_me()
        if me is not None and getattr(me, "id", None):
            try:
                exported = await _export_session_string(client)
            except Exception:
                exported = ""
    finally:
        await _close_client(client)
    if me is None:
        raise TTPlayError("No pude leer la cuenta de Telegram.")
    if not exported:
        raise TTPlayError("No pude exportar la StringSession de la cuenta.")
    try:
        path = save_session_string(config, exported)
    finally:
        restrict_session_permissions(config.session_file)
    print(
        f"Sesión (StringSession) guardada en {path}. "
        f"Cuenta: {getattr(me, 'first_name', '') or 'sin nombre'} (ID {me.id}).\n"
        "Para un servidor sin disco persistente, copia el contenido de ese "
        f"archivo a la variable {SESSION_STRING_ENV}."
    )
    return int(me.id)


_TTPLAY_MANAGER = None
_VINCULAR_MANAGER = None
_CREDENCIALES_MANAGER = None


async def _ttplay_fetch_audio(audio_url: str) -> bytes | None:
    """Descarga el audio con el descargador que ya usa el bot."""
    return await asyncio.to_thread(_download_media, audio_url)


async def _ttplay_fetch_fallback(video_id: str) -> bytes | None:
    """Respaldo como en /mp3: TubeAPI convierte el vídeo y se descarga."""
    try:
        media = await tubeapi_media(video_id, "mp3")
    except Exception:
        return None
    url = str(media.get("url") or "").strip()
    if not url:
        return None
    return await asyncio.to_thread(_download_media, url)


async def _ttplay_resolve(query: str) -> dict:
    """Misma ruta de audio que /mp3: youtube_link y YOSOYYO en formato mp3."""
    link = await youtube_link(query)
    video_id = youtube_video_id(link) or youtube_video_id(query)
    info = await yoyo_json("/api/youtube/v2", {"url": link, "format": "mp3"})
    if not isinstance(info, dict):
                    raise TTPlayError(
            "La API no devolvió información de ese audio."
        )
    candidates = youtube_candidates(info, "audio")
    if not candidates:
        raise TTPlayError(
            "No hay enlaces de audio para esa canción. Prueba con otra."
        )
    # Como /mp3: se guardan hasta 5 enlaces. El primero puede caducar o
    # fallar al descargarlo en el servidor; los demás son el reintento.
    audio_urls: list[str] = []
    for item in candidates[:5]:
        url = str(item.get("download") or "").strip()
        if url and url not in audio_urls:
            audio_urls.append(url)
    if not audio_urls:
        raise TTPlayError("La API no devolvió un enlace de audio.")
    audio_url = audio_urls[0]

    details: dict = {}
    if video_id:
        try:
            details = await youtube_details(video_id)
        except CommandError:
            details = {}
    full_title = str(details.get("title") or info.get("title") or query)
    artist, title = split_song_title(full_title)
    return {
        "title": title or query,
        "artist": artist,
        "audio_url": audio_url,
        "audio_urls": audio_urls,
        "video_id": video_id or "",
        "source": "YouTube",
        "page_url": link,
    }


def _ttplay_manager(context: ContextTypes.DEFAULT_TYPE, config):
    """Crea una sola vez el gestor de llamadas (backend MTProto incluido)."""
    global _TTPLAY_MANAGER
    if _TTPLAY_MANAGER is None:
        backend = MTProtoBackend(config, bot=context.bot)

        async def notify(chat_id: int, text: str) -> None:
            try:
                await context.bot.send_message(chat_id, text)
            except TelegramError:
                pass

        manager = CallPlaybackManager(
            backend,
            _ttplay_fetch_audio,
            notify=notify,
            fetch_fallback=_ttplay_fetch_fallback,
        )
        backend.on_stream_ended = manager.handle_stream_ended
        _TTPLAY_MANAGER = manager
    return _TTPLAY_MANAGER


async def cmd_ttplay(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Reproduce una canción en una llamada de voz del grupo (solo audio)."""
    chat = update.effective_chat
    message = update.effective_message
    config = load_config(credentials_file=TOKEN_FILE)
    try:
        authorize_request(str(getattr(chat, "type", "") or ""))
    except TTPlayError as exc:
        raise CommandError(str(exc))
    query = require_args(
        context,
        "/ttplay <canción o búsqueda>   ej. /ttplay bad bunny - mónaco",
    )
    blockers = runtime_blockers(config)
    if blockers:
        raise CommandError(
            "Bloqueo para /ttplay:\n" + "\n".join("• " + item for item in blockers)
        )
    try:
        track = await resolve_track(query, resolve_fn=_ttplay_resolve)
    except TTPlayError as exc:
        raise CommandError(str(exc))
    manager = _ttplay_manager(context, config)
    chat_id = int(chat.id)

    async def announce() -> None:
        # Se anuncia antes de iniciar la llamada, solo si hay que crear una.
        try:
            await message.reply_text(
                "📢 Atención: se iniciará una llamada de voz en este grupo. "
                "Solo se transmitirá audio y la cámara estará apagada."
            )
        except TelegramError:
            pass

    try:
        result = await manager.enqueue(chat_id, track, announce=announce)
    except TTPlayError as exc:
        raise CommandError(str(exc))
    if result.position <= 1:
        reply = f"▶️ Reproduciendo en la llamada: {track.display()}"
    else:
        reply = (
            f"➕ En cola (posición {result.position}): {track.display()}. "
            "Seguirá sonando en la misma llamada al terminar la anterior, "
            "sin colgar ni volver a llamar."
        )
    await message.reply_text(reply)


def _vincular_manager(context: ContextTypes.DEFAULT_TYPE):
    """Crea una sola vez el gestor de /vincular (un intento a la vez)."""
    global _VINCULAR_MANAGER
    if _VINCULAR_MANAGER is None:
        config = load_config(credentials_file=TOKEN_FILE)

        async def notify_timeout(chat_id: int, text: str) -> None:
            try:
                await context.bot.send_message(chat_id, text)
            except TelegramError:
                pass

        _VINCULAR_MANAGER = LinkManager(
            config, on_timeout=notify_timeout
        )
    return _VINCULAR_MANAGER


async def cmd_vincular(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Vincula la cuenta MTProto con /vincular, solo en chat privado."""
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message
    if str(getattr(chat, "type", "") or "").lower() != "private":
        raise CommandError(
            "Por seguridad, /vincular solo funciona en el chat privado con el "
            "bot. Abre el chat privado y envía /vincular <número>."
        )
    args = " ".join(context.args).strip() if context.args else ""
    manager = _vincular_manager(context)
    try:
        if args.lower() in ("cancelar", "cancel"):
            reply = await manager.cancel(int(user.id), int(chat.id))
        else:
            reply = await manager.start(int(user.id), int(chat.id), args)
    except TTPlayError as exc:
        raise CommandError(str(exc))
    await message.reply_text(reply)


async def on_vincular_message(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Borra cualquier secreto que llegue por el chat, sin procesarlo.

    El código y la contraseña 2FA solo se aceptan en la consola del
    servidor. Si el usuario los manda por error en este chat, el mensaje se
    borra al instante, nunca se entrega al gestor ni a Kurigram, nunca se
    registra ni se repite, y se responde que lo escriba en la consola.
    """
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if message is None or chat is None or user is None:
        return
    manager = _VINCULAR_MANAGER
    if manager is None or not manager.has_pending(int(user.id), int(chat.id)):
        return
    # Si esto falla, nunca se registra ni se repite el texto del mensaje.
    try:
        await context.bot.delete_message(int(chat.id), int(message.message_id))
    except TelegramError:
        pass
    try:
        reply = await manager.handle_message(
            int(user.id), int(chat.id), ""
        )
    except Exception:
        reply = (
            "No pongas el código ni la contraseña en este chat: "
            "Telegram lo detecta y puede bloquear la cuenta. "
            "Escríbelo SOLO en la consola del servidor donde corre el "
            "bot (prompt [vincular] en la consola). "
            "Para cancelar: /vincular cancelar"
        )
    if reply:
        try:
            await context.bot.send_message(int(chat.id), reply)
        except TelegramError:
            pass


def _credenciales_manager(context: ContextTypes.DEFAULT_TYPE):
    """Crea una sola vez el gestor de /credenciales (un intento a la vez)."""
    global _CREDENCIALES_MANAGER
    if _CREDENCIALES_MANAGER is None:
        async def notify_timeout(chat_id: int, text: str) -> None:
            try:
                await context.bot.send_message(chat_id, text)
            except TelegramError:
                pass

        _CREDENCIALES_MANAGER = CredentialsManager(
            TOKEN_FILE, on_timeout=notify_timeout
        )
    return _CREDENCIALES_MANAGER


def _refresh_ttplay_config() -> None:
    """Recarga api_id/api_hash tras /credenciales para los gestores ya creados."""
    config = load_config(credentials_file=TOKEN_FILE)
    if _VINCULAR_MANAGER is not None:
        _VINCULAR_MANAGER.config = config
    backend = getattr(_TTPLAY_MANAGER, "backend", None)
    if backend is not None:
        backend.config = config



async def cmd_credenciales(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Guarda api_id y api_hash para /ttplay, solo en chat privado."""
    chat = update.effective_chat
    user = update.effective_user
    message = update.effective_message
    if str(getattr(chat, "type", "") or "").lower() != "private":
        raise CommandError(
            "Por seguridad, /credenciales solo funciona en el chat privado con "
            "el bot. Abre el chat privado y envía /credenciales."
        )
    args = " ".join(context.args).strip() if context.args else ""
    manager = _credenciales_manager(context)
    try:
        if args.lower() in ("cancelar", "cancel"):
            reply = await manager.cancel(int(user.id), int(chat.id))
        else:
            reply = await manager.start(int(user.id), int(chat.id))
    except TTPlayError as exc:
        raise CommandError(str(exc))
    await message.reply_text(reply)


async def on_credenciales_message(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Recibe api_id y api_hash, borra el mensaje al instante y no lo repite."""
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if message is None or chat is None or user is None:
        return
    manager = _CREDENCIALES_MANAGER
    if manager is None or not manager.has_pending(int(user.id), int(chat.id)):
        return
    # Si hay un /vincular pendiente, ese flujo ya tomó el mensaje.
    vincular = _VINCULAR_MANAGER
    if vincular is not None and vincular.has_pending(int(user.id), int(chat.id)):
        return
    # Si esto falla, nunca se registra ni se repite el texto del mensaje.
    try:
        await context.bot.delete_message(int(chat.id), int(message.message_id))
    except TelegramError:
        pass
    try:
        reply = await manager.handle_message(
            int(user.id), int(chat.id), message.text or ""
        )
    except Exception:
        reply = (
            "⚠️ No pude guardar las credenciales. "
            "Inicia otra vez con /credenciales."
        )
    if reply:
        try:
            await context.bot.send_message(int(chat.id), reply)
        except TelegramError:
            pass
    _refresh_ttplay_config()


async def cmd_fbstalk(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    link = require_args(context, "/fbstalk <enlace de vídeo o perfil>")
    result = await yoyo_json("/api/fbstalk", {"url": link})
    if not isinstance(result, dict):
        raise CommandError("Facebook no devolvió datos de ese enlace.")
    lines = [f"🔎 Facebook ({result.get('type') or 'contenido'})"]
    for field in ("title", "name"):
        if result.get(field):
            lines.append(f"📝 {result.get(field)}")
    author = result.get("author") or {}
    if isinstance(author, dict) and author.get("name"):
        lines.append(f"👤 {author.get('name')}")
        if author.get("url"):
            lines.append(f"  🔗 {author.get('url')}")
    if result.get("username"):
        lines.append(f"👤 @{result.get('username')}")
    stats = result.get("stats") or {}
    if isinstance(stats, dict):
        if stats.get("likes"):
            lines.append(f"👍 {stats.get('likes')} me gusta")
        if stats.get("views"):
            lines.append(f"👀 {stats.get('views')} vistas")
    profile = result.get("authorProfile") or {}
    if isinstance(profile, dict):
        followers = (profile.get("stats") or {}).get("followers")
        if followers:
            lines.append(f"👥 {followers} seguidores")
    if result.get("url"):
        lines.append(f"🔗 {result.get('url')}")
    if len(lines) == 1:
        raise CommandError("No encontré información en ese enlace.")
    await update.effective_message.reply_text(truncate("\n".join(lines)))


MEDIAFIRE_AUDIO = {".mp3", ".m4a", ".ogg", ".opus", ".wav", ".flac", ".aac"}
MEDIAFIRE_VIDEO = {".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v"}
MEDIAFIRE_FILE = re.compile(
    r"^(?:https?://)?(?:www\.)?mediafire\.com/(?:file|file_premium|view)/"
    r"([A-Za-z0-9]+)/([^?#]+)",
    re.I,
)


def mediafire_kind(mime: str, name: str) -> str:
    """Qué tipo de mensaje le toca según el MIME o la extensión del archivo."""
    mime = (mime or "").lower()
    extension = Path(name or "").suffix.lower()
    if mime.startswith("audio/") or extension in MEDIAFIRE_AUDIO:
        return "audio"
    if mime.startswith("video/") or extension in MEDIAFIRE_VIDEO:
        return "video"
    return "document"


def _mediafire_group(pattern: str, page: str) -> str:
    match = re.search(pattern, page)
    return html.unescape(match.group(1)).strip() if match else ""


def _mediafire_blocking(link: str) -> dict:
    """Lee la página del archivo y saca el enlace directo, su nombre y su peso.

    El enlace de la API de YOSOYYO solo vale desde su servidor (MediaFire lo
    ata a la IP que lo pidió y aquí da 403), así que lo saco yo de la página.
    """
    url = link.strip()
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url.lstrip("/")
    status, body, _ = _fetch_url(
        url,
        "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
        40,
        extra_headers={
            "Accept-Language": "es-ES,es;q=0.9",
            "Upgrade-Insecure-Requests": "1",
        },
    )
    if status != 200 or not body:
        raise CommandError(f"MediaFire respondió HTTP {status}.")
    page = body.decode("utf-8", "replace")
    lowered = page.lower()
    if (
        "file has been removed" in lowered
        or "file is unavailable" in lowered
        or "file you are trying to download is no longer available" in lowered
    ):
        raise CommandError("Ese archivo ya no está disponible en MediaFire.")
    found = (
        re.search(r'aria-label="Download file"[^>]*href="([^"]+)"', page)
        or re.search(r'id="downloadButton"[^>]*href="([^"]+)"', page)
        or re.search(r'href="(https?://download[^"]+)"', page)
        or re.search(r'href="(//download[^"]+)"', page)
    )
    if not found:
        raise CommandError(
            "No encontré el enlace de descarga en esa página de MediaFire "
            "(¿es un enlace de carpeta o el archivo está bloqueado?)."
        )
    download = html.unescape(found.group(1)).strip()
    if download.startswith("//"):
        download = "https:" + download
    name = _mediafire_group(r'<div class="filename">([^<]+)</div>', page)
    if not name:
        # El nombre va al final del enlace firmado (…/clave/archivo.zip).
        name = unquote(urlsplit(download).path.rstrip("/").split("/")[-1]).strip()
    if not name:
        name = Path(unquote(url.split("?")[0].rstrip("/").split("/")[-1])).name
    size_text = _mediafire_group(r"Download \(([^)]+)\)", page)
    return {"download": download, "name": name or "mediafire", "size_text": size_text}


async def cmd_mediafire(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    raw = require_args(
        context,
        "/mediafire <enlace del archivo o de la carpeta> [número|all]   ej.\n"
        "/mediafire https://www.mediafire.com/file/xxxx/archivo.zip/file\n"
        "/mediafire https://www.mediafire.com/folder/xxxx/libros all",
    )
    chunks = raw.split()
    link = chunks[0]
    extra = " ".join(chunks[1:])
    if not re.match(r"^[a-z][a-z0-9+.-]*://", link, re.I):
        link = "https://" + link.lstrip("/")
    if _mediafire_es(link) and _mediafire_parte(link):
        await _mediafire_descargar(update, link, extra)
        return
    if not MEDIAFIRE_FILE.match(link.strip()):
        raise CommandError(
            "Mándame un enlace de MediaFire (mediafire.com/file/… o "
            "mediafire.com/folder/…)."
        )
    try:
        info = await asyncio.to_thread(_mediafire_blocking, link)
    except (HTTPError, URLError, TimeoutError, OSError) as exc:
        raise CommandError(f"No pude abrir MediaFire: {exc}")
    name = info["name"]
    kind = mediafire_kind("", name)
    caption_lines = [f"📦 {name}"]
    if info["size_text"]:
        caption_lines.append(f"📏 {info['size_text']}")
    caption = truncate("\n".join(caption_lines), 1000)
    message = update.effective_message
    async with download_task(update, f"MediaFire · {name[:60]}") as job:
        job.stage = "Descargando el archivo de MediaFire"
        ok = await send_media_safely(
            message, kind, info["download"], name, caption, _dl_stopped(job), job.track
        )
        if not ok:
            raise CommandError(
                "No pude descargar o enviar ese archivo (¿pasa de 45 MB?). "
                f"Enlace directo:\n{info['download']}"
            )


async def cmd_tourl(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    link = require_args(context, "/tourl <url de una imagen, audio o vídeo>")
    if not re.match(r"^https?://", link, re.IGNORECASE):
        raise CommandError("Mándame una URL completa que empiece por http:// o https://")
    result = await yoyo_json("/api/tourl", method="POST", payload={"url": link}, timeout=240)
    results = (result.get("results") or []) if isinstance(result, dict) else []
    if not results:
        raise CommandError("Ningún servidor de subida aceptó ese archivo.")
    lines = ["☁️ Enlaces del archivo:"]
    for item in results[:5]:
        if not isinstance(item, dict):
            continue
        lines.append(f"• {item.get('host') or '?'}: {item.get('url')}")
        if item.get("expires"):
            lines.append(f"  ⏳ {item.get('expires')}")
    await update.effective_message.reply_text(truncate("\n".join(lines)))


async def cmd_captura(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    link = require_args(context, "/captura <url>   ej. /captura https://google.com")
    if not re.match(r"^https?://", link, re.IGNORECASE):
        link = "https://" + link
    blob = await yoyo_bytes("/api/ssweb", {"url": link}, timeout=150)
    await update.effective_message.reply_photo(photo=blob, caption=f"🖥 {link}"[:1000])


# --------------------------------------------------------------------------
# Respuestas de IA con animación: primero "pensando" y luego se escriben solas
# --------------------------------------------------------------------------
AI_THINKING_FRAMES = (
    "🤔 Pensando",
    "🤔 Pensando.",
    "🤔 Pensando..",
    "🤔 Pensando...",
)
AI_THINKING_SECONDS = 1.5  # cada cuánto cambia la animación de pensar
AI_TYPE_SECONDS = 0.5  # cada cuánto aparece un trozo nuevo de la respuesta
AI_TYPE_MAX_SECONDS = 25  # tope de la animación de escritura
AI_TEXT_LIMIT = 4000  # Telegram corta en 4096


async def _ai_edit(panel, text: str) -> bool:
    """Edita el mensaje del panel; si Telegram pide esperar, le hace caso."""
    try:
        await panel.edit_text(text)
        return True
    except RetryAfter as exc:
        await asyncio.sleep(float(getattr(exc, "retry_after", 3) or 3))
        return False
    except TelegramError:
        return False


async def _ai_thinking(panel) -> None:
    """Animación de pensando: los puntitos van y vuelven sin parar."""
    step = 0
    while True:
        await _ai_edit(panel, AI_THINKING_FRAMES[step % len(AI_THINKING_FRAMES)])
        step += 1
        await asyncio.sleep(AI_THINKING_SECONDS)


async def _ai_type(panel, text: str) -> None:
    """Escribe la respuesta letra a letra, acelerando para no tardar una vida."""
    started = time.time()
    shown = 0
    chunk = 1
    while shown < len(text):
        if time.time() - started > AI_TYPE_MAX_SECONDS:
            # Se acabó el tiempo de la animación: remate de golpe.
            shown = max(shown, len(text) - 3)
        shown = min(len(text), shown + chunk)
        if await _ai_edit(panel, text[:shown]):
            await asyncio.sleep(AI_TYPE_SECONDS)
        # Letra a letra al principio y cada vez más rápido en respuestas largas.
        chunk = min(30, 1 + shown // 10)


async def ai_reply(message, fetch, prefix: str = "🤖") -> str:
    """Pide la respuesta a la IA con “pensando…” y la escribe letra a letra."""
    panel = await message.reply_text(AI_THINKING_FRAMES[0])
    thinking = asyncio.create_task(_ai_thinking(panel))
    try:
        answer = str(await fetch())
    except BaseException:
        thinking.cancel()
        try:
            await panel.delete()
        except TelegramError:
            pass
        raise
    thinking.cancel()
    text = (f"{prefix} {answer}".strip() if prefix else answer.strip())[:AI_TEXT_LIMIT]
    if not text:
        try:
            await panel.delete()
        except TelegramError:
            pass
        raise CommandError("La IA no devolvió respuesta.")
    await _ai_type(panel, text)
    return answer


async def cmd_ia(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    prompt = require_args(context, "/ia <pregunta>   ej. /ia explícame la fotosíntesis")

    async def fetch() -> str:
        result = await yoyo_json("/api/deepseek", {"prompt": prompt}, timeout=180)
        if not isinstance(result, dict):
            raise CommandError("La IA no devolvió respuesta.")
        answer = result.get("answer") or result.get("response")
        if not answer:
            raise CommandError(
                str(result.get("message") or "La IA no devolvió respuesta.")
            )
        return str(answer)

    await ai_reply(update.effective_message, fetch, "🤖")


async def cmd_tts(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = require_args(context, "/tts <texto>   ej. /tts hola mundo")
    if len(text) > 500:
        raise CommandError("El texto es muy largo; mándame menos de 500 caracteres.")
    blob = await yoyo_bytes("/api/tts", {"text": text, "lang": "es"}, timeout=150)
    message = update.effective_message
    try:
        await message.reply_audio(audio=blob, filename="voz.mp3", title=text[:64])
    except TelegramError:
        await message.reply_document(document=blob, filename="voz.mp3", caption=text[:200])


async def cmd_brat(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = require_args(context, "/brat <texto>")
    blob = await yoyo_bytes("/api/brat", {"text": text, "color": "verde"})
    await update.effective_message.reply_photo(photo=blob, caption=text[:200])


async def cmd_bratvid(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = require_args(context, "/bratvid <texto>")
    blob = await yoyo_bytes(
        "/api/bratvid", {"text": text, "theme": "white", "format": "mp4"}, timeout=240
    )
    await update.effective_message.reply_video(
        video=blob, filename="brat.mp4", caption=text[:200]
    )


async def cmd_banner(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    text = require_args(context, "/banner <texto>   ej. /banner Bienvenido Andrés")
    params = {
        "width": 1000,
        "height": 500,
        "backgroundUrl": "https://picsum.photos/1000/500",
        "profileUrl": "https://ui-avatars.com/api/?size=200&name=" + quote(text, safe=""),
        "profileSize": 200,
        "profileX": 500,
        "profileY": 200,
        "text1": text,
        "text1X": 500,
        "text1Y": 350,
    }
    blob = await yoyo_bytes("/api/image/welcome-banner", params, timeout=180)
    await update.effective_message.reply_photo(photo=blob, caption="🖼 Tu banner")


def _birthday_args(context: ContextTypes.DEFAULT_TYPE, usage: str) -> tuple[str, str, str]:
    raw = require_args(context, usage)
    parts = raw.split(maxsplit=2)
    if len(parts) < 3:
        raise CommandError(f"Uso: {usage}")
    name, age, date = parts
    if not age.isdigit():
        raise CommandError("La edad tiene que ser un número, ej. 25.")
    return name, age, date


async def cmd_cumple(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    name, age, date = _birthday_args(
        context, "/cumple <nombre> <edad> <fecha>   ej. /cumple Juan 25 10/08/2026"
    )
    blob = await yoyo_bytes(
        "/api/birthday", {"name": name, "age": age, "date": date}, timeout=180
    )
    await update.effective_message.reply_photo(photo=blob, caption=f"🎂 {name}, {age} años")


async def cmd_nivel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    raw = require_args(
        context, "/nivel <nombre> <nivel> <xp> <xp máximo>   ej. /nivel Andrés 50 7500 10000"
    )
    parts = raw.split()
    if len(parts) < 4:
        raise CommandError("Uso: /nivel <nombre> <nivel> <xp> <xp máximo>")
    name = " ".join(parts[:-3])
    level, xp, max_xp = parts[-3:]
    if not (level.isdigit() and xp.isdigit() and max_xp.isdigit()):
        raise CommandError("Nivel, XP y XP máximo tienen que ser números.")
    blob = await yoyo_bytes(
        "/api/levelcard",
        {"name": name, "level": level, "xp": xp, "maxXp": max_xp},
        timeout=180,
    )
    await update.effective_message.reply_photo(
        photo=blob, caption=f"🏅 {name} · nivel {level}"
    )


async def cmd_apistatus(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    result = await yoyo_json("/api/auth/status")
    if not isinstance(result, dict):
        raise CommandError("No pude leer el estado de la API.")
    system = result.get("system") or {}
    user = result.get("user_data") or {}
    lines = [
        f"🧩 {result.get('api_name') or 'YOSOYYO API'} — {result.get('creator') or '?'}",
        f"🟢 En línea: {'sí' if system.get('online') else 'no'}",
        f"👤 Usuario: {user.get('username') or '?'}",
        f"📊 Peticiones: {user.get('daily_requests_used', 0)}/{user.get('daily_limit', 0)}",
        f"✅ Quedan: {user.get('remaining_requests', 0)}",
    ]
    await update.effective_message.reply_text("\n".join(lines))


# --------------------------------------------------------------------------
# OMEGA TECH API: búsqueda de música en YouTube Music
# (https://api.omegatech.app/api/download/play)
# --------------------------------------------------------------------------
OMEGA_BASE = "https://api.omegatech.app"
OMEGA_TIMEOUT = 90


async def omega_json(
    path: str, params: dict | None = None, timeout: int = OMEGA_TIMEOUT
) -> object:
    """GET a la API de Omega Tech, que responde {success, data} o {success, error}."""
    url = _build_url(OMEGA_BASE + path, params)
    try:
        status, body, _ = await asyncio.to_thread(
            _fetch_url, url, "application/json", timeout
        )
    except (HTTPError, URLError, TimeoutError, OSError) as exc:
        raise CommandError(f"No pude conectar con Omega Tech: {exc}")
    try:
        data = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        raise CommandError("Omega Tech devolvió una respuesta que no entiendo.")
    if isinstance(data, dict) and data.get("success") is False:
        raise CommandError(
            str(data.get("error") or data.get("message") or f"Omega Tech falló (HTTP {status}).")
        )
    if isinstance(data, dict) and isinstance(data.get("data"), dict):
        return data["data"]
    return data


def _omega_link(item: dict) -> str:
    """Enlace reproducible de un resultado (vídeo normal, para poder usar /mp3)."""
    video = item.get("videoId")
    if video:
        return f"https://www.youtube.com/watch?v={video}"
    return str(item.get("url") or "")


async def cmd_ytmusic(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = require_args(
        context, "/ytmusic <búsqueda>   ej. /ytmusic alone"
    )
    data = await cached(
        f"ytmusic:{fold(query)}",
        600,
        lambda: omega_json(
            "/api/download/play",
            {"action": "search", "query": query, "format": "mp3"},
            timeout=OMEGA_TIMEOUT,
        ),
    )
    if not isinstance(data, dict):
        raise CommandError("YouTube Music no devolvió resultados.")
    lines = [f"🎧 YouTube Music: {query}"]
    seen: set[str] = set()
    top = data.get("topResult")
    if isinstance(top, dict) and top.get("title") and top.get("videoId"):
        seen.add(str(top["videoId"]))
        subtitles = top.get("subtitles")
        extra = ""
        if isinstance(subtitles, list) and len(subtitles) > 1:
            extra = f" — {subtitles[1]}"
        lines.append(f"\n⭐ Mejor resultado: {top.get('title')}{extra}")
        link = _omega_link(top)
        if link:
            lines.append(f"   {link}")
    songs = data.get("songs") if isinstance(data.get("songs"), list) else []
    shown = 0
    buttons: list[list[InlineKeyboardButton]] = []
    if songs:
        lines.append("")
    for song in songs:
        if shown >= 8:
            break
        if not isinstance(song, dict) or not song.get("title"):
            continue
        video = str(song.get("videoId") or "")
        if video and video in seen:
            continue
        if video:
            seen.add(video)
        shown += 1
        artist = str(song.get("artist") or "").strip()
        lines.append(f"{shown}. {song.get('title')}" + (f" — {artist}" if artist else ""))
        link = _omega_link(song)
        if link:
            lines.append(f"   {link}")
        if video:
            buttons.append(
                [
                    InlineKeyboardButton(
                        f"⬇️ {shown}. {str(song.get('title'))[:24]}",
                        callback_data=f"dl:{video}",
                    )
                ]
            )
    if not shown:
        albums = [a for a in data.get("albums") or [] if isinstance(a, dict) and a.get("title")]
        if not albums:
            raise CommandError(f"YouTube Music no encontró canciones para «{query}».")
        lines.append("")
        for album in albums[:5]:
            artist = str(album.get("artist") or "").strip()
            lines.append(f"💿 {album.get('title')}" + (f" — {artist}" if artist else ""))
    lines.append("")
    lines.append("Toca ⬇️ para bajar el audio, o usa /mp3 <enlace>")
    await update.effective_message.reply_text(
        truncate("\n".join(lines)),
        reply_markup=InlineKeyboardMarkup(buttons[:8]) if buttons else None,
    )


# --------------------------------------------------------------------------
# Meme "Windows Media Player" (quote-windows)
# Adaptado del plugin de JavraaSaturn (JavraTools):
# https://code.javraxaturn.my.id/code/quote-windows
# --------------------------------------------------------------------------
QWIN_TEMPLATE_URL = "https://files.catbox.moe/7otzp2.jpg"
QWIN_FONT_URLS = (
    "https://cdn.jsdelivr.net/gh/rsms/inter@v3.19/docs/font-files/Inter-Bold.otf",
    "https://raw.githubusercontent.com/rsms/inter/v3.19/docs/font-files/Inter-Bold.otf",
)
QWIN_DIR = SELF_PATH.parent / "qwindows"
QWIN_BASE_SIZE = 148
QWIN_INK_W = 451
QWIN_BASELINE = 715
QWIN_CX = 351
QWIN_COLOR = (28, 29, 33)
QWIN_MAX_WIDTH = 500
QWIN_BOX_TOP = 390
QWIN_BOX_BOTTOM = 1010
QWIN_MIN_SIZE = 34
QWIN_MAX_LINES = 6
QWIN_MAX_CHARS = 300
QWIN_COOLDOWN = 5
_QWIN_LAST: dict[int, float] = {}
_QWIN_FONTS: dict[int, object] = {}


def _qwin_asset(name: str, urls: tuple[str, ...], minimum: int) -> Path:
    """Plantilla y fuente: se descargan una vez y quedan cacheadas en disco."""
    path = QWIN_DIR / name
    if path.exists() and path.stat().st_size >= minimum:
        return path
    QWIN_DIR.mkdir(parents=True, exist_ok=True)
    problems: list[str] = []
    for url in urls:
        try:
            status, body, _ = _fetch_url(url, "*/*", 45)
        except (HTTPError, URLError, TimeoutError, OSError) as exc:
            problems.append(f"{url}: {exc}")
            continue
        if status == 200 and len(body) >= minimum:
            path.write_bytes(body)
            return path
        problems.append(f"{url}: HTTP {status}")
    raise CommandError(
        "No pude descargar los archivos del meme de Windows. "
        + (problems[-1] if problems else "sin detalles")
    )


def qwindows_image(text: str) -> bytes:
    """Render del meme (1123x1401) con el texto en el hueco blanco de la izquierda."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        raise CommandError(
            "Falta Pillow en el servidor. Ejecuta: pip install Pillow "
            "(ya está en requirements.txt)."
        )

    template = _qwin_asset("template.jpg", (QWIN_TEMPLATE_URL,), 10_000)
    font_path = _qwin_asset("Inter-Bold.otf", QWIN_FONT_URLS, 20_000)

    def load_font(px: int):
        cached = _QWIN_FONTS.get(px)
        if cached is None:
            cached = ImageFont.truetype(str(font_path), px)
            _QWIN_FONTS[px] = cached
        return cached

    def ink(font, value: str) -> float:
        box = font.getbbox(value)
        return max(0.0, float(box[2] - box[0]))

    def wrap(font, value: str) -> list[str]:
        lines: list[str] = []
        for paragraph in value.split("\n"):
            words = paragraph.split()
            if not words:
                lines.append("")
                continue
            line = ""
            for word in words:
                test = f"{line} {word}" if line else word
                if ink(font, test) <= QWIN_MAX_WIDTH:
                    line = test
                    continue
                if line:
                    lines.append(line)
                    line = ""
                if ink(font, word) <= QWIN_MAX_WIDTH:
                    line = word
                    continue
                piece = ""
                for char in word:
                    if piece and ink(font, piece + char) > QWIN_MAX_WIDTH:
                        lines.append(piece)
                        piece = char
                    else:
                        piece += char
                line = piece
            if line:
                lines.append(line)
        return lines

    def layout(value: str, base: int) -> tuple[int, list[str], int]:
        paragraphs = value.split("\n")
        for size in range(base, round(base * 0.5) - 1, -2):
            font = load_font(size)
            if all(ink(font, p.strip()) <= QWIN_MAX_WIDTH for p in paragraphs):
                line_height = round(size * 1.16)
                count = len(paragraphs)
                first_top = QWIN_BASELINE - ((count - 1) / 2) * line_height - size * 0.74
                last_bottom = QWIN_BASELINE + ((count - 1) / 2) * line_height + size * 0.22
                if (
                    count <= QWIN_MAX_LINES
                    and first_top >= QWIN_BOX_TOP
                    and last_bottom <= QWIN_BOX_BOTTOM
                ):
                    return size, [p.strip() for p in paragraphs], line_height
        for size in range(base, QWIN_MIN_SIZE - 1, -2):
            font = load_font(size)
            lines = wrap(font, value)
            line_height = round(size * 1.16)
            count = len(lines)
            if count > QWIN_MAX_LINES:
                continue
            first_top = QWIN_BASELINE - ((count - 1) / 2) * line_height - size * 0.74
            last_bottom = QWIN_BASELINE + ((count - 1) / 2) * line_height + size * 0.22
            if first_top >= QWIN_BOX_TOP and last_bottom <= QWIN_BOX_BOTTOM:
                return size, lines, line_height
        font = load_font(QWIN_MIN_SIZE)
        return (
            QWIN_MIN_SIZE,
            wrap(font, value)[:QWIN_MAX_LINES],
            round(QWIN_MIN_SIZE * 1.16),
        )

    image = Image.open(io.BytesIO(template.read_bytes())).convert("RGB")
    draw = ImageDraw.Draw(image)
    calibrated = max(
        0.8, min(1.15, QWIN_INK_W / ink(load_font(QWIN_BASE_SIZE), "whaty"))
    )
    size, lines, line_height = layout(text, round(QWIN_BASE_SIZE * calibrated))
    font = load_font(size)
    count = len(lines)
    for index, line in enumerate(lines):
        y = round(QWIN_BASELINE + (index - (count - 1) / 2) * line_height)
        draw.text((QWIN_CX, y), line, font=font, fill=QWIN_COLOR, anchor="ms")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


async def cmd_qwindows(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    text = " ".join(context.args).strip() if context.args else ""
    if not text:
        replied = getattr(message, "reply_to_message", None)
        if replied is not None:
            text = str(replied.text or replied.caption or "").strip()
    if not text or text.lower() in ("help", "ayuda", "?"):
        raise CommandError(
            "Uso: /qwindows <texto>   ej. /qwindows Hola mundo\n"
            "También puedes responder a un mensaje de texto y escribir /qwindows."
        )
    if len(text) > QWIN_MAX_CHARS:
        raise CommandError(
            f"El texto es muy largo: {len(text)} caracteres (máximo {QWIN_MAX_CHARS})."
        )
    user = update.effective_user
    uid = int(getattr(user, "id", 0) or 0)
    wait = QWIN_COOLDOWN - (time.time() - _QWIN_LAST.get(uid, 0.0))
    if wait > 0:
        raise CommandError(f"⏳ Espera {int(wait) + 1} segundos antes de otro meme.")
    _QWIN_LAST[uid] = time.time()
    status = await message.reply_text("🪟 Preparando el meme…")
    try:
        blob = await asyncio.to_thread(qwindows_image, text)
    finally:
        try:
            await status.delete()
        except TelegramError:
            pass
    caption = truncate(text, 200)
    try:
        await message.reply_photo(photo=blob, caption=caption)
    except TelegramError:
        await message.reply_document(
            document=blob, filename="qwindows.png", caption=caption
        )


# --------------------------------------------------------------------------
# DeepAI Chat (deepai.org/chat)
# Adaptado del scraper de Vamz Spectre (VamxAPI):
# https://code.vamxapi.my.id/snippet/raw/deepai-chat
# --------------------------------------------------------------------------
DEEPAI_URL = "https://api.deepai.org/hacking_is_a_serious_crime"
DEEPAI_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def deepai_key() -> str:
    """Clave de prueba tipo tryit-<rand>-<hash>, como la que genera la web."""
    rand = random.randint(10**11, 10**12 - 1)
    return f"tryit-{rand}-{hashlib.md5(f'{DEEPAI_UA}{rand}'.encode()).hexdigest()}"


def _deepai_chat_blocking(prompt: str, timeout: int = 90, language: str = "es") -> str:
    """POST multipart al chat de DeepAI; devuelve el texto de la respuesta."""
    boundary = f"----botpy{uuid.uuid4().hex}"
    fields = {
        "chat_style": "chat",
        "language": language,
        "chatHistory": json.dumps(
            [{"role": "user", "content": prompt}], ensure_ascii=False
        ),
        "model": "standard",
        "session_uuid": str(uuid.uuid4()),
        "hacker_is_stinky": "very_stinky",
    }
    body = "".join(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'
        f"{value}\r\n"
        for name, value in fields.items()
    ) + f"--{boundary}--\r\n"
    request = Request(
        DEEPAI_URL,
        data=body.encode("utf-8"),
        method="POST",
        headers={
            "api-key": deepai_key(),
            "User-Agent": DEEPAI_UA,
            "Origin": "https://deepai.org",
            "Referer": "https://deepai.org/chat",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Accept": "text/plain,*/*",
        },
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            text = response.read().decode("utf-8", "replace").strip()
    except HTTPError as exc:
        try:
            detail = exc.read().decode("utf-8", "replace").strip()[:200]
        finally:
            exc.close()
        raise CommandError(f"DeepAI respondió HTTP {exc.code}. {detail}".strip())
    except (URLError, TimeoutError, OSError) as exc:
        raise CommandError(f"No pude contactar con DeepAI: {exc}")
    if not text:
        raise CommandError("DeepAI no devolvió ninguna respuesta.")
    return text


async def deepai_chat(prompt: str) -> str:
    check_provider("deepai")
    try:
        answer = await asyncio.to_thread(_deepai_chat_blocking, prompt)
    except (CommandError, HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
        provider_fail("deepai", "DeepAI", exc)
        raise
    provider_ok("deepai", "DeepAI")
    return answer


async def cmd_deepai(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    prompt = require_args(
        context, "/deepai <pregunta>   ej. /deepai explícame los agujeros negros"
    )
    await ai_reply(
        update.effective_message, lambda: deepai_chat(prompt), "🌀"
    )


# --------------------------------------------------------------------------
# Buscador de comandos
# --------------------------------------------------------------------------
def find_commands(query: str, limit: int = 8) -> list[tuple[str, str, str]]:
    """Busca comandos por nombre y descripción, sin tildes ni mayúsculas."""
    needle = fold(query)
    if not needle:
        return []
    scored: list[tuple[int, tuple[str, str, str]]] = []
    for item in COMMANDS:
        command, _, description = item
        name = fold(command)
        haystack = f"{name} {fold(description)}"
        if needle == name:
            score = 100
        elif name.startswith(needle):
            score = 80
        elif needle in name:
            score = 60
        elif needle in haystack:
            score = 40
        elif all(word in haystack for word in needle.split()):
            score = 20
        elif any(
            word.startswith(needle) or (len(word) >= 4 and needle.startswith(word))
            for word in haystack.split()
        ):
            score = 15
        else:
            continue
        scored.append((score, item))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in scored[:limit]]


async def cmd_buscar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = " ".join(context.args).strip() if context.args else ""
    if not query:
        raise CommandError("Uso: /buscar <texto>   ej. /buscar clima")
    matches = find_commands(query)
    if not matches:
        raise CommandError(f"No encontré comandos que hablen de «{query}». Abre /menu.")
    lines = [f"🔎 Resultados para «{query}»", ""]
    lines.extend(_command_line(command) for command, _, _ in matches)
    lines += ["", "Abre /menu para verlos por categorías."]
    await update.effective_message.reply_text(truncate("\n".join(lines)))


# --------------------------------------------------------------------------
# Salud de las APIs y métricas
# --------------------------------------------------------------------------
def provider_report() -> str:
    lines = ["🩺 SALUD DE LAS APIS", ""]
    if not _PROVIDERS:
        lines.append("Todavía sin datos: usa algún comando con API y vuelve a mirar.")
    for state in _PROVIDERS.values():
        wait = state["open_until"] - time.time()
        if wait > 0:
            status = f"🔴 en cuarentena ({int(wait) + 1} s)"
        elif state["fails"]:
            status = f"🟡 {state['fails']} fallo(s) seguidos"
        else:
            status = "🟢 bien"
        last_ok = (
            datetime.fromtimestamp(state["last_ok"]).strftime("%H:%M:%S")
            if state["last_ok"]
            else "—"
        )
        lines.append(f"{status} · {state['label']} · última OK: {last_ok}")
        if state["fails"] and state["last_error"]:
            lines.append(f"   ↳ {state['last_error']}")
    total = _CACHE_STATS["hits"] + _CACHE_STATS["misses"]
    rate = (100 * _CACHE_STATS["hits"] / total) if total else 0
    lines += [
        "",
        f"🗄 Caché: {len(_CACHE)} entradas · {_CACHE_STATS['hits']}/{total} aciertos ({rate:.0f}%)",
        f"⏱ Activo desde hace {uptime_text()}",
        f"🧩 Comandos: {len(COMMANDS)}",
    ]
    return "\n".join(lines)


async def cmd_salud(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.effective_message.reply_text(truncate(provider_report()))


def usage_report(limit: int = 5) -> str:
    usage = _DATA["usage"]
    if not usage:
        return "📊 Uso: todavía sin datos"
    top = sorted(usage.items(), key=lambda pair: int(pair[1]), reverse=True)[:limit]
    total = sum(int(value) for value in usage.values())
    lines = [f"📊 Comandos usados: {total}", ""]
    lines.extend(f"{index}. /{name} — {count}" for index, (name, count) in enumerate(top, 1))
    return "\n".join(lines)


# --------------------------------------------------------------------------
# Recordatorios
# --------------------------------------------------------------------------
REMINDER_MAX_SECONDS = 30 * 86400


def reminders_of(chat_id: object) -> list[dict]:
    return [item for item in _DATA["reminders"] if str(item.get("chat_id")) == str(chat_id)]


async def cmd_recordar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    chat = update.effective_chat
    chat_id = getattr(chat, "id", None) or getattr(message, "chat_id", 0)
    raw = " ".join(context.args).strip() if context.args else ""
    if not raw:
        items = sorted(reminders_of(chat_id), key=lambda item: item.get("due", 0))
        if not items:
            raise CommandError(
                "No tienes recordatorios pendientes.\n"
                "Uso: /recordar 10m llamar a mamá\nTambién: /recordar 09:30 despertar"
            )
        rows = [
            [InlineKeyboardButton(f"❌ {item['text'][:30]}", callback_data=f"rm:{item['id']}")]
            for item in items[:8]
        ]
        lines = ["⏰ TUS RECORDATORIOS", ""]
        for item in items[:10]:
            lines.append(
                f"• {str(item.get('text'))[:60]} — en "
                f"{pretty_duration(float(item.get('due', 0)) - time.time())}"
            )
        lines += ["", "Toca uno para cancelarlo."]
        await message.reply_text("\n".join(lines), reply_markup=InlineKeyboardMarkup(rows))
        return
    seconds, text = parse_when(raw)
    if seconds is None:
        raise CommandError(
            "No entendí cuándo. Usa 10m, 2h, 1d o una hora como 09:30.\n"
            "Ejemplo: /recordar 15m sacar la ropa"
        )
    if not text:
        raise CommandError("¿Qué te recuerdo? Ejemplo: /recordar 10m llamar a mamá")
    if seconds > REMINDER_MAX_SECONDS:
        raise CommandError("Puedo recordártelo como máximo dentro de 30 días.")
    if len(text) > 300:
        raise CommandError("El recordatorio es muy largo (máximo 300 caracteres).")
    reminder = {
        "id": uuid.uuid4().hex[:10],
        "chat_id": chat_id,
        "text": text,
        "due": time.time() + seconds,
        "user": getattr(update.effective_user, "first_name", "") or "",
    }
    _DATA["reminders"].append(reminder)
    save_data(force=True)
    when = datetime.fromtimestamp(reminder["due"]).strftime("%d/%m %H:%M")
    await message.reply_text(f"⏰ Listo: te aviso el {when} ({pretty_duration(seconds)}).\n📝 {text}")


async def on_reminder_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if query is None:
        return
    reminder_id = (query.data or "")[3:]
    before = len(_DATA["reminders"])
    _DATA["reminders"] = [
        item for item in _DATA["reminders"] if item.get("id") != reminder_id
    ]
    removed = before - len(_DATA["reminders"])
    if removed:
        save_data(force=True)
    await query.answer(
        "Recordatorio cancelado ✅" if removed else "Ese recordatorio ya no existe."
    )


# --------------------------------------------------------------------------
# Conversión de archivos
# --------------------------------------------------------------------------
IMAGE_FORMATS = {"jpg", "jpeg", "png", "webp"}
MEDIA_FORMATS = {"mp3", "ogg", "m4a", "wav", "mp4", "gif", "webm"}


def convert_image(blob: bytes, target: str) -> bytes:
    from PIL import Image

    image = Image.open(io.BytesIO(blob))
    if target in ("jpg", "jpeg"):
        if image.mode in ("RGBA", "LA", "P"):
            image = image.convert("RGBA")
            background = Image.new("RGB", image.size, (255, 255, 255))
            background.paste(image, mask=image.split()[-1])
            image = background
        else:
            image = image.convert("RGB")
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG" if target in ("jpg", "jpeg") else target.upper())
    return buffer.getvalue()


def convert_media(blob: bytes, target: str) -> bytes:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise CommandError(
            "Este hosting no tiene ffmpeg, así que solo puedo convertir imágenes "
            "(jpg, png, webp)."
        )
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "entrada"
        output = Path(folder) / f"salida.{target}"
        source.write_bytes(blob)
        command = [ffmpeg, "-y", "-loglevel", "error", "-i", str(source)]
        if target in ("mp3", "ogg", "m4a", "wav"):
            command.append("-vn")
        command.append(str(output))
        result = subprocess.run(command, capture_output=True, timeout=300)
        if result.returncode != 0 or not output.exists():
            detail = result.stderr.decode("utf-8", "replace")[-200:].strip()
            raise CommandError(f"ffmpeg no pudo convertir el archivo. {detail}")
        return output.read_bytes()


async def cmd_convertir(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    replied = getattr(message, "reply_to_message", None)
    target = context.args[0].lower().lstrip(".") if context.args else ""
    if replied is None or not (
        replied.photo
        or replied.document
        or replied.audio
        or replied.video
        or replied.voice
    ):
        raise CommandError(
            "Responde a una imagen, audio o vídeo con /convertir <formato>.\n"
            "Formatos: jpg, png, webp, mp3, ogg, m4a, wav, mp4, gif."
        )
    if target not in IMAGE_FORMATS | MEDIA_FORMATS:
        raise CommandError(
            "Formato no soportado. Usa jpg, png, webp, mp3, ogg, m4a, wav, mp4 o gif."
        )
    if replied.photo:
        media = replied.photo[-1]
    else:
        media = replied.document or replied.audio or replied.video or replied.voice
    if media is None:
        raise CommandError("No pude leer el archivo de ese mensaje.")
    blob = bytes(await (await media.get_file()).download_as_bytearray())
    if len(blob) > 20 * 1024 * 1024:
        raise CommandError("El archivo pasa de 20 MB: Telegram no me deja bajarlo así.")
    status = await message.reply_text("🔄 Convirtiendo…")
    try:
        if target in IMAGE_FORMATS:
            result = await asyncio.to_thread(convert_image, blob, target)
        else:
            result = await asyncio.to_thread(convert_media, blob, target)
    finally:
        try:
            await status.delete()
        except TelegramError:
            pass
    filename = f"convertido.{target}"
    if target in IMAGE_FORMATS:
        await message.reply_document(document=result, filename=filename)
    elif target in ("mp3", "ogg", "m4a", "wav"):
        try:
            await message.reply_audio(audio=result, filename=filename)
        except TelegramError:
            await message.reply_document(document=result, filename=filename)
    else:
        try:
            await message.reply_video(video=result, filename=filename)
        except TelegramError:
            await message.reply_document(document=result, filename=filename)


# --------------------------------------------------------------------------
# Noise Reducer AI (remove.music): separa voz/música y reduce ruido
# Portado del scraper de ayashiiiyo:
# https://gist.github.com/ayashiiiyo/d736bd4e372f4430ffcc9bc72600ea6b
# --------------------------------------------------------------------------
NR_API_BASE = "https://api.remove.music"
NR_APP_END_SECRET = "ae$#@%^6f35deb44eed2c0895992b3a4f$6%d&2e"
NR_BUNDLE_ID = "com.inverseai.audio_video_noise_reducer"
NR_UA = "okhttp/4.9.0"
NR_MIME = {
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
    ".ogg": "audio/ogg",
    ".flac": "audio/flac",
    ".opus": "audio/opus",
    ".weba": "audio/webm",
    ".webm": "audio/webm",
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".mkv": "video/x-matroska",
}

_nr_guest_key: str | None = None


def _nr_mime(name: str) -> str:
    return NR_MIME.get(Path(name or "").suffix.lower()) or "application/octet-stream"


def _nr_login_sync() -> str:
    """Inicia sesión como invitado y guarda el token en memoria."""
    global _nr_guest_key
    url = f"{NR_API_BASE}/accounts/v1/login/guest/"
    data = json.dumps({"bundle_id": NR_BUNDLE_ID}).encode("utf-8")
    request = Request(
        url,
        data=data,
        method="POST",
        headers={
            "User-Agent": NR_UA,
            "Accept": "application/json",
            "Content-Type": "application/json",
            "app-end-secret": NR_APP_END_SECRET,
        },
    )
    try:
        with urlopen(request, timeout=30) as response:
            payload = json.loads(response.read().decode("utf-8", "replace"))
    except (HTTPError, URLError) as exc:
        raise CommandError(f"No pude iniciar sesión en el servicio de ruido: {exc}")
    if not payload.get("key"):
        raise CommandError("El servicio de ruido no devolvió un token.")
    _nr_guest_key = payload["key"]
    return _nr_guest_key


def _nr_ensure_key_sync() -> str:
    global _nr_guest_key
    if _nr_guest_key:
        return _nr_guest_key
    return _nr_login_sync()


def _nr_request_sync(
    method: str, url: str, headers: dict | None = None, data=None, timeout: int = 30
) -> tuple[int, bytes]:
    """Petición HTTP con reintento automático si el token caduca (401)."""
    global _nr_guest_key
    base_headers = {"User-Agent": NR_UA, "Accept": "application/json"}
    if headers:
        base_headers.update(headers)
    if _nr_guest_key and "Authorization" not in base_headers:
        base_headers["Authorization"] = f"Token {_nr_guest_key}"

    def _do(hdrs):
        req = Request(url, data=data, method=method, headers=hdrs)
        with urlopen(req, timeout=timeout) as response:
            return response.status, response.read()

    try:
        return _do(base_headers)
    except HTTPError as exc:
        body = exc.read()
        exc.close()
        if exc.code == 401:
            try:
                _nr_login_sync()
            except CommandError:
                raise
            retry_headers = dict(base_headers)
            retry_headers["Authorization"] = f"Token {_nr_guest_key}"
            try:
                return _do(retry_headers)
            except HTTPError as exc2:
                body2 = exc2.read()
                exc2.close()
                raise CommandError(
                    f"Error HTTP {exc2.code}: {body2.decode('utf-8', 'replace')[:200]}"
                )
            except URLError as exc2:
                raise CommandError(f"No pude conectar: {exc2.reason}")
        raise CommandError(f"Error HTTP {exc.code}: {body.decode('utf-8', 'replace')[:200]}")
    except URLError as exc:
        raise CommandError(f"No pude conectar: {exc.reason}")


def _nr_upload_sync(endpoint: str, blob: bytes, filename: str) -> dict:
    """Sube un archivo como multipart/form-data y devuelve el JSON del servidor."""
    _nr_ensure_key_sync()
    boundary = "----nr" + uuid.uuid4().hex
    head = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="input_audio"; filename="{filename}"\r\n'
        f"Content-Type: {_nr_mime(filename)}\r\n\r\n"
    ).encode("utf-8")
    tail = f"\r\n--{boundary}--\r\n".encode("utf-8")
    body = head + blob + tail
    url = f"{NR_API_BASE}{endpoint}"
    status, raw = _nr_request_sync(
        "POST",
        url,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        data=body,
        timeout=120,
    )
    try:
        return json.loads(raw.decode("utf-8", "replace"))
    except json.JSONDecodeError:
        raise CommandError("Respuesta inválida del servidor de ruido.")


def _nr_poll_sync(base_path: str, item_id, interval: int = 6, timeout: int = 240) -> dict:
    """Consulta el estado hasta que termine (3) o falle (>=4)."""
    deadline = time.time() + timeout
    last: dict | None = None
    while time.time() < deadline:
        time.sleep(interval)
        url = f"{NR_API_BASE}{base_path}{item_id}/"
        status, raw = _nr_request_sync("GET", url, timeout=30)
        try:
            last = json.loads(raw.decode("utf-8", "replace"))
        except json.JSONDecodeError:
            continue
        st = int((last or {}).get("conversion_status") or 0)
        if st == 3:
            return last or {}
        if st >= 4:
            raise CommandError(f"El procesamiento falló (estado {st}).")
    raise CommandError("Tiempo de espera agotado procesando el audio.")


def _nr_fetch_media_sync(url: str) -> bytes:
    request = Request(url, headers={"User-Agent": NR_UA})
    try:
        with urlopen(request, timeout=120) as response:
            return response.read()
    except (HTTPError, URLError) as exc:
        raise CommandError(f"No pude descargar el resultado: {exc}")


def nr_separate_sync(blob: bytes, filename: str, interval: int = 6, timeout: int = 240) -> dict:
    uploaded = _nr_upload_sync(
        "/separator/v1/vocal-music-separations/upload/", blob, filename
    )
    infos = uploaded.get("vocal_music_separator_infos") or []
    child = infos[0] if infos else None
    if not child or not child.get("id"):
        raise CommandError("El servidor rechazó el archivo.")
    done = _nr_poll_sync(
        "/separator/v1/vocal-music-separations/", child["id"], interval, timeout
    )
    vocal = (
        _nr_fetch_media_sync(done["output_vocal_audio"])
        if done.get("output_vocal_audio")
        else None
    )
    instrument = (
        _nr_fetch_media_sync(done["output_instrument_audio"])
        if done.get("output_instrument_audio")
        else None
    )
    return {
        "duration": int(float(uploaded.get("duration") or 0)),
        "model": (child.get("ml_model") or {}).get("title"),
        "vocal": vocal,
        "instrument": instrument,
    }


def nr_denoise_sync(blob: bytes, filename: str, interval: int = 6, timeout: int = 240) -> dict:
    uploaded = _nr_upload_sync(
        "/denoiser/v1/noise-reductions/upload/", blob, filename
    )
    infos = uploaded.get("noise_reduction_infos") or []
    child = infos[0] if infos else None
    if not child or not child.get("id"):
        raise CommandError("El servidor rechazó el archivo.")
    done = _nr_poll_sync(
        "/denoiser/v1/noise-reductions/", child["id"], interval, timeout
    )
    audio = (
        _nr_fetch_media_sync(done["output_audio"])
        if done.get("output_audio")
        else None
    )
    return {
        "duration": int(float(uploaded.get("duration") or 0)),
        "model": (child.get("ml_model") or {}).get("title"),
        "audio": audio,
    }


async def nr_separate(blob: bytes, filename: str, interval: int = 6, timeout: int = 240) -> dict:
    return await asyncio.to_thread(nr_separate_sync, blob, filename, interval, timeout)


async def nr_denoise(blob: bytes, filename: str, interval: int = 6, timeout: int = 240) -> dict:
    return await asyncio.to_thread(nr_denoise_sync, blob, filename, interval, timeout)


def _nr_filename(media) -> str:
    name = getattr(media, "file_name", None)
    if name:
        return name
    if getattr(media, "mime_type", "") and "video" in (media.mime_type or ""):
        return "video.mp4"
    return "audio.mp3"


async def cmd_separar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    replied = getattr(message, "reply_to_message", None)
    if replied is None or not (
        replied.audio or replied.voice or replied.video or replied.document
    ):
        raise CommandError(
            "Responde a un audio o vídeo con /separar para separar voz y música."
        )
    media = replied.audio or replied.voice or replied.video or replied.document
    if media is None:
        raise CommandError("No pude leer el archivo de ese mensaje.")
    blob = bytes(await (await media.get_file()).download_as_bytearray())
    if len(blob) > 20 * 1024 * 1024:
        raise CommandError("El archivo pasa de 20 MB: Telegram no me deja bajarlo así.")
    status = await message.reply_text("🎧 Separando voz y música… (15-60 s)")
    try:
        result = await nr_separate(blob, _nr_filename(media))
    finally:
        try:
            await status.delete()
        except TelegramError:
            pass
    sent = 0
    if result.get("vocal"):
        caption = f"🎤 Voz — {result.get('model') or 'IA'}"
        if result.get("duration"):
            caption += f" ({result['duration']} s)"
        try:
            await message.reply_audio(audio=result["vocal"], filename="vocal.mp3", caption=caption)
        except TelegramError:
            await message.reply_document(document=result["vocal"], filename="vocal.mp3", caption=caption)
        sent += 1
    if result.get("instrument"):
        caption = f"🎵 Música — {result.get('model') or 'IA'}"
        try:
            await message.reply_audio(audio=result["instrument"], filename="musica.mp3", caption=caption)
        except TelegramError:
            await message.reply_document(document=result["instrument"], filename="musica.mp3", caption=caption)
        sent += 1
    if not sent:
        raise CommandError("El servidor no devolvió resultados.")


async def cmd_denoise(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    replied = getattr(message, "reply_to_message", None)
    if replied is None or not (
        replied.audio or replied.voice or replied.video or replied.document
    ):
        raise CommandError(
            "Responde a un audio o vídeo con /denoise para reducir el ruido."
        )
    media = replied.audio or replied.voice or replied.video or replied.document
    if media is None:
        raise CommandError("No pude leer el archivo de ese mensaje.")
    blob = bytes(await (await media.get_file()).download_as_bytearray())
    if len(blob) > 20 * 1024 * 1024:
        raise CommandError("El archivo pasa de 20 MB: Telegram no me deja bajarlo así.")
    status = await message.reply_text("🔇 Reduciendo ruido… (15-60 s)")
    try:
        result = await nr_denoise(blob, _nr_filename(media))
    finally:
        try:
            await status.delete()
        except TelegramError:
            pass
    if result.get("audio"):
        caption = f"🔇 Limpio — {result.get('model') or 'IA'}"
        if result.get("duration"):
            caption += f" ({result['duration']} s)"
        try:
            await message.reply_audio(audio=result["audio"], filename="limpio.mp3", caption=caption)
        except TelegramError:
            await message.reply_document(document=result["audio"], filename="limpio.mp3", caption=caption)
    else:
        raise CommandError("El servidor no devolvió resultados.")


# --------------------------------------------------------------------------
# Resumen de un enlace (extractivo, sin claves de IA)
# --------------------------------------------------------------------------
SUMMARY_POINTS = 5
SUMMARY_LIMIT = 2600
SUMMARY_MIN_CHARS = 400
SUMMARY_MIN_CHARS = 400

# Palabras vacías en los idiomas que más se resumen (es, en, fr, pt).
SUMMARY_STOPWORDS = set(
    """
    a al algo algun alguna algunas alguno algunos ante antes aquel aquella
    aquellas aquello aquellos aqui asi aun cada como con contra cual cuales
    cuando de del desde donde dos el ella ellas ello ellos en entre era eran
    eres es esa esas ese eso esos esta estaba estan estas este esto estos estoy
    fue fueron ha haber han hasta hay la las le les lo los mas me mi mis mucho
    muchos muy nada ni no nos nosotros o os otra otro para pero poco por porque
    que quien se sea segun ser si sido sin sobre solo son su sus tambien tan
    tanto te tengo tiene tienen todo todos tu tus un una unas uno unos usted
    ustedes y ya yo
    the a an and are as at be been but by for from had has have he her his i if
    in into is it its my not of on or our she that their them there these they
    this those to was were what when which who will with would you your
    le les des du et en est un une pour pas que qui dans sur au aux avec ce ces
    cette il elle ils elles nous vous son sa ses ont plus par ne
    o os um uma de da do das dos em no na nas para com que se por aos eu voce
    """.split()
)

SUMMARY_NOISE = re.compile(
    r"(?is)<(script|style|noscript|svg|iframe|form|button|select|textarea|"
    r"footer|nav|aside|header)\b[^>]*>.*?</\1>"
)
WIKI_PAGE = re.compile(
    r"^https?://([a-z]{2,3})\.(?:m\.)?wikipedia\.org/wiki/([^?#]+)", re.I
)

def _strip_wiki_markup(text: str) -> str:
    """Quita plantillas, enlaces wiki y etiquetas que se cuelan como texto."""
    for _ in range(3):
        text = re.sub(r"\{\{[^{}]*\}\}", " ", text)
    text = re.sub(r"\[\[([^\]|]+)\|([^\]]+)\]\]", r"\2", text)
    text = re.sub(r"\[\[([^\]]+)\]\]", r"\1", text)
    text = re.sub(r"\[(?:https?://)?[^\]]{0,200}\]", " ", text)
    text = re.sub(r"</?[a-z][^>]{0,200}>", " ", text, flags=re.I)
    return re.sub(r"\s+", " ", text).strip()


def _looks_like_junk(text: str) -> bool:
    """Descarta trozos de código, JSON o scripts que quedaron como texto."""
    if not text:
        return True
    symbols = sum(text.count(char) for char in '{}[]"\\|=<>')
    if symbols / len(text) > 0.04:
        return True
    return bool(re.search(r'"(?:template|href|params|target)"\s*:', text))


def _page_title(page: str) -> str:
    """Título de la página, por orden de fiabilidad."""
    candidates: list[str] = []
    meta = re.search(
        r"(?is)<meta[^>]+(?:property|name)=[\"'](?:og:title|twitter:title)[\"'][^>]*>",
        page,
    )
    if meta:
        content = re.search(r"(?i)content=[\"']([^\"']+)", meta.group(0))
        if content:
            candidates.append(content.group(1))
    for pattern in (r"(?is)<h1[^>]*>(.*?)</h1>", r"(?is)<title[^>]*>(.*?)</title>"):
        match = re.search(pattern, page)
        if match:
            candidates.append(match.group(1))
    for raw in candidates:
        title = re.sub(r"\s+", " ", strip_html(raw)).strip()
        if title:
            return truncate(html.unescape(title), 160)
    return ""


def _page_paragraphs(page: str) -> list[str]:
    """Párrafos con texto útil: quita menús, scripts y avisos de cookies."""
    page = re.sub(r"(?is)<!--.*?-->", " ", page)
    page = re.sub(r"(?is)<head\b[^>]*>.*?</head>", " ", page)
    page = SUMMARY_NOISE.sub(" ", page)
    for pattern in (
        r"(?is)<article\b[^>]*>(.*?)</article>",
        r"(?is)<main\b[^>]*>(.*?)</main>",
    ):
        match = re.search(pattern, page)
        if match and len(strip_html(match.group(1))) > 400:
            page = match.group(1)
            break
    blocks = re.split(
        r"(?i)</(?:p|div|section|li|h[1-6]|tr|td|blockquote|pre|dd|figcaption)\s*>",
        page,
    )
    paragraphs: list[str] = []
    for block in blocks:
        text = _strip_wiki_markup(strip_html(block))
        if len(text) >= 60 and not _looks_like_junk(text):
            paragraphs.append(text)
    if not paragraphs:
        text = _strip_wiki_markup(strip_html(page))
        if text and not _looks_like_junk(text):
            paragraphs = [text]
    return paragraphs[:200]


async def _wiki_extract(lang: str, title: str, intro: bool) -> tuple[str, str] | None:
    params = {
        "action": "query",
        "prop": "extracts",
        "explaintext": "1",
        "redirects": "1",
        "format": "json",
        "titles": title,
    }
    if intro:
        params["exintro"] = "1"
    data = await http_json(f"https://{lang}.wikipedia.org/w/api.php", params)
    pages = ((data or {}).get("query") or {}).get("pages") or {}
    for page in pages.values():
        text = str(page.get("extract") or "").strip()
        if text:
            return str(page.get("title") or title), text
    return None


async def _wiki_plain_text(url: str) -> tuple[str, str, str] | None:
    """(título, entradilla, texto completo) de un artículo de Wikipedia."""
    match = WIKI_PAGE.match(url)
    if not match:
        return None
    lang = match.group(1).lower()
    title = unquote(match.group(2)).replace("_", " ")
    intro = await _wiki_extract(lang, title, True)
    if not intro:
        return None
    name, lead = intro
    if len(lead) >= 200:
        return name, lead, ""
    full = await _wiki_extract(lang, name, False)
    return (name, lead, full[1] if full else "")


def _cut_sentences(text: str, limit: int) -> str:
    """Corta por frases completas, sin dejar una a medias."""
    text = re.sub(r"\s+", " ", text).strip()
    pieces: list[str] = []
    total = 0
    for sentence in re.split(r"(?<=[.!?…])\s+", text):
        sentence = sentence.strip()
        if not sentence:
            continue
        if total + len(sentence) + 1 > limit:
            break
        pieces.append(sentence)
        total += len(sentence) + 1
    return " ".join(pieces) if pieces else truncate(text, limit)


def _summary_sentences(text: str) -> list[str]:
    text = re.sub(r"\s+", " ", text)
    sentences: list[str] = []
    for sentence in re.split(r"(?<=[.!?…])\s+", text):
        sentence = sentence.strip(" -–—•·|»«\"'")
        words = sentence.split()
        if 6 <= len(words) <= 90:
            sentences.append(sentence)
    return sentences


def _summarize_text(paragraphs: list[str], points: int = SUMMARY_POINTS) -> str:
    """Elige las frases más representativas, en el orden del texto."""
    sentences: list[str] = []
    for paragraph in paragraphs:
        sentences.extend(_summary_sentences(paragraph))
    if not sentences:
        return ""
    freq: dict[str, int] = {}
    for sentence in sentences:
        for word in re.findall(r"[^\W\d_]{4,}", sentence.lower()):
            if word not in SUMMARY_STOPWORDS:
                freq[word] = freq.get(word, 0) + 1
    chosen: list[str]
    if not freq:
        chosen = sentences[:points]
    else:
        top = max(freq.values())
        scored: list[tuple[float, int, str]] = []
        for index, sentence in enumerate(sentences):
            words = [
                word
                for word in re.findall(r"[^\W\d_]{4,}", sentence.lower())
                if word not in SUMMARY_STOPWORDS
            ]
            if not words:
                continue
            score = sum(freq[word] / top for word in words) / (len(words) ** 0.5)
            # Lo que abre el texto suele ser la idea principal: pesa más.
            score *= 1 + 0.6 / (1 + index)
            scored.append((score, index, sentence))
        scored.sort(key=lambda item: (-item[0], item[1]))
        chosen = [item[2] for item in sorted(scored[:points], key=lambda i: i[1])]
    bullets: list[str] = []
    total = 0
    for sentence in chosen:
        bullet = f"• {sentence}"
        if total + len(bullet) > SUMMARY_LIMIT:
            break
        bullets.append(bullet)
        total += len(bullet) + 1
    return "\n".join(bullets)


async def summarize_url(url: str) -> str:
    wiki: tuple[str, str] | None = None
    try:
        wiki = await _wiki_plain_text(url)
    except (CommandError, HTTPError, URLError, TimeoutError, OSError, ValueError):
        wiki = None
    if wiki:
        title, lead, body = wiki
        if len(lead) >= 200:
            summary = _cut_sentences(lead, SUMMARY_LIMIT)
        else:
            paragraphs = [
                line.strip() for line in body.splitlines() if len(line.strip()) >= 60
            ] or [body]
            summary = _summarize_text(paragraphs)
    else:
        try:
            page = await http_text(url)
        except HTTPError as exc:
            raise CommandError(
                f"El enlace respondió HTTP {exc.code}. ¿Seguro que la página existe?"
            )
        title = _page_title(page)
        paragraphs = _page_paragraphs(page)
        if len("\n".join(paragraphs)) < SUMMARY_MIN_CHARS:
            raise CommandError(
                "No pude sacar texto de ese enlace: puede pedir iniciar sesión "
                "o cargar todo el contenido con JavaScript."
            )
        summary = _summarize_text(paragraphs)
    if not summary:
        raise CommandError("No encontré frases completas que resumir en ese enlace.")
    try:
        translated, language = await traducir_largo(summary, "auto", "es")
    except (CommandError, HTTPError, URLError, TimeoutError, OSError, ValueError):
        translated, language = summary, "es"
    headline = f"📝 Resumen de {url}"
    if title:
        headline += f"\n\n🗞 {title}"
    note = ""
    if not str(language).lower().startswith("es"):
        note = f"\n\n🌐 Traducido del {IDIOMAS.get(str(language)[:2], language)}"
    return truncate(f"{headline}\n\n{translated}{note}", 3800)


async def cmd_resumen(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    url = require_args(
        context, "/resumen <url>   ej. /resumen https://es.wikipedia.org/wiki/Python"
    )
    if not re.match(r"^https?://", url, re.I):
        raise CommandError("Mándame un enlace que empiece por http:// o https://")
    message = update.effective_message
    status = await message.reply_text("📝 Leyendo el enlace…")
    try:
        report = await summarize_url(url)
    finally:
        try:
            await status.delete()
        except TelegramError:
            pass
    await message.reply_text(report, disable_web_page_preview=True)


# --------------------------------------------------------------------------
# Botón de descarga de audio en /ytmusic y modo inline
# --------------------------------------------------------------------------
async def on_download_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if query is None:
        return
    video_id = (query.data or "")[3:]
    if not youtube_video_id(video_id):
        await query.answer("Ese enlace no me sirve.", show_alert=True)
        return
    await query.answer("⬇️ Bajando el audio…")
    message = update.effective_message
    try:
        async with download_task(update, "MP3 · audio de /ytmusic") as job:
            job.stage = "Leyendo la ficha del vídeo"
            details: dict = {}
            try:
                details = await youtube_details(video_id)
            except CommandError:
                details = {}
            artist_guess, title_guess = split_song_title(
                str(details.get("title") or "")
            )
            job.stage = "Pidiendo el audio a TubeAPI"
            media = await tubeapi_media(video_id, "mp3", cancelled=_dl_stopped(job))
            job.stage = "Subiendo el audio a Telegram"
            job.begin()
            if not await send_song(
                message,
                media["url"],
                artist_guess,
                title_guess or str(media.get("title") or ""),
                duration=_as_int(media.get("duration")) or _as_int(details.get("duration")),
                filename="youtube.mp3",
                job=job,
                cancelled=_dl_stopped(job),
                progress=job.track,
            ):
                raise CommandError(
                    f"No pude subir el audio. Enlace directo:\n{media['url']}"
                )
    except DownloadCancelled:
        return
    except CommandError as exc:
        await message.reply_text(f"⚠️ {exc}")


async def on_inline(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Modo inline: @bot gato / @bot perro en cualquier chat."""
    inline = update.inline_query
    if inline is None:
        return
    lowered = fold(inline.query or "")
    results: list = []
    if lowered.startswith(("gato", "cat")):
        image = f"https://cataas.com/cat?width=800&t={random.randint(1, 10**9)}"
        results.append(
            InlineQueryResultPhoto(
                id="gato", photo_url=image, thumbnail_url=image, caption="🐱"
            )
        )
    if lowered.startswith(("perro", "dog")):
        data = await http_json("https://dog.ceo/api/breeds/image/random")
        image = (data or {}).get("message") if isinstance(data, dict) else None
        if image:
            results.append(
                InlineQueryResultPhoto(
                    id="perro", photo_url=str(image), thumbnail_url=str(image), caption="🐶"
                )
            )
    if not results:
        results.append(
            InlineQueryResultArticle(
                id="ayuda",
                title="Escribe «gato» o «perro»",
                description="Mando la foto aquí mismo, sin abrir el chat",
                input_message_content=InputTextMessageContent(
                    "🐾 Escribe mi nombre y luego «gato» o «perro»"
                ),
            )
        )
    await inline.answer(results, cache_time=5)


# --------------------------------------------------------------------------
# Errores
# --------------------------------------------------------------------------
async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Convierte cualquier fallo en un mensaje claro para el usuario."""
    error = context.error
    message = getattr(update, "effective_message", None)
    try:
        if isinstance(error, DownloadCancelled):
            # El mensaje de progreso ya avisa de la cancelación.
            return
        if isinstance(error, CommandError):
            if message is not None:
                await message.reply_text(f"⚠️ {error}")
            return
        if isinstance(error, (HTTPError, URLError, TimeoutError, OSError, ValueError)):
            print(f"Fallo de red en un comando: {error!r}")
            if message is not None:
                await message.reply_text(
                    "⚠️ No pude conectar con el servicio. Inténtalo de nuevo en un minuto."
                )
            return
        print(f"Error inesperado en un comando: {error!r}")
        if OWNER_ID:
            command = getattr(message, "text", "") or ""
            _ALERTS.append(f"💥 Error en {command[:60] or 'un comando'}: {error!r}"[:400])
        if message is not None:
            await message.reply_text("⚠️ Algo falló con ese comando. Prueba otra vez.")
    except TelegramError as exc:
        print(f"No se pudo avisar del error: {exc}")


# --------------------------------------------------------------------------
# Validación del token
# --------------------------------------------------------------------------
def check_token(token: str) -> bool:
    """Pregunta a Telegram si el token es válido (sin ruido de logs)."""

    async def _check() -> None:
        async with Bot(token) as bot:
            await bot.get_me()

    try:
        asyncio.run(_check())
    except InvalidToken:
        return False
    except NetworkError as exc:
        print(f"No se pudo contactar con Telegram: {exc}")
        raise SystemExit(1)
    return True


# --------------------------------------------------------------------------
# Auto-actualización desde GitHub
# --------------------------------------------------------------------------
def fetch_latest_source() -> str | None:
    """Descarga bot.py desde GitHub. Devuelve None si no se pudo."""
    url = f"{UPDATE_URL}?t={int(time.time())}"
    request = Request(
        url,
        headers={"User-Agent": "Bot.python-auto-update", "Cache-Control": "no-cache"},
    )
    try:
        with urlopen(request, timeout=15) as response:
            return response.read().decode("utf-8")
    except (HTTPError, URLError, OSError) as exc:
        print(f"No se pudo comprobar si hay actualizaciones: {exc}")
        return None


def check_and_update(verbose: bool = True) -> bool:
    """Escribe la versión de GitHub si es distinta. True si hay que reiniciar."""
    global LAST_UPDATE_CHECK
    LAST_UPDATE_CHECK = time.time()
    source = fetch_latest_source()
    if source is None:
        return False

    try:
        compile(source, str(SELF_PATH), "exec")
    except SyntaxError as exc:
        print(f"La versión de GitHub no compila, se ignora: {exc}")
        return False
    if "def main(" not in source:
        print("Lo descargado no parece este bot, se ignora.")
        return False

    current = SELF_PATH.read_text(encoding="utf-8")
    if source == current:
        if verbose:
            print("No hay actualizaciones.")
        return False

    temporary = SELF_PATH.with_name(SELF_PATH.name + ".new")
    temporary.write_text(source, encoding="utf-8")
    os.replace(temporary, SELF_PATH)
    print("Actualización descargada desde GitHub.")
    return True


def restart_with_new_version() -> None:
    """Reemplaza este proceso por el bot.py recién descargado."""
    print("Reiniciando con la versión nueva…")
    sys.stdout.flush()
    sys.stderr.flush()
    os.execv(sys.executable, [sys.executable, str(SELF_PATH), *sys.argv[1:]])


async def auto_update_loop() -> None:
    """Comprueba GitHub cada UPDATE_INTERVAL_SECONDS."""
    while True:
        await asyncio.sleep(max(1, next_check_in()))
        if check_and_update(verbose=False):
            restart_with_new_version()


async def on_update_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Instala la versión nueva al tocar el botón de /version."""
    query = update.callback_query
    if query is None:
        return
    message = update.effective_message
    await query.answer("⬆️ Comprobando GitHub…")
    try:
        changed = await asyncio.to_thread(check_and_update, False)
    except Exception as exc:  # aviso claro si algo revienta
        await message.reply_text(f"⚠️ No pude actualizar: {exc}")
        return
    if not changed:
        await message.reply_text(
            "ℹ️ No hay nada que instalar: ya estás en la última versión "
            f"(v{VERSION}).\n⏳ Próximo auto-update en "
            f"{human_seconds(next_check_in())}."
        )
        return
    await message.reply_text("✅ Versión nueva descargada. Reiniciando el bot…")
    await asyncio.sleep(1)
    restart_with_new_version()


async def on_startup(application: Application) -> None:
    """Publica los comandos, carga el estado y arranca las tareas de fondo."""
    load_data()
    await register_commands(application)
    application.create_task(auto_update_loop())
    application.create_task(maintenance_loop(application))


async def on_shutdown(application: Application) -> None:
    """Cierra /ttplay, /vincular y /credenciales (y sus medios) al apagar."""
    global _TTPLAY_MANAGER, _VINCULAR_MANAGER, _CREDENCIALES_MANAGER
    manager, _TTPLAY_MANAGER = _TTPLAY_MANAGER, None
    linker, _VINCULAR_MANAGER = _VINCULAR_MANAGER, None
    credentials, _CREDENCIALES_MANAGER = _CREDENCIALES_MANAGER, None
    if manager is not None:
        try:
            await manager.shutdown()
        except Exception as exc:
            print(f"No pude limpiar /ttplay al apagar: {exc}")
    if linker is not None:
        try:
            await linker.close()
        except Exception as exc:
            print(f"No pude limpiar /vincular al apagar: {exc}")
    if credentials is not None:
        try:
            await credentials.close()
        except Exception as exc:
            print(f"No pude limpiar /credenciales al apagar: {exc}")


async def register_commands(application: Application) -> None:
    """Publica el menú de comandos en Telegram (se ejecuta al arrancar)."""
    try:
        # Telegram corta en 100 comandos: mando los primeros y el resto vive en /menu.
        listed = [item for item in COMMANDS if item[0] not in NATIVE_MENU_SKIP]
        await application.bot.set_my_commands(
            [
                BotCommand(command, description)
                for command, _, description in listed[:NATIVE_MENU_LIMIT]
            ]
        )
        print("Comandos registrados en el menú de Telegram.")
    except TelegramError as exc:
        print(f"No se pudieron registrar los comandos en el menú: {exc}")


# --------------------------------------------------------------------------
# Antilink: moderación de enlaces en los grupos
# --------------------------------------------------------------------------
ANTILINK_WARN_LIMIT = 3
ANTILINK_ACTIONS = {
    "delete": "🗑 Solo borrar",
    "warn": "⚠️ Advertir",
    "kick": "👢 Expulsar",
}
ANTILINK_ALIASES = {
    "delete": "delete",
    "borrar": "delete",
    "eliminar": "delete",
    "del": "delete",
    "borra": "delete",
    "warn": "warn",
    "advertir": "warn",
    "aviso": "warn",
    "avisar": "warn",
    "warning": "warn",
    "kick": "kick",
    "expulsar": "kick",
    "patada": "kick",
    "ban": "kick",
    "banear": "kick",
}
# Extensiones de archivo que no deben confundirse con dominios (bot.py, foto.jpg…)
ANTILINK_FILE_SUFFIXES = {
    "py", "js", "ts", "json", "txt", "md", "png", "jpg", "jpeg", "gif",
    "webp", "mp3", "mp4", "pdf", "zip", "rar", "exe", "apk", "csv", "html", "css",
}
ANTILINK_RE = re.compile(
    r"(?:https?://|www\.|t\.me/|telegram\.me/|tg://)"
    r"|\b[\w-]+(?:\.[\w-]+)*\.([a-z]{2,24})\b",
    re.IGNORECASE,
)

_ADMIN_CACHE: dict[tuple[str, int], tuple[float, bool]] = {}
_ADMIN_CACHE_SECONDS = 180
_KEEP_ALIVE: set = set()
_ANTILINK_NOTICED: set[str] = set()


def looks_like_link(text: str, entities=()) -> bool:
    """True si el texto (o sus entidades) trae un enlace."""
    for entity in entities or ():
        if getattr(entity, "type", "") in ("url", "text_link"):
            return True
    for match in ANTILINK_RE.finditer(text or ""):
        suffix = match.group(1)
        if suffix is None or suffix.lower() not in ANTILINK_FILE_SUFFIXES:
            return True
    return False


def antilink_config(chat_id: object) -> dict:
    """Configuración del antilink de un grupo (la crea si no existe)."""
    config = _DATA["antilink"].get(str(chat_id))
    if not isinstance(config, dict):
        config = {}
        _DATA["antilink"][str(chat_id)] = config
    config.setdefault("on", False)
    config.setdefault("action", "warn")
    config.setdefault("warns", {})
    return config


def antilink_saved() -> None:
    global _DATA_DIRTY
    _DATA_DIRTY = True
    save_data()


def delete_later(message, seconds: float) -> None:
    """Borra un mensaje del bot un rato después, sin bloquear el handler."""
    async def worker() -> None:
        await asyncio.sleep(seconds)
        try:
            await message.delete()
        except TelegramError:
            pass

    task = asyncio.create_task(worker())
    _KEEP_ALIVE.add(task)
    task.add_done_callback(_KEEP_ALIVE.discard)


async def is_chat_admin(
    context: ContextTypes.DEFAULT_TYPE, chat_id: object, user_id: int, fresh: bool = False
) -> bool:
    """Mira si un usuario es administrador del grupo (con caché corta)."""
    key = (str(chat_id), int(user_id))
    now = time.time()
    cached = _ADMIN_CACHE.get(key)
    if cached and not fresh and cached[0] > now:
        return cached[1]
    try:
        member = await context.bot.get_chat_member(chat_id, user_id)
    except TelegramError:
        return False
    is_admin = member.status in ("administrator", "creator", "owner")
    _ADMIN_CACHE[key] = (now + _ADMIN_CACHE_SECONDS, is_admin)
    return is_admin


def antilink_text(chat_title: str, config: dict) -> str:
    action = config.get("action", "warn")
    total_warns = sum(int(value) for value in (config.get("warns") or {}).values())
    lines = [
        "🛡 ANTILINK",
        f"Grupo: {chat_title}",
        f"Estado: {'✅ activado' if config.get('on') else '⛔️ desactivado'}",
        f"Acción: {ANTILINK_ACTIONS.get(action, action)}",
        f"Avisos puestos: {total_warns}",
        "",
        "Qué hace con cada enlace:",
        "🗑 Solo borrar — elimina el mensaje y ya.",
        "⚠️ Advertir — borra y avisa; al aviso "
        f"{ANTILINK_WARN_LIMIT} expulsa del grupo.",
        "👢 Expulsar — borra el mensaje y saca al usuario del grupo.",
        "",
        "Los administradores nunca se ven afectados.",
        "Uso: /antilink on · /antilink off · /antilink accion advertir",
        "Para quitar avisos: /antilink perdonar (respondiendo a la persona) o /antilink perdonar @usuario.",
        "Necesito ser administrador con permiso para borrar mensajes y banear.",
    ]
    return truncate("\n".join(lines))


def antilink_keyboard(config: dict) -> InlineKeyboardMarkup:
    action = config.get("action", "warn")
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton("🟢 Activar" if not config.get("on") else "🟢 Activado", callback_data="al:on"),
            InlineKeyboardButton("🔴 Desactivar", callback_data="al:off"),
        ]
    ]
    row: list[InlineKeyboardButton] = []
    for key, label in ANTILINK_ACTIONS.items():
        mark = "✅ " if key == action else ""
        row.append(InlineKeyboardButton(f"{mark}{label}", callback_data=f"al:a:{key}"))
    rows.append(row)
    return InlineKeyboardMarkup(rows)


async def cmd_antilink(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Configura el antilink del grupo (solo administradores)."""
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if message is None or chat is None or user is None:
        return
    if chat.type not in ("group", "supergroup"):
        raise CommandError("El antilink solo funciona dentro de un grupo.")
    if not await is_chat_admin(context, chat.id, user.id, fresh=True):
        raise CommandError("Solo un administrador del grupo puede configurar el antilink.")

    config = antilink_config(chat.id)
    args = [part for part in (context.args or []) if part.strip()]
    sub = fold(args[0]) if args else ""
    title = chat.title or "este grupo"

    if sub in ("on", "activar", "encender", "si"):
        config["on"] = True
        antilink_saved()
        await message.reply_text(
            "🛡 Antilink ACTIVADO.\n"
            f"Acción actual: {ANTILINK_ACTIONS.get(config.get('action'), config.get('action'))}.\n"
            "Cualquier enlace de alguien que no sea administrador se frena.",
            reply_markup=antilink_keyboard(config),
        )
        return

    if sub in ("off", "desactivar", "apagar", "no"):
        config["on"] = False
        antilink_saved()
        await message.reply_text(
            "⛔️ Antilink desactivado. Los enlaces vuelven a pasar sin problema.",
            reply_markup=antilink_keyboard(config),
        )
        return

    if sub in ("accion", "modo", "opcion"):
        if len(args) < 2:
            raise CommandError("Uso: /antilink accion eliminar | advertir | kick")
        alias = fold(args[1])
        action = ANTILINK_ALIASES.get(alias)
        if action is None:
            raise CommandError(
                "Esa acción no existe. Elige eliminar (solo borrar), advertir o kick (expulsar)."
            )
        config["action"] = action
        config["on"] = True
        antilink_saved()
        await message.reply_text(
            f"✅ Antilink activo con la acción: {ANTILINK_ACTIONS[action]}.",
            reply_markup=antilink_keyboard(config),
        )
        return

    if sub in ("perdonar", "perdon", "reset"):
        await antilink_forgive(update, context, chat, config, args[1:])
        return

    if sub and sub not in ("estado", "panel", "ver") and sub in ANTILINK_ALIASES:
        config["action"] = ANTILINK_ALIASES[sub]
        config["on"] = True
        antilink_saved()
        await message.reply_text(
            f"✅ Antilink activo con la acción: {ANTILINK_ACTIONS[config['action']]}.",
            reply_markup=antilink_keyboard(config),
        )
        return

    if sub and sub not in ("estado", "panel", "ver"):
        raise CommandError(
            "Uso: /antilink [on|off] · /antilink accion eliminar|advertir|kick · "
            "/antilink perdonar @usuario"
        )

    await message.reply_text(antilink_text(title, config), reply_markup=antilink_keyboard(config))


async def antilink_forgive(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    chat,
    config: dict,
    args: list[str],
) -> None:
    """Quita los avisos de antilink a una persona."""
    message = update.effective_message
    target = None
    replied = message.reply_to_message if message is not None else None
    if replied is not None and replied.from_user is not None:
        target = replied.from_user
    elif args:
        who = args[0].lstrip("@")
        try:
            member = await context.bot.get_chat_member(
                chat.id, int(who) if who.isdigit() else f"@{who}"
            )
            target = member.user
        except (TelegramError, ValueError):
            raise CommandError(
                "No encontré a esa persona en el grupo. Responde a un mensaje suyo o pasa su @usuario."
            )
    if target is None:
        raise CommandError("Responde a un mensaje de esa persona o escribe /antilink perdonar @usuario.")
    warns = config.setdefault("warns", {})
    if warns.pop(str(target.id), None) is None:
        await message.reply_text(f"ℹ️ {target.first_name or 'Ese usuario'} no tiene avisos de antilink.")
        return
    antilink_saved()
    await message.reply_text(
        f"✅ Avisos de antilink borrados para {target.first_name or 'ese usuario'}."
    )


async def antilink_guard(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Borra, avisa o expulsa cuando alguien manda un enlace al grupo."""
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if message is None or chat is None or user is None:
        return
    if chat.type not in ("group", "supergroup") or user.is_bot:
        return
    if getattr(message, "sender_chat", None) is not None:
        return
    stored = _DATA["antilink"].get(str(chat.id))
    if not isinstance(stored, dict) or not stored.get("on"):
        return
    entities = list(message.entities or []) + list(message.caption_entities or [])
    if not looks_like_link(message.text or message.caption or "", entities):
        return
    if await is_chat_admin(context, chat.id, user.id):
        return

    config = antilink_config(chat.id)
    try:
        await message.delete()
    except TelegramError as exc:
        print(f"Antilink: no pude borrar un mensaje en {chat.id}: {exc}")
        if str(chat.id) not in _ANTILINK_NOTICED:
            _ANTILINK_NOTICED.add(str(chat.id))
            try:
                note = await context.bot.send_message(
                    chat.id,
                    "⚠️ El antilink está activo pero no puedo borrar mensajes. "
                    "Hazme administrador con permiso para borrar y banear.",
                )
                delete_later(note, 30)
            except TelegramError:
                pass
        return

    name = user.first_name or "usuario"
    action = config.get("action", "warn")

    if action == "delete":
        return

    if action == "warn":
        warns = config.setdefault("warns", {})
        count = int(warns.get(str(user.id), 0)) + 1
        if count >= ANTILINK_WARN_LIMIT:
            await antilink_kick(context, chat, user, config)
            return
        warns[str(user.id)] = count
        antilink_saved()
        try:
            note = await context.bot.send_message(
                chat.id,
                f"⚠️ {name}, los enlaces no están permitidos aquí.\n"
                f"Aviso {count}/{ANTILINK_WARN_LIMIT}: al siguiente te saco del grupo.",
            )
            delete_later(note, 20)
        except TelegramError as exc:
            print(f"Antilink: no pude avisar en {chat.id}: {exc}")
        return

    await antilink_kick(context, chat, user, config)


async def antilink_kick(context: ContextTypes.DEFAULT_TYPE, chat, user, config: dict) -> None:
    """Expulsa a alguien del grupo (y borra sus avisos)."""
    config.setdefault("warns", {}).pop(str(user.id), None)
    antilink_saved()
    name = user.first_name or "Usuario"
    try:
        await context.bot.ban_chat_member(chat.id, user.id, revoke_messages=False)
        # Se levanta el veto enseguida: así puede volver si lo invitan.
        await context.bot.unban_chat_member(chat.id, user.id, only_if_banned=True)
    except TelegramError as exc:
        print(f"Antilink: no pude expulsar a {user.id} de {chat.id}: {exc}")
        try:
            note = await context.bot.send_message(
                chat.id,
                "⚠️ No pude expulsar a esa persona. Revisa que yo sea administrador "
                "con permiso para banear.",
            )
            delete_later(note, 30)
        except TelegramError:
            pass
        return
    try:
        note = await context.bot.send_message(
            chat.id, f"👢 {name} fuera del grupo: los enlaces no están permitidos."
        )
        delete_later(note, 30)
    except TelegramError as exc:
        print(f"Antilink: no pude avisar de la expulsión en {chat.id}: {exc}")


async def on_antilink_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Botones del panel de /antilink."""
    query = update.callback_query
    if query is None:
        return
    chat = update.effective_chat
    user = update.effective_user
    if chat is None or user is None:
        await query.answer()
        return
    if chat.type not in ("group", "supergroup"):
        await query.answer("Esto solo funciona en grupos.", show_alert=True)
        return
    if not await is_chat_admin(context, chat.id, user.id, fresh=True):
        await query.answer("Solo un administrador puede cambiar el antilink.", show_alert=True)
        return

    config = antilink_config(chat.id)
    data = query.data or ""
    if data == "al:on":
        config["on"] = True
    elif data == "al:off":
        config["on"] = False
    elif data.startswith("al:a:"):
        action = data[len("al:a:") :]
        if action not in ANTILINK_ACTIONS:
            await query.answer("Esa opción no existe.", show_alert=True)
            return
        config["action"] = action
        config["on"] = True
    else:
        await query.answer()
        return

    antilink_saved()
    await query.answer("Guardado ✅")
    try:
        await query.edit_message_text(
            antilink_text(chat.title or "este grupo", config), reply_markup=antilink_keyboard(config)
        )
    except TelegramError as exc:
        print(f"Antilink: no pude editar el panel en {chat.id}: {exc}")


# --------------------------------------------------------------------------
# HumanizeAI: reescribe un texto para que no parezca escrito por una IA
# --------------------------------------------------------------------------
HUMANIZE_ENDPOINT = "https://www.humanizeai.pro/api/process"
HUMANIZE_MAX_CHARS = 4000
HUMANIZE_TONES = {
    "estandar": "standard",
    "estándar": "standard",
    "simple": "simple",
    "fluido": "flowing",
    "informal": "informal",
    "formal": "formal",
    "academico": "academic",
    "académico": "academic",
    "expandir": "expand",
    "acortar": "shorten",
    "libre": "free",
}


def _humanize_blocking(text: str, style: str) -> str:
    """Pide a HumanizeAI que reescriba el texto; devuelve solo el resultado."""
    payload = {
        "test_allultra": None,
        "text": text,
        "trialNumber": 0,
        "alg": 0,
        "sessionId": uuid.uuid4().hex[:26],
        "keywords": [],
        "style": style,
        "isLogged": False,
        "ultra": False,
        "mode": "balanced",
        "isSample": False,
        "visibleWords": 200,
    }
    headers = {
        "Origin": "https://www.humanizeai.pro",
        "Referer": "https://www.humanizeai.pro/",
    }
    last = ""
    for attempt in range(3):
        try:
            status, body, _ = _fetch_url(
                HUMANIZE_ENDPOINT,
                "application/json",
                60,
                method="POST",
                payload=payload,
                extra_headers=headers,
            )
        except (URLError, TimeoutError, OSError) as exc:
            last = str(exc)
            time.sleep(1.5 * (attempt + 1))
            continue
        if status == 200:
            try:
                data = json.loads(body.decode("utf-8", "replace"))
            except ValueError:
                raise CommandError("HumanizeAI devolvió algo que no es JSON.")
            results = data.get("result") if isinstance(data, dict) else None
            if isinstance(results, list) and results:
                last_item = results[-1] if isinstance(results[-1], dict) else {}
                out = str(last_item.get("text") or "").strip()
                if out:
                    return out
            raise CommandError("HumanizeAI no devolvió ningún texto.")
        if status == 429 or status >= 500:
            last = f"HTTP {status}"
            time.sleep(1.5 * (attempt + 1))
            continue
        raise CommandError(f"HumanizeAI rechazó el texto (HTTP {status}).")
    raise CommandError(f"HumanizeAI no respondió bien ({last or 'sin respuesta'}).")


async def cmd_humanizar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    raw = require_args(
        context,
        "/humanizar [estilo] <texto>   ej. /humanizar informal Hola, necesito un favor",
    )
    parts = raw.split(maxsplit=1)
    style = "standard"
    text = raw
    if len(parts) > 1 and parts[0].lower() in HUMANIZE_TONES:
        style = HUMANIZE_TONES[parts[0].lower()]
        text = parts[1]
    text = text.strip()
    if not text:
        raise CommandError("Escríbeme el texto que quieres humanizar.")
    if len(text) > HUMANIZE_MAX_CHARS:
        raise CommandError(
            f"El texto es muy largo ({len(text)} caracteres). "
            f"Mándame como máximo {HUMANIZE_MAX_CHARS}."
        )
    check_provider("humanizeai")
    try:
        result = await asyncio.to_thread(_humanize_blocking, text, style)
    except CommandError as exc:
        provider_fail("humanizeai", "HumanizeAI", exc)
        raise
    provider_ok("humanizeai", "HumanizeAI")
    await update.effective_message.reply_text(
        truncate(f"✍️ Texto humanizado:\n\n{result}"),
        link_preview_options=LinkPreviewOptions(is_disabled=True),
    )


# --------------------------------------------------------------------------
# TeraBox: resuelve enlaces de archivo compartido y descarga el archivo
# --------------------------------------------------------------------------
TERABOX_HOSTS = (
    "terabox.com",
    "terabox.app",
    "teraboxshare.com",
    "1024terabox.com",
    "1024tera.com",
    "4funbox.com",
    "mirrobox.com",
    "nephobox.com",
    "freeterabox.com",
    "tibabox.com",
    "momerybox.com",
    "teraboxlink.com",
)
TERABOX_API_HOSTS = ("https://www.terabox.com", "https://terabox.com")
TERABOX_HMAC_KEY = "B8ec!4caf34ef7!!7c66767d!9ffd3fb"
TERABOX_CUID = "1000000000000001"
TERABOX_MAX_FILES = 300
TERABOX_LISTED = 15  # cuántos archivos enumero cuando el enlace es una carpeta


def _tb_size(value: object) -> str:
    """Bytes a algo legible (1.4 GB)."""
    try:
        size = float(value or 0)
    except (TypeError, ValueError):
        return "?"
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024:
            return f"{size:.0f} {unit}" if unit in ("B", "KB") else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def terabox_share(link: str) -> dict:
    """Saca el código (y la contraseña, si la lleva) del enlace de TeraBox."""
    value = (link or "").strip()
    if not value:
        raise CommandError("Mándame un enlace de TeraBox.")
    if not re.match(r"^https?://", value, re.I):
        if value.startswith("/"):
            value = "https://www.terabox.com" + value
        elif value.startswith("s/"):
            value = "https://www.terabox.com/" + value
        else:
            value = "https://www.terabox.com/s/" + value
    parsed = urlsplit(value)
    host = (parsed.netloc or "").lower()
    if not any(name in host for name in TERABOX_HOSTS):
        raise CommandError("Ese enlace no parece de TeraBox (terabox.com/s/…).")
    query = parse_qs(parsed.query)
    found = re.search(r"/s/([^/?#]+)", parsed.path)
    code = found.group(1) if found else ""
    if not code:
        code = (query.get("surl") or query.get("shorturl") or [""])[0]
    if not code:
        raise CommandError("No encontré el código del enlace de TeraBox.")
    code = unquote(code).strip()
    if not code:
        raise CommandError("No encontré el código del enlace de TeraBox.")
    if not code.startswith("1"):
        code = "1" + code
    password = (query.get("pwd") or query.get("password") or [""])[0]
    return {"code": code, "pwd": unquote(password).strip()}


def _tb_extract_json(page: str, marker: str) -> dict | None:
    """Saca el objeto JSON que va justo después de un marcador del HTML."""
    position = page.find(marker)
    if position < 0:
        return None
    start = page.find("{", position + len(marker))
    if start < 0:
        return None
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(page)):
        char = page[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(page[start : index + 1])
                except ValueError:
                    return None
    return None


def _tb_js_token(page: str) -> str:
    """Token anti-bot que la página esconde en un eval(decodeURIComponent(…))."""
    encoded = re.search(r"eval\(decodeURIComponent\(`([^`]+)`\)\)", page)
    if encoded:
        try:
            decoded = unquote(encoded.group(1))
        except Exception:
            decoded = ""
        token = re.search(r'fn\("([^"]+)"\)', decoded or "")
        if token:
            return token.group(1)
    direct = re.search(r"window\.jsToken\s*=\s*['\"]([^'\"]+)", page)
    return direct.group(1) if direct else ""


def _tb_http(url: str, method: str = "GET", form: dict | None = None, referer: str = "") -> dict:
    """GET/POST a la API de TeraBox devolviendo el JSON ya parseado."""
    data = None
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-US,en;q=0.9",
    }
    if form is not None:
        data = urlencode(form).encode("utf-8")
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    if referer:
        headers["Referer"] = referer
    request = Request(url, data=data, method=method, headers=headers)
    try:
        with urlopen(request, timeout=40) as response:
            raw = response.read().decode("utf-8", "replace")
    except HTTPError as exc:
        try:
            raw = exc.read().decode("utf-8", "replace")
        finally:
            exc.close()
    except (URLError, TimeoutError, OSError) as exc:
        raise CommandError(f"No pude hablar con TeraBox: {exc}")
    try:
        parsed = json.loads(raw)
    except ValueError:
        raise CommandError("TeraBox devolvió una página en vez de datos (¿enlace roto?).")
    if not isinstance(parsed, dict):
        raise CommandError("TeraBox devolvió una respuesta rara.")
    return parsed


def _tb_error(data: dict, label: str) -> str:
    """Traduce el errno de TeraBox a algo que se entienda."""
    code = data.get("errno", data.get("error_code"))
    message = str(
        data.get("errmsg") or data.get("show_msg") or data.get("message") or ""
    ).strip()
    if code in (-3, 400210):
        return "Ese enlace de TeraBox caducó o ya no está disponible."
    if code == -9:
        return "Ese enlace de TeraBox pide contraseña: pásamela con ?pwd=…"
    if code in (105, 460030):
        return "El código de ese enlace de TeraBox no es válido."
    text = f"TeraBox respondió con un error ({label}"
    text += f" {code})" if code is not None else ")"
    return text + (f": {message}" if message else ".")


def _tb_url(path: str, params: dict) -> str:
    clean = {key: value for key, value in params.items() if value not in (None, "")}
    return f"{TERABOX_API_HOSTS[0]}{path}?{urlencode(clean)}"


def _tb_meta(data: dict) -> dict:
    share_id = data.get("shareid") or data.get("shareId")
    uk = data.get("uk")
    if not share_id or not uk:
        raise CommandError("TeraBox no devolvió el identificador del enlace.")
    try:
        kind = int(data.get("type") or 0)
    except (TypeError, ValueError):
        kind = 0
    return {
        "shareid": str(share_id),
        "uk": str(uk),
        "sign": data.get("sign") or "",
        "timestamp": data.get("timestamp") or 0,
        "randsk": data.get("randsk") or data.get("sekey") or "",
        "list": data.get("list") if isinstance(data.get("list"), list) else [],
        "type": kind,
    }


def _tb_hmac(text: str) -> str:
    return hmac.new(TERABOX_HMAC_KEY.encode(), text.encode(), hashlib.sha1).hexdigest()


def _tb_list(meta: dict, fid: str = "") -> list:
    """Lista el contenido del enlace (o de una carpeta concreta)."""
    stamp = int(time.time())
    params = {
        "shareid": meta["shareid"],
        "uk": meta["uk"],
        "page": "1",
        "needsublist": "1",
        "sign": _tb_hmac(f"{meta['shareid']}_{meta['uk']}_{TERABOX_CUID}_{stamp}"),
        "timestamp": str(stamp),
        "share_type": str(meta["type"]),
    }
    if fid:
        params["fid"] = str(fid)
    else:
        params["root"] = "1"
    sekey = unquote(meta["randsk"]) if meta["randsk"] else ""
    if sekey:
        params["sekey"] = sekey
    data = _tb_http(_tb_url("/api/list", params))
    if data.get("errno") != 0:
        raise CommandError(_tb_error(data, "lista"))
    return [item for item in (data.get("list") or []) if isinstance(item, dict)]



def _tb_page(share: dict) -> dict:
    """Lee la página del enlace: de ahí salen shareid, uk, sign y jsToken."""
    url = f"https://www.terabox.com/s/{quote(share['code'])}"
    request = Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            "Upgrade-Insecure-Requests": "1",
        },
    )
    try:
        with urlopen(request, timeout=40) as response:
            page = response.read().decode("utf-8", "replace")
            final_url = response.geturl() or url
    except HTTPError as exc:
        exc.close()
        raise CommandError(f"TeraBox respondió HTTP {exc.code} en la página del enlace.")
    except (URLError, TimeoutError, OSError) as exc:
        raise CommandError(f"No pude abrir el enlace de TeraBox: {exc}")
    state = _tb_extract_json(page, "window.__INITIAL_STATE__")
    share_state = ((state or {}).get("pinia") or {}).get("share") or {}
    info = share_state.get("shareInfo") or {}
    if not info:
        raise CommandError("Ese enlace de TeraBox no tiene ningún archivo visible.")
    if info.get("errno") not in (None, 0):
        raise CommandError(_tb_error(info, "página"))
    items = share_state.get("shareFiles") or []
    if not items and info.get("fileInfo"):
        items = [info["fileInfo"]]
    return {
        "info": info,
        "items": [item for item in items if isinstance(item, dict)],
        "jsToken": _tb_js_token(page),
        "pageUrl": final_url,
    }


def _tb_shorturl(share: dict, js_token: str = "", page_url: str = "") -> dict:
    """Pide los datos del enlace a la API (con contraseña si hace falta)."""
    params = {
        "app_id": "250528",
        "web": "1",
        "channel": "dubox",
        "clienttype": "0",
        "shorturl": share["code"],
        "root": "1",
    }
    if js_token:
        params["jsToken"] = js_token
    data = _tb_http(_tb_url("/api/shorturlinfo", params), referer=page_url)
    if data.get("errno") == -9 and share["pwd"]:
        verified = _tb_verify(share, data)
        if verified:
            return verified
    if data.get("errno") != 0:
        raise CommandError(_tb_error(data, "enlace"))
    return data


def _tb_verify(share: dict, partial: dict) -> dict | None:
    """Manda la contraseña del enlace y vuelve a pedir los datos."""
    share_id = partial.get("shareid") or partial.get("shareId")
    uk = partial.get("uk")
    if not share_id or not uk:
        return None
    answer = _tb_http(
        _tb_url("/share/verify", {"shareid": share_id, "uk": uk}),
        method="POST",
        form={"pwd": share["pwd"], "vcode": "", "vcode_str": ""},
    )
    if answer.get("errno") != 0:
        return None
    again = _tb_http(
        _tb_url(
            "/api/shorturlinfo",
            {
                "app_id": "250528",
                "web": "1",
                "channel": "dubox",
                "clienttype": "0",
                "shareid": share_id,
                "uk": uk,
                "spd": share["pwd"],
                "root": "1",
                "type": "0",
            },
        )
    )
    return again if again.get("errno") == 0 else None


def _tb_pick_dlink(data: dict) -> str:
    direct = data.get("dlink")
    if isinstance(direct, str) and direct:
        return direct
    if isinstance(direct, list) and direct:
        return str(direct[0])
    for item in data.get("list") or []:
        if isinstance(item, dict) and item.get("dlink"):
            return str(item["dlink"])
    return ""


def _tb_dlink(meta: dict, file: dict, js_token: str = "", page_url: str = "") -> str:
    """Pide a TeraBox el enlace directo de descarga de un archivo."""
    sign = meta["sign"]
    stamp = meta["timestamp"]
    if sign and stamp:
        params = {
            "app_id": "250528",
            "web": "1",
            "channel": "dubox",
            "clienttype": "0",
            "scene": "purchased_list",
            "shareid": meta["shareid"],
            "sign": sign,
            "timestamp": str(stamp),
        }
        if js_token:
            params["jsToken"] = js_token
        form = {
            "product": "share",
            "nozip": "0",
            "fid_list": json.dumps([int(float(file["fid"]))]),
            "uk": meta["uk"],
            "primaryid": meta["shareid"],
        }
        data = _tb_http(
            _tb_url("/share/download", params), method="POST", form=form, referer=page_url
        )
        if data.get("errno") == 0:
            found = _tb_pick_dlink(data)
            if found:
                return found
    sekey = unquote(meta["randsk"]) if meta["randsk"] else ""
    legacy = _tb_http(
        _tb_url(
            "/api/sharedownload",
            {
                "app_id": "250528",
                "web": "1",
                "channel": "dubox",
                "clienttype": "0",
                "jsToken": js_token,
                "shareid": meta["shareid"],
                "uk": meta["uk"],
                "sign": meta["sign"],
                "timestamp": str(meta["timestamp"]),
                "fid_list": json.dumps([int(float(file["fid"]))]),
                "primaryid": meta["shareid"],
                "product": "share",
                "nozip": "0",
                "type": "download",
                "extra": json.dumps({"sekey": sekey}),
            },
        )
    )
    if legacy.get("errno") == 0:
        found = _tb_pick_dlink(legacy)
        if found:
            return found
    raise CommandError(_tb_error(legacy or {}, "descarga"))


def _tb_resolve(link: str) -> dict:
    """Devuelve los datos del enlace y la lista de archivos que contiene."""
    share = terabox_share(link)
    page: dict = {"info": {}, "items": [], "jsToken": "", "pageUrl": ""}
    try:
        page = _tb_page(share)
    except CommandError:
        # Un enlace roto no siempre trae datos en la página: pregunta a la API,
        # que sí sabe decir si el código no existe o si caducó.
        pass
    try:
        data = _tb_shorturl(share, page["jsToken"], page["pageUrl"])
    except CommandError:
        if not page["items"]:
            raise
        data = {
            "shareid": page["info"].get("shareid") or page["info"].get("shareId"),
            "uk": page["info"].get("uk"),
            "sign": page["info"].get("sign"),
            "timestamp": page["info"].get("timestamp"),
            "randsk": page["info"].get("randsk") or page["info"].get("sekey"),
            "list": page["items"],
            "type": page["info"].get("type"),
        }
    meta = _tb_meta(data)
    items = meta["list"] or page["items"]
    if not items:
        items = _tb_list(meta)
    files: list = []
    seen: set = set()
    for item in items:
        name = str(
            item.get("server_filename") or item.get("filename") or item.get("name") or ""
        ).strip()
        fid = item.get("fs_id", item.get("fid", item.get("id")))
        if fid in (None, ""):
            continue
        if int(item.get("isdir") or 0) == 1:
            seen.add(str(fid))
            for child in _tb_folder(meta, str(fid)):
                if len(files) >= TERABOX_MAX_FILES:
                    break
                files.append(child)
        else:
            files.append(
                {"name": name or f"archivo-{fid}", "size": item.get("size") or 0, "fid": str(fid)}
            )
    if not files:
        raise CommandError("Ese enlace de TeraBox no tiene archivos que pueda descargar.")
    return {
        "meta": meta,
        "files": files,
        "jsToken": page["jsToken"],
        "pageUrl": page["pageUrl"],
    }


def _tb_folder(meta: dict, fid: str, depth: int = 0) -> list:
    """Archivos dentro de una carpeta del enlace, entrando en subcarpetas."""
    if depth > 12:
        return []
    found: list = []
    for item in _tb_list(meta, fid):
        name = str(
            item.get("server_filename") or item.get("filename") or item.get("name") or ""
        ).strip()
        item_fid = item.get("fs_id", item.get("fid", item.get("id")))
        if item_fid in (None, ""):
            continue
        if int(item.get("isdir") or 0) == 1:
            found.extend(_tb_folder(meta, str(item_fid), depth + 1))
        else:
            found.append(
                {
                    "name": name or f"archivo-{item_fid}",
                    "size": item.get("size") or 0,
                    "fid": str(item_fid),
                }
            )
        if len(found) >= TERABOX_MAX_FILES:
            break
    return found


async def cmd_terabox(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    raw = require_args(
        context,
        "/terabox <enlace> [número]   ej. /terabox https://www.terabox.com/s/1abcDEF 2",
    )
    parts = raw.split()
    link = parts[0]
    number = 0
    if len(parts) > 1:
        try:
            number = int(parts[1])
        except ValueError:
            number = 0
    if not terabox_share(link):
        raise CommandError("Mándame el enlace completo de TeraBox.")
    message = update.effective_message
    try:
        info = await asyncio.to_thread(_tb_resolve, link)
    except (URLError, TimeoutError, OSError) as exc:
        raise CommandError(f"No pude abrir TeraBox: {exc}")
    files = info["files"]
    if len(files) > 1 and not number:
        lines = [f"📂 Ese enlace tiene {len(files)} archivos:"]
        for position, item in enumerate(files[:TERABOX_LISTED], start=1):
            lines.append(f"{position}. {item['name'][:70]} · {_tb_size(item['size'])}")
        if len(files) > TERABOX_LISTED:
            lines.append(f"… y {len(files) - TERABOX_LISTED} más")
        lines.append(
            "\nElige uno: /terabox " + link + " <número>"
        )
        await message.reply_text(
            truncate("\n".join(lines)),
            link_preview_options=LinkPreviewOptions(is_disabled=True),
        )
        return
    if number < 0 or number > len(files):
        raise CommandError(f"Ese enlace solo tiene {len(files)} archivo(s).")
    chosen = files[(number or 1) - 1]
    name = chosen["name"]
    caption = truncate(f"📦 {name}\n📏 {_tb_size(chosen['size'])}", 1000)
    kind = mediafire_kind("", name)
    async with download_task(update, f"TeraBox · {name[:60]}") as job:
        job.stage = "Pidiendo el enlace a TeraBox"
        direct = await asyncio.to_thread(
            _tb_dlink, info["meta"], chosen, info["jsToken"], info["pageUrl"]
        )
        if not direct:
            raise CommandError("TeraBox no quiso darme el enlace de descarga de ese archivo.")
        job.stage = "Descargando el archivo de TeraBox"
        ok = await send_media_safely(
            message, kind, direct, name, caption, _dl_stopped(job), job.track
        )
        if not ok:
            raise CommandError(
                "No pude descargar o enviar ese archivo (¿pasa de 45 MB?). "
                f"Enlace directo:\n{direct}"
            )


# --------------------------------------------------------------------------
# Oploverz: buscador de anime con enlaces de descarga comprobados
# --------------------------------------------------------------------------
OPLOVERZ_API = "https://backapi.oploverz.ac"
OPLOVERZ_SITE = "https://oploverz.diy"
OPLOVERZ_RESULTS = 5
OPLOVERZ_EPISODES = 3
OPLOVERZ_LINKS_PER_EPISODE = 4
OPLOVERZ_LINKS_ONE_EPISODE = 6
OPLOVERZ_PROBE_TIMEOUT = 8
OPLOVERZ_PROBE_CACHE_TTL = 900
OPLOVERZ_HOST_NAMES = {
    "GD": "Acefile",
    "AKIRA": "Akirabox",
    "FILEDON": "Filedon",
    "BUZZ": "Buzzheavier",
    "GDRIVE": "Google Drive",
    "PIXELDRAIN": "PixelDrain",
    "MEGA": "MEGA",
    "GOFILE": "GoFile",
}
OPLOVERZ_DOMAINS = {
    "filedon.co": "Filedon",
    "acefile.co": "Acefile",
    "akirabox.com": "Akirabox",
    "akirabox.to": "Akirabox",
    "buzzheavier.com": "Buzzheavier",
    "pixeldrain.com": "PixelDrain",
    "vikingfile.com": "Viking",
    "fileq.net": "Fileq",
    "uploadwith.me": "UploadWith",
    "upbolt.to": "Upbolt",
    "mega.nz": "MEGA",
    "drive.google.com": "Google Drive",
    "mediafire.com": "MediaFire",
    "gofile.io": "GoFile",
    "1fichier.com": "1fichier",
    "krakenfiles.com": "KrakenFiles",
}
OPLOVERZ_QUALITIES = ("720p", "1080p", "480p", "360p")
OPLOVERZ_HOST_ORDER = ("FILEDON", "BUZZ", "GD", "AKIRA")
# Servidores desde los que el bot puede bajar el archivo en vez de solo dar el enlace
OPLOVERZ_SEND_HOSTS = ("filedon.co", "pixeldrain.com")
OPLOVERZ_SEND_LIMIT = 2000 * 1024 * 1024  # tope de Telegram: 2 GB por archivo
OPLOVERZ_BUTTONS = 10  # botones de descarga por respuesta
_OPLOVERZ_CACHE: dict[str, tuple[str, str, float]] = {}
_OPLOVERZ_SEND: dict[str, dict] = {}
_OPLOVERZ_EP_ARG = re.compile(
    r"^(?P<query>.*?)\s*(?:ep\.?|cap\.?|episodio|#)\s*(?P<ep>\d{1,4})$", re.I
)
_OPLOVERZ_LAST_ARG = re.compile(
    r"^(?P<query>.*?)\s*(?:ultimo|último|last)$", re.I
)


def _oplo_json(path: str, params: dict | None = None) -> dict:
    status, body, _ = _fetch_url(
        _build_url(OPLOVERZ_API + path, params), "application/json", 30
    )
    if status != 200 or not body:
        raise CommandError(f"Oploverz respondió HTTP {status}.")
    try:
        data = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        raise CommandError("Oploverz devolvió algo que no es JSON.")
    return data if isinstance(data, dict) else {}


def _oplo_search(query: str) -> list[dict]:
    """Busca series y películas; recorre las páginas que hagan falta."""
    found: dict[str, dict] = {}
    page, last = 1, 1
    while page <= last and page <= 3:
        data = _oplo_json("/api/series", {"q": query, "page": page, "pageSize": 100})
        for item in data.get("data") or []:
            if isinstance(item, dict) and item.get("slug"):
                found[str(item["slug"])] = item
        try:
            last = int(((data.get("meta") or {}).get("lastPage")) or page)
        except (TypeError, ValueError):
            last = page
        page += 1
    return list(found.values())


def _oplo_episodes(slug: str) -> list[dict]:
    """Episodios de una serie (o de una película), del primero al último."""
    episodes: list[dict] = []
    page, last = 1, 1
    while page <= last and page <= 3:
        data = _oplo_json(
            f"/api/series/{quote(slug)}/episodes", {"page": page, "pageSize": 1000}
        )
        for item in data.get("data") or []:
            if isinstance(item, dict):
                episodes.append(item)
        try:
            last = int(((data.get("meta") or {}).get("lastPage")) or page)
        except (TypeError, ValueError):
            last = page
        page += 1
    return sorted(episodes, key=_oplo_number)


def _oplo_number(episode: dict) -> float:
    try:
        return float(str(episode.get("episodeNumber") or 0).strip())
    except (TypeError, ValueError):
        return 0.0


def _oplo_is_movie(item: dict) -> bool:
    return str(item.get("releaseType") or "").strip().lower() == "movie"


def _oplo_series_url(item: dict) -> str:
    kind = "movie" if _oplo_is_movie(item) else "series"
    return f"{OPLOVERZ_SITE}/{kind}/{item.get('slug')}"


def _oplo_episode_url(item: dict, number: str) -> str:
    if _oplo_is_movie(item):
        return _oplo_series_url(item)
    return f"{_oplo_series_url(item)}/episode/{number}"


def _oplo_online(episode: dict) -> str:
    """Enlace del reproductor que mejor suele responder."""
    fallback = ""
    for item in episode.get("streamUrl") or []:
        if not isinstance(item, dict) or not item.get("url"):
            continue
        url = str(item["url"])
        source = str(item.get("source") or "")
        if "filedon.co/embed/" in url:
            return url
        if not fallback and "360" not in source:
            fallback = url
    if fallback:
        return fallback
    for item in episode.get("streamUrl") or []:
        if isinstance(item, dict) and item.get("url"):
            return str(item["url"])
    return ""


def _oplo_format(fmt: str) -> str:
    """Etiqueta corta del formato: mp4, mkv o x265."""
    clean = str(fmt or "").strip().lower()
    if "x265" in clean or "hemat" in clean:
        return "x265"
    if clean.startswith("mkv"):
        return "mkv"
    if clean.startswith("mp4"):
        return "mp4"
    return clean[:8] or "?"


def _oplo_words(text: str) -> list[str]:
    plain = unicodedata.normalize("NFKD", text.lower())
    plain = "".join(ch for ch in plain if not unicodedata.combining(ch))
    return [word for word in re.split(r"[^a-z0-9]+", plain) if word]


def _oplo_best(found: list[dict], query: str) -> dict:
    """El resultado que de verdad corresponde a lo que se buscó.

    La API a veces pone delante spin-offs (buscar «one piece» daba
    «One Piece: Heroines»), así que se premia cubrir la búsqueda y se
    castiga el título con palabras de más.
    """
    wanted = _oplo_words(query)
    best, best_key = found[0], None
    for index, item in enumerate(found):
        title = _oplo_words(str(item.get("title") or ""))
        coverage = (
            sum(1 for word in wanted if word in title) / len(wanted) if wanted else 0
        )
        extra = len([word for word in title if word not in wanted])
        key = (-coverage, extra, index)
        if best_key is None or key < best_key:
            best, best_key = item, key
    return best


def _oplo_host(host: str, url: str = "") -> str:
    """Nombre del servidor: mejor el dominio real, porque la API a veces
    etiqueta mal (pone «One Drive» y el enlace es de PixelDrain)."""
    try:
        domain = (urlsplit(url).netloc or "").lower().removeprefix("www.")
    except ValueError:
        domain = ""
    for known, name in OPLOVERZ_DOMAINS.items():
        if domain == known or domain.endswith("." + known):
            return name
    key = str(host or "").strip().upper()
    return OPLOVERZ_HOST_NAMES.get(key, key.title() or "?")


def _oplo_size(value: int) -> str:
    if value >= 1024 ** 3:
        return f"{value / 1024 ** 3:.1f} GB".replace(".0 GB", " GB")
    if value >= 1024 ** 2:
        return f"{value / 1024 ** 2:.0f} MB"
    return f"{max(1, value // 1024)} KB"


def _oplo_candidates(episode: dict) -> list[tuple[str, str, str, str]]:
    """(formato, calidad, servidor, url) de lo más útil a lo menos."""
    items: list[tuple[str, str, str, str]] = []
    for group in episode.get("downloadUrl") or []:
        if not isinstance(group, dict):
            continue
        fmt = str(group.get("format") or "?").strip()
        for resolution in group.get("resolutions") or []:
            if not isinstance(resolution, dict):
                continue
            quality = str(resolution.get("quality") or "?").strip()
            for link in resolution.get("download_links") or []:
                if isinstance(link, dict) and link.get("url"):
                    items.append(
                        (fmt, quality, str(link.get("host") or "?"), str(link["url"]))
                    )

    def rank(item: tuple[str, str, str, str]) -> tuple[int, int, int]:
        fmt, quality, host, _ = item
        clean = quality.lower().replace(" ", "")
        try:
            quality_rank = OPLOVERZ_QUALITIES.index(clean)
        except ValueError:
            quality_rank = len(OPLOVERZ_QUALITIES)
        upper = host.upper()
        host_rank = (
            OPLOVERZ_HOST_ORDER.index(upper)
            if upper in OPLOVERZ_HOST_ORDER
            else len(OPLOVERZ_HOST_ORDER)
        )
        fmt_rank = 0 if fmt.lower().startswith("mp4") else 1
        return (quality_rank, fmt_rank, host_rank)

    return sorted(items, key=rank)


def _oplo_probe(url: str) -> tuple[str, str]:
    """Comprueba un enlace: ok, bloqueado (Cloudflare), duda o muerto."""
    now = time.time()
    cached = _OPLOVERZ_CACHE.get(url)
    if cached and now - cached[2] < OPLOVERZ_PROBE_CACHE_TTL:
        return cached[0], cached[1]

    state, detail = "duda", ""
    wants_size = "filedon.co/view/" in url or "uploadwith.me/f/" in url
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/octet-stream;q=0.9,*/*;q=0.8",
        "Accept-Language": "es,en;q=0.8",
    }
    attempts: list[tuple[str, dict]] = (
        [("GET", {"Range": "bytes=0-262143"})]
        if wants_size
        else [("HEAD", {}), ("GET", {"Range": "bytes=0-2047"})]
    )
    for method, extra in attempts:
        body = b""
        mitigated = ""
        try:
            request = Request(url, method=method, headers={**headers, **extra})
            with urlopen(request, timeout=OPLOVERZ_PROBE_TIMEOUT) as response:
                status = response.status
                body = b"" if method == "HEAD" else response.read(262144)
        except HTTPError as exc:
            status = exc.code
            mitigated = (exc.headers.get("cf-mitigated") if exc.headers else "") or ""
            try:
                exc.close()
            except Exception:  # noqa: BLE001 - cerrar nunca debe romper la comprobación
                pass
        except (URLError, OSError, ValueError):
            continue

        if status in (200, 206):
            state = "ok"
            if wants_size and body:
                match = re.search(rb'(?:&quot;|")size(?:&quot;|")\s*:\s*(\d{5,})', body)
                if match:
                    detail = _oplo_size(int(match.group(1)))
            break
        if status in (404, 410):
            state = "muerto"
            break
        if mitigated == "challenge" or status in (401, 403, 429):
            state = "bloqueado"
            break
        state = "duda"

    if len(_OPLOVERZ_CACHE) > 500:
        _OPLOVERZ_CACHE.clear()
    _OPLOVERZ_CACHE[url] = (state, detail, now)
    return state, detail


def _oplo_check(
    links: list[tuple[str, str, str, str]]
) -> dict[str, tuple[str, str]]:
    """Comprueba todos los enlaces en paralelo y devuelve el estado por URL."""
    urls = list(dict.fromkeys(url for *_, url in links))
    if not urls:
        return {}
    with ThreadPoolExecutor(max_workers=12) as pool:
        return dict(zip(urls, pool.map(_oplo_probe, urls)))


def _oplo_can_send(url: str) -> bool:
    """¿Se puede bajar el archivo de ese servidor para mandarlo por Telegram?"""
    host = (urlsplit(url).netloc or "").lower().removeprefix("www.")
    return any(host == known or host.endswith("." + known) for known in OPLOVERZ_SEND_HOSTS)


def _oplo_filedon(url: str) -> tuple[str, str, int]:
    """Enlace firmado de Filedon: la página da el token y de ahí sale la descarga.

    Filedon es Laravel + Inertia: hay que abrir la ficha con cookies, pedir
    `POST /download/<slug>` con el token CSRF y leer `flash.download_url`.
    """
    parts = [part for part in urlsplit(url).path.split("/") if part]
    slug = parts[-1] if parts else ""
    if not slug:
        raise CommandError("Ese enlace de Filedon no tiene identificador.")
    view = f"https://filedon.co/view/{quote(slug)}"
    opener = build_opener(HTTPCookieProcessor(CookieJar()))
    base = {"User-Agent": USER_AGENT, "Accept-Language": "es,en;q=0.8"}
    try:
        with opener.open(
            Request(view, headers={**base, "Accept": "text/html"}), timeout=40
        ) as response:
            page = response.read(600_000).decode("utf-8", "replace")
    except HTTPError as exc:
        code = exc.code
        exc.close()
        raise CommandError(f"Filedon respondió HTTP {code} al abrir el archivo.")
    except (URLError, TimeoutError, OSError) as exc:
        raise CommandError(f"No pude abrir Filedon: {exc}")

    page = html.unescape(page)
    name = re.search(r'"files":\{[^{}]*?"name":"([^"]+)"', page)
    size = re.search(r'"size":(\d{5,})', page)
    token = re.search(r'name="csrf-token" content="([^"]+)"', page)
    version = re.search(r'"version":"([0-9a-f]{16,})"', page)
    headers = {
        **base,
        "Accept": "text/html, application/xhtml+xml",
        "Content-Type": "application/json",
        "X-Requested-With": "XMLHttpRequest",
        "X-Inertia": "true",
        "Referer": view,
        "Origin": "https://filedon.co",
    }
    if token:
        headers["X-CSRF-TOKEN"] = token.group(1)
    if version:
        headers["X-Inertia-Version"] = version.group(1)
    try:
        with opener.open(
            Request(
                f"https://filedon.co/download/{quote(slug)}",
                data=b"{}",
                headers=headers,
                method="POST",
            ),
            timeout=60,
        ) as response:
            answer = response.read(2_000_000)
    except HTTPError as exc:
        code = exc.code
        exc.close()
        raise CommandError(f"Filedon no dejó descargar el archivo (HTTP {code}).")
    except (URLError, TimeoutError, OSError) as exc:
        raise CommandError(f"Filedon cortó la petición de descarga: {exc}")
    try:
        data = json.loads(answer.decode("utf-8", "replace"))
    except ValueError:
        data = {}
    flash = ((data.get("props") or {}).get("flash") or {}) if isinstance(data, dict) else {}
    direct = str(flash.get("download_url") or "")
    if not direct:
        raise CommandError("Filedon no devolvió el enlace de descarga del archivo.")
    filename = ""
    if name:
        filename = Path(html.unescape(name.group(1))).name
    if not filename:
        filename = f"oploverz-{slug}"
    if not Path(filename).suffix:
        filename += Path(urlsplit(direct).path).suffix or ".mp4"
    return direct, filename, int(size.group(1)) if size else 0


def _oplo_pixeldrain(url: str) -> tuple[str, str, int]:
    """PixelDrain tiene API: /api/file/<id>?download es el archivo tal cual."""
    parts = [part for part in urlsplit(url).path.split("/") if part]
    ident = parts[-1] if parts else ""
    if not ident:
        raise CommandError("Ese enlace de PixelDrain no tiene identificador.")
    name, size = f"pixeldrain-{ident}", 0
    status, body, _ = _fetch_url(
        f"https://pixeldrain.com/api/file/{quote(ident)}/info", "application/json", 30
    )
    if status == 200 and body:
        try:
            info = json.loads(body.decode("utf-8", "replace"))
            if isinstance(info, dict):
                name = str(info.get("name") or name)
                size = int(info.get("size") or 0)
        except (ValueError, TypeError):
            pass
    return f"https://pixeldrain.com/api/file/{quote(ident)}?download", name, size


def _oplo_direct(url: str) -> tuple[str, str, int]:
    """Enlace directo, nombre y peso de un enlace de descarga de Oploverz."""
    host = (urlsplit(url).netloc or "").lower().removeprefix("www.")
    if host == "filedon.co" or host.endswith(".filedon.co"):
        return _oplo_filedon(url)
    if host == "pixeldrain.com" or host.endswith(".pixeldrain.com"):
        return _oplo_pixeldrain(url)
    raise CommandError(
        f"{_oplo_host('', url)} no deja descargar el archivo desde el bot; "
        "abre su enlace en el navegador."
    )


def _oplo_download(direct: str, path: Path, job: DownloadJob, size: int = 0) -> int:
    """Baja el archivo a disco por trozos (así no se llena la memoria)."""
    request = Request(direct, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    total = 0
    try:
        with urlopen(request, timeout=120) as response:
            expected = _size_bytes(response.headers.get("Content-Length")) or size
            job.track(0, expected)
            with path.open("wb") as handle:
                while True:
                    if job.cancelled:
                        raise DownloadCancelled("Descarga cancelada ⛔️")
                    chunk = response.read(256 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    handle.write(chunk)
                    job.track(total, expected)
    except HTTPError as exc:
        code = exc.code
        exc.close()
        raise CommandError(f"El servidor cortó la descarga (HTTP {code}).")
    except (URLError, TimeoutError, OSError) as exc:
        raise CommandError(f"Se cortó la descarga: {exc}")
    if not total:
        raise CommandError("El archivo llegó vacío.")
    return total


async def _oplo_deliver(message, job: DownloadJob, payload: dict) -> None:
    """Baja el archivo elegido y lo manda entero (Telegram acepta hasta 2 GB)."""
    job.stage = f"Pidiendo el enlace a {_oplo_host('', payload['url'])}"
    direct, name, size = await asyncio.to_thread(_oplo_direct, payload["url"])
    job.stage = "Descargando el archivo"
    with tempfile.TemporaryDirectory(prefix="oplo-") as folder:
        path = Path(folder) / "archivo"
        total = await asyncio.to_thread(_oplo_download, direct, path, job, size)
        job.begin()
        if total > OPLOVERZ_SEND_LIMIT:
            raise CommandError(
                f"Pesa {_oplo_size(total)} y Telegram no deja pasar de "
                f"{_oplo_size(OPLOVERZ_SEND_LIMIT)} por archivo."
            )
        suffix = Path(name).suffix or Path(urlsplit(direct).path).suffix or ".mp4"
        human = _oplo_size(total)
        caption = truncate(
            f"🎬 {payload['title']} · {payload['label']}\n📁 {name}\n📏 {human}", 1000
        )
        job.stage = "Subiendo el archivo a Telegram"
        try:
            if suffix.lower() in (".mp4", ".m4v", ".mov"):
                try:
                    await message.reply_video(
                        video=path,
                        filename=name,
                        caption=caption,
                        supports_streaming=True,
                    )
                    return
                except TelegramError:
                    pass
            await message.reply_document(document=path, filename=name, caption=caption)
        except TelegramError as exc:
            raise _redes_rechazo(total, exc) from exc


async def on_oplo_send(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Botón «⬇️» de /oploverz: baja el archivo y lo manda al chat."""
    query = update.callback_query
    if query is None:
        return
    payload = _OPLOVERZ_SEND.get((query.data or "")[3:])
    if not payload:
        await query.answer(
            "Ese botón ya caducó (o el bot se reinició): vuelve a buscarlo con /oploverz.",
            show_alert=True,
        )
        return
    await query.answer("⬇️ Preparando el archivo…")
    message = update.effective_message
    try:
        async with download_task(update, f"Oploverz · {payload['label']}") as job:
            await _oplo_deliver(message, job, payload)
    except DownloadCancelled:
        return
    except CommandError as exc:
        await message.reply_text(f"⚠️ {exc}")


def _oplo_parse_query(raw: str) -> tuple[str, int | None, bool]:
    """Separa el anime de un «ep12» o «ultimo» opcional."""
    text = " ".join(raw.split())
    match = _OPLOVERZ_EP_ARG.match(text)
    if match and match.group("query").strip():
        return match.group("query").strip(), int(match.group("ep")), False
    match = _OPLOVERZ_LAST_ARG.match(text)
    if match and match.group("query").strip():
        return match.group("query").strip(), None, True
    return text, None, False


def _oplo_targets(
    episodes: list[dict], wanted: int | None, last_only: bool
) -> list[dict]:
    if last_only:
        return episodes[-1:]
    if wanted is None:
        return episodes[-OPLOVERZ_EPISODES:]
    for episode in episodes:
        if abs(_oplo_number(episode) - float(wanted)) < 0.001:
            return [episode]
    first = int(_oplo_number(episodes[0]))
    final = int(_oplo_number(episodes[-1]))
    raise CommandError(
        f"Ese anime no tiene el episodio {wanted}; hay del {first} al {final}."
    )


async def cmd_oploverz(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    raw = require_args(
        context, "/oploverz <anime> [ep12]   ej. /oploverz jujutsu kaisen ep12"
    )
    query, wanted, last_only = _oplo_parse_query(raw)
    found = await asyncio.to_thread(_oplo_search, query)
    if not found:
        raise CommandError(f"No encontré «{query}» en Oploverz.")

    best = _oplo_best(found, query)
    is_movie = _oplo_is_movie(best)
    details = ["película" if is_movie else "serie"]
    if best.get("status"):
        details.append(str(best["status"]))
    if best.get("totalEpisodes") and not is_movie:
        details.append(f"{best['totalEpisodes']} eps")
    if best.get("score"):
        details.append(f"⭐ {best['score']}")
    year = str(best.get("releaseDate") or "")[:4]
    if year.isdigit():
        details.append(year)

    lines = [
        f"🎬 Oploverz · «{query}»",
        "",
        f"Elegido: {best.get('title') or '?'}",
        f"   {' · '.join(details)}",
        f"   {_oplo_series_url(best)}",
    ]
    others = [
        item
        for item in found[1:OPLOVERZ_RESULTS]
        if item.get("slug") != best.get("slug")
    ]
    if others:
        lines.append("")
        lines.append("Otros resultados:")
        for item in others:
            other_year = str(item.get("releaseDate") or "")[:4]
            kind = "película" if _oplo_is_movie(item) else "serie"
            suffix = f", {other_year}" if other_year.isdigit() else ""
            lines.append(f"• {item.get('title') or '?'} ({kind}{suffix})")
            lines.append(f"   {_oplo_series_url(item)}")

    try:
        episodes = await asyncio.to_thread(_oplo_episodes, str(best["slug"]))
    except CommandError:
        episodes = []

    buttons: list[list[InlineKeyboardButton]] = []
    if not episodes:
        lines.extend(
            ["", "La API no tiene episodios con enlaces; abre la ficha de arriba."]
        )
    else:
        targets = _oplo_targets(episodes, wanted, last_only)
        limit = (
            OPLOVERZ_LINKS_ONE_EPISODE
            if (wanted is not None or last_only)
            else OPLOVERZ_LINKS_PER_EPISODE
        )
        plan = [
            (episode, _oplo_candidates(episode)[: limit + 5]) for episode in targets
        ]
        status = await asyncio.to_thread(
            _oplo_check, [link for _, links in plan for link in links]
        )
        if len(_OPLOVERZ_SEND) > 1500:
            _OPLOVERZ_SEND.clear()
        for episode, candidates in plan:
            number = str(episode.get("episodeNumber") or "").strip()
            label = "película" if is_movie else f"episodio {number}"
            short = "película" if is_movie else f"ep{number}"
            lines.extend(["", f"📥 {best.get('title') or '?'} · {label}"])
            online = _oplo_online(episode)
            if online:
                lines.append(f"   ▶️ Ver online: {online}")
            shown = 0
            dead = 0
            for fmt, quality, host, url in candidates:
                state, extra = status.get(url, ("duda", ""))
                if state == "muerto":
                    dead += 1
                    continue
                if shown >= limit:
                    break
                shown += 1
                note = ""
                if state == "bloqueado":
                    note = " · se abre en el navegador"
                elif state == "duda":
                    note = " · sin confirmar"
                elif not _oplo_can_send(url):
                    note = " · sin descarga directa"
                size = f" · {extra}" if extra else ""
                lines.append(
                    f"   • {_oplo_format(fmt)} {quality.lower()} · "
                    f"{_oplo_host(host, url)}{size}{note}"
                )
                lines.append(f"     {url}")
                if _oplo_can_send(url) and len(buttons) < OPLOVERZ_BUTTONS:
                    token = uuid.uuid4().hex[:8]
                    _OPLOVERZ_SEND[token] = {
                        "url": url,
                        "title": str(best.get("title") or "?"),
                        "label": f"{short} · {_oplo_format(fmt)} {quality.lower()}",
                    }
                    text = f"⬇️ {short} · {_oplo_format(fmt)} {quality.lower()}"
                    if extra:
                        text += f" · {extra}"
                    buttons.append(
                        [InlineKeyboardButton(text[:60], callback_data=f"op:{token}")]
                    )
            if not shown:
                lines.append(
                    "   • Ahora mismo no hay ningún enlace vivo (los servidores "
                    "los tumban a menudo)."
                )
            if dead:
                lines.append(f"   ({dead} enlace(s) caído(s) omitidos)")
            lines.append(f"   🔗 {_oplo_episode_url(best, number)}")
    if buttons:
        lines.extend(
            [
                "",
                "👇 Toca un botón y te mando el archivo entero (hasta 2 GB) "
                "(lo que deja Telegram) va en partes para unirlas.",
            ]
        )

    await update.effective_message.reply_text(
        truncate("\n".join(lines)),
        reply_markup=InlineKeyboardMarkup(buttons) if buttons else None,
        link_preview_options=LinkPreviewOptions(is_disabled=True),
    )


# --------------------------------------------------------------------------
# Threads sin yt-dlp
# yt-dlp recibe 429/403 de Threads (Meta frena a los extractores genéricos).
# La web de Threads usa su propia API GraphQL para visitantes sin cuenta y esa
# sí responde: devuelve el texto, las fotos y los vídeos del post en JSON.
# --------------------------------------------------------------------------
THREADS_SITE = "https://www.threads.com"
THREADS_APP_ID = "238260118697367"
THREADS_ASBD_ID = "359341"
THREADS_POST_DOC = "28881847464743900"
THREADS_MAX_MEDIA = 10  # fotos y vídeos que mando de un carrusel
THREADS_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36"
)
THREADS_CODE_CHARS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
# La consulta declara estos interruptores internos y hay que mandarlos todos;
# si falta uno, Threads contesta «execution error» aunque el post exista.
THREADS_RELAY_PROVIDERS = (
    "BarcelonaHasCommunityPermalinkPivots",
    "BarcelonaHasPodcastV2Consumption",
    "BarcelonaHasPodcastV2Production",
    "BarcelonaHasInsightsPermalinkUFI",
    "BarcelonaHasBestOfThreads",
    "BarcelonaShouldShowFediverseM1Features",
    "BarcelonaHasDearAlgoConsumption",
    "BarcelonaHasMetaAiContentAttachments",
    "BarcelonaShouldFetchPostAuthorFullName",
    "BarcelonaIsLoggedIn",
    "BarcelonaMessagesHasLiveChatMessaging",
    "BarcelonaHasEventBadge",
    "BarcelonaMessagingHasMetaAIBot",
    "BarcelonaGenAIRepliesEnabled",
    "BarcelonaIsSearchDiscoveryEnabled",
    "BarcelonaHasCommunities",
    "BarcelonaHasGameScoreShare",
    "BarcelonaHasPublicViewCountCard",
    "BarcelonaHasCommunityEmojiUpdateCard",
    "BarcelonaHasCommunityEntityCard",
    "BarcelonaHasScorecardCommunity",
    "BarcelonaHasSportTeamAllegianceCard",
    "BarcelonaHasNewspaperLinkStyle",
    "BarcelonaHasMessaging",
    "BarcelonaHasPodcastTranscriptConsumption",
    "BarcelonaOptionalCookiesEnabled",
    "BarcelonaShouldFulfillLightboxQuery",
    "BarcelonaCanSeeSponsoredContent",
    "BarcelonaHasWebFavicons",
    "BarcelonaIsCrawler",
    "BarcelonaHasDearAlgoWebProduction",
    "BarcelonaHasCommunityTopContributors",
    "BarcelonaHasUnseenReplies",
    "BarcelonaHasCustomLikesConsumption",
    "BarcelonaHasViewerReplied",
    "BarcelonaHasPrivateRepliesDeprecation",
    "BarcelonaHasGhostPostEmojiActivation",
    "BarcelonaHasGhostPostProduction",
    "BarcelonaHasNewsletterLinkPreview",
    "BarcelonaShouldShowFediverseM075Features",
    "BarcelonaIsInternalUser",
)
THREADS_RELAY_TRUE = frozenset(
    {
        "BarcelonaHasCommunities",
        "BarcelonaHasCommunitiesOrLoggedOut",
        "BarcelonaHasCommunityEmojiUpdateCard",
        "BarcelonaHasDearAlgoConsumption",
        "BarcelonaHasGameScoreShare",
        "BarcelonaHasMusic",
        "BarcelonaHasPodcastTranscriptConsumption",
        "BarcelonaHasPodcastV2Consumption",
        "BarcelonaHasPublicViewCountCard",
        "BarcelonaHasViewerReplied",
        "BarcelonaIsLoggedOut",
        "BarcelonaOptionalCookiesEnabled",
        "BarcelonaShouldFulfillLightboxQuery",
    }
)


def _threads_es(url: str) -> bool:
    """¿El enlace es de Threads?"""
    host = _redes_host(url)
    return any(
        host == domain or host.endswith("." + domain)
        for domain in ("threads.net", "threads.com")
    )


def _threads_code(url: str) -> str:
    """Saca el código corto del post: /@usuario/post/CODIGO o /t/CODIGO."""
    raw = url if "://" in url else "https://" + url.lstrip("/")
    path = urlsplit(raw).path
    match = re.search(r"/(?:post|t)/([A-Za-z0-9_-]{4,})", path)
    if not match:
        raise CommandError(
            "Ese enlace de Threads no es de una publicación. Copia el enlace de "
            "un post (…/@usuario/post/XXXX) y pásalo otra vez."
        )
    return match.group(1)


def _threads_post_id(code: str) -> str:
    """Código corto → id numérico del post (base 64 de Instagram)."""
    number = 0
    for char in code:
        number = number * 64 + THREADS_CODE_CHARS.index(char)
    return str(number)


def _threads_variables(post_id: str) -> dict:
    values: dict[str, object] = {"postID": post_id}
    for provider in THREADS_RELAY_PROVIDERS:
        values["__relay_internal__pv__" + provider + "relayprovider"] = (
            provider in THREADS_RELAY_TRUE
        )
    return values


def _threads_graphql(post_id: str) -> dict:
    """Pide el post a la API pública de la web de Threads."""
    csrf = uuid.uuid4().hex
    lsd = "AV" + uuid.uuid4().hex[:9]
    body = urlencode(
        {
            "lsd": lsd,
            "doc_id": THREADS_POST_DOC,
            "variables": json.dumps(
                _threads_variables(post_id), separators=(",", ":")
            ),
            "fb_api_req_friendly_name": "BarcelonaPostPageTargetQuery",
            "fb_api_caller_class": "RelayModern",
            "server_timestamps": "true",
            "__a": "1",
            "__comet_req": "29",
            "__user": "0",
            "av": "0",
        }
    ).encode("utf-8")
    request = Request(
        THREADS_SITE + "/graphql/query",
        data=body,
        method="POST",
        headers={
            "User-Agent": THREADS_UA,
            "Accept": "*/*",
            "Accept-Language": "es,en;q=0.8",
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": THREADS_SITE,
            "Referer": THREADS_SITE + "/",
            "X-ASBD-ID": THREADS_ASBD_ID,
            "X-CSRFToken": csrf,
            "X-FB-Friendly-Name": "BarcelonaPostPageTargetQuery",
            "X-FB-LSD": lsd,
            "X-IG-App-ID": THREADS_APP_ID,
            "X-Logged-Out-Threads-Migrated-Request": "true",
            "Cookie": f"csrftoken={csrf}",
        },
    )
    try:
        with urlopen(request, timeout=REDES_ESPERA) as response:
            raw = response.read()
    except HTTPError as exc:
        if exc.code in (403, 429):
            raise CommandError(
                f"Threads está frenando las peticiones desde este servidor "
                f"(error {exc.code}). Prueba otra vez en un rato."
            ) from exc
        raise CommandError(f"Threads respondió con error {exc.code}.") from exc
    except (URLError, TimeoutError) as exc:
        raise CommandError("No pude hablar con Threads: el sitio no respondió.") from exc
    try:
        payload = json.loads(raw.decode("utf-8", "replace"))
    except ValueError as exc:
        raise CommandError("Threads devolvió una página en vez del post.") from exc
    media = (payload.get("data") or {}).get("media")
    if not isinstance(media, dict) or not media.get("pk"):
        raise CommandError(
            "No encontré esa publicación: puede ser privada, haber caducado o "
            "estar borrada."
        )
    return media


def _threads_mejor_video(media: dict) -> str:
    """URL del vídeo de más calidad que traiga el post."""
    best = None
    for item in media.get("video_versions") or []:
        if not isinstance(item, dict) or not item.get("url"):
            continue
        width = int(item.get("width") or 0)
        if best is None or width > best[0]:
            best = (width, str(item["url"]))
    return best[1] if best else ""


def _threads_mejor_foto(media: dict) -> str:
    """URL de la foto de más tamaño que traiga el post."""
    versions = media.get("image_versions2") or {}
    best = None
    for item in versions.get("candidates") or []:
        if not isinstance(item, dict) or not item.get("url"):
            continue
        width = int(item.get("width") or 0)
        if best is None or width > best[0]:
            best = (width, str(item["url"]))
    return best[1] if best else ""


def _threads_items(media: dict) -> list[dict]:
    """Cada foto o vídeo del post; los carruseles traen varios bloques."""
    blocks = media.get("carousel_media") or [media]
    items: list[dict] = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        video = _threads_mejor_video(block)
        if video:
            items.append({"kind": "video", "url": video})
            continue
        photo = _threads_mejor_foto(block)
        if photo:
            items.append({"kind": "photo", "url": photo})
    return items[:THREADS_MAX_MEDIA]


def _threads_archivo(url: str, destino: Path, job: DownloadJob) -> Path:
    """Baja un archivo de Threads por trozos para no llenar la memoria."""
    request = Request(url, headers={"User-Agent": THREADS_UA, "Accept": "*/*"})
    with urlopen(request, timeout=REDES_ESPERA) as response:
        total = int(response.headers.get("Content-Length") or 0)
        done = 0
        with destino.open("wb") as handle:
            while True:
                chunk = response.read(256 * 1024)
                if not chunk:
                    break
                if job.cancelled:
                    raise DownloadCancelled("Descarga cancelada ⛔️")
                done += len(chunk)
                handle.write(chunk)
                job.track(done, total)
    return destino


def _threads_bajar(url: str, folder: str, job: DownloadJob) -> dict:
    """Lee el post de Threads y deja sus fotos y vídeos en disco."""
    code = _threads_code(url)
    job.stage = "Leyendo la publicación de Threads"
    media = _threads_graphql(_threads_post_id(code))
    author = str((media.get("user") or {}).get("username") or "")
    caption = str((media.get("caption") or {}).get("text") or "").strip()
    items = _threads_items(media)
    files: list[dict] = []
    for index, item in enumerate(items, 1):
        job.stage = f"Bajando el archivo {index} de {len(items)}"
        suffix = ".mp4" if item["kind"] == "video" else ".jpg"
        path = Path(folder) / f"threads-{code}-{index}{suffix}"
        files.append(
            {
                "kind": item["kind"],
                "path": _threads_archivo(item["url"], path, job),
            }
        )
    link = str(media.get("canonical_url") or "").strip()
    if not link:
        link = f"https://www.threads.com/@{author}/post/{code}" if author else ""
    return {
        "code": code,
        "author": author,
        "caption": caption,
        "link": link,
        "files": files,
    }


async def _threads_entregar(message, job: DownloadJob, data: dict) -> None:
    """Manda el texto del post o sus fotos y vídeos."""
    author = data["author"]
    caption = data["caption"]
    files: list[dict] = data["files"]
    head = "🧵 Threads · @" + author if author else "🧵 Threads"
    if not files:
        lines = [head]
        if caption:
            lines.append(caption)
        else:
            lines.append("Esa publicación no tiene texto ni archivos que bajar.")
        if data["link"]:
            lines.append(data["link"])
        await message.reply_text(truncate("\n\n".join(lines), 3800))
        return
    job.stage = "Subiendo los archivos a Telegram"
    for index, item in enumerate(files, 1):
        lines = [head]
        if len(files) > 1:
            lines.append(f"📎 {index}/{len(files)}")
        if caption:
            lines.append(truncate(caption, 800))
        text = truncate("\n".join(lines), 1000)
        with item["path"].open("rb") as handle:
            if item["kind"] == "video":
                await message.reply_video(
                    video=handle, caption=text, supports_streaming=True
                )
            else:
                await message.reply_photo(photo=handle, caption=text)


async def _threads_descargar(update: Update, link: str) -> None:
    """Tronco de /threads (y de /descargar con enlaces de Threads)."""
    message = update.effective_message
    try:
        async with download_task(update, "Threads · descarga") as job:
            with tempfile.TemporaryDirectory(prefix="threads-") as folder:
                data = await asyncio.to_thread(_threads_bajar, link, folder, job)
                _dl_check(job)
                await _threads_entregar(message, job, data)
    except DownloadCancelled:
        raise


# --------------------------------------------------------------------------
# Descargas de redes sociales con yt-dlp
# Una sola tubería para todas las plataformas: yt-dlp resuelve el enlace, se
# baja el archivo a disco (para no llenar la memoria) y se manda entero al
# chat, con el tope de 2 GB por archivo que pone Telegram.
# --------------------------------------------------------------------------
REDES_LIMITE = 2000 * 1024 * 1024  # tope de Telegram: 2 GB por archivo
REDES_ESPERA = 30  # segundos sin respuesta antes de rendirse
# Opcional: si dejas un cookies.txt junto a bot.py, se usa para las webs que
# piden sesión (Instagram, X, Vimeo, YouTube…). Sin él todo sigue funcionando.
REDES_COOKIES = Path(__file__).resolve().with_name("cookies.txt")
REDES_AUDIO = {".mp3", ".m4a", ".ogg", ".opus", ".flac", ".wav", ".aac"}
REDES_VIDEO = {".mp4", ".m4v", ".mov", ".webm", ".mkv", ".avi"}

# comando → (dominios que acepta, nombre para los mensajes)
REDES_PLATAFORMAS: dict[str, tuple[tuple[str, ...], str]] = {
    "descargar": ((), "casi cualquier sitio"),
    "reddit": (("reddit.com", "redd.it", "redditmedia.com"), "Reddit"),
    "discord": (
        ("discord.com", "discordapp.com", "discordapp.net", "discord.gg"),
        "Discord",
    ),
    "x": (("x.com", "twitter.com", "t.co"), "X (Twitter)"),
    "threads": (("threads.net", "threads.com"), "Threads"),
    "vimeo": (("vimeo.com",), "Vimeo"),
    "twitch": (("twitch.tv",), "Twitch"),
    "soundcloud": (("soundcloud.com", "snd.sc"), "SoundCloud"),
    "dailymotion": (("dailymotion.com", "dai.ly"), "Dailymotion"),
    "rumble": (("rumble.com",), "Rumble"),
    "bilibili": (("bilibili.com", "b23.tv"), "Bilibili"),
}

REDES_AYUDA = (
    "Sirve para YouTube, TikTok, Instagram, Facebook, X, Reddit, Discord "
    "(archivos), Vimeo, Twitch, SoundCloud, Dailymotion, Rumble, Bilibili, "
    "Pinterest, Threads… y miles de webs más.\n\n"
    "Carpetas de Google Drive: paso el enlace y te enseño lo que hay con "
    "botones para bajar un archivo concreto o todo (◀️ ▶️ para pasar de "
    "página si hay muchas entradas), siempre uno por uno. Y con "
    "/descargar <enlace> all bajo todo: carpeta por carpeta y archivo a "
    "archivo, también lo que haya en las subcarpetas.\n\n"
    "Carpetas de MediaFire: igual, /mediafire <enlace de la carpeta> te "
    "enseña el contenido con botones (dentro de la carpeta se queda en el "
    "mismo mensaje, ◀️ ▶️ para las páginas) y «todo» o "
    "/mediafire <enlace> all baja también las subcarpetas, una por una.\n\n"
    "Atajos: /reddit /discord /x /threads /vimeo /twitch /soundcloud "
    "/dailymotion /rumble /bilibili\n"
    "Ya dentro: /mp3 /mp4 /tiktok /instagram /facebook /terabox /mediafire."
)


def _redes_modulo():
    """yt-dlp se importa aquí para que el bot arranque aunque falte."""
    try:
        import yt_dlp
    except ImportError as exc:  # pragma: no cover - depende del hosting
        raise CommandError(
            "Me falta yt-dlp en este hosting: añade «yt-dlp» a requirements.txt "
            "y reinicia el bot."
        ) from exc
    return yt_dlp


def _redes_rechazo(size: int, exc: TelegramError) -> CommandError:
    """Traduce el rechazo de Telegram por tamaño del archivo."""
    texto = str(exc).lower()
    if any(
        parte in texto
        for parte in ("too large", "too big", "file is too big", "entity too large")
    ):
        return CommandError(
            f"Telegram rechazó subir {_oplo_size(size)}. La API en la nube de bots "
            "corta en 50 MB; con un servidor local de Bot API el tope son 2 GB."
        )
    return CommandError(f"Telegram no aceptó el archivo: {exc}")


def _redes_host(url: str) -> str:
    raw = (url or "").strip()
    if not re.match(r"^[a-z][a-z0-9+.-]*://", raw, re.I):
        raw = "https://" + raw.lstrip("/")
    try:
        return (urlsplit(raw).netloc or "").lower().removeprefix("www.")
    except ValueError:
        return ""


def _redes_formato() -> str:
    """Formato que yt-dlp puede entregar en un solo archivo.

    Sin ffmpeg no se pueden pegar la pista de vídeo y la de audio, así que se
    pide un formato ya combinado; con ffmpeg se permite hasta 720p.
    """
    if shutil.which("ffmpeg"):
        return "bv*[height<=720]+ba[height<=720]/b[height<=720]/b"
    return "b[height<=720]/b"


def _redes_error(exc: Exception) -> str:
    """Traduce el error de yt-dlp a algo que se entienda en el chat."""
    text = " ".join(str(exc).split())
    low = text.lower()
    if any(
        word in low
        for word in ("login", "log in", "sign in", "cookies", "authenticat")
    ):
        return (
            "ese enlace pide iniciar sesión o cookies (cada vez más redes lo "
            "piden: Instagram, Facebook, X, Threads, Vimeo…). Sin cuenta no hay "
            "forma de bajarlo desde el bot."
        )
    if any(
        word in low
        for word in ("private", "unavailable", "not available", "removed", "404")
    ):
        return "ese contenido es privado, ha caducado o ya no existe."
    if "unsupported url" in low:
        return (
            "no reconozco ese sitio. Si es un archivo directo, pásalo igual "
            "por /descargar y lo intento."
        )
    if any(word in low for word in ("timed out", "timeout", "connection")):
        return "el sitio no respondió a tiempo. Prueba otra vez en un rato."
    if "geo" in low or "country" in low:
        return "el contenido está bloqueado por país desde el servidor del bot."
    message = text.removeprefix("ERROR: ")
    return message[:200] or "no pude descargarlo."


def _redes_bajar(url: str, folder: str, job: DownloadJob) -> dict:
    """Baja con yt-dlp al disco del servidor y devuelve la ruta del archivo."""
    yt_dlp = _redes_modulo()

    def hook(status: dict) -> None:
        if job.cancelled:
            raise DownloadCancelled("Descarga cancelada ⛔️")
        if status.get("status") == "downloading":
            total = _size_bytes(
                status.get("total_bytes") or status.get("total_bytes_estimate") or 0
            )
            job.track(int(status.get("downloaded_bytes") or 0), total)
        elif status.get("status") == "finished":
            job.stage = "Preparando el archivo para Telegram"

    options = {
        "outtmpl": str(Path(folder) / "%(title).80s-%(id)s.%(ext)s"),
        "format": _redes_formato(),
        "noplaylist": True,
        "playlist_items": "1",
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "consoletitle": False,
        "retries": 2,
        "fragment_retries": 2,
        "socket_timeout": REDES_ESPERA,
        "progress_hooks": [hook],
        "overwrites": True,
        "continuedl": True,
        "cachedir": False,
        "windowsfilenames": True,
    }
    if REDES_COOKIES.is_file():
        options["cookiefile"] = str(REDES_COOKIES)
    job.stage = "Buscando el contenido en el enlace"
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(url, download=True)
    except DownloadCancelled:
        raise
    except Exception as exc:  # yt-dlp lanza DownloadError y variantes
        if job.cancelled:
            raise DownloadCancelled("Descarga cancelada ⛔️") from exc
        raise CommandError("No pude descargarlo: " + _redes_error(exc)) from exc
    if isinstance(info, dict) and info.get("_type") == "playlist":
        entries = [entry for entry in (info.get("entries") or []) if isinstance(entry, dict)]
        if not entries:
            raise CommandError("Ese enlace no tiene nada que descargar.")
        info = entries[0]
    files = [
        item
        for item in Path(folder).iterdir()
        if item.is_file() and item.suffix.lower() not in (".part", ".ytdl", ".temp")
    ]
    if not files:
        raise CommandError("El sitio no me entregó ningún archivo.")
    return {
        "path": max(files, key=lambda item: item.stat().st_mtime),
        "info": info if isinstance(info, dict) else {},
    }


def _redes_nombre(path: Path, info: dict) -> str:
    """Nombre limpio para Telegram: sin barras ni caracteres raros."""
    title = str(info.get("title") or info.get("description") or path.stem)
    title = " ".join(title.split()).strip(" .")
    title = re.sub(r"[^\w\-. ()]+", "", title)
    title = " ".join(title.split())[:80].strip() or "descarga"
    suffix = path.suffix.lower()
    if suffix not in REDES_AUDIO | REDES_VIDEO:
        suffix = "." + str(info.get("ext") or "mp4").lstrip(".")
    return f"{title}{suffix}"


async def _redes_entregar(message, job: DownloadJob, item: dict) -> None:
    """Manda el archivo (o sus partes) con el título y el autor."""
    path: Path = item["path"]
    info: dict = item["info"]
    size = path.stat().st_size
    if not size:
        raise CommandError("El archivo llegó vacío.")
    name = _redes_nombre(path, info)
    suffix = Path(name).suffix.lower()
    title = str(info.get("title") or Path(name).stem)
    who = str(
        info.get("uploader")
        or info.get("channel")
        or info.get("creator")
        or info.get("artist")
        or ""
    )
    site = str(info.get("extractor_key") or info.get("extractor") or "")
    head = [f"📥 {title[:150]}"]
    if who:
        head.append(f"👤 {who[:60]}")
    head.append("🌐 " + " · ".join(part for part in (site, _oplo_size(size)) if part))
    caption = "\n".join(head)
    if size > REDES_LIMITE:
        raise CommandError(
            f"Pesa {_oplo_size(size)} y Telegram no deja pasar de "
            f"{_oplo_size(REDES_LIMITE)} por archivo."
        )
    job.stage = "Subiendo el archivo a Telegram"
    # Se manda el archivo entero desde el disco: nada de trocear ni de cargarlo
    # en memoria (python-telegram-bot lo transmite por streaming).
    try:
        if suffix in REDES_AUDIO:
            try:
                await message.reply_audio(
                    audio=path,
                    filename=name,
                    caption=truncate(caption, 1000),
                    title=title[:64],
                    performer=who[:64] or None,
                )
                return
            except TelegramError:
                pass
        if suffix in REDES_VIDEO:
            try:
                await message.reply_video(
                    video=path,
                    filename=name,
                    caption=truncate(caption, 1000),
                    supports_streaming=True,
                )
                return
            except TelegramError:
                pass
        await message.reply_document(
            document=path, filename=name, caption=truncate(caption, 1000)
        )
    except TelegramError as exc:
        raise _redes_rechazo(size, exc) from exc


# --------------------------------------------------------------------------
# Google Drive: carpetas y archivos públicos, sin clave de API
# Drive no tiene una API abierta sin OAuth, así que se usa la vista incrustada
# de carpeta (embeddedfolderview), que entrega el listado en HTML, y el enlace
# de descarga directa (drive.usercontent.google.com).
# --------------------------------------------------------------------------
GDRIVE_MAX_FILES = 10  # archivos que manda de una vez
GDRIVE_PAGINA = 10  # entradas por página del listado (con ◀️ ▶️)
GDRIVE_TODO_MAX = 150  # archivos que manda con «all» (tope de seguridad)
GDRIVE_TODO_CARPETAS = 150  # carpetas que recorre con «all»
GDRIVE_TODO_DEPTH = 8  # niveles que baja con «all»
GDRIVE_PAUSA = 2.0  # segundos entre archivo y archivo para no saturar el chat
GDRIVE_TIMEOUT = 40
# Cada botón guarda aquí su archivo o carpeta: Telegram no deja meter el
# identificador de Drive en callback_data (64 bytes) y así no se adivina nada.
_GDRIVE_PEDIDOS: dict[str, dict] = {}
GDRIVE_DOMINIOS = (
    "drive.google.com",
    "docs.google.com",
    "drive.usercontent.google.com",
)
GDRIVE_ID = re.compile(r"/(?:folders|file/d)/([A-Za-z0-9_-]{10,})")


def _gdrive_es(url: str) -> bool:
    host = _redes_host(url)
    return any(host == d or host.endswith("." + d) for d in GDRIVE_DOMINIOS)


def _gdrive_parte(url: str) -> tuple[str, str] | None:
    """(«folder» o «file», id) de un enlace de Drive, o None."""
    path = urlsplit(url).path or ""
    found = GDRIVE_ID.search(path)
    if found:
        return ("folder" if "/folders/" in path else "file"), found.group(1)
    query = parse_qs(urlsplit(url).query)
    ident = (query.get("id") or [""])[0]
    if re.fullmatch(r"[A-Za-z0-9_-]{10,}", ident):
        return "file", ident
    return None


def _gdrive_listar(folder_id: str) -> list[dict]:
    """Entradas de una carpeta pública: id, nombre y si es carpeta."""
    url = f"https://drive.google.com/embeddedfolderview?id={quote(folder_id)}#list"
    headers = {"User-Agent": USER_AGENT, "Referer": "https://drive.google.com/"}
    status, body, _ = _fetch_url(url, "text/html", GDRIVE_TIMEOUT, extra_headers=headers)
    if status != 200 or not body:
        raise CommandError(f"Drive respondió HTTP {status} al abrir esa carpeta.")
    page = body.decode("utf-8", "replace")
    entries: list[dict] = []
    for block in page.split('<div class="flip-entry"')[1:]:
        ident = re.search(r'id="entry-([^"]+)"', block)
        title = re.search(r'class="flip-entry-title">([^<]*)<', block)
        href = re.search(r'<a href="([^"]+)"', block)
        if not ident or not title:
            continue
        entries.append(
            {
                "id": ident.group(1),
                "name": html.unescape(title.group(1)).strip() or "sin nombre",
                "folder": bool(href and "/folders/" in href.group(1)),
            }
        )
    return entries


def _gdrive_arbol(folder_id: str, nombre: str = "") -> list[dict]:
    """Todos los archivos de una carpeta y de sus subcarpetas, en orden."""
    pending: list[tuple[str, str, int]] = [(folder_id, nombre, 0)]
    files: list[dict] = []
    visited = 0
    while pending and visited < GDRIVE_TODO_CARPETAS:
        if len(files) >= GDRIVE_TODO_MAX:
            break
        current, ruta, level = pending.pop(0)
        visited += 1
        try:
            entries = _gdrive_listar(current)
        except CommandError:
            continue
        for item in entries:
            if item["folder"]:
                if level < GDRIVE_TODO_DEPTH:
                    sub = f"{ruta} / {item['name']}" if ruta else item["name"]
                    pending.append((item["id"], sub, level + 1))
                continue
            if len(files) >= GDRIVE_TODO_MAX:
                break
            files.append({**item, "ruta": ruta})
    return files


def _gdrive_nombre(name: str) -> str:
    """Nombre apto para disco y para Telegram."""
    clean = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "-", name or "")
    clean = " ".join(clean.split()).strip(" .")
    return clean[:90] or "archivo"


def _gdrive_cd_name(header: str) -> str:
    """Nombre que anuncia Drive en Content-Disposition."""
    found = re.search(r"filename\*=UTF-8''([^;]+)", header or "", re.I)
    if found:
        return unquote(found.group(1).strip())
    found = re.search(r'filename="?([^";]+)"?', header or "", re.I)
    return found.group(1).strip() if found else ""


def _gdrive_extension(path: Path) -> str:
    """Extensión para nombres sin ella: un EPUB es un ZIP con «mimetype».

    «1. Respira» engaña a Path, que toma «. Respira» por extensión, así que
    solo se acepta un sufijo corto y sin espacios.
    """
    if re.fullmatch(r"\.[A-Za-z0-9]{1,8}", path.suffix):
        return ""
    try:
        with zipfile.ZipFile(path) as archive:
            if archive.namelist()[:1] == ["mimetype"]:
                return ".epub"
    except (zipfile.BadZipFile, OSError):
        return ""
    return ""


def _gdrive_error(page: str) -> str:
    """Traduce la página que Drive manda en vez del archivo."""
    low = (page or "").lower()
    if "quota" in low or "too many users" in low:
        return (
            "Drive dice que se superó la cuota de descargas de ese archivo; "
            "prueba más tarde."
        )
    if "request access" in low or "sign in" in low or "iniciar sesión" in low:
        return (
            "ese archivo no es público: en Drive usa Compartir → "
            "«Cualquier persona con el enlace»."
        )
    return "Drive devolvió una página en vez del archivo (¿es público?)."


def _gdrive_bajar(item: dict, folder: str, job: DownloadJob) -> Path:
    """Baja un archivo público de Drive al disco, con progreso."""
    raw_name = (item.get("name") or "").strip()
    ident = quote(item["id"], safe="")
    bases = (
        f"https://drive.usercontent.google.com/download?id={ident}&export=download&confirm=t",
        f"https://drive.google.com/uc?export=download&id={ident}&confirm=t",
    )
    headers = {"User-Agent": USER_AGENT, "Referer": "https://drive.google.com/"}
    job.stage = f"Descargando {(raw_name or 'el archivo')[:50]}"
    problem = ""
    for url in bases:
        target = Path(folder) / _gdrive_nombre(raw_name or item["id"])
        try:
            request = Request(url, headers=headers)
            with urlopen(request, timeout=GDRIVE_TIMEOUT) as response:
                kind = (response.headers.get("Content-Type") or "").lower()
                if "text/html" in kind:
                    problem = _gdrive_error(response.read(300000).decode("utf-8", "replace"))
                    continue
                if not raw_name:
                    announced = _gdrive_cd_name(
                        response.headers.get("Content-Disposition") or ""
                    )
                    raw_name = announced or item["id"]
                    target = Path(folder) / _gdrive_nombre(raw_name)
                total = int(response.headers.get("Content-Length") or 0)
                done = 0
                with target.open("wb") as handle:
                    while True:
                        if job.cancelled:
                            raise DownloadCancelled("Descarga cancelada ⛔️")
                        chunk = response.read(512 * 1024)
                        if not chunk:
                            break
                        handle.write(chunk)
                        done += len(chunk)
                        job.track(done, total)
        except DownloadCancelled:
            raise
        except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
            problem = f"Drive no dejó bajar el archivo ({exc})."
            continue
        if target.is_file() and target.stat().st_size:
            extension = _gdrive_extension(target)
            if extension:
                renamed = target.with_name(target.name + extension)
                target.replace(renamed)
                target = renamed
            return target
        problem = problem or "Drive entregó el archivo vacío."
    raise CommandError(problem or "No pude bajar ese archivo de Drive.")


def _gdrive_paginas(entries: list[dict]) -> int:
    """Cuántas páginas ocupa el listado de una carpeta."""
    return max(1, (len(entries) + GDRIVE_PAGINA - 1) // GDRIVE_PAGINA)


def _gdrive_mensaje(
    nombre: str, entries: list[dict], folder_id: str, page: int = 0
) -> str:
    """Listado numerado de una página de la carpeta, con la pista para seguir."""
    total = _gdrive_paginas(entries)
    page = max(0, min(page, total - 1))
    window = entries[page * GDRIVE_PAGINA : (page + 1) * GDRIVE_PAGINA]
    folders = sum(1 for item in entries if item["folder"])
    files = len(entries) - folders
    lines = [f"📁 {nombre[:120]}", f"📂 {folders} carpeta(s) · 📄 {files} archivo(s)"]
    if total > 1:
        lines.append(f"Página {page + 1} de {total}")
    lines.append("")
    for offset, item in enumerate(window):
        index = page * GDRIVE_PAGINA + offset + 1
        icon = "📂" if item["folder"] else "📄"
        lines.append(f"{index}. {icon} {item['name'][:80]}")
    if total > 1:
        lines.append("")
        lines.append("◀️ ▶️ para pasar de página.")
    lines.append("")
    if files:
        lines.append("👇 Toca abajo el archivo que quieras o «todo» para bajarlos todos.")
    else:
        lines.append("👇 Toca abajo la carpeta que quieras abrir.")
    lines.append(f"También puedes escribirlo: /descargar {drive_folder_url(folder_id)} <número>")
    return truncate("\n".join(lines), 3800)


def _gdrive_botones(
    entries: list[dict], folder_id: str, page: int = 0, nombre: str = ""
) -> InlineKeyboardMarkup | None:
    """Botones de una página: archivos, carpetas, «todo» y ◀️ ▶️ si hace falta."""
    if len(_GDRIVE_PEDIDOS) > 800:
        _GDRIVE_PEDIDOS.clear()
    total = _gdrive_paginas(entries)
    page = max(0, min(page, total - 1))
    window = entries[page * GDRIVE_PAGINA : (page + 1) * GDRIVE_PAGINA]
    rows: list[list[InlineKeyboardButton]] = []
    for offset, item in enumerate(window):
        index = page * GDRIVE_PAGINA + offset + 1
        token = uuid.uuid4().hex[:8]
        _GDRIVE_PEDIDOS[token] = {
            "kind": "folder" if item["folder"] else "file",
            "id": item["id"],
            "name": item["name"],
        }
        icon = "📂" if item["folder"] else "📄"
        rows.append(
            [InlineKeyboardButton(f"{icon} {index}. {item['name']}"[:64], callback_data=f"gd:{token}")]
        )
    if any(not item["folder"] for item in entries):
        token = uuid.uuid4().hex[:8]
        _GDRIVE_PEDIDOS[token] = {"kind": "all", "id": folder_id, "name": "todo"}
        rows.append(
            [
                InlineKeyboardButton(
                    "⬇️ Descargar todo (carpetas incluidas)", callback_data=f"gd:{token}"
                )
            ]
        )
    if total > 1:
        nav: list[InlineKeyboardButton] = []
        for target, etiqueta in ((page - 1, "◀️ Anterior"), (page + 1, "Siguiente ▶️")):
            if not 0 <= target < total:
                continue
            token = uuid.uuid4().hex[:8]
            _GDRIVE_PEDIDOS[token] = {
                "kind": "page",
                "id": folder_id,
                "name": nombre,
                "page": target,
                "entries": entries,
            }
            nav.append(InlineKeyboardButton(etiqueta, callback_data=f"gd:{token}"))
        rows.append(nav)
    return InlineKeyboardMarkup(rows) if rows else None


def drive_folder_url(folder_id: str) -> str:
    return f"https://drive.google.com/drive/folders/{folder_id}"


LOTE_BARRA = 12  # cuadros de la barra de progreso del lote
LOTE_FALLOS = 6  # fallos que caben en el resumen final


def _lote_barra(hechos: int, total: int) -> str:
    """Barra de bloques para ver «cuántos de cuántos» van."""
    total = max(1, int(total))
    hechos = max(0, min(int(hechos), total))
    llenos = int(round(LOTE_BARRA * hechos / total))
    return "█" * llenos + "░" * (LOTE_BARRA - llenos)


def _lote_texto(cabeza: str, hechos: int, total: int, nota: str = "") -> str:
    """Mensaje del lote: qué se baja, la barra, el porcentaje y el aviso."""
    total = max(1, int(total))
    hechos = max(0, min(int(hechos), total))
    tanto = int(round(100 * hechos / total))
    lineas = [
        cabeza,
        f"{_lote_barra(hechos, total)} {tanto}%",
        f"📦 {hechos} de {total} archivo(s)",
    ]
    if nota:
        lineas.append(nota)
    return truncate("\n".join(lineas), 900)


async def _lote_editar(panel, texto: str) -> None:
    """Edita el mensaje del lote sin romper la descarga si Telegram falla."""
    if panel is None:
        return
    try:
        await panel.edit_text(texto)
    except RetryAfter as exc:
        await asyncio.sleep(float(getattr(exc, "retry_after", 3) or 3))
    except TelegramError:
        pass


async def _lote_mandar(
    update: Update,
    files: list[dict],
    etiqueta: str,
    bajar,
    limite: int | None,
    pausa: float,
    aviso: str = "",
    prefijo: str = "lote-",
) -> None:
    """Manda los archivos uno por uno, con pausa y barra de progreso.

    Si uno falla (vacío, cuota, enlace caído, Telegram se queja) se apunta en
    el mismo mensaje y se sigue con el siguiente: un archivo malo no tumba la
    lista entera.
    """
    message = update.effective_message
    total = len(files) if limite is None else min(len(files), limite)
    cabeza = aviso.strip() or f"📥 {etiqueta}"
    if not aviso and len(files) > total:
        cabeza += f"\n(te mando los primeros {total}, uno por uno)"
    panel = None
    if total > 1:
        panel = await message.reply_text(_lote_texto(cabeza, 0, total, "⏳ Empezando…"))
    fallos: list[tuple[str, str]] = []
    enviados = 0
    vistos = 0
    arrancado = False
    cancelado = False
    job = None
    try:
        async with download_task(update, etiqueta) as job:
            arrancado = True
            with tempfile.TemporaryDirectory(prefix=prefijo) as folder:
                for index, item in enumerate(files[:total], 1):
                    nombre = str(item.get("name") or item.get("id") or "archivo")
                    ruta = (item.get("ruta") or "").strip()
                    sitio = f" · {ruta[:30]}" if ruta else ""
                    job.stage = f"{etiqueta} · archivo {index}/{total}{sitio}"
                    await _lote_editar(
                        panel,
                        _lote_texto(
                            cabeza, index - 1, total, f"⏳ {index}/{total}: {nombre[:50]}"
                        ),
                    )
                    path = None
                    try:
                        path = await asyncio.to_thread(bajar, item, folder, job)
                        _dl_check(job)
                        info = {
                            "title": path.stem[:150],
                            "ext": path.suffix.lstrip(".").lower(),
                            "extractor_key": f"{etiqueta} · {index}/{total}{sitio}",
                        }
                        await _redes_entregar(message, job, {"path": path, "info": info})
                        enviados += 1
                        nota = f"✅ {index}/{total}: {nombre[:50]}"
                    except DownloadCancelled:
                        cancelado = True
                        raise
                    except (CommandError, TelegramError) as exc:
                        if isinstance(exc, RetryAfter):
                            await asyncio.sleep(
                                float(getattr(exc, "retry_after", 5) or 5)
                            )
                        fallos.append((nombre, str(exc) or exc.__class__.__name__))
                        nota = f"⚠️ {index}/{total}: {nombre[:50]} falló, sigo"
                    finally:
                        if path is not None:
                            path.unlink(missing_ok=True)
                    vistos = index
                    await _lote_editar(panel, _lote_texto(cabeza, index, total, nota))
                    if index < total:
                        job.stage = f"{etiqueta} · {index}/{total} · siguiente"
                        await asyncio.sleep(pausa)
    finally:
        if job is not None and getattr(job, "cancelled", False):
            cancelado = True
        if panel is not None:
            if not arrancado:
                try:
                    await panel.delete()
                except TelegramError:
                    pass
            elif cancelado:
                await _lote_editar(
                    panel,
                    _lote_texto(
                        cabeza, vistos, total, "⛔️ Detenida. Lo enviado, enviado."
                    ),
                )
            elif fallos:
                resumen = [
                    f"• {who[:60]} — {why[:120]}" for who, why in fallos[:LOTE_FALLOS]
                ]
                if len(fallos) > LOTE_FALLOS:
                    resumen.append(f"… y {len(fallos) - LOTE_FALLOS} más.")
                await _lote_editar(
                    panel,
                    _lote_texto(
                        f"🏁 {etiqueta}",
                        total,
                        total,
                        f"⚠️ Fallaron {len(fallos)}:\n" + "\n".join(resumen),
                    ),
                )
            else:
                await _lote_editar(
                    panel,
                    _lote_texto(
                        f"🏁 {etiqueta}",
                        total,
                        total,
                        f"✅ {enviados} de {total} enviado(s).",
                    ),
                )
    if enviados == 0 and fallos:
        if total == 1:
            raise CommandError(fallos[0][1])
        raise CommandError(
            "No pude bajar ninguno de los archivos:\n"
            + "\n".join(
                f"• {who[:60]} — {why[:120]}" for who, why in fallos[:LOTE_FALLOS]
            )
        )


async def _gdrive_mandar(
    update: Update,
    files: list[dict],
    etiqueta: str,
    limite: int | None = GDRIVE_MAX_FILES,
    aviso: str = "",
) -> None:
    """Manda los archivos de Drive uno por uno y con progreso."""
    await _lote_mandar(
        update,
        files,
        etiqueta,
        _gdrive_bajar,
        limite,
        GDRIVE_PAUSA,
        aviso=aviso,
        prefijo="drive-",
    )


async def _gdrive_bajar_todo(update: Update, folder_id: str, nombre: str = "") -> None:
    """«all»: baja todo, carpeta por carpeta y archivo por archivo."""
    files = await asyncio.to_thread(_gdrive_arbol, folder_id, nombre)
    if not files:
        raise CommandError("No encontré archivos dentro de esa carpeta.")
    rutas: list[str] = []
    for item in files:
        ruta = item.get("ruta") or ""
        if ruta not in rutas:
            rutas.append(ruta)
    carpetas = max(1, len([ruta for ruta in rutas if ruta]))
    aviso = [
        f"⬇️ {len(files)} archivo(s) en {carpetas} carpeta(s).",
        "Te los mando uno por uno, carpeta por carpeta.",
    ]
    if len(files) >= GDRIVE_TODO_MAX:
        aviso.append(
            f"(Me quedo con los primeros {GDRIVE_TODO_MAX}; para el resto "
            "pásame la carpeta concreta.)"
        )
    await _gdrive_mandar(
        update, files, "Google Drive · todo", limite=None, aviso="\n".join(aviso)
    )


async def _gdrive_descargar(update: Update, link: str, extra: str) -> None:
    """Tronco de /descargar para enlaces de Google Drive."""
    message = update.effective_message
    part = _gdrive_parte(link)
    if not part:
        raise CommandError(
            "Ese enlace de Drive no trae carpeta ni archivo. Copia el enlace "
            "completo (drive.google.com/drive/folders/…)."
        )
    kind, ident = part
    if kind == "file":
        await _gdrive_mandar(
            update,
            [{"id": ident, "name": "", "folder": False}],
            "Google Drive · archivo",
        )
        return
    choice = (extra or "").strip().lower()
    entries = await asyncio.to_thread(_gdrive_listar, ident)
    if not entries:
        raise CommandError(
            "Esa carpeta está vacía o no es pública (en Drive: Compartir → "
            "«Cualquier persona con el enlace»)."
        )
    if choice in ("todo", "all", "todos", "*"):
        await _gdrive_bajar_todo(update, ident)
        return
    if choice:
        try:
            picked = entries[int(choice) - 1]
        except (ValueError, IndexError):
            raise CommandError(
                f"Elige un número del 1 al {len(entries)} "
                "(o «all» para bajarlo todo, subcarpetas incluidas)."
            )
        if picked["folder"]:
            inside = await asyncio.to_thread(_gdrive_listar, picked["id"])
            if not inside:
                raise CommandError(f"«{picked['name']}» está vacía o no es pública.")
            await message.reply_text(
                _gdrive_mensaje(picked["name"], inside, picked["id"]),
                reply_markup=_gdrive_botones(
                    inside, picked["id"], nombre=picked["name"]
                ),
            )
            return
        await _gdrive_mandar(
            update, [picked], f"Google Drive · {picked['name'][:40]}"
        )
        return
    direct = [item for item in entries if not item["folder"]]
    if len(entries) == 1 and direct:
        await _gdrive_mandar(
            update, direct, f"Google Drive · {direct[0]['name'][:40]}"
        )
        return
    await message.reply_text(
        _gdrive_mensaje("Carpeta de Google Drive", entries, ident),
        reply_markup=_gdrive_botones(entries, ident, nombre="Carpeta de Google Drive"),
    )


async def on_gdrive_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Botón del listado de Drive: abre la carpeta o manda lo elegido."""
    query = update.callback_query
    if query is None:
        return
    payload = _GDRIVE_PEDIDOS.get((query.data or "")[3:])
    if not payload:
        await query.answer(
            "Ese botón caducó (o el bot se reinició): vuelve a pasar el enlace "
            "con /descargar.",
            show_alert=True,
        )
        return
    message = update.effective_message
    kind = payload["kind"]
    try:
        if kind == "page":
            entries = payload.get("entries") or []
            page = int(payload.get("page") or 0)
            nombre = payload.get("name") or "Carpeta de Google Drive"
            await query.answer()
            text = _gdrive_mensaje(nombre, entries, payload["id"], page=page)
            markup = _gdrive_botones(entries, payload["id"], page=page, nombre=nombre)
            try:
                await query.edit_message_text(text, reply_markup=markup)
            except TelegramError:
                await message.reply_text(text, reply_markup=markup)
            return
        if kind == "folder":
            await query.answer("📂 Abriendo la carpeta…")
            inside = await asyncio.to_thread(_gdrive_listar, payload["id"])
            if not inside:
                text = (
                    "Esa carpeta está vacía o no es pública (en Drive: "
                    "Compartir → «Cualquier persona con el enlace»)."
                )
                try:
                    await query.edit_message_text(text)
                except TelegramError:
                    await message.reply_text(text)
                return
            text = _gdrive_mensaje(payload["name"], inside, payload["id"])
            markup = _gdrive_botones(inside, payload["id"], nombre=payload["name"])
            try:
                await query.edit_message_text(text, reply_markup=markup)
            except TelegramError:
                await message.reply_text(text, reply_markup=markup)
            return
        await query.answer("⬇️ Preparando la descarga…")
        if kind == "all":
            await _gdrive_bajar_todo(
                update, payload["id"], "" if payload["name"] == "todo" else payload["name"]
            )
            return
        await _gdrive_mandar(
            update,
            [{"id": payload["id"], "name": payload["name"], "folder": False}],
            f"Google Drive · {payload['name'][:40]}",
        )
    except DownloadCancelled:
        return
    except CommandError as exc:
        await message.reply_text(f"⚠️ {exc}")


# --------------------------------------------------------------------------
# MediaFire: carpetas públicas, con la API 1.4 (sin clave) y el listado con
# botones igual que en Google Drive. Esa API entrega los archivos y las
# subcarpetas en JSON; el enlace de descarga directa sigue saliendo de la
# página del archivo, que es la que lo firma.
# --------------------------------------------------------------------------
MF_API = "https://www.mediafire.com/api/1.4/folder/get_content.php"
MF_MAX_FILES = 10  # archivos que manda de una vez
MF_PAGINA = 10  # entradas por página del listado (con ◀️ ▶️)
MF_TODO_MAX = 150  # archivos que manda con «all» (tope de seguridad)
MF_TODO_CARPETAS = 150  # carpetas que recorre con «all»
MF_TODO_DEPTH = 8  # niveles que baja con «all»
MF_PAUSA = 2.0  # segundos entre archivo y archivo para no saturar el chat
MF_TIMEOUT = 40
MF_MAX_CHUNKS = 40  # tandas de 100 entradas por carpeta
# Igual que en Drive: el identificador no cabe en callback_data (64 bytes).
_MF_PEDIDOS: dict[str, dict] = {}
MEDIAFIRE_DOMINIOS = ("mediafire.com",)
MEDIAFIRE_RUTA = re.compile(r"/(folder|file|file_premium|view)/([A-Za-z0-9]{4,})", re.I)


def _mediafire_es(url: str) -> bool:
    host = _redes_host(url)
    return any(host == d or host.endswith("." + d) for d in MEDIAFIRE_DOMINIOS)


def _mediafire_parte(url: str) -> tuple[str, str] | None:
    """(«folder» o «file», clave) de un enlace de MediaFire, o None."""
    path = urlsplit(url).path or ""
    found = MEDIAFIRE_RUTA.search(path)
    if not found:
        return None
    kind = "folder" if found.group(1).lower() == "folder" else "file"
    return kind, found.group(2)


def _mediafire_api(folder_key: str, tipo: str, chunk: int = 1) -> dict:
    """Una tanda del contenido de una carpeta pública (100 entradas)."""
    url = _build_url(
        MF_API,
        {
            "folder_key": folder_key,
            "content_type": tipo,
            "chunk": chunk,
            "response_format": "json",
            "version": "1.5",
        },
    )
    status, body, _ = _fetch_url(url, "application/json", MF_TIMEOUT)
    if status != 200 or not body:
        raise CommandError(f"MediaFire respondió HTTP {status} al abrir esa carpeta.")
    try:
        data = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        raise CommandError("MediaFire devolvió algo que no es JSON.")
    response = (data if isinstance(data, dict) else {}).get("response") or {}
    content = response.get("folder_content")
    if not isinstance(content, dict):
        detail = str(response.get("message") or "sin detalle")
        if "access denied" in detail.lower():
            raise CommandError(
                "Esa carpeta de MediaFire no es pública o ya no existe."
            )
        raise CommandError(f"MediaFire no me dio esa carpeta ({detail}).")
    return content


def _mediafire_listar(folder_key: str) -> list[dict]:
    """Entradas de una carpeta pública: clave, nombre, si es carpeta y peso."""
    entries: list[dict] = []
    for tipo in ("folders", "files"):
        chunk = 1
        while chunk <= MF_MAX_CHUNKS:
            try:
                content = _mediafire_api(folder_key, tipo, chunk)
            except CommandError:
                if chunk == 1:
                    raise
                break
            items = content.get(tipo) or []
            for item in items:
                if not isinstance(item, dict):
                    continue
                if tipo == "folders":
                    key = str(item.get("folderkey") or "")
                    if not key:
                        continue
                    entries.append(
                        {
                            "id": key,
                            "name": str(item.get("name") or "sin nombre"),
                            "folder": True,
                        }
                    )
                    continue
                key = str(item.get("quickkey") or "")
                if not key:
                    continue
                links = item.get("links") if isinstance(item.get("links"), dict) else {}
                entries.append(
                    {
                        "id": key,
                        "name": str(item.get("filename") or "sin nombre"),
                        "folder": False,
                        "link": str(links.get("normal_download") or ""),
                        "size": str(item.get("size") or ""),
                    }
                )
            if str(content.get("more_chunks") or "no") != "yes" or not items:
                break
            chunk += 1
    return entries


def _mediafire_arbol(folder_key: str, nombre: str = "") -> list[dict]:
    """Todos los archivos de una carpeta y de sus subcarpetas, en orden."""
    pending: list[tuple[str, str, int]] = [(folder_key, nombre, 0)]
    files: list[dict] = []
    visited = 0
    while pending and visited < MF_TODO_CARPETAS:
        if len(files) >= MF_TODO_MAX:
            break
        current, ruta, level = pending.pop(0)
        visited += 1
        try:
            entries = _mediafire_listar(current)
        except CommandError:
            continue
        for item in entries:
            if item["folder"]:
                if level < MF_TODO_DEPTH:
                    sub = f"{ruta} / {item['name']}" if ruta else item["name"]
                    pending.append((item["id"], sub, level + 1))
                continue
            if len(files) >= MF_TODO_MAX:
                break
            files.append({**item, "ruta": ruta})
    return files


def _mediafire_directo(item: dict) -> str:
    """Enlace directo que MediaFire firma para un archivo de la carpeta."""
    link = (item.get("link") or "").strip()
    if link and _redes_host(link).startswith("download"):
        return link
    if not link:
        key = quote(str(item["id"]), safe="")
        link = f"https://www.mediafire.com/file/{key}/file"
    return _mediafire_blocking(link)["download"]


def _mediafire_bajar(item: dict, folder: str, job: DownloadJob) -> Path:
    """Baja un archivo público de MediaFire al disco, con progreso."""
    name = (item.get("name") or "").strip()
    job.stage = f"MediaFire · enlace de {(name or 'el archivo')[:40]}"
    direct = _mediafire_directo(item)
    target = Path(folder) / _gdrive_nombre(name or str(item["id"]))
    headers = {"User-Agent": USER_AGENT, "Referer": "https://www.mediafire.com/"}
    job.stage = f"Descargando {(name or 'el archivo')[:50]}"
    try:
        with urlopen(Request(direct, headers=headers), timeout=MF_TIMEOUT) as response:
            kind = (response.headers.get("Content-Type") or "").lower()
            if "text/html" in kind:
                raise CommandError(
                    "MediaFire devolvió una página en vez del archivo "
                    "(¿el enlace caducó o el archivo está bloqueado?)."
                )
            total = int(response.headers.get("Content-Length") or 0)
            done = 0
            with target.open("wb") as handle:
                while True:
                    if job.cancelled:
                        raise DownloadCancelled("Descarga cancelada ⛔️")
                    chunk = response.read(512 * 1024)
                    if not chunk:
                        break
                    handle.write(chunk)
                    done += len(chunk)
                    job.track(done, total)
    except DownloadCancelled:
        raise
    except CommandError:
        raise
    except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
        raise CommandError(f"MediaFire no dejó bajar el archivo ({exc}).")
    if not (target.is_file() and target.stat().st_size):
        raise CommandError("MediaFire entregó el archivo vacío.")
    return target


def _mediafire_paginas(entries: list[dict]) -> int:
    """Cuántas páginas ocupa el listado de una carpeta."""
    return max(1, (len(entries) + MF_PAGINA - 1) // MF_PAGINA)


def _mediafire_peso(item: dict) -> str:
    try:
        size = int(item.get("size") or 0)
    except (TypeError, ValueError):
        return ""
    return f" · {_oplo_size(size)}" if size else ""


def mediafire_folder_url(folder_key: str) -> str:
    return f"https://www.mediafire.com/folder/{folder_key}"


def _mediafire_mensaje(
    nombre: str, entries: list[dict], folder_key: str, page: int = 0
) -> str:
    """Listado numerado de una página de la carpeta, con la pista para seguir."""
    total = _mediafire_paginas(entries)
    page = max(0, min(page, total - 1))
    window = entries[page * MF_PAGINA : (page + 1) * MF_PAGINA]
    folders = sum(1 for item in entries if item["folder"])
    files = len(entries) - folders
    lines = [f"📁 {nombre[:120]}", f"📂 {folders} carpeta(s) · 📄 {files} archivo(s)"]
    if total > 1:
        lines.append(f"Página {page + 1} de {total}")
    lines.append("")
    for offset, item in enumerate(window):
        index = page * MF_PAGINA + offset + 1
        icon = "📂" if item["folder"] else "📄"
        peso = "" if item["folder"] else _mediafire_peso(item)
        lines.append(f"{index}. {icon} {item['name'][:80]}{peso}")
    if total > 1:
        lines.append("")
        lines.append("◀️ ▶️ para pasar de página.")
    lines.append("")
    if files:
        lines.append("👇 Toca abajo el archivo que quieras o «todo» para bajarlos todos.")
    else:
        lines.append("👇 Toca abajo la carpeta que quieras abrir.")
    lines.append(f"También puedes escribirlo: /mediafire {mediafire_folder_url(folder_key)} <número>")
    return truncate("\n".join(lines), 3800)


def _mediafire_botones(
    entries: list[dict], folder_key: str, page: int = 0, nombre: str = ""
) -> InlineKeyboardMarkup | None:
    """Botones de una página: archivos, carpetas, «todo» y ◀️ ▶️ si hace falta."""
    if len(_MF_PEDIDOS) > 800:
        _MF_PEDIDOS.clear()
    total = _mediafire_paginas(entries)
    page = max(0, min(page, total - 1))
    window = entries[page * MF_PAGINA : (page + 1) * MF_PAGINA]
    rows: list[list[InlineKeyboardButton]] = []
    for offset, item in enumerate(window):
        index = page * MF_PAGINA + offset + 1
        token = uuid.uuid4().hex[:8]
        _MF_PEDIDOS[token] = {
            "kind": "folder" if item["folder"] else "file",
            "id": item["id"],
            "name": item["name"],
            "link": item.get("link") or "",
        }
        icon = "📂" if item["folder"] else "📄"
        rows.append(
            [
                InlineKeyboardButton(
                    f"{icon} {index}. {item['name']}"[:64], callback_data=f"mf:{token}"
                )
            ]
        )
    if any(not item["folder"] for item in entries):
        token = uuid.uuid4().hex[:8]
        _MF_PEDIDOS[token] = {"kind": "all", "id": folder_key, "name": "todo"}
        rows.append(
            [
                InlineKeyboardButton(
                    "⬇️ Descargar todo (carpetas incluidas)", callback_data=f"mf:{token}"
                )
            ]
        )
    if total > 1:
        nav: list[InlineKeyboardButton] = []
        for target, etiqueta in ((page - 1, "◀️ Anterior"), (page + 1, "Siguiente ▶️")):
            if not 0 <= target < total:
                continue
            token = uuid.uuid4().hex[:8]
            _MF_PEDIDOS[token] = {
                "kind": "page",
                "id": folder_key,
                "name": nombre,
                "page": target,
                "entries": entries,
            }
            nav.append(InlineKeyboardButton(etiqueta, callback_data=f"mf:{token}"))
        rows.append(nav)
    return InlineKeyboardMarkup(rows) if rows else None


async def _mediafire_mandar(
    update: Update,
    files: list[dict],
    etiqueta: str,
    limite: int | None = MF_MAX_FILES,
    aviso: str = "",
) -> None:
    """Manda los archivos de MediaFire uno por uno y con progreso."""
    await _lote_mandar(
        update,
        files,
        etiqueta,
        _mediafire_bajar,
        limite,
        MF_PAUSA,
        aviso=aviso,
        prefijo="mediafire-",
    )


async def _mediafire_bajar_todo(
    update: Update, folder_key: str, nombre: str = ""
) -> None:
    """«all»: baja todo, carpeta por carpeta y archivo por archivo."""
    files = await asyncio.to_thread(_mediafire_arbol, folder_key, nombre)
    if not files:
        raise CommandError("No encontré archivos dentro de esa carpeta.")
    rutas: list[str] = []
    for item in files:
        ruta = item.get("ruta") or ""
        if ruta not in rutas:
            rutas.append(ruta)
    carpetas = max(1, len([ruta for ruta in rutas if ruta]))
    aviso = [
        f"⬇️ {len(files)} archivo(s) en {carpetas} carpeta(s).",
        "Te los mando uno por uno, carpeta por carpeta.",
    ]
    if len(files) >= MF_TODO_MAX:
        aviso.append(
            f"(Me quedo con los primeros {MF_TODO_MAX}; para el resto "
            "pásame la carpeta concreta.)"
        )
    await _mediafire_mandar(
        update, files, "MediaFire · todo", limite=None, aviso="\n".join(aviso)
    )


async def _mediafire_descargar(update: Update, link: str, extra: str) -> None:
    """Tronco de /mediafire y /descargar para enlaces de MediaFire."""
    message = update.effective_message
    part = _mediafire_parte(link)
    if not part:
        raise CommandError(
            "Ese enlace de MediaFire no trae archivo ni carpeta. Copia el "
            "enlace completo (mediafire.com/folder/… o mediafire.com/file/…)."
        )
    kind, ident = part
    if kind == "file":
        info = await asyncio.to_thread(_mediafire_blocking, link)
        await _mediafire_mandar(
            update,
            [
                {
                    "id": ident,
                    "name": info["name"],
                    "folder": False,
                    "link": info["download"],
                }
            ],
            f"MediaFire · {info['name'][:40]}",
        )
        return
    choice = (extra or "").strip().lower()
    entries = await asyncio.to_thread(_mediafire_listar, ident)
    if not entries:
        raise CommandError(
            "Esa carpeta está vacía o no es pública (en MediaFire: clic derecho "
            "en la carpeta → «Share folder» → «Anyone with the link»)."
        )
    if choice in ("todo", "all", "todos", "*"):
        await _mediafire_bajar_todo(update, ident)
        return
    if choice:
        try:
            picked = entries[int(choice) - 1]
        except (ValueError, IndexError):
            raise CommandError(
                f"Elige un número del 1 al {len(entries)} "
                "(o «all» para bajarlo todo, subcarpetas incluidas)."
            )
        if picked["folder"]:
            inside = await asyncio.to_thread(_mediafire_listar, picked["id"])
            if not inside:
                raise CommandError(f"«{picked['name']}» está vacía o no es pública.")
            await message.reply_text(
                _mediafire_mensaje(picked["name"], inside, picked["id"]),
                reply_markup=_mediafire_botones(
                    inside, picked["id"], nombre=picked["name"]
                ),
            )
            return
        await _mediafire_mandar(
            update, [picked], f"MediaFire · {picked['name'][:40]}"
        )
        return
    direct = [item for item in entries if not item["folder"]]
    if len(entries) == 1 and direct:
        await _mediafire_mandar(
            update, direct, f"MediaFire · {direct[0]['name'][:40]}"
        )
        return
    await message.reply_text(
        _mediafire_mensaje("Carpeta de MediaFire", entries, ident),
        reply_markup=_mediafire_botones(entries, ident, nombre="Carpeta de MediaFire"),
    )


async def on_mediafire_callback(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """Botón del listado de MediaFire: abre la carpeta o manda lo elegido."""
    query = update.callback_query
    if query is None:
        return
    payload = _MF_PEDIDOS.get((query.data or "")[3:])
    if not payload:
        await query.answer(
            "Ese botón caducó (o el bot se reinició): vuelve a pasar el enlace "
            "con /mediafire.",
            show_alert=True,
        )
        return
    message = update.effective_message
    kind = payload["kind"]
    try:
        if kind == "page":
            entries = payload.get("entries") or []
            page = int(payload.get("page") or 0)
            nombre = payload.get("name") or "Carpeta de MediaFire"
            await query.answer()
            text = _mediafire_mensaje(nombre, entries, payload["id"], page=page)
            markup = _mediafire_botones(
                entries, payload["id"], page=page, nombre=nombre
            )
            try:
                await query.edit_message_text(text, reply_markup=markup)
            except TelegramError:
                await message.reply_text(text, reply_markup=markup)
            return
        if kind == "folder":
            await query.answer("📂 Abriendo la carpeta…")
            inside = await asyncio.to_thread(_mediafire_listar, payload["id"])
            if not inside:
                text = (
                    "Esa carpeta está vacía o no es pública (en MediaFire: "
                    "«Share folder» → «Anyone with the link»)."
                )
                try:
                    await query.edit_message_text(text)
                except TelegramError:
                    await message.reply_text(text)
                return
            text = _mediafire_mensaje(payload["name"], inside, payload["id"])
            markup = _mediafire_botones(inside, payload["id"], nombre=payload["name"])
            try:
                await query.edit_message_text(text, reply_markup=markup)
            except TelegramError:
                await message.reply_text(text, reply_markup=markup)
            return
        await query.answer("⬇️ Preparando la descarga…")
        if kind == "all":
            await _mediafire_bajar_todo(
                update,
                payload["id"],
                "" if payload["name"] == "todo" else payload["name"],
            )
            return
        await _mediafire_mandar(
            update,
            [
                {
                    "id": payload["id"],
                    "name": payload["name"],
                    "folder": False,
                    "link": payload.get("link") or "",
                }
            ],
            f"MediaFire · {payload['name'][:40]}",
        )
    except DownloadCancelled:
        return
    except CommandError as exc:
        await message.reply_text(f"⚠️ {exc}")


async def _redes_descargar(
    update: Update, context: ContextTypes.DEFAULT_TYPE, plataforma: str
) -> None:
    """Tronco común de /descargar y de los atajos por plataforma."""
    etiqueta = REDES_PLATAFORMAS[plataforma][1]
    usage = f"/{plataforma} <enlace>"
    if plataforma == "descargar":
        usage = "/descargar <enlace> [número|all]\n\n" + REDES_AYUDA
    raw = require_args(context, usage)
    chunks = raw.strip().split()
    link = chunks[0]
    extra = " ".join(chunks[1:])
    if not re.match(r"^[a-z][a-z0-9+.-]*://", link, re.I):
        link = "https://" + link.lstrip("/")
    if plataforma != "descargar":
        host = _redes_host(link)
        dominios = REDES_PLATAFORMAS[plataforma][0]
        if not any(host == d or host.endswith("." + d) for d in dominios):
            raise CommandError(
                f"Ese enlace no es de {etiqueta}. Para cualquier otro sitio "
                "usa /descargar."
            )
    if _gdrive_es(link):
        await _gdrive_descargar(update, link, extra)
        return
    if _mediafire_es(link):
        await _mediafire_descargar(update, link, extra)
        return
    if _threads_es(link):
        await _threads_descargar(update, link)
        return
    message = update.effective_message
    try:
        async with download_task(update, f"{etiqueta} · descarga") as job:
            with tempfile.TemporaryDirectory(prefix="redes-") as folder:
                item = await asyncio.to_thread(_redes_bajar, link, folder, job)
                _dl_check(job)
                await _redes_entregar(message, job, item)
    except DownloadCancelled:
        raise
    except CommandError as exc:
        if plataforma == "discord":
            raise CommandError(
                f"{exc}\n\n💡 De Discord solo puedo bajar archivos con enlace "
                "directo (cdn.discordapp.com o media.discordapp.net): los "
                "canales piden sesión."
            ) from exc
        raise


async def cmd_descargar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _redes_descargar(update, context, "descargar")


async def cmd_reddit(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _redes_descargar(update, context, "reddit")


async def cmd_discord(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _redes_descargar(update, context, "discord")


async def cmd_x(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _redes_descargar(update, context, "x")


async def cmd_threads(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _redes_descargar(update, context, "threads")


async def cmd_vimeo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _redes_descargar(update, context, "vimeo")


async def cmd_twitch(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _redes_descargar(update, context, "twitch")


async def cmd_soundcloud(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _redes_descargar(update, context, "soundcloud")


async def cmd_dailymotion(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _redes_descargar(update, context, "dailymotion")


async def cmd_rumble(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _redes_descargar(update, context, "rumble")


async def cmd_bilibili(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _redes_descargar(update, context, "bilibili")


# ---------------------------------------------------------------------------
# Economía RPG: monedas, gacha, waifus, tienda, banco y duelos.
# La base de personajes vive en personajes.json del repositorio y se descarga
# en caliente con _fetch_url: el servidor no clona nada, solo baja el JSON.
# ---------------------------------------------------------------------------
PERSONAJES_URL = (
    "https://raw.githubusercontent.com/Andresv27728/Bot.python/main/personajes.json"
)
PERSONAJES_TTL = 6 * 3600  # segundos que vale la base antes de volver a bajarla
_PERSONAJES: list[dict] = []
_PERSONAJES_CARGADO = 0.0

RAREZAS: dict[str, dict] = {
    "comun": {
        "nombre": "Común",
        "icono": "⚪",
        "peso": 50,
        "poder": 12,
        "valor": 120,
        "xp": 12,
    },
    "raro": {
        "nombre": "Raro",
        "icono": "🔵",
        "peso": 27,
        "poder": 32,
        "valor": 450,
        "xp": 30,
    },
    "epico": {
        "nombre": "Épico",
        "icono": "🟣",
        "peso": 15,
        "poder": 70,
        "valor": 1400,
        "xp": 70,
    },
    "legendario": {
        "nombre": "Legendario",
        "icono": "🟡",
        "peso": 6,
        "poder": 150,
        "valor": 5000,
        "xp": 160,
    },
    "mitico": {
        "nombre": "Mítico",
        "icono": "🔴",
        "peso": 2,
        "poder": 320,
        "valor": 16000,
        "xp": 350,
    },
}
RPG_ORDEN = ("comun", "raro", "epico", "legendario", "mitico")
RPG_GACHA = 350  # monedas por tirada
RPG_DIARIO = 400  # base de la recompensa diaria
RPG_DIARIO_ESPERA = 24 * 3600
RPG_TRABAJO_ESPERA = 30 * 60
RPG_AVENTURA_ESPERA = 45 * 60
RPG_DUELO_ESPERA = 3 * 60
RPG_NIVEL_XP = 250  # xp para el nivel 2; sube 120 por nivel
RPG_EQUIPO = 3  # personajes que cuentan para el poder
RPG_NIVEL_MAX = 50
RPG_VENTA_PCT = 0.30  # /vender paga el 30 % del valor de referencia
RPG_DUP_PCT = 0.20  # reembolso de un personaje repetido (gacha o cofre)
RPG_COCINA_ESPERA = 10 * 60  # segundos entre recetas

_PERSONAJES_FALLBACK: list[dict] = [
    {"id": "fb-naruto", "nombre": "Naruto Uzumaki", "serie": "Naruto", "genero": "male", "rareza": "legendario", "imagen": ""},
    {"id": "fb-sasuke", "nombre": "Sasuke Uchiha", "serie": "Naruto", "genero": "male", "rareza": "epico", "imagen": ""},
    {"id": "fb-sakura", "nombre": "Sakura Haruno", "serie": "Naruto", "genero": "female", "rareza": "raro", "imagen": ""},
    {"id": "fb-luffy", "nombre": "Monkey D. Luffy", "serie": "One Piece", "genero": "male", "rareza": "mitico", "imagen": ""},
    {"id": "fb-zoro", "nombre": "Roronoa Zoro", "serie": "One Piece", "genero": "male", "rareza": "legendario", "imagen": ""},
    {"id": "fb-nami", "nombre": "Nami", "serie": "One Piece", "genero": "female", "rareza": "epico", "imagen": ""},
    {"id": "fb-robin", "nombre": "Nico Robin", "serie": "One Piece", "genero": "female", "rareza": "epico", "imagen": ""},
    {"id": "fb-goku", "nombre": "Son Goku", "serie": "Dragon Ball", "genero": "male", "rareza": "mitico", "imagen": ""},
    {"id": "fb-vegeta", "nombre": "Vegeta", "serie": "Dragon Ball", "genero": "male", "rareza": "legendario", "imagen": ""},
    {"id": "fb-bulma", "nombre": "Bulma", "serie": "Dragon Ball", "genero": "female", "rareza": "raro", "imagen": ""},
    {"id": "fb-levi", "nombre": "Levi Ackerman", "serie": "Shingeki no Kyojin", "genero": "male", "rareza": "mitico", "imagen": ""},
    {"id": "fb-mikasa", "nombre": "Mikasa Ackerman", "serie": "Shingeki no Kyojin", "genero": "female", "rareza": "legendario", "imagen": ""},
    {"id": "fb-gojo", "nombre": "Satoru Gojo", "serie": "Jujutsu Kaisen", "genero": "male", "rareza": "mitico", "imagen": ""},
    {"id": "fb-nobara", "nombre": "Nobara Kugisaki", "serie": "Jujutsu Kaisen", "genero": "female", "rareza": "epico", "imagen": ""},
    {"id": "fb-tanjiro", "nombre": "Tanjiro Kamado", "serie": "Kimetsu no Yaiba", "genero": "male", "rareza": "legendario", "imagen": ""},
    {"id": "fb-nezuko", "nombre": "Nezuko Kamado", "serie": "Kimetsu no Yaiba", "genero": "female", "rareza": "legendario", "imagen": ""},
    {"id": "fb-zenitsu", "nombre": "Zenitsu Agatsuma", "serie": "Kimetsu no Yaiba", "genero": "male", "rareza": "raro", "imagen": ""},
    {"id": "fb-rem", "nombre": "Rem", "serie": "Re:Zero", "genero": "female", "rareza": "legendario", "imagen": ""},
    {"id": "fb-emilia", "nombre": "Emilia", "serie": "Re:Zero", "genero": "female", "rareza": "epico", "imagen": ""},
    {"id": "fb-asuna", "nombre": "Asuna Yuuki", "serie": "Sword Art Online", "genero": "female", "rareza": "epico", "imagen": ""},
    {"id": "fb-kirito", "nombre": "Kirito", "serie": "Sword Art Online", "genero": "male", "rareza": "raro", "imagen": ""},
    {"id": "fb-frieren", "nombre": "Frieren", "serie": "Sousou no Frieren", "genero": "female", "rareza": "legendario", "imagen": ""},
    {"id": "fb-fern", "nombre": "Fern", "serie": "Sousou no Frieren", "genero": "female", "rareza": "epico", "imagen": ""},
    {"id": "fb-anime", "nombre": "Anya Forger", "serie": "Spy x Family", "genero": "female", "rareza": "epico", "imagen": ""},
]

RPG_TRABAJOS = (
    "repartidor de ramen",
    "cazador de demonios",
    "mesero del Maid Café",
    "domador de slimes",
    "minero de cristales",
    "profesor de la Academia Ninja",
    "guardaespaldas de la tsundere",
    "herrero de katanas",
    "cocinero del Baratie",
    "recolector de hierbas mágicas",
    "entrenador de Pokémon",
    "cartógrafo del Mundo Perdido",
    "bardo en la taberna del gremio",
    "limpiabotas de la secta oscura",
    "repartidor de pizzas a domicilio ninja",
)

RPG_ENEMIGOS = (
    ("un slime gigante", 40),
    ("un goblin ladrón", 90),
    ("un esqueleto con espada oxidada", 160),
    ("una araña del bosque oscuro", 240),
    ("un ogro de las montañas", 330),
    ("un caballero caído", 430),
    ("un titán de 15 metros", 560),
    ("un dragón adolescente", 720),
)

RPG_ITEMS: dict[str, dict] = {
    "pocion": {
        "nombre": "Poción de energía",
        "icono": "🧪",
        "precio": 250,
        "desc": "quita las esperas de diario, trabajo y aventura",
    },
    "bebida": {
        "nombre": "Bebida energética",
        "icono": "🥤",
        "precio": 400,
        "desc": "+120 XP al instante",
    },
    "amuleto": {
        "nombre": "Amuleto de la suerte",
        "icono": "🍀",
        "precio": 1800,
        "desc": "la próxima tirada sale rara o mejor",
    },
    "cofre": {
        "nombre": "Cofre misterioso",
        "icono": "🎁",
        "precio": 1200,
        "desc": "monedas o un personaje al azar",
    },
    "cofre_comun": {
        "nombre": "Cofre común",
        "icono": "📦",
        "precio": 800,
        "desc": "un personaje al azar (mínimo común)",
        "garantia": "comun",
    },
    "cofre_raro": {
        "nombre": "Cofre raro",
        "icono": "🛍️",
        "precio": 2200,
        "desc": "un personaje raro o mejor",
        "garantia": "raro",
    },
    "cofre_epico": {
        "nombre": "Cofre épico",
        "icono": "🎁",
        "precio": 5500,
        "desc": "un personaje épico o mejor",
        "garantia": "epico",
    },
    "cofre_mitico": {
        "nombre": "Cofre mítico",
        "icono": "💎",
        "precio": 12000,
        "desc": "un personaje legendario o mítico",
        "garantia": "legendario",
    },
    "armadura": {
        "nombre": "Armadura del héroe",
        "icono": "🛡",
        "precio": 2600,
        "desc": "+50 de poder en duelos y aventuras",
    },
    "espada": {
        "nombre": "Espada legendaria",
        "icono": "🗡",
        "precio": 3000,
        "desc": "+80 de poder en duelos y aventuras",
    },
    "trigo": {"nombre": "Trigo", "icono": "🌾", "precio": 50, "desc": "ingrediente de cocina"},
    "arroz": {"nombre": "Arroz", "icono": "🍚", "precio": 50, "desc": "ingrediente de cocina"},
    "huevo": {"nombre": "Huevo", "icono": "🥚", "precio": 100, "desc": "ingrediente de cocina"},
    "carne": {"nombre": "Carne", "icono": "🥩", "precio": 300, "desc": "ingrediente de cocina"},
    "hierba": {"nombre": "Hierba", "icono": "🌿", "precio": 150, "desc": "ingrediente de cocina y alquimia"},
    "zanahoria": {"nombre": "Zanahoria", "icono": "🥕", "precio": 50, "desc": "ingrediente de cocina"},
    "papa": {"nombre": "Papa", "icono": "🥔", "precio": 50, "desc": "ingrediente de cocina"},
    "manzana": {"nombre": "Manzana", "icono": "🍎", "precio": 60, "desc": "ingrediente de cocina"},
    "anillo": {
        "nombre": "Anillo de compromiso",
        "icono": "💍",
        "precio": 5000,
        "desc": "hace falta para /casar",
    },
}

RPG_LOGROS = (
    ("nivel2", "🥉 Primer paso", "llega al nivel 2", lambda p: _rpg_nivel_info(p.get("xp", 0))[0] >= 2),
    ("nivel10", "🏅 Veterano", "llega al nivel 10", lambda p: _rpg_nivel_info(p.get("xp", 0))[0] >= 10),
    ("nivel20", "👑 Leyenda", "llega al nivel 20", lambda p: _rpg_nivel_info(p.get("xp", 0))[0] >= 20),
    ("coleccion10", "🎴 Coleccionista", "reúne 10 personajes", lambda p: len(p.get("chars") or {}) >= 10),
    ("coleccion50", "📚 Otaku de élite", "reúne 50 personajes", lambda p: len(p.get("chars") or {}) >= 50),
    ("mitico1", "🔴 Cazador de mitos", "consigue un mítico", lambda p: any((v or {}).get("r") == "mitico" for v in (p.get("chars") or {}).values())),
    ("gacha25", "🎰 Adicto al gacha", "haz 25 tiradas", lambda p: int(p.get("gachas", 0)) >= 25),
    ("duelos5", "⚔️ Duelista", "gana 5 duelos", lambda p: int(p.get("victorias", 0)) >= 5),
    ("trabajos10", "💼 Asalariado", "trabaja 10 veces", lambda p: int(p.get("trabajos", 0)) >= 10),
    ("aventuras10", "🗺 Explorador", "completa 10 aventuras", lambda p: int(p.get("aventuras", 0)) >= 10),
    ("rico", "💎 Rico de verdad", "junta 10 000 monedas", lambda p: _rpg_total(p) >= 10000),
    ("casado", "💍 Prometido", "cásate con alguien", lambda p: bool(p.get("pareja"))),
)


def _rpg_nivel_info(xp: object) -> tuple[int, int, int]:
    """(nivel, xp dentro del nivel, xp que pide el siguiente)."""
    nivel = 1
    resto = max(0, int(xp or 0))
    necesita = RPG_NIVEL_XP
    while resto >= necesita and nivel < 99:
        resto -= necesita
        nivel += 1
        necesita = RPG_NIVEL_XP + (nivel - 1) * 120
    return nivel, resto, necesita


def _rpg_sumar_xp(perfil: dict, xp: int) -> int:
    """Suma XP y devuelve cuántos niveles subió (con bonus de monedas)."""
    antes = _rpg_nivel_info(perfil.get("xp", 0))[0]
    perfil["xp"] = max(0, int(perfil.get("xp", 0) or 0)) + max(0, int(xp))
    despues = _rpg_nivel_info(perfil["xp"])[0]
    subidos = max(0, despues - antes)
    if subidos:
        perfil["coins"] = max(0, int(perfil.get("coins", 0) or 0)) + subidos * 250
    return subidos


def _rpg_tiempo(segundos: object) -> str:
    total = max(0, int(segundos or 0))
    horas, resto = divmod(total, 3600)
    minutos, segs = divmod(resto, 60)
    if horas:
        return f"{horas} h {minutos} min"
    if minutos:
        return f"{minutos} min {segs} s"
    return f"{segs} s"


def _rpg_perfil_nuevo(nombre: str = "") -> dict:
    return {
        "nombre": (nombre or "")[:40],
        "coins": 600,
        "bank": 0,
        "xp": 0,
        "chars": {},
        "inv": {},
        "cd": {},
        "pareja": "",
        "racha": 0,
        "ultimo_diario": 0,
        "gachas": 0,
        "trabajos": 0,
        "aventuras": 0,
        "duelos": 0,
        "victorias": 0,
        "suerte": False,
        "pets": {},
        "clan": "",
        "oficios": {},
        "misiones": {},
        "creado": time.time(),
    }


def _rpg_normal(perfil: dict) -> dict:
    """Rellena claves que falten y arregla tipos de un perfil guardado."""
    for clave, valor in _rpg_perfil_nuevo().items():
        perfil.setdefault(clave, valor)
    if not isinstance(perfil.get("chars"), dict):
        perfil["chars"] = {}
    if not isinstance(perfil.get("inv"), dict):
        perfil["inv"] = {}
    if not isinstance(perfil.get("cd"), dict):
        perfil["cd"] = {}
    if not isinstance(perfil.get("pets"), dict):
        perfil["pets"] = {}
    if not isinstance(perfil.get("oficios"), dict):
        perfil["oficios"] = {}
    if not isinstance(perfil.get("misiones"), dict):
        perfil["misiones"] = {}
    return perfil


def _rpg_usuarios() -> dict:
    rpg = _DATA.get("rpg")
    if not isinstance(rpg, dict):
        rpg = {}
        _DATA["rpg"] = rpg
    usuarios = rpg.get("users")
    if not isinstance(usuarios, dict):
        usuarios = {}
        rpg["users"] = usuarios
    return usuarios


def _rpg_por_id(uid: str, nombre: str = "") -> dict:
    usuarios = _rpg_usuarios()
    perfil = usuarios.get(uid)
    if not isinstance(perfil, dict):
        perfil = _rpg_perfil_nuevo(nombre)
        usuarios[uid] = perfil
    return _rpg_normal(perfil)


def _rpg_usuario(update: Update) -> dict:
    user = getattr(update, "effective_user", None)
    uid = str(getattr(user, "id", 0) or 0)
    nombre = (
        getattr(user, "first_name", None)
        or getattr(user, "username", None)
        or ""
    )
    perfil = _rpg_por_id(uid, str(nombre))
    if nombre:
        perfil["nombre"] = str(nombre)[:40]
    return perfil


def _rpg_total(perfil: dict) -> int:
    """Monedas en cartera más las del banco."""
    return max(0, int(perfil.get("coins", 0) or 0)) + max(0, int(perfil.get("bank", 0) or 0))


def _rpg_espera(perfil: dict, clave: str, segundos: int) -> int:
    ultimo = float((perfil.get("cd") or {}).get(clave, 0) or 0)
    return max(0, int(ultimo + segundos - time.time()))


def _rpg_marcar(perfil: dict, clave: str) -> None:
    perfil.setdefault("cd", {})[clave] = time.time()


def _rpg_precio_venta(entrada: dict) -> int:
    """Lo que /vender paga por un personaje: bastante menos que su valor de referencia."""
    datos = RAREZAS.get(str(entrada.get("r"))) or RAREZAS["comun"]
    nivel = max(1, int(entrada.get("lvl", 1) or 1))
    return max(
        1,
        int(int(datos["valor"]) * RPG_VENTA_PCT * (1 + (nivel - 1) * 0.15)),
    )


def _rpg_poder_personaje(entrada: dict) -> int:
    datos = RAREZAS.get(str(entrada.get("r") or "comun")) or RAREZAS["comun"]
    nivel = max(1, int(entrada.get("lvl", 1) or 1))
    afecto = max(0, int(entrada.get("af", 0) or 0))
    return (
        int(datos["poder"])
        + (nivel - 1) * max(4, int(datos["poder"]) // 4)
        + afecto * 2
    )


def _rpg_bonus(perfil: dict) -> int:
    inv = perfil.get("inv") or {}
    return 80 * max(0, int(inv.get("espada", 0) or 0)) + 50 * max(
        0, int(inv.get("armadura", 0) or 0)
    )


def _rpg_poder_total(perfil: dict) -> int:
    entradas = [v for v in (perfil.get("chars") or {}).values() if isinstance(v, dict)]
    entradas.sort(key=_rpg_poder_personaje, reverse=True)
    nivel = _rpg_nivel_info(perfil.get("xp", 0))[0]
    return (
        sum(_rpg_poder_personaje(e) for e in entradas[:RPG_EQUIPO])
        + _rpg_bonus(perfil)
        + _rpg_mascota_poder(perfil)
        + _rpg_poder_clan(perfil)
        + 5 * nivel
    )


def _rpg_mejores(perfil: dict, cuantos: int = RPG_EQUIPO) -> list[dict]:
    entradas = [v for v in (perfil.get("chars") or {}).values() if isinstance(v, dict)]
    entradas.sort(key=_rpg_poder_personaje, reverse=True)
    return entradas[:cuantos]


def _rpg_orden(rareza: object) -> int:
    """Posición de una rareza; una desconocida cuenta como común."""
    try:
        return RPG_ORDEN.index(str(rareza or "comun"))
    except ValueError:
        return 0


def _rpg_icono(rareza: object) -> str:
    datos = RAREZAS.get(str(rareza or "comun")) or RAREZAS["comun"]
    return f"{datos['icono']} {datos['nombre']}"


def _rpg_clave(nombre: str) -> str:
    return fold(nombre).replace(" ", "-")[:60] or "personaje"


async def _rpg_base() -> list[dict]:
    """Baja personajes.json del repo (o usa el respaldo) y lo cachea."""
    global _PERSONAJES, _PERSONAJES_CARGADO
    ahora = time.time()
    if _PERSONAJES and ahora - _PERSONAJES_CARGADO < PERSONAJES_TTL:
        return _PERSONAJES
    base: list[dict] = []
    try:
        status, body, _ = await asyncio.to_thread(
            _fetch_url, PERSONAJES_URL, "application/json", 25
        )
        if status == 200 and body:
            datos = json.loads(body.decode("utf-8", "replace"))
            if isinstance(datos, list):
                base = [
                    item
                    for item in datos
                    if isinstance(item, dict) and str(item.get("nombre") or "").strip()
                ]
    except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
        print(f"No pude bajar la base de personajes: {exc}")
    if not base:
        base = _PERSONAJES_FALLBACK
    _PERSONAJES = base
    _PERSONAJES_CARGADO = ahora
    return base


def _rpg_rareza_tirada(suerte: bool = False) -> str:
    total = sum(int(datos["peso"]) for datos in RAREZAS.values())
    dado = random.uniform(0, total)
    elegida = "comun"
    for clave in RPG_ORDEN:
        dado -= int(RAREZAS[clave]["peso"])
        if dado <= 0:
            elegida = clave
            break
    if suerte and elegida == "comun":
        elegida = "raro"
    return elegida


def _rpg_sortear(base: list[dict], suerte: bool = False) -> dict:
    rareza = _rpg_rareza_tirada(suerte)
    grupo = [x for x in base if str(x.get("rareza") or "comun") == rareza]
    if not grupo:
        grupo = base
    return random.choice(grupo)


async def _rpg_foto(message, personaje: dict, caption: str) -> None:
    """Manda la ficha con imagen; si Telegram no puede, solo texto."""
    url = str(personaje.get("imagen") or "").strip()
    if url.startswith("https://"):
        try:
            await message.reply_photo(photo=url, caption=truncate(caption, 1000))
            return
        except TelegramError:
            pass
    await message.reply_text(truncate(caption, 3800))


def _rpg_objetivo(update: Update, texto: str) -> tuple[str, str]:
    """ID y nombre del destinatario: por respuesta o por ID numérico."""
    message = update.effective_message
    reply = getattr(message, "reply_to_message", None)
    suyo = getattr(reply, "from_user", None) if reply is not None else None
    if suyo is not None:
        nombre = getattr(suyo, "first_name", None) or getattr(suyo, "username", "") or ""
        return str(getattr(suyo, "id", 0) or 0), str(nombre)
    limpio = (texto or "").strip().lstrip("@")
    if limpio.isdigit() and int(limpio) > 0:
        return limpio, ""
    raise CommandError("Responde a un mensaje suyo o pásame su ID numérico.")


def _rpg_item(texto: str) -> tuple[str, dict]:
    clave = fold(texto).replace(" ", "")
    if not clave:
        raise CommandError("¿Qué objeto? Mira /tienda.")
    if clave in RPG_ITEMS:
        return clave, RPG_ITEMS[clave]
    for nombre, datos in RPG_ITEMS.items():
        if clave in fold(datos["nombre"]).replace(" ", ""):
            return nombre, datos
    raise CommandError(f"No tengo «{texto[:30]}». Mira /tienda para ver qué hay.")


async def cmd_rpg(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Perfil de la economía: nivel, monedas, colección y pareja."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    nivel, resto, necesita = _rpg_nivel_info(perfil.get("xp", 0))
    mejores = _rpg_mejores(perfil)
    lineas = [
        f"⚔️ PERFIL RPG · {perfil.get('nombre') or 'jugador'}",
        "",
        f"🏅 Nivel {nivel} · {resto}/{necesita} XP",
        f"💰 Cartera: {money(int(perfil.get('coins', 0) or 0))} monedas",
        f"🏦 Banco: {money(int(perfil.get('bank', 0) or 0))} monedas",
        f"🎴 Personajes: {len(perfil.get('chars') or {})} · 💪 Poder: {_rpg_poder_total(perfil):,}",
    ]
    if mejores:
        lineas.append("")
        lineas.append("🌟 Tu equipo:")
        for entrada in mejores:
            lineas.append(
                f"{RAREZAS.get(str(entrada.get('r')), RAREZAS['comun'])['icono']} "
                f"{str(entrada.get('n') or '?')[:40]} · nv {int(entrada.get('lvl', 1) or 1)}"
            )
    pareja = str(perfil.get("pareja") or "")
    if pareja:
        otro = _rpg_usuarios().get(pareja) or {}
        lineas.append(f"💍 Pareja: {str(otro.get('nombre') or pareja)[:40]}")
    else:
        lineas.append("💍 Pareja: todavía nadie")
    if perfil.get("pets"):
        lineas.append(f"🐾 Mascotas: {len(perfil['pets'])} (+{_rpg_mascota_poder(perfil)} poder)")
    _, clan = _rpg_clan_de(perfil)
    if clan:
        lineas.append(f"🛡 Clan: {clan.get('nombre')} (+{_rpg_poder_clan(perfil)} poder)")
    oficios = perfil.get("oficios") or {}
    if oficios:
        lineas.append(
            "🧰 Oficios: "
            + " · ".join(
                f"{clave} {int(oficios.get(clave, 0) or 0)}"
                for clave in ("pescas", "minas", "talas", "cocinas", "mimos", "jefes")
                if int(oficios.get(clave, 0) or 0)
            )
        )
    lineas += [
        "",
        f"🔥 Racha diaria: {int(perfil.get('racha', 0) or 0)}",
        "",
        "🎴 /gacha tira personajes · 🛒 /tienda · 🏆 /top",
    ]
    await message.reply_text(truncate("\n".join(lineas)))


async def cmd_diario(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Recompensa diaria con racha: cada día seguido paga más."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    espera = _rpg_espera(perfil, "diario", RPG_DIARIO_ESPERA)
    if espera:
        raise CommandError(
            f"Ya cobraste hoy. Vuelve en {_rpg_tiempo(espera)}.\n"
            f"🔥 Racha actual: {int(perfil.get('racha', 0) or 0)}"
        )
    hoy = int(time.time() // 86400)
    ultimo = int(perfil.get("ultimo_diario", 0) or 0)
    perfil["racha"] = (
        min(30, int(perfil.get("racha", 0) or 0) + 1) if ultimo == hoy - 1 else 1
    )
    perfil["ultimo_diario"] = hoy
    nivel = _rpg_nivel_info(perfil.get("xp", 0))[0]
    premio = RPG_DIARIO + 75 * int(perfil["racha"]) + 20 * nivel
    perfil["coins"] = int(perfil.get("coins", 0) or 0) + premio
    subidos = _rpg_sumar_xp(perfil, 25)
    _rpg_marcar(perfil, "diario")
    save_data(force=True)
    lineas = [
        "🎁 RECOMPENSA DIARIA",
        f"💰 +{money(premio)} monedas",
        f"⭐ +25 XP · 🔥 Racha: {int(perfil['racha'])} día(s)",
        f"💼 Cartera: {money(int(perfil['coins']))}",
    ]
    if subidos:
        lineas.append(f"🎉 ¡Subiste {subidos} nivel(es)! +{subidos * 250} monedas de bonus.")
    lineas.append("\nVuelve mañana para no perder la racha.")
    await message.reply_text("\n".join(lineas))


async def cmd_trabajar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Trabajitos cada media hora: monedas y un poco de XP."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    espera = _rpg_espera(perfil, "trabajo", RPG_TRABAJO_ESPERA)
    if espera:
        raise CommandError(
            f"Estás cansado. Descansa {_rpg_tiempo(espera)} y vuelve a /trabajar."
        )
    nivel = _rpg_nivel_info(perfil.get("xp", 0))[0]
    trabajo = random.choice(RPG_TRABAJOS)
    paga = random.randint(120, 320) + nivel * 12
    xp = random.randint(15, 35)
    perfil["coins"] = int(perfil.get("coins", 0) or 0) + paga
    perfil["trabajos"] = int(perfil.get("trabajos", 0) or 0) + 1
    subidos = _rpg_sumar_xp(perfil, xp)
    _rpg_marcar(perfil, "trabajo")
    save_data(force=True)
    lineas = [
        f"💼 Trabajaste de {trabajo}",
        f"💰 +{money(paga)} monedas · ⭐ +{xp} XP",
        f"💼 Cartera: {money(int(perfil['coins']))}",
    ]
    if subidos:
        lineas.append(f"🎉 ¡Subiste {subidos} nivel(es)! +{subidos * 250} monedas.")
    await message.reply_text("\n".join(lineas))


async def cmd_aventura(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Pelea contra un enemigo al azar: botín si ganas, susto si pierdes."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    espera = _rpg_espera(perfil, "aventura", RPG_AVENTURA_ESPERA)
    if espera:
        raise CommandError(
            f"Todavía estás vendado. Vuelve en {_rpg_tiempo(espera)}."
        )
    nombre, poder_enemigo = random.choice(RPG_ENEMIGOS)
    poder = _rpg_poder_total(perfil)
    probabilidad = poder / max(1, poder + poder_enemigo)
    gane = random.random() < probabilidad
    nivel = _rpg_nivel_info(perfil.get("xp", 0))[0]
    lineas = ["🗺 AVENTURA", f"Te topaste con {nombre} ({poder_enemigo} de poder)."]
    if gane:
        botin = random.randint(180, 520) + nivel * 15 + poder_enemigo // 2
        xp = random.randint(25, 60) + poder_enemigo // 10
        perfil["coins"] = int(perfil.get("coins", 0) or 0) + botin
        subidos = _rpg_sumar_xp(perfil, xp)
        lineas += ["⚔️ ¡Ganaste!", f"💰 +{money(botin)} monedas · ⭐ +{xp} XP"]
        if subidos:
            lineas.append(f"🎉 ¡Subiste {subidos} nivel(es)! +{subidos * 250} monedas.")
    else:
        perdida = min(int(perfil.get("coins", 0) or 0), random.randint(60, 180))
        perfil["coins"] = int(perfil.get("coins", 0) or 0) - perdida
        _rpg_sumar_xp(perfil, 10)
        lineas += [
            "💥 Perdiste el combate.",
            f"💰 -{money(perdida)} monedas (se te cayeron al huir) · ⭐ +10 XP",
        ]
    perfil["aventuras"] = int(perfil.get("aventuras", 0) or 0) + 1
    _rpg_marcar(perfil, "aventura")
    save_data(force=True)
    lineas.append(f"💪 Poder: {poder:,} · 💼 Cartera: {money(int(perfil['coins']))}")
    await message.reply_text("\n".join(lineas))


async def cmd_gacha(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Tira personajes anime al azar (1 a 10) desde la base del repositorio."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    crudo = " ".join(context.args).strip().lower() if context.args else "1"
    if crudo in ("10", "x10"):
        veces = 10
    elif crudo.isdigit():
        veces = int(crudo)
    elif crudo in ("", "1"):
        veces = 1
    else:
        raise CommandError("Uso: /gacha [1-10]   (10 tiradas de golpe con /gacha 10)")
    veces = max(1, min(veces, 10))
    coste = RPG_GACHA * veces
    if int(perfil.get("coins", 0) or 0) < coste:
        raise CommandError(
            f"Necesitas {money(coste)} monedas y tienes {money(int(perfil.get('coins', 0))) }."
            "\nPrueba /diario, /trabajar o /aventura."
        )
    base = await _rpg_base()
    perfil["coins"] = int(perfil.get("coins", 0) or 0) - coste
    suerte = bool(perfil.get("suerte"))
    nuevos: list[dict] = []
    repetidos: list[dict] = []
    devuelto = 0
    for _ in range(veces):
        personaje = _rpg_sortear(base, suerte)
        suerte = False
        nombre = str(personaje.get("nombre") or "?").strip()[:60]
        caso = str(personaje.get("rareza") or "comun")
        datos = RAREZAS.get(caso) or RAREZAS["comun"]
        clave = _rpg_clave(nombre)
        entrada = {
            "n": nombre,
            "s": str(personaje.get("serie") or "Desconocida")[:80],
            "r": caso,
            "img": str(personaje.get("imagen") or ""),
            "lvl": 1,
        }
        if clave in (perfil.get("chars") or {}):
            devuelto += max(50, int(int(datos["valor"]) * RPG_DUP_PCT))
            repetidos.append(entrada)
        else:
            perfil.setdefault("chars", {})[clave] = entrada
            nuevos.append(entrada)
        perfil["gachas"] = int(perfil.get("gachas", 0) or 0) + 1
    perfil["suerte"] = False
    perfil["coins"] = int(perfil.get("coins", 0) or 0) + devuelto
    _rpg_sumar_xp(perfil, 5 * veces)
    save_data(force=True)
    todos = nuevos + repetidos
    mejores = sorted(todos, key=lambda e: _rpg_orden(e.get("r")), reverse=True)
    lineas = [f"🎴 GACHA · {veces} tirada(s) · -{money(coste)} monedas", ""]
    for entrada in todos:
        clave = _rpg_clave(str(entrada.get("n")))
        marca = "🆕" if entrada in nuevos else "♻️"
        lineas.append(
            f"{marca} {_rpg_icono(entrada.get('r'))} · {entrada['n']} · {entrada['s']}"
        )
    if repetidos:
        lineas.append(f"\n♻️ Repetidos convertidos en +{money(devuelto)} monedas.")
    lineas.append(f"💼 Cartera: {money(int(perfil['coins']))}")
    if mejores:
        await _rpg_foto(message, mejores[0], "\n".join(lineas))
    else:
        await message.reply_text(truncate("\n".join(lineas)))


async def cmd_waifus(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Tu colección, con paginación por texto."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    chars = perfil.get("chars") or {}
    if not chars:
        raise CommandError(
            "Todavía no tienes personajes. Prueba /gacha (350 monedas la tirada)."
        )
    por_pagina = 12
    total_paginas = max(1, -(-len(chars) // por_pagina))
    crudo = " ".join(context.args).strip() if context.args else "1"
    pagina = int(crudo) if crudo.isdigit() else 1
    pagina = max(1, min(pagina, total_paginas))
    entradas = sorted(
        chars.values(),
        key=lambda e: (_rpg_orden(e.get("r")), str(e.get("n"))),
        reverse=True,
    )
    trozo = entradas[(pagina - 1) * por_pagina : pagina * por_pagina]
    lineas = [
        f"🎴 TUS PERSONAJES · {len(chars)}",
        f"Página {pagina} de {total_paginas}",
        "",
    ]
    for entrada in trozo:
        lineas.append(
            f"{_rpg_icono(entrada.get('r'))} · {str(entrada.get('n') or '?')[:38]}"
            f" · nv {int(entrada.get('lvl', 1) or 1)}"
        )
    if total_paginas > 1:
        lineas += ["", f"Escribe /waifus {min(pagina + 1, total_paginas)} para la siguiente."]
    lineas += ["", "Detalle: /waifu <nombre> · Subir nivel: /entrenar <nombre>"]
    await message.reply_text(truncate("\n".join(lineas)))


async def cmd_waifu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Ficha con imagen de uno de tus personajes."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    texto = require_args(context, "/waifu <nombre>")
    buscado = fold(texto)
    encontrado: dict | None = None
    for entrada in (perfil.get("chars") or {}).values():
        if not isinstance(entrada, dict):
            continue
        if fold(str(entrada.get("n") or "")) == buscado:
            encontrado = entrada
            break
    if encontrado is None:
        for entrada in (perfil.get("chars") or {}).values():
            if isinstance(entrada, dict) and buscado in fold(str(entrada.get("n") or "")):
                encontrado = entrada
                break
    if encontrado is None:
        raise CommandError(
            f"No tienes a «{texto[:30]}». Mira /waifus o tira /gacha."
        )
    datos = RAREZAS.get(str(encontrado.get("r"))) or RAREZAS["comun"]
    nivel = max(1, int(encontrado.get("lvl", 1) or 1))
    detalle = [
        f"{datos['icono']} {datos['nombre'].upper()} · {encontrado.get('n')}",
        f"📺 {encontrado.get('s') or 'Desconocida'}",
        "",
        f"🎚 Nivel: {nivel}",
        f"💪 Poder: {_rpg_poder_personaje(encontrado):,}",
        f"💵 Valor de venta: {money(_rpg_precio_venta(encontrado))}",
    ]
    await _rpg_foto(message, encontrado, "\n".join(detalle))


async def cmd_tienda(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Objetos de la tienda con sus precios y efectos."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    lineas = [
        "🛒 TIENDA RPG",
        f"💰 Cartera: {money(int(perfil.get('coins', 0) or 0))} monedas",
        "",
    ]
    for clave, datos in RPG_ITEMS.items():
        lineas.append(
            f"{datos['icono']} {datos['nombre']} · {money(datos['precio'])} monedas"
            f"\n   ↳ {datos['desc']}"
        )
    lineas += [
        "",
        "Compra con /comprar <objeto> [cantidad]",
        "Usa lo tuyo con /inventario y /usar <objeto>",
    ]
    await message.reply_text(truncate("\n".join(lineas)))


async def cmd_comprar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Compra objetos de la tienda, de uno en uno o por lotes."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    partes = list(context.args or [])
    if not partes:
        raise CommandError("Uso: /comprar <objeto> [cantidad]   (mira /tienda)")
    cantidad = 1
    if len(partes) > 1 and partes[-1].isdigit():
        cantidad = max(1, min(int(partes[-1]), 99))
        partes = partes[:-1]
    clave, datos = _rpg_item(" ".join(partes))
    coste = int(datos["precio"]) * cantidad
    if int(perfil.get("coins", 0) or 0) < coste:
        raise CommandError(
            f"{cantidad}x {datos['nombre']} cuesta {money(coste)} y tienes "
            f"{money(int(perfil.get('coins', 0)))}. Prueba /diario o /trabajar."
        )
    perfil["coins"] = int(perfil.get("coins", 0) or 0) - coste
    perfil.setdefault("inv", {})
    perfil["inv"][clave] = int(perfil["inv"].get(clave, 0) or 0) + cantidad
    save_data(force=True)
    lineas = [
        f"✅ Compraste {cantidad}x {datos['icono']} {datos['nombre']}",
        f"💰 -{money(coste)} monedas · Cartera: {money(int(perfil['coins']))}",
        f"📦 Ahora tienes {int(perfil['inv'][clave])}.",
    ]
    if clave in ("pocion", "bebida", "amuleto") or clave.startswith("cofre"):
        lineas.append(f"Úsalo con /usar {clave}.")
    elif clave == "anillo":
        lineas.append("Con un anillo puedes /casar con alguien.")
    else:
        lineas.append("Ese objeto suma poder solo con tenerlo.")
    await message.reply_text("\n".join(lineas))


async def cmd_inventario(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Lo que llevas encima y el poder extra que da."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    inv = {k: int(v or 0) for k, v in (perfil.get("inv") or {}).items() if int(v or 0)}
    lineas = ["🎒 INVENTARIO", ""]
    if not inv:
        lineas.append("Vacío. Mira /tienda para comprar algo.")
    for clave, cuantos in inv.items():
        datos = _rpg_objeto(clave)
        descripcion = str((RPG_ITEMS.get(clave) or {}).get("desc") or "se vende en /vender")
        lineas.append(f"{datos['icono']} {datos['nombre']} × {cuantos} — {descripcion}")
    lineas += [
        "",
        f"🗡 Poder extra por equipo: +{_rpg_bonus(perfil)}",
        f"💪 Poder total: {_rpg_poder_total(perfil):,}",
    ]
    if perfil.get("suerte"):
        lineas.append("🍀 Tienes la suerte activada para el próximo /gacha.")
    await message.reply_text(truncate("\n".join(lineas)))


async def cmd_usar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Gasta un objeto del inventario."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    texto = require_args(context, "/usar <objeto>")
    clave, datos = _rpg_item(texto)
    inv = perfil.setdefault("inv", {})
    if int(inv.get(clave, 0) or 0) <= 0:
        raise CommandError(f"No tienes {datos['nombre']}. Cómpralo en /tienda.")
    if clave in ("espada", "armadura"):
        raise CommandError(
            f"{datos['nombre']} funciona solo con llevarlo: suma +{_rpg_bonus(perfil)} de poder."
        )
    if clave in ("trigo", "arroz", "huevo", "carne", "hierba", "zanahoria", "papa", "manzana"):
        raise CommandError(
            f"{datos['nombre']} es un ingrediente: se usa en /cocinar o /alquimia."
        )
    if clave == "anillo":
        raise CommandError("El anillo se gasta solo al usar /casar con alguien.")
    inv[clave] = int(inv.get(clave, 0) or 0) - 1
    if not inv[clave]:
        inv.pop(clave, None)
    lineas = [f"{datos['icono']} Usaste {datos['nombre']}"]
    if clave == "pocion":
        for enfriamiento in ("diario", "trabajo", "aventura"):
            (perfil.get("cd") or {}).pop(enfriamiento, None)
        lineas.append("⚡ Se te quitaron las esperas de /diario, /trabajar y /aventura.")
    elif clave == "bebida":
        perfil["xp"] = max(0, int(perfil.get("xp", 0) or 0))
        subidos = _rpg_sumar_xp(perfil, 120)
        lineas.append("⭐ +120 XP")
        if subidos:
            lineas.append(f"🎉 ¡Subiste {subidos} nivel(es)! +{subidos * 250} monedas.")
    elif clave == "amuleto":
        perfil["suerte"] = True
        lineas.append("🍀 Tu próximo /gacha sale raro o mejor.")
    elif clave.startswith("cofre"):
        garantia = str(datos.get("garantia") or "")
        if not garantia and random.random() < 0.55:
            premio = random.randint(400, 2000)
            perfil["coins"] = int(perfil.get("coins", 0) or 0) + premio
            lineas.append(f"💰 ¡{money(premio)} monedas dentro!")
        else:
            base = await _rpg_base()
            if garantia in RPG_ORDEN:
                minimo = RPG_ORDEN.index(garantia)
                grupo = [x for x in base if _rpg_orden(x.get("rareza")) >= minimo]
                personaje = random.choice(grupo or base)
            else:
                personaje = _rpg_sortear(base, False)
            nombre = str(personaje.get("nombre") or "?")[:60]
            caso = str(personaje.get("rareza") or "comun")
            llave = _rpg_clave(nombre)
            if llave in (perfil.get("chars") or {}):
                datos_extra = RAREZAS.get(caso) or RAREZAS["comun"]
                premio = max(50, int(int(datos_extra["valor"]) * RPG_DUP_PCT))
                perfil["coins"] = int(perfil.get("coins", 0) or 0) + premio
                lineas.append(f"♻️ Salió {nombre} repetido: +{money(premio)} monedas.")
            else:
                perfil.setdefault("chars", {})[llave] = {
                    "n": nombre,
                    "s": str(personaje.get("serie") or "Desconocida")[:80],
                    "r": caso,
                    "img": str(personaje.get("imagen") or ""),
                    "lvl": 1,
                }
                lineas.append(f"🎴 ¡Salió {_rpg_icono(caso)} {nombre}!")
    save_data(force=True)
    lineas.append(f"📦 Quedan {int(inv.get(clave, 0) or 0)} en el inventario.")
    await message.reply_text("\n".join(lineas))


async def cmd_entrenar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Sube un nivel un personaje pagando monedas."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    texto = require_args(context, "/entrenar <personaje>")
    buscado = fold(texto)
    llave = ""
    entrada: dict | None = None
    for clave, valor in (perfil.get("chars") or {}).items():
        if not isinstance(valor, dict):
            continue
        if fold(str(valor.get("n") or "")) == buscado or buscado in fold(
            str(valor.get("n") or "")
        ):
            llave, entrada = clave, valor
            break
    if entrada is None:
        raise CommandError(f"No tienes a «{texto[:30]}». Mira /waifus.")
    nivel = max(1, int(entrada.get("lvl", 1) or 1))
    if nivel >= RPG_NIVEL_MAX:
        raise CommandError(f"{entrada.get('n')} ya está en el nivel máximo ({RPG_NIVEL_MAX}).")
    coste = 150 * nivel
    if int(perfil.get("coins", 0) or 0) < coste:
        raise CommandError(
            f"Entrenar a {entrada.get('n')} en nv {nivel} cuesta {money(coste)} y tienes "
            f"{money(int(perfil.get('coins', 0)))}."
        )
    perfil["coins"] = int(perfil.get("coins", 0) or 0) - coste
    entrada["lvl"] = nivel + 1
    _rpg_sumar_xp(perfil, 10)
    save_data(force=True)
    await message.reply_text(
        f"🏋️ {entrada.get('n')} subió al nivel {nivel + 1}.\n"
        f"💰 -{money(coste)} monedas · 💪 Poder: {_rpg_poder_personaje(entrada):,}\n"
        f"💼 Cartera: {money(int(perfil['coins']))}"
    )


async def cmd_duelo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Duelo con otro jugador por una apuesta opcional."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    uid_yo = str(getattr(update.effective_user, "id", 0) or 0)
    partes = list(context.args or [])
    respuesta = getattr(message, "reply_to_message", None)
    if respuesta is not None and getattr(respuesta, "from_user", None) is not None:
        uid_rival, nombre_rival = _rpg_objetivo(update, "")
        apuesta_txt = partes[0] if partes else "100"
    else:
        if not partes:
            raise CommandError("Uso: /duelo <@usuario|ID> [apuesta]  (o responde a su mensaje)")
        uid_rival, nombre_rival = _rpg_objetivo(update, partes[0])
        apuesta_txt = partes[1] if len(partes) > 1 else "100"
    if not uid_rival or uid_rival == "0":
        raise CommandError("No reconozco a ese rival.")
    if uid_rival == uid_yo:
        raise CommandError("No puedes duelarte contigo mismo… o sí, pero no cuenta.")
    espera = _rpg_espera(perfil, "duelo", RPG_DUELO_ESPERA)
    if espera:
        raise CommandError(f"Estás agotado de tanto pelear. Espera {_rpg_tiempo(espera)}.")
    if not (perfil.get("chars") or {}):
        raise CommandError("Necesitas al menos un personaje para pelear. Prueba /gacha.")
    rival = _rpg_por_id(uid_rival, nombre_rival)
    if not (rival.get("chars") or {}):
        raise CommandError(
            f"{rival.get('nombre') or 'Ese jugador'} todavía no tiene personajes: que tire /gacha."
        )
    if not apuesta_txt.isdigit():
        raise CommandError("La apuesta tiene que ser un número entero de monedas.")
    apuesta = int(apuesta_txt)
    if apuesta < 10:
        raise CommandError("La apuesta mínima es de 10 monedas.")
    if int(perfil.get("coins", 0) or 0) < apuesta:
        raise CommandError(
            f"No tienes {money(apuesta)} en la cartera (en el banco no cuenta)."
        )
    if int(rival.get("coins", 0) or 0) < apuesta:
        raise CommandError(
            f"{rival.get('nombre') or 'El rival'} no tiene {money(apuesta)} en la cartera."
        )
    poder_yo = _rpg_poder_total(perfil)
    poder_rival = _rpg_poder_total(rival)
    gane = random.random() < poder_yo / max(1, poder_yo + poder_rival)
    ganador, perdedor = (perfil, rival) if gane else (rival, perfil)
    ganador["coins"] = int(ganador.get("coins", 0) or 0) + apuesta
    perdedor["coins"] = int(perdedor.get("coins", 0) or 0) - apuesta
    perfil["duelos"] = int(perfil.get("duelos", 0) or 0) + 1
    rival["duelos"] = int(rival.get("duelos", 0) or 0) + 1
    if gane:
        perfil["victorias"] = int(perfil.get("victorias", 0) or 0) + 1
        _rpg_sumar_xp(perfil, 35)
    else:
        rival["victorias"] = int(rival.get("victorias", 0) or 0) + 1
        _rpg_sumar_xp(rival, 35)
    _rpg_marcar(perfil, "duelo")
    save_data(force=True)
    lineas = [
        "⚔️ DUELO",
        f"{perfil.get('nombre') or 'Tú'} ({poder_yo:,}) vs "
        f"{rival.get('nombre') or 'rival'} ({poder_rival:,})",
        "",
        f"🏆 Ganó {ganador.get('nombre') or 'el rival'} y se llevó {money(apuesta)} monedas.",
        f"💼 Tu cartera: {money(int(perfil['coins']))}",
    ]
    await message.reply_text("\n".join(lineas))


async def cmd_banco(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Guarda monedas en el banco o sácalas a la cartera."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    partes = list(context.args or [])
    if len(partes) < 2:
        raise CommandError(
            "Uso: /banco <depositar|retirar> <cantidad|todo>\n"
            f"💰 Cartera: {money(int(perfil.get('coins', 0) or 0))} · "
            f"🏦 Banco: {money(int(perfil.get('bank', 0) or 0))}"
        )
    accion = fold(partes[0])
    cantidad_txt = partes[1].lower()
    cartera = int(perfil.get("coins", 0) or 0)
    banco = int(perfil.get("bank", 0) or 0)
    if accion in ("depositar", "deposito", "guardar", "meter"):
        disponible = cartera
    elif accion in ("retirar", "retiro", "sacar"):
        disponible = banco
    else:
        raise CommandError("Dime «depositar» o «retirar». Ejemplo: /banco depositar 500")
    if cantidad_txt in ("todo", "all", "max"):
        cantidad = disponible
    elif cantidad_txt.isdigit():
        cantidad = int(cantidad_txt)
    else:
        raise CommandError("La cantidad tiene que ser un número o «todo».")
    if cantidad <= 0:
        raise CommandError("Cantidad no válida.")
    if cantidad > disponible:
        raise CommandError(f"Solo tienes {money(disponible)} para eso.")
    if accion in ("depositar", "deposito", "guardar", "meter"):
        perfil["coins"] = cartera - cantidad
        perfil["bank"] = banco + cantidad
        hechos = f"🏦 Guardaste {money(cantidad)} monedas en el banco."
    else:
        perfil["bank"] = banco - cantidad
        perfil["coins"] = cartera + cantidad
        hechos = f"💸 Sacaste {money(cantidad)} monedas del banco."
    save_data(force=True)
    await message.reply_text(
        f"{hechos}\n💰 Cartera: {money(int(perfil['coins']))} · "
        f"🏦 Banco: {money(int(perfil['bank']))}"
    )


async def cmd_pagar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Transfiere monedas de tu cartera a otro jugador."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    partes = list(context.args or [])
    respuesta = getattr(message, "reply_to_message", None)
    if respuesta is not None and getattr(respuesta, "from_user", None) is not None:
        uid, nombre = _rpg_objetivo(update, "")
        cantidad_txt = partes[0] if partes else ""
    else:
        if len(partes) < 2:
            raise CommandError("Uso: /pagar <@usuario|ID> <cantidad>  (o responde a su mensaje)")
        uid, nombre = _rpg_objetivo(update, partes[0])
        cantidad_txt = partes[1]
    if uid == str(getattr(update.effective_user, "id", 0) or 0):
        raise CommandError("Pagarte a ti mismo no cambia nada.")
    if not cantidad_txt.isdigit() or int(cantidad_txt) <= 0:
        raise CommandError("La cantidad tiene que ser un número entero mayor que cero.")
    cantidad = int(cantidad_txt)
    if int(perfil.get("coins", 0) or 0) < cantidad:
        raise CommandError(f"No tienes {money(cantidad)} en la cartera.")
    otro = _rpg_por_id(uid, nombre)
    perfil["coins"] = int(perfil.get("coins", 0) or 0) - cantidad
    otro["coins"] = int(otro.get("coins", 0) or 0) + cantidad
    save_data(force=True)
    await message.reply_text(
        f"💸 Le pagaste {money(cantidad)} monedas a {otro.get('nombre') or uid}.\n"
        f"💰 Tu cartera: {money(int(perfil['coins']))}"
    )


async def cmd_apostar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Cara o cruz por monedas."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    partes = list(context.args or [])
    if not partes:
        raise CommandError("Uso: /apostar <cantidad>   (ej. /apostar 200)")
    eleccion = "cara"
    if not partes[0].isdigit():
        raise CommandError("Uso: /apostar <cantidad> [cara|cruz]")
    cantidad = int(partes[0])
    if len(partes) > 1 and fold(partes[1]) in ("cara", "cruz"):
        eleccion = fold(partes[1])
    if cantidad < 10:
        raise CommandError("La apuesta mínima es de 10 monedas.")
    if int(perfil.get("coins", 0) or 0) < cantidad:
        raise CommandError(f"No tienes {money(cantidad)} en la cartera.")
    resultado = random.choice(("cara", "cruz"))
    gane = resultado == eleccion
    if gane:
        perfil["coins"] = int(perfil.get("coins", 0) or 0) + cantidad
        _rpg_sumar_xp(perfil, 8)
    else:
        perfil["coins"] = int(perfil.get("coins", 0) or 0) - cantidad
    save_data(force=True)
    await message.reply_text(
        f"🪙 Salió {resultado}." + ("\n🎉 ¡Ganaste!" if gane else "\n💔 Perdiste.")
        + f"\n💰 Cartera: {money(int(perfil['coins']))}"
    )


async def cmd_casar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Boda entre dos jugadores: hace falta anillo y estar solteros."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    texto = " ".join(context.args).strip() if context.args else ""
    respuesta = getattr(message, "reply_to_message", None)
    if respuesta is None or getattr(respuesta, "from_user", None) is None:
        if not texto:
            raise CommandError("Uso: /casar <@usuario|ID>  (o responde a su mensaje)")
    uid, nombre = _rpg_objetivo(update, texto)
    if uid == str(getattr(update.effective_user, "id", 0) or 0):
        raise CommandError("Casarte contigo mismo es triste hasta para un bot.")
    if perfil.get("pareja"):
        raise CommandError("Ya estás casado. Usa /divorciar primero.")
    otro = _rpg_por_id(uid, nombre)
    if otro.get("pareja"):
        raise CommandError(f"{otro.get('nombre') or 'Esa persona'} ya tiene pareja.")
    if int((perfil.get("inv") or {}).get("anillo", 0) or 0) <= 0:
        raise CommandError("Necesitas un 💍 Anillo de compromiso (5 000 monedas en /tienda).")
    inv = perfil.setdefault("inv", {})
    inv["anillo"] = int(inv.get("anillo", 0) or 0) - 1
    if not inv["anillo"]:
        inv.pop("anillo", None)
    perfil["pareja"] = uid
    otro["pareja"] = str(getattr(update.effective_user, "id", 0) or 0)
    perfil["coins"] = int(perfil.get("coins", 0) or 0) + 500
    otro["coins"] = int(otro.get("coins", 0) or 0) + 500
    _rpg_sumar_xp(perfil, 100)
    _rpg_sumar_xp(otro, 100)
    save_data(force=True)
    await message.reply_text(
        f"💍 ¡{perfil.get('nombre') or 'Tú'} y {otro.get('nombre') or uid} se casaron!\n"
        "🎁 +500 monedas y +100 XP para los dos."
    )


async def cmd_divorciar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Rompe el compromiso (solo la parte que lo pide)."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    pareja = str(perfil.get("pareja") or "")
    if not pareja:
        raise CommandError("No estás casado con nadie. Disfruta la soltería.")
    otro = _rpg_usuarios().get(pareja)
    perfil["pareja"] = ""
    if isinstance(otro, dict):
        otro["pareja"] = ""
    save_data(force=True)
    await message.reply_text("💔 Divorcio hecho. Ya puedes volver a /casar (con anillo nuevo).")


async def cmd_pareja(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Quién es tu pareja y qué poder tienen juntos."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    pareja = str(perfil.get("pareja") or "")
    if not pareja:
        raise CommandError("Estás soltero. Compra un 💍 anillo en /tienda y usa /casar.")
    otro = _rpg_usuarios().get(pareja) or {}
    juntos = _rpg_poder_total(perfil) + _rpg_poder_total(otro if isinstance(otro, dict) else {})
    await message.reply_text(
        f"💍 Estás con {str(otro.get('nombre') or pareja)[:40]}.\n"
        f"⚔️ Poder en pareja: {juntos:,}"
    )


async def cmd_regalar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Le regala uno de tus personajes a otra persona."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    partes = list(context.args or [])
    respuesta = getattr(message, "reply_to_message", None)
    if respuesta is not None and getattr(respuesta, "from_user", None) is not None:
        uid, nombre = _rpg_objetivo(update, "")
        nombre_personaje = " ".join(partes)
    else:
        if len(partes) < 2:
            raise CommandError(
                "Uso: /regalar <personaje> <@usuario|ID>  (o responde a su mensaje)"
            )
        uid, nombre = _rpg_objetivo(update, partes[-1])
        nombre_personaje = " ".join(partes[:-1])
    if uid == str(getattr(update.effective_user, "id", 0) or 0):
        raise CommandError("Regalártelo a ti mismo no tiene gracia.")
    buscado = fold(nombre_personaje)
    llave = ""
    entrada: dict | None = None
    for clave, valor in (perfil.get("chars") or {}).items():
        if isinstance(valor, dict) and (
            fold(str(valor.get("n") or "")) == buscado
            or buscado in fold(str(valor.get("n") or ""))
        ):
            llave, entrada = clave, valor
            break
    if entrada is None:
        raise CommandError(f"No tienes a «{nombre_personaje[:30]}». Mira /waifus.")
    otro = _rpg_por_id(uid, nombre)
    (perfil.get("chars") or {}).pop(llave, None)
    otro.setdefault("chars", {})[llave] = entrada
    save_data(force=True)
    await message.reply_text(
        f"🎁 Le regalaste a {entrada.get('n')} a {otro.get('nombre') or uid}.\n"
        f"🎴 Te quedan {len(perfil.get('chars') or {})} personaje(s)."
    )


async def cmd_vender(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Vende un personaje por monedas (más nivel, más vale)."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    texto = require_args(context, "/vender <personaje>")
    buscado = fold(texto)
    llave = ""
    entrada: dict | None = None
    for clave, valor in (perfil.get("chars") or {}).items():
        if isinstance(valor, dict) and (
            fold(str(valor.get("n") or "")) == buscado
            or buscado in fold(str(valor.get("n") or ""))
        ):
            llave, entrada = clave, valor
            break
    if entrada is None:
        # No es un personaje: prueba con recursos u objetos del inventario.
        objetivo = fold(texto)
        for clave, cuantos in list((perfil.get("inv") or {}).items()):
            if int(cuantos or 0) <= 0:
                continue
            datos_obj = _rpg_objeto(clave)
            if objetivo in (fold(clave), fold(datos_obj["nombre"])):
                precio_unidad = max(1, int(datos_obj["precio"]))
                if clave in RPG_ITEMS:
                    precio_unidad = max(1, precio_unidad // 2)
                total = precio_unidad * int(cuantos)
                perfil["inv"].pop(clave, None)
                perfil["coins"] = int(perfil.get("coins", 0) or 0) + total
                save_data(force=True)
                await message.reply_text(
                    f"💸 Vendiste {int(cuantos)}x {datos_obj['icono']} "
                    f"{datos_obj['nombre']} por {money(total)} monedas.\n"
                    f"💰 Cartera: {money(int(perfil['coins']))}"
                )
                return
        raise CommandError(f"No tienes a «{texto[:30]}» ni ese objeto. Mira /waifus y /inventario.")
    precio = _rpg_precio_venta(entrada)
    (perfil.get("chars") or {}).pop(llave, None)
    perfil["coins"] = int(perfil.get("coins", 0) or 0) + precio
    save_data(force=True)
    await message.reply_text(
        f"💸 Vendiste a {entrada.get('n')} por {money(precio)} monedas.\n"
        f"💰 Cartera: {money(int(perfil['coins']))}"
    )


async def cmd_logros(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Lista de logros con lo que llevas hecho."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    hechos = 0
    lineas = ["🏆 LOGROS DEL RPG", ""]
    for _clave, titulo, descripcion, prueba in RPG_LOGROS:
        try:
            cumple = bool(prueba(perfil))
        except (TypeError, ValueError, KeyError, AttributeError):
            cumple = False
        hechos += 1 if cumple else 0
        lineas.append(f"{'✅' if cumple else '⬜'} {titulo} — {descripcion}")
    lineas += ["", f"📊 {hechos} de {len(RPG_LOGROS)} completados"]
    await message.reply_text(truncate("\n".join(lineas)))


async def cmd_top(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Ranking del RPG por dinero, nivel o colección."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    modo = fold(" ".join(context.args)) if context.args else "dinero"
    if modo in ("nivel", "xp"):
        clave = lambda item: int(item.get("xp", 0) or 0)
        titulo = "🏅 TOP POR NIVEL"
        valor = lambda item: f"nivel {_rpg_nivel_info(item.get('xp', 0))[0]}"
    elif modo in ("waifus", "personajes", "coleccion", "colección"):
        clave = lambda item: len(item.get("chars") or {})
        titulo = "🎴 TOP POR COLECCIÓN"
        valor = lambda item: f"{len(item.get('chars') or {})} personaje(s)"
    else:
        clave = lambda item: _rpg_total(item)
        titulo = "💰 TOP POR FORTUNA"
        valor = lambda item: f"{money(_rpg_total(item))} monedas"
    usuarios = _rpg_usuarios()
    jugadores = [
        item
        for item in usuarios.values()
        if isinstance(item, dict) and item.get("nombre") and clave(item) > 0
    ]
    if not jugadores:
        raise CommandError("Todavía nadie juega. Sé el primero con /rpg.")
    jugadores.sort(key=clave, reverse=True)
    lineas = [titulo, ""]
    for puesto, item in enumerate(jugadores[:10], 1):
        medalla = {1: "🥇", 2: "🥈", 3: "🥉"}.get(puesto, f"{puesto}.")
        yo = " ← tú" if item is perfil else ""
        lineas.append(f"{medalla} {str(item.get('nombre'))[:30]} · {valor(item)}{yo}")
    lineas += ["", "También: /top nivel · /top waifus"]
    await message.reply_text(truncate("\n".join(lineas)))


# ---------------------------------------------------------------------------
# RPG parte 2: recursos, oficios, mascotas, misiones, jefes, casino y clanes.
# Ideas y listas adaptadas de bots de WhatsApp como OURIN (plugins/rpg).
# ---------------------------------------------------------------------------
RPG_RECURSOS: dict[str, dict] = {
    "madera": {"nombre": "Madera", "icono": "🪵", "precio": 50},
    "bambu": {"nombre": "Bambú", "icono": "🎋", "precio": 90},
    "resina": {"nombre": "Resina", "icono": "🧴", "precio": 220},
    "savia": {"nombre": "Savia", "icono": "🍯", "precio": 450},
    "piedra": {"nombre": "Piedra", "icono": "🪨", "precio": 10},
    "carbon": {"nombre": "Carbón", "icono": "⚫", "precio": 25},
    "hierro": {"nombre": "Hierro", "icono": "⛓️", "precio": 90},
    "oro": {"nombre": "Oro", "icono": "🥇", "precio": 350},
    "diamante": {"nombre": "Diamante", "icono": "💠", "precio": 1200},
    "esmeralda": {"nombre": "Esmeralda", "icono": "💚", "precio": 2600},
    "basura": {"nombre": "Basura", "icono": "🗑️", "precio": 8},
    "pez": {"nombre": "Pez", "icono": "🐟", "precio": 40},
    "camaron": {"nombre": "Camarón", "icono": "🦐", "precio": 90},
    "pulpo": {"nombre": "Pulpo", "icono": "🐙", "precio": 200},
    "tiburon": {"nombre": "Tiburón", "icono": "🦈", "precio": 600},
    "ballena": {"nombre": "Ballena", "icono": "🐳", "precio": 2400},
}

RPG_PESCA = (
    ("basura", 32),
    ("pez", 30),
    ("camaron", 18),
    ("pulpo", 11),
    ("tiburon", 6),
    ("ballena", 3),
)
RPG_MINA = (
    ("piedra", 34),
    ("carbon", 27),
    ("hierro", 20),
    ("oro", 11),
    ("diamante", 5),
    ("esmeralda", 3),
)
RPG_TALA = (
    ("madera", 50),
    ("bambu", 25),
    ("resina", 17),
    ("savia", 8),
)

RPG_RECETAS: dict[str, dict] = {
    "sopa": {
        "nombre": "Sopa de pescado",
        "icono": "🍲",
        "necesita": {"pez": 2, "hierba": 1},
        "xp": 80,
        "coins": 350,
    },
    "carne_asada": {
        "nombre": "Carne asada",
        "icono": "🥩",
        "necesita": {"carne": 2, "carbon": 1},
        "xp": 110,
        "coins": 800,
    },
    "tarta": {
        "nombre": "Tarta de manzana",
        "icono": "🥧",
        "necesita": {"manzana": 2, "trigo": 1, "huevo": 1},
        "xp": 130,
        "coins": 300,
    },
    "estofado": {
        "nombre": "Estofado del gremio",
        "icono": "🥘",
        "necesita": {"carne": 1, "zanahoria": 1, "papa": 1},
        "xp": 160,
        "coins": 450,
    },
}

RPG_FORJA: dict[str, dict] = {
    "espada": {"necesita": {"hierro": 5, "carbon": 3}, "nombre": "Espada legendaria"},
    "armadura": {
        "necesita": {"hierro": 6, "carbon": 4},
        "nombre": "Armadura del héroe",
    },
}

RPG_ALQUIMIA: dict[str, dict] = {
    "pocion": {"necesita": {"hierba": 1, "bambu": 1}, "nombre": "Poción de energía"},
    "bebida": {"necesita": {"hierba": 2, "bambu": 1}, "nombre": "Bebida energética"},
    "amuleto": {
        "necesita": {"hierba": 3, "savia": 1},
        "nombre": "Amuleto de la suerte",
    },
}

RPG_MASCOTAS: dict[str, dict] = {
    "gato": {"nombre": "Gato", "icono": "🐱", "precio": 1500, "poder": 35},
    "perro": {"nombre": "Perro", "icono": "🐕", "precio": 1200, "poder": 45},
    "pajaro": {"nombre": "Pájaro", "icono": "🐦", "precio": 900, "poder": 20},
    "conejo": {"nombre": "Conejo", "icono": "🐰", "precio": 800, "poder": 15},
    "zorro": {"nombre": "Zorro", "icono": "🦊", "precio": 3500, "poder": 70},
    "lobo": {"nombre": "Lobo", "icono": "🐺", "precio": 6000, "poder": 110},
    "fenix": {"nombre": "Fénix", "icono": "🔥", "precio": 15000, "poder": 250},
    "dragon": {"nombre": "Dragón", "icono": "🐉", "precio": 35000, "poder": 450},
}

RPG_MISIONES: tuple[tuple[str, str, int, int], ...] = (
    ("gachas", "Tira 3 veces en el gacha", 3, 1200),
    ("trabajos", "Trabaja 2 veces", 2, 600),
    ("aventuras", "Completa 2 aventuras", 2, 800),
    ("pescas", "Pesca 2 veces", 2, 500),
    ("minas", "Pica en la mina 2 veces", 2, 600),
    ("talas", "Tala 2 veces", 2, 500),
    ("mimos", "Da 3 mimos a tus personajes", 3, 400),
    ("jefes", "Pelea contra un jefe 1 vez", 1, 900),
    ("victorias", "Gana 1 duelo", 1, 1000),
    ("cocinas", "Cocina 1 receta", 1, 700),
)

RPG_JEFES = (
    ("el Rey Demonio", 950),
    ("un dragón anciano", 780),
    ("la Bruja del Abismo", 640),
    ("un titán colosal", 860),
    ("el Señor de las Sombras", 1100),
)

RPG_SLOT = (("🍒", 5), ("🍋", 6), ("🔔", 8), ("💎", 12), ("7️⃣", 20))
RPG_LOTERIA_PRECIO = 300
RPG_CLAN_COSTE = 5000


def _rpg_recurso(clave: str) -> dict:
    return RPG_RECURSOS.get(clave) or {"nombre": clave, "icono": "📦", "precio": 0}


def _rpg_objeto(clave: str) -> dict:
    """Nombre, icono y precio de un objeto o recurso del inventario."""
    item = RPG_ITEMS.get(clave)
    if item:
        return {
            "nombre": item["nombre"],
            "icono": item["icono"],
            "precio": int(item["precio"]),
        }
    return _rpg_recurso(clave)


def _rpg_dar(perfil: dict, clave: str, cuantos: int = 1) -> int:
    inv = perfil.setdefault("inv", {})
    inv[clave] = max(0, int(inv.get(clave, 0) or 0)) + max(0, int(cuantos))
    return inv[clave]


def _rpg_quitar(perfil: dict, clave: str, cuantos: int = 1) -> bool:
    inv = perfil.setdefault("inv", {})
    tengo = max(0, int(inv.get(clave, 0) or 0))
    if tengo < cuantos:
        return False
    if tengo == cuantos:
        inv.pop(clave, None)
    else:
        inv[clave] = tengo - cuantos
    return True


def _rpg_tirar_tabla(tabla) -> str:
    total = sum(int(peso) for _, peso in tabla)
    dado = random.uniform(0, total)
    for clave, peso in tabla:
        dado -= int(peso)
        if dado <= 0:
            return clave
    return tabla[-1][0]


def _rpg_mascota_poder(perfil: dict) -> int:
    total = 0
    for clave, datos in (perfil.get("pets") or {}).items():
        base = RPG_MASCOTAS.get(clave)
        if not base or not isinstance(datos, dict):
            continue
        nivel = max(1, int(datos.get("nivel", 1) or 1))
        total += int(base["poder"]) + (nivel - 1) * max(3, int(base["poder"]) // 5)
    return total


def _rpg_clanes() -> dict:
    rpg = _DATA.get("rpg")
    if not isinstance(rpg, dict):
        rpg = {}
        _DATA["rpg"] = rpg
    clanes = rpg.get("clanes")
    if not isinstance(clanes, dict):
        clanes = {}
        rpg["clanes"] = clanes
    return clanes


def _rpg_clan_de(perfil: dict) -> tuple[str, dict] | tuple[str, None]:
    clave = str(perfil.get("clan") or "")
    clan = _rpg_clanes().get(clave)
    if clave and isinstance(clan, dict):
        return clave, clan
    return "", None


def _rpg_poder_clan(perfil: dict) -> int:
    _, clan = _rpg_clan_de(perfil)
    if not clan:
        return 0
    return 15 * max(1, int(clan.get("nivel", 1) or 1))


async def _rpg_recolectar(
    update: Update,
    clave_cd: str,
    espera: int,
    tabla,
    etiqueta: str,
    verbo: str,
    xp: int,
) -> None:
    """Recolectar recursos con enfriamiento, XP y contador de misiones."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    restante = _rpg_espera(perfil, clave_cd, espera)
    if restante:
        raise CommandError(f"{verbo} otra vez en {_rpg_tiempo(restante)}.")
    recurso = _rpg_tirar_tabla(tabla)
    cuantos = random.randint(1, 3)
    total = _rpg_dar(perfil, recurso, cuantos)
    datos = _rpg_recurso(recurso)
    _rpg_marcar(perfil, clave_cd)
    oficios = perfil.setdefault("oficios", {})
    oficios[clave_cd] = int(oficios.get(clave_cd, 0) or 0) + 1
    subidos = _rpg_sumar_xp(perfil, xp)
    save_data(force=True)
    lineas = [
        etiqueta,
        f"{datos['icono']} +{cuantos} {datos['nombre']} · tienes {total}",
        f"⭐ +{xp} XP",
    ]
    if subidos:
        lineas.append(f"🎉 ¡Subiste {subidos} nivel(es)! +{subidos * 250} monedas.")
    lineas.append("💸 /vender <recurso> para cambiarlo por monedas.")
    await message.reply_text("\n".join(lineas))


async def cmd_pescar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _rpg_recolectar(
        update, "pescas", 20 * 60, RPG_PESCA, "🎣 PESCA", "Pesca", 18
    )


async def cmd_minar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _rpg_recolectar(
        update, "minas", 25 * 60, RPG_MINA, "⛏ MINA", "Pica", 22
    )


async def cmd_talar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _rpg_recolectar(
        update, "talas", 20 * 60, RPG_TALA, "🪓 TALA", "Tala", 16
    )


def _rpg_faltantes(perfil: dict, necesita: dict) -> list[str]:
    inv = perfil.get("inv") or {}
    faltan = []
    for clave, cuantos in necesita.items():
        tengo = int(inv.get(clave, 0) or 0)
        if tengo < int(cuantos):
            datos = _rpg_objeto(clave)
            faltan.append(f"{datos['icono']} {datos['nombre']} ({tengo}/{cuantos})")
    return faltan


def _rpg_consumir(perfil: dict, necesita: dict) -> None:
    for clave, cuantos in necesita.items():
        _rpg_quitar(perfil, clave, int(cuantos))


def _rpg_lista_recetas(titulo: str, recetas: dict) -> str:
    lineas = [titulo, ""]
    for clave, datos in recetas.items():
        cosas = ", ".join(
            f"{_rpg_objeto(k)['icono']} {_rpg_objeto(k)['nombre']} x{n}"
            for k, n in datos["necesita"].items()
        )
        extra = ""
        if datos.get("coins"):
            extra = f" → {money(int(datos['coins']))} monedas + {datos['xp']} XP"
        lineas.append(f"• {clave}: {cosas}{extra}")
    return truncate("\n".join(lineas), 3800)


async def cmd_cocinar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Cocina recetas con los ingredientes de la mochila."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    texto = fold(" ".join(context.args or []))
    recetas = {clave: datos for clave, datos in RPG_RECETAS.items()}
    if not texto:
        lineas = [_rpg_lista_recetas("🍳 COCINA", recetas), "", "Usa: /cocinar <receta>"]
        await message.reply_text("\n".join(lineas))
        return
    clave = next(
        (k for k in recetas if k == texto or fold(RPG_RECETAS[k]["nombre"]) == texto),
        "",
    )
    if not clave:
        raise CommandError("No conozco esa receta. Mira /cocinar sin argumentos.")
    restante = _rpg_espera(perfil, "cocina", RPG_COCINA_ESPERA)
    if restante:
        raise CommandError(f"La cocina está ocupada. Vuelve en {_rpg_tiempo(restante)}.")
    receta = RPG_RECETAS[clave]
    faltan = _rpg_faltantes(perfil, receta["necesita"])
    if faltan:
        raise CommandError("Te falta: " + ", ".join(faltan) + ". Pesca, mina o compra.")
    _rpg_consumir(perfil, receta["necesita"])
    _rpg_marcar(perfil, "cocina")
    perfil["coins"] = int(perfil.get("coins", 0) or 0) + int(receta["coins"])
    subidos = _rpg_sumar_xp(perfil, int(receta["xp"]))
    oficios = perfil.setdefault("oficios", {})
    oficios["cocinas"] = int(oficios.get("cocinas", 0) or 0) + 1
    save_data(force=True)
    lineas = [
        f"{receta['icono']} Cocinaste {receta['nombre']}",
        f"💰 +{money(int(receta['coins']))} monedas · ⭐ +{receta['xp']} XP",
    ]
    if subidos:
        lineas.append(f"🎉 ¡Subiste {subidos} nivel(es)!")
    await message.reply_text("\n".join(lineas))


async def cmd_forjar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Fabrica armas y armaduras con hierro y carbón."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    texto = fold(" ".join(context.args or []))
    if not texto:
        recetas = {
            clave: {**datos, "coins": 0, "xp": 25, "nombre": datos["nombre"]}
            for clave, datos in RPG_FORJA.items()
        }
        await message.reply_text(
            _rpg_lista_recetas("⚒ FORJA", recetas) + "\n\nUsa: /forjar <espada|armadura>"
        )
        return
    clave = "espada" if texto.startswith("espada") else "armadura" if texto.startswith("armadura") else ""
    if not clave:
        raise CommandError("Puedo forjar «espada» o «armadura».")
    datos = RPG_FORJA[clave]
    faltan = _rpg_faltantes(perfil, datos["necesita"])
    if faltan:
        raise CommandError("Te falta: " + ", ".join(faltan) + ". Pica en /minar.")
    _rpg_consumir(perfil, datos["necesita"])
    total = _rpg_dar(perfil, clave, 1)
    _rpg_sumar_xp(perfil, 25)
    save_data(force=True)
    item = RPG_ITEMS[clave]
    await message.reply_text(
        f"⚒ Forjaste {item['icono']} {item['nombre']} (ahora tienes {total}).\n"
        f"💪 Poder extra: +{_rpg_bonus(perfil)}"
    )


async def cmd_alquimia(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Prepara pociones y amuletos con hierbas y minerales."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    texto = fold(" ".join(context.args or []))
    if not texto:
        recetas = {
            clave: {**datos, "coins": 0, "xp": 20}
            for clave, datos in RPG_ALQUIMIA.items()
        }
        await message.reply_text(
            _rpg_lista_recetas("🧪 ALQUIMIA", recetas)
            + "\n\nUsa: /alquimia <pocion|bebida|amuleto>"
        )
        return
    clave = next((k for k in RPG_ALQUIMIA if texto.startswith(k)), "")
    if not clave:
        raise CommandError("Puedo preparar «pocion», «bebida» o «amuleto».")
    datos = RPG_ALQUIMIA[clave]
    faltan = _rpg_faltantes(perfil, datos["necesita"])
    if faltan:
        raise CommandError("Te falta: " + ", ".join(faltan) + ". Consigue hierbas y resina.")
    _rpg_consumir(perfil, datos["necesita"])
    total = _rpg_dar(perfil, clave, 1)
    _rpg_sumar_xp(perfil, 20)
    save_data(force=True)
    item = RPG_ITEMS[clave]
    await message.reply_text(
        f"🧪 Preparaste {item['icono']} {item['nombre']} (tienes {total}).\n"
        f"Úsalo con /usar {clave}."
    )


async def cmd_mascota(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Adopta, alimenta y consulta tus mascotas de combate."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    partes = [fold(p) for p in (context.args or [])]
    accion = partes[0] if partes else ""
    pets = perfil.setdefault("pets", {})
    if accion in ("", "lista", "ver", "mis"):
        lineas = ["🐾 TUS MASCOTAS", ""]
        if not pets:
            lineas.append("No tienes ninguna. Adopta con /mascota adoptar gato")
        for clave, datos in pets.items():
            base = RPG_MASCOTAS.get(clave)
            if not base:
                continue
            nivel = max(1, int((datos or {}).get("nivel", 1) or 1))
            lineas.append(
                f"{base['icono']} {base['nombre']} · nv {nivel} · "
                f"+{int(base['poder']) + (nivel - 1) * max(3, int(base['poder']) // 5)} de poder"
            )
        lineas += [
            "",
            f"⚔️ Poder total de mascotas: +{_rpg_mascota_poder(perfil)}",
            "",
            "Adoptar: /mascota adoptar <tipo> · Alimentar: /mascota alimentar <tipo>",
        ]
        await message.reply_text(truncate("\n".join(lineas)))
        return
    if accion in ("adoptar", "comprar", "adopt"):
        tipo = partes[1] if len(partes) > 1 else ""
        base = RPG_MASCOTAS.get(tipo)
        if not base:
            disponibles = "\n".join(
                f"{d['icono']} {clave} · {money(int(d['precio']))} monedas"
                for clave, d in RPG_MASCOTAS.items()
            )
            raise CommandError(
                "¿Qué mascota? Elige una:\n" + disponibles + "\n\nUsa: /mascota adoptar gato"
            )
        if tipo in pets:
            raise CommandError(f"Ya tienes un {base['nombre']}.")
        precio = int(base["precio"])
        if int(perfil.get("coins", 0) or 0) < precio:
            raise CommandError(
                f"{base['nombre']} cuesta {money(precio)} y tienes "
                f"{money(int(perfil.get('coins', 0)))}."
            )
        perfil["coins"] = int(perfil.get("coins", 0) or 0) - precio
        pets[tipo] = {"nivel": 1, "nombre": base["nombre"]}
        save_data(force=True)
        await message.reply_text(
            f"{base['icono']} ¡Adoptaste un {base['nombre']}!\n"
            f"💪 +{int(base['poder'])} de poder · Aliméntalo con /mascota alimentar {tipo}"
        )
        return
    if accion in ("alimentar", "dar"):
        tipo = partes[1] if len(partes) > 1 else ""
        if not tipo and len(pets) == 1:
            tipo = next(iter(pets))
        base = RPG_MASCOTAS.get(tipo)
        if not base or tipo not in pets:
            raise CommandError("No tienes esa mascota. Mira /mascota.")
        nivel = max(1, int((pets.get(tipo) or {}).get("nivel", 1) or 1))
        if nivel >= 30:
            raise CommandError(f"Tu {base['nombre']} ya está en el nivel máximo.")
        precio = 200 + 50 * nivel
        if int(perfil.get("coins", 0) or 0) < precio:
            raise CommandError(f"Alimentarlo cuesta {money(precio)} monedas.")
        perfil["coins"] = int(perfil.get("coins", 0) or 0) - precio
        pets[tipo]["nivel"] = nivel + 1
        save_data(force=True)
        await message.reply_text(
            f"🍖 {base['icono']} {base['nombre']} subió al nivel {nivel + 1}.\n"
            f"💪 Poder de mascotas: +{_rpg_mascota_poder(perfil)}"
        )
        return
    raise CommandError("Usa /mascota, /mascota adoptar <tipo> o /mascota alimentar <tipo>.")


async def cmd_mimos(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Sube el afecto de un personaje: más afecto, más poder."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    texto = require_args(context, "/mimos <personaje>")
    restante = _rpg_espera(perfil, "mimos", 5 * 60)
    if restante:
        raise CommandError(f"Dale un respiro… vuelve en {_rpg_tiempo(restante)}.")
    buscado = fold(texto)
    entrada = None
    for valor in (perfil.get("chars") or {}).values():
        if isinstance(valor, dict) and (
            fold(str(valor.get("n") or "")) == buscado
            or buscado in fold(str(valor.get("n") or ""))
        ):
            entrada = valor
            break
    if entrada is None:
        raise CommandError(f"No tienes a «{texto[:30]}». Mira /waifus.")
    antes = int(entrada.get("af", 0) or 0)
    ganado = random.randint(3, 7)
    entrada["af"] = min(100, antes + ganado)
    oficios = perfil.setdefault("oficios", {})
    oficios["mimos"] = int(oficios.get("mimos", 0) or 0) + 1
    subidos = _rpg_sumar_xp(perfil, 10)
    _rpg_marcar(perfil, "mimos")
    save_data(force=True)
    lineas = [
        f"💞 Le diste mimos a {entrada.get('n')}",
        f"❤️ Afecto: {antes} → {entrada['af']}/100 (+{ganado})",
        f"💪 Poder del personaje: {_rpg_poder_personaje(entrada):,}",
        "⭐ +10 XP",
    ]
    if subidos:
        lineas.append(f"🎉 ¡Subiste {subidos} nivel(es)!")
    await message.reply_text("\n".join(lineas))


def _rpg_contador(perfil: dict, clave: str) -> int:
    """Cuántas veces hizo algo el jugador (para las misiones diarias)."""
    oficios = perfil.get("oficios") or {}
    if clave in ("pescas", "minas", "talas", "cocinas", "mimos", "jefes"):
        return int(oficios.get(clave, 0) or 0)
    return int(perfil.get(clave, 0) or 0)


def _rpg_misiones_hoy(perfil: dict) -> tuple[list[tuple], dict]:
    """Misiones del día (3 al azar, estables durante el día)."""
    hoy = int(time.time() // 86400)
    estado = perfil.get("misiones")
    if not isinstance(estado, dict) or int(estado.get("dia", 0) or 0) != hoy:
        base = {clave: _rpg_contador(perfil, clave) for clave, *_ in RPG_MISIONES}
        estado = {"dia": hoy, "base": base, "hechas": []}
        perfil["misiones"] = estado
    if not isinstance(estado.get("base"), dict):
        estado["base"] = {}
    if not isinstance(estado.get("hechas"), list):
        estado["hechas"] = []
    elegidas = random.Random(hoy).sample(list(RPG_MISIONES), 3)
    return elegidas, estado


async def cmd_mision(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Misiones diarias: progresa jugando y reclama la recompensa."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    elegidas, estado = _rpg_misiones_hoy(perfil)
    accion = fold(" ".join(context.args or []))
    base = estado["base"]
    lineas = ["📜 MISIONES DEL DÍA", ""]
    cobradas = 0
    premio_total = 0
    xp_total = 0
    for clave, texto, meta, premio in elegidas:
        avance = max(0, _rpg_contador(perfil, clave) - int(base.get(clave, 0) or 0))
        hecha = avance >= meta
        cobrada = clave in estado["hechas"]
        marca = "✅" if cobrada else ("📬" if hecha else "⬜")
        lineas.append(f"{marca} {texto} · {min(avance, meta)}/{meta} → {money(premio)}")
        if accion.startswith("reclam") and hecha and not cobrada:
            estado["hechas"].append(clave)
            perfil["coins"] = int(perfil.get("coins", 0) or 0) + int(premio)
            xp_total += 40
            premio_total += int(premio)
            cobradas += 1
    if accion and not accion.startswith("reclam"):
        raise CommandError("Usa /mision para verlas o /mision reclamar para cobrar.")
    if cobradas:
        subidos = _rpg_sumar_xp(perfil, xp_total)
        save_data(force=True)
        lineas += [
            "",
            f"🎁 Cobraste {cobradas} misión(es): +{money(premio_total)} monedas y +{xp_total} XP",
        ]
        if subidos:
            lineas.append(f"🎉 ¡Subiste {subidos} nivel(es)!")
    else:
        save_data(force=True)
        lineas += ["", "Se renuevan cada día. /mision reclamar cuando toque."]
    await message.reply_text(truncate("\n".join(lineas)))


async def cmd_jefe(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Pelea contra un jefe una vez por hora."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    restante = _rpg_espera(perfil, "jefe", 3600)
    if restante:
        raise CommandError(f"El jefe se está curando. Vuelve en {_rpg_tiempo(restante)}.")
    if not (perfil.get("chars") or {}):
        raise CommandError("Necesitas personajes para pelear contra un jefe. /gacha")
    nombre, fuerza = random.choice(RPG_JEFES)
    poder = _rpg_poder_total(perfil)
    vida = random.randint(int(fuerza * 0.8), int(fuerza * 1.2))
    danio = int(poder * random.uniform(0.85, 1.2))
    gane = danio >= vida
    nivel = _rpg_nivel_info(perfil.get("xp", 0))[0]
    lineas = ["👹 JEFE", f"Te enfrentas a {nombre} ({vida} de vida).", f"⚔️ Tu golpe: {danio} de daño."]
    if gane:
        premio = 500 + vida // 2 + nivel * 15
        xp = 80 + vida // 10
        perfil["coins"] = int(perfil.get("coins", 0) or 0) + premio
        subidos = _rpg_sumar_xp(perfil, xp)
        extra = ""
        if random.random() < 0.35:
            botin = _rpg_tirar_tabla((("hierro", 40), ("oro", 30), ("diamante", 20), ("esmeralda", 10)))
            cuantos = random.randint(1, 2)
            _rpg_dar(perfil, botin, cuantos)
            datos = _rpg_recurso(botin)
            extra = f"\n🎁 Botín: +{cuantos} {datos['icono']} {datos['nombre']}"
        lineas += [f"🏆 ¡Lo derrotaste!", f"💰 +{money(premio)} monedas · ⭐ +{xp} XP{extra}"]
        if subidos:
            lineas.append(f"🎉 ¡Subiste {subidos} nivel(es)!")
    else:
        perdida = min(int(perfil.get("coins", 0) or 0), random.randint(80, 220))
        perfil["coins"] = int(perfil.get("coins", 0) or 0) - perdida
        _rpg_sumar_xp(perfil, 20)
        lineas += [
            "💀 Te faltó golpe y te sacó del campo.",
            f"💰 -{money(perdida)} monedas · ⭐ +20 XP",
        ]
    oficios = perfil.setdefault("oficios", {})
    oficios["jefes"] = int(oficios.get("jefes", 0) or 0) + 1
    _rpg_marcar(perfil, "jefe")
    save_data(force=True)
    lineas.append(f"💼 Cartera: {money(int(perfil['coins']))}")
    await message.reply_text("\n".join(lineas))


async def cmd_arena(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Combate de arena contra un rival de tu nivel, cada media hora."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    restante = _rpg_espera(perfil, "arena", 1800)
    if restante:
        raise CommandError(f"La arena está cerrada para ti {_rpg_tiempo(restante)}.")
    if not (perfil.get("chars") or {}):
        raise CommandError("Necesitas personajes. Tira /gacha primero.")
    poder = _rpg_poder_total(perfil)
    rival = max(30, int(poder * random.uniform(0.6, 1.4)))
    gane = random.random() < poder / max(1, poder + rival)
    nivel = _rpg_nivel_info(perfil.get("xp", 0))[0]
    if gane:
        premio = 200 + nivel * 15 + min(400, rival // 3)
        perfil["coins"] = int(perfil.get("coins", 0) or 0) + premio
        subidos = _rpg_sumar_xp(perfil, 45)
        texto = f"🏆 Ganaste el combate.\n💰 +{money(premio)} monedas · ⭐ +45 XP"
        if subidos:
            texto += f"\n🎉 ¡Subiste {subidos} nivel(es)!"
    else:
        _rpg_sumar_xp(perfil, 15)
        texto = "💥 Perdiste el combate. ⭐ +15 XP"
    _rpg_marcar(perfil, "arena")
    save_data(force=True)
    await message.reply_text(
        f"🏟 ARENA\nTú ({poder:,}) vs un rival ({rival:,})\n\n{texto}"
    )


async def cmd_expedicion(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Tres rondas de mazmorra con recompensa acumulada, cada 2 horas."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    restante = _rpg_espera(perfil, "expedicion", 2 * 3600)
    if restante:
        raise CommandError(f"Estás descansando de la última. Vuelve en {_rpg_tiempo(restante)}.")
    if not (perfil.get("chars") or {}):
        raise CommandError("Necesitas personajes para la expedición. /gacha")
    poder = _rpg_poder_total(perfil)
    lineas = ["🗺 EXPEDICIÓN", ""]
    ganado = 0
    xp = 0
    for ronda in range(1, 5):
        enemigo = int(poder * (0.5 + ronda * 0.22))
        if random.random() > poder / max(1, poder + enemigo):
            lineas.append(f"Ronda {ronda}: caíste ante un enemigo de {enemigo:,}.")
            break
        botin = 100 + ronda * 110 + min(200, poder // 15)
        ganado += botin
        xp += 25 + ronda * 10
        lineas.append(f"Ronda {ronda}: superada (+{money(botin)} monedas).")
    else:
        extra = 400
        ganado += extra
        lineas.append(f"🏁 ¡Completaste las 4 rondas! Bonus +{money(extra)}.")
    perfil["coins"] = int(perfil.get("coins", 0) or 0) + ganado
    subidos = _rpg_sumar_xp(perfil, xp)
    _rpg_marcar(perfil, "expedicion")
    save_data(force=True)
    lineas += ["", f"💰 Total: +{money(ganado)} monedas · ⭐ +{xp} XP"]
    if subidos:
        lineas.append(f"🎉 ¡Subiste {subidos} nivel(es)!")
    await message.reply_text("\n".join(lineas))


async def cmd_tragaperras(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Tragaperras: tres iguales pagan multiplicador."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    texto = " ".join(context.args or []).strip()
    if not texto.isdigit():
        raise CommandError("Uso: /tragaperras <apuesta>   (mínimo 50)")
    apuesta = int(texto)
    if apuesta < 50:
        raise CommandError("La apuesta mínima es de 50 monedas.")
    if int(perfil.get("coins", 0) or 0) < apuesta:
        raise CommandError(f"No tienes {money(apuesta)} en la cartera.")
    simbolos = [clave for clave, _ in RPG_SLOT]
    tirada = [random.choices(simbolos, weights=[30, 25, 20, 15, 10])[0] for _ in range(3)]
    perfil["coins"] = int(perfil.get("coins", 0) or 0) - apuesta
    premio = 0
    if tirada[0] == tirada[1] == tirada[2]:
        multiplicador = dict(RPG_SLOT)[tirada[0]]
        premio = apuesta * int(multiplicador)
        resultado = f"🎉 ¡Tres {tirada[0]}! x{multiplicador}"
    elif tirada[0] == tirada[1] or tirada[0] == tirada[2] or tirada[1] == tirada[2]:
        premio = apuesta
        resultado = "🔁 Dos iguales: te devolvemos la apuesta"
    else:
        resultado = "😬 Ninguna coincidencia."
    if premio:
        perfil["coins"] = int(perfil.get("coins", 0) or 0) + premio
        _rpg_sumar_xp(perfil, 10)
    save_data(force=True)
    await message.reply_text(
        f"🎰 TRAGAPERRAS\n{' | '.join(tirada)}\n\n{resultado}\n"
        f"💰 Apuesta: {money(apuesta)} · Premio: {money(premio)}\n"
        f"💼 Cartera: {money(int(perfil['coins']))}"
    )


async def cmd_loteria(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Boleto de lotería instantánea: 3 dígitos contra 3 dígitos."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    if int(perfil.get("coins", 0) or 0) < RPG_LOTERIA_PRECIO:
        raise CommandError(f"El boleto cuesta {money(RPG_LOTERIA_PRECIO)} monedas.")
    perfil["coins"] = int(perfil.get("coins", 0) or 0) - RPG_LOTERIA_PRECIO
    mias = [random.randint(0, 9) for _ in range(3)]
    premio_digitos = [random.randint(0, 9) for _ in range(3)]
    aciertos = sum(1 for a, b in zip(mias, premio_digitos) if a == b)
    premio = {0: 0, 1: 500, 2: 3000, 3: 25000}.get(aciertos, 0)
    if premio:
        perfil["coins"] = int(perfil.get("coins", 0) or 0) + premio
        _rpg_sumar_xp(perfil, 15)
    save_data(force=True)
    await message.reply_text(
        f"🎟 LOTERÍA\nTu número: {' '.join(map(str, mias))}\n"
        f"Sorteo: {' '.join(map(str, premio_digitos))}\n\n"
        f"{'🎉 ' + str(aciertos) + ' acierto(s): +' + money(premio) + ' monedas' if premio else '😐 Ningún acierto.'}\n"
        f"💼 Cartera: {money(int(perfil['coins']))}"
    )


async def cmd_robar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Intenta robarle monedas a otro jugador (una vez por hora)."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    texto = " ".join(context.args or []).strip()
    respuesta = getattr(message, "reply_to_message", None)
    if not texto and (respuesta is None or getattr(respuesta, "from_user", None) is None):
        raise CommandError("Uso: /robar <@usuario|ID>  (o responde a su mensaje)")
    uid, nombre = _rpg_objetivo(update, texto)
    if uid == str(getattr(update.effective_user, "id", 0) or 0):
        raise CommandError("Robarte a ti mismo no suma.")
    restante = _rpg_espera(perfil, "robo", 3600)
    if restante:
        raise CommandError(f"Estás escondido de la policía: {_rpg_tiempo(restante)}.")
    otro = _rpg_por_id(uid, nombre)
    if int(otro.get("coins", 0) or 0) < 100:
        raise CommandError(f"{otro.get('nombre') or 'Ese jugador'} no tiene nada que valga la pena.")
    exito = random.random() < 0.42
    lineas = ["🕵️ ROBÓ"]
    if exito:
        botin = min(2000, max(50, int(int(otro["coins"]) * random.uniform(0.05, 0.15))))
        otro["coins"] = int(otro["coins"]) - botin
        perfil["coins"] = int(perfil.get("coins", 0) or 0) + botin
        _rpg_sumar_xp(perfil, 30)
        lineas += [
            f"Le robaste {money(botin)} monedas a {otro.get('nombre') or uid}.",
            "⭐ +30 XP",
        ]
    else:
        multa = min(int(perfil.get("coins", 0) or 0), random.randint(100, 300))
        perfil["coins"] = int(perfil.get("coins", 0) or 0) - multa
        otro["coins"] = int(otro.get("coins", 0) or 0) + multa
        _rpg_sumar_xp(perfil, 10)
        lineas += [
            "Te pillaron y tuviste que pagar la fianza.",
            f"💸 -{money(multa)} monedas para {otro.get('nombre') or uid} · ⭐ +10 XP",
        ]
    _rpg_marcar(perfil, "robo")
    save_data(force=True)
    lineas.append(f"💼 Cartera: {money(int(perfil['coins']))}")
    await message.reply_text("\n".join(lineas))


async def cmd_mendigar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Pide limosna cada cuarto de hora."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    restante = _rpg_espera(perfil, "mendigar", 15 * 60)
    if restante:
        raise CommandError(f"Dale tiempo a la gente: {_rpg_tiempo(restante)}.")
    monedas = random.randint(20, 90)
    perfil["coins"] = int(perfil.get("coins", 0) or 0) + monedas
    _rpg_sumar_xp(perfil, 8)
    _rpg_marcar(perfil, "mendigar")
    save_data(force=True)
    await message.reply_text(
        f"🙏 Mendigaste y juntaste {money(monedas)} monedas. ⭐ +8 XP\n"
        f"💼 Cartera: {money(int(perfil['coins']))}"
    )


async def cmd_crimen(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Un crimen arriesgado cada 45 minutos."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    restante = _rpg_espera(perfil, "crimen", 45 * 60)
    if restante:
        raise CommandError(f"Todavía te buscan: {_rpg_tiempo(restante)}.")
    if random.random() < 0.5:
        premio = random.randint(350, 1100)
        perfil["coins"] = int(perfil.get("coins", 0) or 0) + premio
        subidos = _rpg_sumar_xp(perfil, 40)
        texto = f"🦹 El golpe salió perfecto: +{money(premio)} monedas. ⭐ +40 XP"
        if subidos:
            texto += f"\n🎉 ¡Subiste {subidos} nivel(es)!"
    else:
        multa = min(int(perfil.get("coins", 0) or 0), random.randint(150, 500))
        perfil["coins"] = int(perfil.get("coins", 0) or 0) - multa
        _rpg_sumar_xp(perfil, 10)
        texto = f"🚨 Te atraparon: -{money(multa)} monedas. ⭐ +10 XP"
    _rpg_marcar(perfil, "crimen")
    save_data(force=True)
    await message.reply_text(f"{texto}\n💼 Cartera: {money(int(perfil['coins']))}")


async def cmd_clan(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Clanes: crear, unirse, aportar y ranking."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    partes = list(context.args or [])
    accion = fold(partes[0]) if partes else ""
    resto = " ".join(partes[1:]).strip()
    clanes = _rpg_clanes()
    uid = str(getattr(update.effective_user, "id", 0) or 0)
    clave_actual, clan_actual = _rpg_clan_de(perfil)
    if not accion or accion in ("info", "ver"):
        if not clan_actual:
            lineas = ["🛡 CLANES", "", "No estás en ninguno."]
            if clanes:
                lineas.append("\nTop de clanes:")
                for clave, clan in sorted(
                    clanes.items(), key=lambda p: int(p[1].get("banco", 0) or 0), reverse=True
                )[:5]:
                    lineas.append(
                        f"• {clan.get('nombre')} · nv {clan.get('nivel', 1)} · "
                        f"{len(clan.get('miembros') or [])} miembro(s)"
                    )
            lineas += [
                "",
                f"Crear: /clan crear <nombre> ({money(RPG_CLAN_COSTE)} monedas)",
                "Unirse: /clan unirse <nombre> · Aportar: /clan aportar <cantidad>",
            ]
            await message.reply_text(truncate("\n".join(lineas)))
            return
        miembros = clan_actual.get("miembros") or []
        await message.reply_text(
            f"🛡 {clan_actual.get('nombre')}\n"
            f"👑 Jefe: {clan_actual.get('jefe_nombre') or clan_actual.get('jefe')}\n"
            f"🏅 Nivel: {clan_actual.get('nivel', 1)} · 🏦 Banco: "
            f"{money(int(clan_actual.get('banco', 0) or 0))}\n"
            f"👥 {len(miembros)} miembro(s) · ⚔️ +{_rpg_poder_clan(perfil)} de poder"
        )
        return
    if accion in ("crear", "fundar"):
        if not resto:
            raise CommandError("Uso: /clan crear <nombre del clan>")
        nombre = " ".join(resto.split())[:24]
        slug = _rpg_clave(nombre)
        if clave_actual:
            raise CommandError("Ya estás en un clan. Sal con /clan salir.")
        if slug in clanes:
            raise CommandError("Ese nombre de clan ya existe.")
        if int(perfil.get("coins", 0) or 0) < RPG_CLAN_COSTE:
            raise CommandError(f"Fundar un clan cuesta {money(RPG_CLAN_COSTE)} monedas.")
        perfil["coins"] = int(perfil.get("coins", 0) or 0) - RPG_CLAN_COSTE
        clanes[slug] = {
            "nombre": nombre,
            "jefe": uid,
            "jefe_nombre": perfil.get("nombre") or uid,
            "miembros": [uid],
            "banco": 0,
            "nivel": 1,
            "creado": time.time(),
        }
        perfil["clan"] = slug
        save_data(force=True)
        await message.reply_text(
            f"🛡 Clan «{nombre}» fundado.\n"
            f"Invita con /clan unirse {nombre} · Aporta con /clan aportar 1000"
        )
        return
    if accion in ("unirse", "entrar"):
        if clave_actual:
            raise CommandError("Ya estás en un clan.")
        if not resto:
            raise CommandError("Uso: /clan unirse <nombre del clan>")
        slug = _rpg_clave(resto)
        clan = clanes.get(slug)
        if not clan:
            raise CommandError("No existe ese clan. Mira /clan para los disponibles.")
        miembros = clan.setdefault("miembros", [])
        if uid not in miembros:
            miembros.append(uid)
        perfil["clan"] = slug
        save_data(force=True)
        await message.reply_text(f"🛡 Te uniste a «{clan.get('nombre')}».")
        return
    if accion in ("salir", "irme"):
        if not clan_actual:
            raise CommandError("No estás en ningún clan.")
        miembros = clan_actual.get("miembros") or []
        if uid in miembros:
            miembros.remove(uid)
        if clan_actual.get("jefe") == uid:
            if miembros:
                clan_actual["jefe"] = miembros[0]
                clan_actual["jefe_nombre"] = (
                    (_rpg_usuarios().get(miembros[0]) or {}).get("nombre") or miembros[0]
                )
            else:
                clanes.pop(clave_actual, None)
        perfil["clan"] = ""
        save_data(force=True)
        await message.reply_text("👋 Saliste del clan.")
        return
    if accion in ("aportar", "donar"):
        if not clan_actual:
            raise CommandError("No estás en ningún clan.")
        if not resto.isdigit() or int(resto) <= 0:
            raise CommandError("Uso: /clan aportar <cantidad>")
        cantidad = int(resto)
        if int(perfil.get("coins", 0) or 0) < cantidad:
            raise CommandError(f"No tienes {money(cantidad)} en la cartera.")
        perfil["coins"] = int(perfil.get("coins", 0) or 0) - cantidad
        clan_actual["banco"] = int(clan_actual.get("banco", 0) or 0) + cantidad
        clan_actual["nivel"] = max(1, min(20, 1 + int(clan_actual["banco"]) // 10000))
        save_data(force=True)
        await message.reply_text(
            f"🏦 Aportaste {money(cantidad)} al clan.\n"
            f"Banco: {money(int(clan_actual['banco']))} · Nivel {clan_actual['nivel']}"
        )
        return
    if accion in ("top", "ranking"):
        if not clanes:
            raise CommandError("Todavía no hay clanes. Funda el primero.")
        lineas = ["🛡 TOP DE CLANES", ""]
        for puesto, (_, clan) in enumerate(
            sorted(clanes.items(), key=lambda p: int(p[1].get("banco", 0) or 0), reverse=True)[:10],
            1,
        ):
            lineas.append(
                f"{puesto}. {clan.get('nombre')} · nv {clan.get('nivel', 1)} · "
                f"{money(int(clan.get('banco', 0) or 0))}"
            )
        await message.reply_text("\n".join(lineas))
        return
    raise CommandError("Usa /clan, crear, unirse, salir, aportar o top.")


async def cmd_semanal(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Recompensa semanal, una vez cada 7 días."""
    message = update.effective_message
    perfil = _rpg_usuario(update)
    restante = _rpg_espera(perfil, "semanal", 7 * 86400)
    if restante:
        raise CommandError(f"Vuelve en {_rpg_tiempo(restante)} para la semanal.")
    nivel = _rpg_nivel_info(perfil.get("xp", 0))[0]
    premio = 2500 + nivel * 100
    perfil["coins"] = int(perfil.get("coins", 0) or 0) + premio
    subidos = _rpg_sumar_xp(perfil, 150)
    _rpg_marcar(perfil, "semanal")
    save_data(force=True)
    lineas = [
        "🗓 RECOMPENSA SEMANAL",
        f"💰 +{money(premio)} monedas · ⭐ +150 XP",
        f"💼 Cartera: {money(int(perfil['coins']))}",
    ]
    if subidos:
        lineas.append(f"🎉 ¡Subiste {subidos} nivel(es)!")
    await message.reply_text("\n".join(lineas))


HANDLERS = {
    "start": cmd_start,
    "menu": cmd_menu,
    "help": cmd_help,
    "ping": cmd_ping,
    "info": cmd_info,
    "buscar": cmd_buscar,
    "salud": cmd_salud,
    "recordar": cmd_recordar,
    "convertir": cmd_convertir,
    "separar": cmd_separar,
    "denoise": cmd_denoise,
    "resumen": cmd_resumen,
    "estado": cmd_estado,
    "version": cmd_version,
    "calc": cmd_calc,
    "clima": cmd_clima,
    "noticias": cmd_noticias,
    "wiki": cmd_wiki,
    "traducir": cmd_traducir,
    "cripto": cmd_cripto,
    "divisa": cmd_divisa,
    "sismos": cmd_sismos,
    "pokemon": cmd_pokemon,
    "perro": cmd_perro,
    "gato": cmd_gato,
    "chiste": cmd_chiste,
    "github": cmd_github,
    "ip": cmd_ip,
    "dns": cmd_dns,
    "whois": cmd_whois,
    "yt": cmd_yt,
    "qr": cmd_qr,
    "acortar": cmd_acortar,
    "dado": cmd_dado,
    "moneda": cmd_moneda,
    "nasa": cmd_nasa,
    "receta": cmd_receta,
    "trago": cmd_trago,
    "serie": cmd_serie,
    "anime": cmd_anime,
    "libro": cmd_libro,
    "aire": cmd_aire,
    "pais": cmd_pais,
    "stack": cmd_stack,
    "radio": cmd_radio,
    "mc": cmd_mc,
    "carta": cmd_carta,
    "trivia": cmd_trivia,
    "wayback": cmd_wayback,
    "publicar": cmd_publicar,
    "sol": cmd_sol,
    "accion": cmd_accion,
    "gif": cmd_gif,
    "pelicula": cmd_pelicula,
    "claves": cmd_claves,
    "iss": cmd_iss,
    "arte": cmd_arte,
    "poema": cmd_poema,
    "consejo": cmd_consejo,
    "nombre": cmd_nombre,
    "feriados": cmd_feriados,
    "cerveza": cmd_cerveza,
    "producto": cmd_producto,
    "musica": cmd_musica,
    "letra": cmd_letra,
    "color": cmd_color,
    "aburrido": cmd_aburrido,
    "zorro": cmd_zorro,
    "dato": cmd_dato,
    "tcg": cmd_tcg,
    "f1": cmd_f1,
    "mar": cmd_mar,
    "http": cmd_http,
    "universidad": cmd_universidad,
    "deporte": cmd_deporte,
    "covid": cmd_covid,
    "app": cmd_app,
    "mp3": cmd_mp3,
    "mp4": cmd_mp4,
    "spotify": cmd_spotify,
    "spotifydl": cmd_spotifydl,
    "ytmusic": cmd_ytmusic,
    "pinterest": cmd_pinterest,
    "instagram": cmd_instagram,
    "facebook": cmd_facebook,
    "tiktok": cmd_tiktok,
    "ttplay": cmd_ttplay,
    "vincular": cmd_vincular,
    "credenciales": cmd_credenciales,
    "fbstalk": cmd_fbstalk,
    "mediafire": cmd_mediafire,
    "terabox": cmd_terabox,
    "oploverz": cmd_oploverz,
    "humanizar": cmd_humanizar,
    "tourl": cmd_tourl,
    "captura": cmd_captura,
    "descargar": cmd_descargar,
    "reddit": cmd_reddit,
    "discord": cmd_discord,
    "x": cmd_x,
    "threads": cmd_threads,
    "vimeo": cmd_vimeo,
    "twitch": cmd_twitch,
    "soundcloud": cmd_soundcloud,
    "dailymotion": cmd_dailymotion,
    "rumble": cmd_rumble,
    "bilibili": cmd_bilibili,
    "ia": cmd_ia,
    "deepai": cmd_deepai,
    "tts": cmd_tts,
    "brat": cmd_brat,
    "bratvid": cmd_bratvid,
    "banner": cmd_banner,
    "qwindows": cmd_qwindows,
    "cumple": cmd_cumple,
    "nivel": cmd_nivel,
    "apistatus": cmd_apistatus,
    "antilink": cmd_antilink,
    "echo": cmd_echo,
    "rpg": cmd_rpg,
    "diario": cmd_diario,
    "trabajar": cmd_trabajar,
    "aventura": cmd_aventura,
    "gacha": cmd_gacha,
    "waifus": cmd_waifus,
    "waifu": cmd_waifu,
    "tienda": cmd_tienda,
    "comprar": cmd_comprar,
    "inventario": cmd_inventario,
    "usar": cmd_usar,
    "entrenar": cmd_entrenar,
    "duelo": cmd_duelo,
    "banco": cmd_banco,
    "pagar": cmd_pagar,
    "apostar": cmd_apostar,
    "casar": cmd_casar,
    "divorciar": cmd_divorciar,
    "pareja": cmd_pareja,
    "regalar": cmd_regalar,
    "vender": cmd_vender,
    "logros": cmd_logros,
    "top": cmd_top,
    "pescar": cmd_pescar,
    "minar": cmd_minar,
    "talar": cmd_talar,
    "cocinar": cmd_cocinar,
    "forjar": cmd_forjar,
    "alquimia": cmd_alquimia,
    "mascota": cmd_mascota,
    "mimos": cmd_mimos,
    "mision": cmd_mision,
    "jefe": cmd_jefe,
    "arena": cmd_arena,
    "expedicion": cmd_expedicion,
    "tragaperras": cmd_tragaperras,
    "loteria": cmd_loteria,
    "robar": cmd_robar,
    "mendigar": cmd_mendigar,
    "crimen": cmd_crimen,
    "clan": cmd_clan,
    "semanal": cmd_semanal,
}


async def maintenance_loop(application: Application) -> None:
    """Entrega recordatorios, avisa al dueño de los fallos y guarda el estado."""
    while True:
        now = time.time()
        pending = [r for r in _DATA["reminders"] if float(r.get("due", 0)) <= now]
        for reminder in pending:
            try:
                await application.bot.send_message(
                    reminder["chat_id"], f"⏰ Recordatorio: {reminder.get('text', '')}"
                )
            except TelegramError as exc:
                print(f"No pude enviar un recordatorio: {exc}")
            try:
                _DATA["reminders"].remove(reminder)
            except ValueError:
                pass
            save_data(force=True)
        while _ALERTS:
            alert = _ALERTS[0]
            print(f"AVISO: {alert}")
            if OWNER_ID:
                try:
                    await application.bot.send_message(OWNER_ID, alert)
                except TelegramError as exc:
                    print(f"No pude avisar al dueño: {exc}")
            _ALERTS.pop(0)
        save_data()
        await asyncio.sleep(15)


def _counted(command: str, handler):
    """Envuelve un comando para llevar la cuenta de cuántas veces se usa."""

    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        bump_usage(command)
        await handler(update, context)

    return wrapper


def register_handlers(application: Application) -> None:
    for command, handler in HANDLERS.items():
        application.add_handler(CommandHandler(command, _counted(command, handler)))
    # El antilink va en el grupo -1 para revisar los mensajes antes que nadie.
    application.add_handler(
        MessageHandler(
            filters.ChatType.GROUPS & (filters.TEXT | filters.CAPTION) & ~filters.COMMAND,
            antilink_guard,
        ),
        group=-1,
    )
    application.add_handler(CallbackQueryHandler(on_antilink_callback, pattern=r"^al:"))
    application.add_handler(CallbackQueryHandler(on_menu_callback, pattern=r"^m:"))
    application.add_handler(CallbackQueryHandler(on_update_callback, pattern=r"^upd:"))
    application.add_handler(CallbackQueryHandler(on_reminder_callback, pattern=r"^rm:"))
    application.add_handler(CallbackQueryHandler(on_download_callback, pattern=r"^dl:"))
    application.add_handler(CallbackQueryHandler(on_oplo_send, pattern=r"^op:"))
    application.add_handler(CallbackQueryHandler(on_gdrive_callback, pattern=r"^gd:"))
    application.add_handler(CallbackQueryHandler(on_mediafire_callback, pattern=r"^mf:"))
    application.add_handler(InlineQueryHandler(on_inline))
    # En privado, el texto sin comando puede ser el código o la contraseña 2FA.
    application.add_handler(
        MessageHandler(
            filters.ChatType.PRIVATE & filters.TEXT & ~filters.COMMAND,
            on_vincular_message,
        ),
        group=1,
    )
    # En privado también llegan el api_id y el api_hash de /credenciales.
    application.add_handler(
        MessageHandler(
            filters.ChatType.PRIVATE & filters.TEXT & ~filters.COMMAND,
            on_credenciales_message,
        ),
        group=2,
    )


# --------------------------------------------------------------------------
# Arranque
# --------------------------------------------------------------------------
def main() -> None:
    while True:
        token = load_or_ask_token()

        if check_token(token):
            break

        print("Telegram rechazó ese token. Vamos a pedirlo otra vez.")
        forget_token()

    if check_and_update():
        restart_with_new_version()

    application = (
        Application.builder()
        .token(token)
        .post_init(on_startup)
        .post_shutdown(on_shutdown)
        .build()
    )
    register_handlers(application)
    application.add_error_handler(on_error)

    print(f"Bot v{VERSION} arrancado con {len(COMMANDS)} comandos. Pulsa Ctrl+C para detenerlo.")
    application.run_polling()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nBot detenido.")
