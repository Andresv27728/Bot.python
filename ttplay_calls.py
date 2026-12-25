#!/usr/bin/env python3
"""Música en llamadas de voz de grupo con una cuenta personal de Telegram.

Usa Kurigram (userbot MTProto) y la versión estable py-tgcalls 3.0.1. El bot
de Telegram no puede iniciar llamadas grupales ni agregar a una persona por
su número: por eso la llamada la crea una cuenta personal con sesión MTProto.

La cuenta personal necesita el permiso MTProto ``manage_call`` en el grupo
para crear la llamada. El bot no cambia permisos ni usa sus propios permisos
(``can_manage_video_chats``) como sustituto.

El camino principal para vincular la cuenta es /vincular en el chat privado
con el bot. /credenciales (también en privado) guarda TTPLAY_API_ID y
TTPLAY_API_HASH en token.txt, el mismo archivo local del token del bot. El
código, la contraseña de dos pasos, el api_id y el api_hash se borran en
cuanto llegan y nunca se guardan en logs ni se repiten. ``ttplay_login.py``
queda como alternativa por consola privada.
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import re
import shutil
import sys
import tempfile
import time
from collections import deque
from dataclasses import dataclass, field
from importlib import metadata
from pathlib import Path
from typing import Any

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


# --------------------------------------------------------------------------
# Configuración (variables de entorno; nada de secretos en el repositorio)
# --------------------------------------------------------------------------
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


# --------------------------------------------------------------------------
# Permisos del comando
# --------------------------------------------------------------------------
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


# --------------------------------------------------------------------------
# Membresía, invitación y permiso MTProto manage_call
# --------------------------------------------------------------------------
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
    solo si tiene can_invite_users. Si no, se pide al owner que la agregue
    manualmente. Nunca se promociona ni se cambian permisos.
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
        raise TTPlayError(
            "La cuenta personal no tiene el permiso MTProto manage_call en "
            "este grupo. Pide al owner que la haga administradora con "
            "«Gestionar llamadas» de forma manual; el bot no cambia permisos."
        )
    return permissions


# --------------------------------------------------------------------------
# Resolver la canción con el buscador que ya usa el bot
# --------------------------------------------------------------------------
@dataclass
class Track:
    title: str
    artist: str = ""
    audio_url: str = ""
    source: str = ""
    page_url: str = ""
    temp_dir: str | None = None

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
    title = str(data.get("title") or "").strip() or text
    artist = str(data.get("artist") or "").strip()
    return Track(
        title=title,
        artist=artist,
        audio_url=audio,
        source=str(data.get("source") or ""),
        page_url=str(data.get("page_url") or ""),
    )


# --------------------------------------------------------------------------
# Cola, lock por grupo, temporizadores y limpieza
# --------------------------------------------------------------------------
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
    ):
        self.backend = backend
        self.fetch_audio = fetch_audio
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
        blob = await self.fetch_audio(track.audio_url)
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
                try:
                    path = await self._materialize(track)
                    await self.backend.play_audio(session.chat_id, path)
                    session.call_active = True
                    session.playing = True
                    await session.finished.wait()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    await self._notify(
                        session.chat_id,
                        f"⚠️ No pude reproducir «{track.display()}»: "
                        f"{_short_error(exc)}",
                    )
                finally:
                    session.playing = False
                    session.current = None
                    self._cleanup_track(track)
        except asyncio.CancelledError:
            raise

    async def handle_stream_ended(self, chat_id: int) -> None:
        """Aviso del evento StreamEnded (solo audio) de PyTgCalls."""
        session = self._sessions.get(int(chat_id))
        if session is not None and session.current is not None:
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


# --------------------------------------------------------------------------
# /vincular: conectar la cuenta MTProto desde el chat privado
# --------------------------------------------------------------------------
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


class LinkManager:
    """Vincula la cuenta MTProto con /vincular, solo por chat privado.

    Hay un solo intento activo a la vez. El código y la contraseña de dos
    pasos nunca se guardan, imprimen ni repiten: solo pasan a Kurigram.
    """

    def __init__(
        self,
        config: TTCallConfig,
        *,
        client_factory=None,
        timeout: float = LINK_ATTEMPT_TIMEOUT_SECONDS,
        clock=None,
        on_timeout=None,
    ):
        self.config = config
        self._client_factory = client_factory
        self._timeout = float(timeout)
        self._clock = clock or time.monotonic
        self._on_timeout = on_timeout
        self._lock = asyncio.Lock()
        self._attempt: _LinkAttempt | None = None

    def _now(self) -> float:
        return float(self._clock())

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
            return (
                f"📲 Envié un código de Telegram al número {clean}. "
                "Pégame aquí el código que te llegó; lo borraré en cuanto lo reciba. "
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
        """Procesa el código o la contraseña 2FA sin repetir el secreto."""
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
            secret = str(text or "")
            if not secret.strip():
                return "Envía el código que te llegó por Telegram."
            if attempt.stage == "code":
                code = re.sub(r"\s+", "", secret)
                if not re.fullmatch(r"\d{4,10}", code):
                    return (
                        "El código debe ser solo números. Pégamelo otra vez "
                        "o envía /vincular cancelar."
                    )
                try:
                    await attempt.client.sign_in(
                        attempt.phone, attempt.phone_code_hash, code
                    )
                except Exception as exc:
                    if exc.__class__.__name__ == "SessionPasswordNeeded":
                        # El mismo intento sigue con el plazo original de 5 min.
                        attempt.stage = "password"
                        return (
                            "🔐 Esta cuenta tiene contraseña de dos pasos. "
                            "Pégame la contraseña en este chat; la borraré en cuanto la reciba. "
                            f"El intento caduca en {self._expiry_text()}. "
                            "Para cancelar: /vincular cancelar"
                        )
                    await self._finish(attempt)
                    return _auth_error_message(exc, stage="code")
            else:
                try:
                    await attempt.client.check_password(secret)
                except Exception as exc:
                    await self._finish(attempt)
                    return _auth_error_message(exc, stage="password")
            return await self._complete(attempt)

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


# --------------------------------------------------------------------------
# /credenciales: guardar api_id y api_hash en token.txt desde chat privado
# --------------------------------------------------------------------------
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


# --------------------------------------------------------------------------
# Backend real: Kurigram (userbot MTProto) + PyTgCalls 3.0.1
# --------------------------------------------------------------------------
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


# --------------------------------------------------------------------------
# Inicio de sesión: solo desde una consola privada (ttplay_login.py)
# --------------------------------------------------------------------------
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
