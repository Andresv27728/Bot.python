"""Pruebas de /ttplay con mocks: sin login, llamadas, invitaciones ni expulsiones reales."""

from __future__ import annotations

import asyncio
import importlib.util
import queue
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import bot
import pyrogram
import bot as tc


def member(status: str, **kwargs):
    return SimpleNamespace(status=status, **kwargs)


def kurigram_member(status: str, can_manage_video_chats: bool = False):
    return SimpleNamespace(
        status=SimpleNamespace(name=status),
        privileges=SimpleNamespace(
            can_manage_video_chats=can_manage_video_chats
        ),
    )


async def wait_until(predicate, timeout: float = 2.0) -> None:
    limit = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() > limit:
            raise AssertionError("La condición no se cumplió a tiempo")
        await asyncio.sleep(0.002)


class FakeConsole:
    """Consola simulada: entrega valores escritos y registra prompts.

    Nunca toca la consola real del proceso de pruebas.
    """

    def __init__(self, values=None, *, eof_when_empty: bool = False):
        self._queue: queue.Queue = queue.Queue()
        for value in values or []:
            self._queue.put(value)
        self._eof_when_empty = eof_when_empty
        self._closed = False
        self.prompts: list[str] = []
        self.printed: list[str] = []

    def input(self, prompt=""):
        self.prompts.append(str(prompt))
        while True:
            if self._closed:
                raise EOFError
            try:
                return self._queue.get(timeout=0.05)
            except queue.Empty:
                if self._eof_when_empty:
                    raise EOFError

    def close(self):
        self._closed = True

    def print(self, *args, **kwargs):
        self.printed.append(" ".join(str(a) for a in args))

    def push(self, value):
        self._queue.put(value)

    @property
    def printed_text(self):
        return "\n".join(self.printed)


class FakeBot:
    """Bot de Telegram simulado para membresía e invitaciones."""

    def __init__(self, members: dict, *, invite_link: str = "https://t.me/+AbCdEf123", me_id: int = 999):
        self.members = members
        self.invite_link = invite_link
        self.me_id = me_id
        self.created: list[tuple[int, dict]] = []
        self.revoked: list[tuple[int, str]] = []
        self.promoted: list[tuple[int, int, dict]] = []
        self.promote_error: Exception | None = None

    async def get_chat_member(self, chat_id: int, user_id: int):
        value = self.members.get((chat_id, user_id))
        if isinstance(value, Exception):
            raise value
        if value is None:
            return member("left")
        return value

    async def get_me(self):
        return SimpleNamespace(id=self.me_id)

    async def promote_chat_member(self, chat_id: int, user_id: int, **kwargs):
        self.promoted.append((chat_id, user_id, kwargs))
        if self.promote_error is not None:
            raise self.promote_error
        return True

    async def create_chat_invite_link(self, chat_id: int, **kwargs):
        self.created.append((chat_id, kwargs))
        return SimpleNamespace(invite_link=self.invite_link)

    async def revoke_chat_invite_link(self, chat_id: int, link: str):
        self.revoked.append((chat_id, link))


class FakeClient:
    """Cliente Kurigram simulado para get_chat_member."""

    def __init__(self, permissions=None, error: Exception | None = None):
        self.permissions = permissions
        self.error = error
        self.calls = 0
        self.last_user = None

    async def get_chat_member(self, chat_id: int, user_id: int):
        self.calls += 1
        self.last_user = user_id
        if self.error is not None:
            raise self.error
        return self.permissions


class FakeBackend:
    """Backend de llamadas simulado; no contacta con Telegram."""

    def __init__(self, *, ensure_error: Exception | None = None):
        self.ensure_calls: list[int] = []
        self.play_calls: list[tuple[int, bytes]] = []
        self.played_paths: list[Path] = []
        self.leave_call_calls: list[int] = []
        self.leave_group_calls: list[int] = []
        self.events: list[str] = []
        self.ensure_error = ensure_error
        self.closed = 0

    async def ensure_ready(self, chat_id: int):
        self.ensure_calls.append(chat_id)
        if self.ensure_error is not None:
            raise self.ensure_error
        return SimpleNamespace(manage_call=True)

    async def play_audio(self, chat_id: int, path):
        path = Path(path)
        self.events.append("play")
        self.play_calls.append((chat_id, path.read_bytes()))
        self.played_paths.append(path)

    async def leave_call(self, chat_id: int):
        self.leave_call_calls.append(chat_id)

    async def leave_group(self, chat_id: int):
        self.leave_group_calls.append(chat_id)

    async def close(self):
        self.closed += 1


class PermissionsTests(unittest.IsolatedAsyncioTestCase):
    async def test_any_member_can_use_ttplay_in_groups_without_owner_or_allowlist(self):
        # Sin owner ni allowlist: cualquier miembro de un grupo puede usarlo.
        tc.authorize_request("group")
        tc.authorize_request("supergroup")
        with self.assertRaises(tc.TTPlayError):
            tc.authorize_request("private")
        with self.assertRaises(tc.TTPlayError):
            tc.authorize_request("channel")
        with self.assertRaises(tc.TTPlayError):
            tc.authorize_request("")
        self.assertFalse(hasattr(tc, "is_authorized"))
        self.assertFalse(hasattr(tc.TTCallConfig, "allowlist"))
        self.assertFalse(hasattr(tc.TTCallConfig, "owner_id"))

    async def test_already_member_with_manage_call_does_not_invite(self):
        bot = FakeBot(
            {
                (1, 42): member(
                    "administrator",
                    can_invite_users=False,
                    can_manage_video_chats=True,
                )
            }
        )
        client = FakeClient(
            kurigram_member("ADMINISTRATOR", can_manage_video_chats=True)
        )
        join_fn = AsyncMock()
        perms = await tc.ensure_account_ready(
            client, bot, 1, 42, join_fn=join_fn
        )
        self.assertTrue(tc.account_can_manage_call(perms))
        self.assertEqual(client.last_user, 42)
        self.assertEqual(bot.created, [])
        join_fn.assert_not_awaited()

    async def test_not_member_and_bot_can_invite_creates_link_and_joins(self):
        bot = FakeBot(
            {
                (1, 42): member("left"),
                (1, 999): member("administrator", can_invite_users=True),
            }
        )
        client = FakeClient(kurigram_member("ADMINISTRATOR", True))
        join_fn = AsyncMock()
        await tc.ensure_account_ready(client, bot, 1, 42, join_fn=join_fn)
        self.assertEqual(bot.created, [(1, {"member_limit": 1, "name": "ttplay"})])
        join_fn.assert_awaited_once_with("AbCdEf123")

    async def test_not_member_and_bot_cannot_invite_asks_owner(self):
        bot = FakeBot(
            {
                (1, 42): member("left"),
                (1, 999): member("administrator", can_invite_users=False),
            }
        )
        client = FakeClient(kurigram_member("ADMINISTRATOR", True))
        join_fn = AsyncMock()
        with self.assertRaises(tc.TTPlayError) as ctx:
            await tc.ensure_account_ready(client, bot, 1, 42, join_fn=join_fn)
        self.assertIn("can_invite_users", str(ctx.exception))
        self.assertEqual(bot.created, [])
        join_fn.assert_not_awaited()

    async def test_not_member_and_bot_is_plain_member_asks_owner(self):
        bot = FakeBot(
            {(1, 42): member("left"), (1, 999): member("member")}
        )
        client = FakeClient(kurigram_member("ADMINISTRATOR", True))
        join_fn = AsyncMock()
        with self.assertRaises(tc.TTPlayError):
            await tc.ensure_account_ready(client, bot, 1, 42, join_fn=join_fn)
        self.assertEqual(bot.created, [])

    async def test_missing_manage_call_bot_promotes_account_and_rechecks(self):
        # El permiso can_manage_video_chats del bot no sustituye manage_call
        # de la cuenta personal, pero si el bot puede promocionar
        # (can_promote_members), el bot mismo le da el permiso a la cuenta
        # real y vuelve a comprobar hasta que MTProto lo refleja.
        class PromotingClient:
            def __init__(self):
                self.calls = 0

            async def get_chat_member(self, chat_id, user_id):
                self.calls += 1
                # 1ª lectura: sin manage_call. Tras promocionar: con permiso.
                return kurigram_member("ADMINISTRATOR", self.calls > 1)

        bot = FakeBot(
            {
                (1, 42): member(
                    "administrator",
                    can_invite_users=True,
                    can_manage_video_chats=True,
                ),
                (1, 999): member(
                    "administrator",
                    can_invite_users=True,
                    can_promote_members=True,
                    can_manage_video_chats=True,
                ),
            }
        )
        client = PromotingClient()
        perms = await tc.ensure_account_ready(client, bot, 1, 42)
        self.assertTrue(tc.account_can_manage_call(perms))
        self.assertEqual(
            bot.promoted, [(1, 42, {"can_manage_video_chats": True})]
        )
        self.assertEqual(bot.created, [])
        self.assertEqual(bot.revoked, [])

    async def test_missing_manage_call_bot_without_promote_permission_asks_owner(self):
        # Si el bot no tiene can_promote_members, no intenta promocionar:
        # avisa del motivo concreto y pide hacerlo a mano.
        bot = FakeBot(
            {
                (1, 42): member(
                    "administrator",
                    can_invite_users=True,
                    can_manage_video_chats=True,
                ),
                (1, 999): member(
                    "administrator",
                    can_invite_users=True,
                    can_promote_members=False,
                    can_manage_video_chats=True,
                ),
            }
        )
        client = FakeClient(kurigram_member("ADMINISTRATOR", False))
        with self.assertRaises(tc.TTPlayError) as ctx:
            await tc.ensure_account_ready(client, bot, 1, 42)
        self.assertIn("manage_call", str(ctx.exception))
        self.assertIn("can_promote_members", str(ctx.exception))
        self.assertEqual(bot.promoted, [])
        self.assertEqual(bot.created, [])
        self.assertEqual(bot.revoked, [])

    async def test_promote_rejected_reports_reason_and_asks_owner(self):
        # Si Telegram rechaza la promoción, el error se reporta tal cual.
        bot = FakeBot(
            {
                (1, 42): member("member"),
                (1, 999): member("creator"),
            }
        )
        bot.promote_error = RuntimeError("CHAT_ADMIN_REQUIRED")
        client = FakeClient(kurigram_member("MEMBER", False))
        with self.assertRaises(tc.TTPlayError) as ctx:
            await tc.ensure_account_ready(client, bot, 1, 42)
        self.assertIn("rechazó", str(ctx.exception))
        self.assertEqual(
            bot.promoted, [(1, 42, {"can_manage_video_chats": True})]
        )

    async def test_promoted_but_permission_not_yet_visible_asks_to_retry(self):
        # Promoción OK pero MTProto aún no refleja manage_call: se avisa
        # para reintentar, sin afirmar que ya funciona.
        bot = FakeBot(
            {
                (1, 42): member("member"),
                (1, 999): member("creator"),
            }
        )
        client = FakeClient(kurigram_member("MEMBER", False))
        with self.assertRaises(tc.TTPlayError) as ctx:
            await tc.ensure_account_ready(client, bot, 1, 42)
        self.assertIn("aún no lo refleja", str(ctx.exception))
        self.assertEqual(
            bot.promoted, [(1, 42, {"can_manage_video_chats": True})]
        )

    async def test_promote_attempted_even_if_bot_permission_read_fails(self):
        # Si leer el permiso del propio bot falla, igual se intenta la
        # promoción y deja que Telegram decida; tras promocionar se
        # re-verifica manage_call de la cuenta real.
        class PromotingClient:
            def __init__(self):
                self.calls = 0

            async def get_chat_member(self, chat_id, user_id):
                self.calls += 1
                return kurigram_member("ADMINISTRATOR", self.calls > 1)

        bot = FakeBot({(1, 42): member("member")})
        bot.get_chat_member = AsyncMock(side_effect=RuntimeError("sin acceso"))
        client = PromotingClient()
        perms = await tc.ensure_account_ready(client, bot, 1, 42)
        self.assertTrue(tc.account_can_manage_call(perms))
        self.assertEqual(
            bot.promoted, [(1, 42, {"can_manage_video_chats": True})]
        )

    async def test_invite_failure_revokes_link(self):
        bot = FakeBot(
            {
                (1, 42): member("left"),
                (1, 999): member("creator"),
            }
        )
        client = FakeClient(kurigram_member("ADMINISTRATOR", True))
        join_fn = AsyncMock(side_effect=tc.TTPlayError("no entró"))
        with self.assertRaises(tc.TTPlayError):
            await tc.ensure_account_ready(client, bot, 1, 42, join_fn=join_fn)
        self.assertEqual(
            bot.revoked, [(1, "https://t.me/+AbCdEf123")]
        )

    async def test_permissions_lookup_retries_after_refreshing_dialogs(self):
        class RetryClient:
            def __init__(self):
                self.calls = 0

            async def get_chat_member(self, chat_id, user_id):
                self.calls += 1
                if self.calls == 1:
                    raise ValueError("no conozco el chat")
                return kurigram_member("ADMINISTRATOR", True)

        bot = FakeBot({(1, 42): member("member")})
        client = RetryClient()
        refresh = AsyncMock()
        perms = await tc.ensure_account_ready(
            client, bot, 1, 42, refresh_fn=refresh
        )
        refresh.assert_awaited_once()
        self.assertEqual(client.calls, 2)
        self.assertTrue(tc.account_can_manage_call(perms))

    async def test_bot_cannot_check_membership_uses_mtproto_permissions(self):
        bot = FakeBot({})
        bot.get_chat_member = AsyncMock(side_effect=RuntimeError("sin acceso"))
        client = FakeClient(kurigram_member("ADMINISTRATOR", True))
        perms = await tc.ensure_account_ready(client, bot, 1, 42)
        self.assertTrue(tc.account_can_manage_call(perms))

    async def test_import_invite_uses_kurigram_join_chat(self):
        client = SimpleNamespace(join_chat=AsyncMock())
        await tc._import_invite(client, "AbC_123")
        client.join_chat.assert_awaited_once_with("https://t.me/+AbC_123")

        already = SimpleNamespace(
            join_chat=AsyncMock(side_effect=error_type("UserAlreadyParticipant")())
        )
        await tc._import_invite(already, "AbC_123")

        expired = SimpleNamespace(
            join_chat=AsyncMock(side_effect=error_type("InviteHashExpired")())
        )
        with self.assertRaises(tc.TTPlayError) as ctx:
            await tc._import_invite(expired, "AbC_123")
        self.assertIn("caducó", str(ctx.exception))

    def test_account_permissions_with_kurigram_chat_member(self):
        self.assertTrue(
            tc.account_can_manage_call(kurigram_member("OWNER", False))
        )
        self.assertTrue(
            tc.account_can_manage_call(
                kurigram_member("ADMINISTRATOR", can_manage_video_chats=True)
            )
        )
        self.assertFalse(
            tc.account_can_manage_call(
                kurigram_member("ADMINISTRATOR", can_manage_video_chats=False)
            )
        )
        self.assertFalse(tc.account_can_manage_call(kurigram_member("MEMBER")))
        self.assertFalse(tc.account_can_manage_call(kurigram_member("LEFT")))

    def test_helpers(self):
        self.assertTrue(tc.bot_can_invite(member("creator")))
        self.assertTrue(
            tc.bot_can_invite(member("administrator", can_invite_users=True))
        )
        self.assertFalse(
            tc.bot_can_invite(member("administrator", can_invite_users=False))
        )
        self.assertFalse(tc.bot_can_invite(member("member")))
        self.assertTrue(tc.bot_can_promote(member("creator")))
        self.assertTrue(
            tc.bot_can_promote(
                member("administrator", can_promote_members=True)
            )
        )
        self.assertFalse(
            tc.bot_can_promote(
                member("administrator", can_promote_members=False)
            )
        )
        self.assertFalse(tc.bot_can_promote(member("member")))
        self.assertTrue(tc.member_is_in_chat(member("member")))
        self.assertFalse(
            tc.member_is_in_chat(member("restricted", is_member=False))
        )
        self.assertEqual(
            tc.invite_hash_from_link("https://t.me/+AbC_123"), "AbC_123"
        )
        self.assertEqual(
            tc.invite_hash_from_link("https://t.me/joinchat/XyZ-9"), "XyZ-9"
        )
        self.assertIsNone(tc.invite_hash_from_link("https://t.me/grupo"))


class SearchTests(unittest.IsolatedAsyncioTestCase):
    async def test_failed_search_empty_result(self):
        async def resolve(_query):
            return {}

        with self.assertRaises(tc.TTPlayError) as ctx:
            await tc.resolve_track("nada", resolve_fn=resolve)
        self.assertIn("No encontré audio", str(ctx.exception))

    async def test_failed_search_result_without_audio(self):
        async def resolve(_query):
            return {"title": "x", "audio_url": ""}

        with self.assertRaises(tc.TTPlayError) as ctx:
            await tc.resolve_track("x", resolve_fn=resolve)
        self.assertIn("No encontré audio", str(ctx.exception))

    async def test_failed_search_exception(self):
        async def resolve(_query):
            raise RuntimeError("api caída")

        with self.assertRaises(tc.TTPlayError) as ctx:
            await tc.resolve_track("x", resolve_fn=resolve)
        self.assertIn("No pude buscar", str(ctx.exception))

    async def test_missing_audio_resolver_reports_blocker(self):
        with self.assertRaises(tc.TTPlayError) as ctx:
            await tc.resolve_track("x", resolve_fn=None)
        self.assertIn("resolvedor de audio", str(ctx.exception))

    async def test_success_uses_resolver_result(self):
        calls = []

        async def resolve(query):
            calls.append(query)
            return {
                "title": "mónaco",
                "artist": "bad bunny",
                "audio_url": "https://cdn.example/a.mp3",
                "source": "YouTube",
                "page_url": "https://www.youtube.com/watch?v=abc",
            }

        track = await tc.resolve_track("bad bunny - mónaco", resolve_fn=resolve)
        self.assertEqual(calls, ["bad bunny - mónaco"])
        self.assertEqual(track.artist, "bad bunny")
        self.assertEqual(track.title, "mónaco")
        self.assertEqual(track.audio_url, "https://cdn.example/a.mp3")
        self.assertEqual(track.source, "YouTube")
        self.assertEqual(track.display(), "bad bunny - mónaco")


class DependencyTests(unittest.TestCase):
    def base_kwargs(self):
        return {
            "python_version": (3, 12),
            "tgcalls_version": "3.0.1",
            "has_kurigram": True,
            "has_ffmpeg": True,
            "has_credentials": True,
            "has_session": True,
        }

    def test_compatible_environment_has_no_blockers(self):
        self.assertEqual(tc.dependency_blockers(**self.base_kwargs()), [])

    def test_python_version_blocker(self):
        kwargs = self.base_kwargs()
        kwargs["python_version"] = (3, 9)
        blockers = tc.dependency_blockers(**kwargs)
        self.assertTrue(any("Python 3.10" in item for item in blockers))

    def test_preliminary_or_wrong_tgcalls_version_blocker(self):
        kwargs = self.base_kwargs()
        kwargs["tgcalls_version"] = "3.1.0b2"
        blockers = tc.dependency_blockers(**kwargs)
        self.assertTrue(any("3.0.1" in item for item in blockers))
        self.assertTrue(any("preliminares" in item for item in blockers))

    def test_missing_dependency_credentials_session_and_ffmpeg(self):
        kwargs = {
            "python_version": (3, 12),
            "tgcalls_version": None,
            "has_kurigram": False,
            "has_ffmpeg": False,
            "has_credentials": False,
            "has_session": False,
        }
        blockers = tc.dependency_blockers(**kwargs)
        text = "\n".join(blockers)
        self.assertIn("py-tgcalls==3.0.1", text)
        self.assertIn("kurigram==2.2.28", text)
        self.assertNotIn("telethon", text.lower())
        self.assertIn("ffmpeg", text)
        self.assertIn("TTPLAY_API_ID", text)
        self.assertIn("TTPLAY_API_HASH", text)
        self.assertIn("/credenciales", text)
        self.assertIn("https://my.telegram.org/apps", text)
        self.assertIn("variables de entorno", text)
        self.assertIn("/vincular", text)
        # El login por consola cuadró también cuando bot.py es el archivo raíz;
        # en ese escenario /credenciales apunta aquí mediante el mensaje faltante.
        self.assertIn("ttplay_login.py", text)

    def test_load_config_parses_env_without_logging_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = tc.load_config(
                environ={
                    "TTPLAY_API_ID": "12345",
                    "TTPLAY_API_HASH": "secreto",
                    "TTPLAY_ALLOWLIST": "200, 201;malo",
                    "TTPLAY_SESSION": "/tmp/mi_sesion",
                    "TTPLAY_SESSION_STRING": "cadena-secreta",
                },
                credentials_file=Path(tmp) / "token.txt",
            )
        self.assertEqual(config.api_id, 12345)
        self.assertEqual(config.api_hash, "secreto")
        self.assertEqual(config.session_string, "cadena-secreta")
        self.assertEqual(config.session_file, Path("/tmp/mi_sesion.session"))
        self.assertEqual(config.session_string_file, Path("/tmp/mi_sesion.string"))
        self.assertNotIn("secreto", repr(config))
        self.assertNotIn("cadena-secreta", repr(config))

    def test_save_session_string_writes_atomic_file_with_0600(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = tc.TTCallConfig(
                api_id=1,
                api_hash="x",
                session_base=Path(tmp) / "ttplay_session",
            )
            path = tc.save_session_string(config, " cadena123 \n")
            self.assertEqual(path, Path(tmp) / "ttplay_session.string")
            self.assertEqual(path.read_text(encoding="utf-8"), "cadena123\n")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(config.stored_session_string, "cadena123")
            self.assertTrue(config.has_session)
            self.assertNotIn("cadena123", repr(config))
            with self.assertRaises(tc.TTPlayError):
                tc.save_session_string(config, "  ")

    def test_string_file_extends_session_base_without_session_suffix(self):
        config = tc.TTCallConfig(
            api_id=1,
            api_hash="x",
            session_base=Path("/tmp/juan/ttplay_session.session"),
        )
        self.assertEqual(
            config.session_string_file, Path("/tmp/juan/ttplay_session.string")
        )

    def test_string_file_is_preferred_over_env_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = tc.TTCallConfig(
                api_id=1,
                api_hash="x",
                session_base=Path(tmp) / "ttplay_session",
                session_string="cadena-del-entorno",
            )
            self.assertEqual(config.stored_session_string, "cadena-del-entorno")
            tc.save_session_string(config, "cadena-del-archivo")
            self.assertEqual(config.stored_session_string, "cadena-del-archivo")

    def test_runtime_blockers_uses_injected_checkers(self):
        def versions(name):
            return "2.2.28" if name == "kurigram" else "3.0.1"

        with tempfile.TemporaryDirectory() as tmp:
            config = tc.TTCallConfig(
                api_id=1,
                api_hash="x",
                session_base=Path(tmp) / "sesion",
            )
            self.assertIn(
                "/vincular",
                "\n".join(
                    tc.runtime_blockers(
                        config,
                        python_version=(3, 12),
                        find_module=lambda name: object(),
                        version_getter=versions,
                        find_ffmpeg=lambda name: "/usr/bin/ffmpeg",
                    )
                ),
            )
            config.session_file.write_bytes(b"sesion-falsa")
            self.assertEqual(
                tc.runtime_blockers(
                    config,
                    python_version=(3, 12),
                    find_module=lambda name: object(),
                    version_getter=versions,
                    find_ffmpeg=lambda name: "/usr/bin/ffmpeg",
                ),
                [],
            )
            # La StringSession guardada en archivo local también sirve.
            config.session_file.unlink()
            tc.save_session_string(config, "cadena-local")
            self.assertEqual(
                tc.runtime_blockers(
                    config,
                    python_version=(3, 12),
                    find_module=lambda name: object(),
                    version_getter=versions,
                    find_ffmpeg=lambda name: "/usr/bin/ffmpeg",
                ),
                [],
            )

    def test_runtime_blockers_rejects_pyrogram_without_kurigram(self):
        def versions(name):
            if name == "kurigram":
                raise Exception("no instalado")
            return "3.0.1"

        with tempfile.TemporaryDirectory() as tmp:
            config = tc.TTCallConfig(
                api_id=1,
                api_hash="x",
                session_base=Path(tmp) / "sesion",
            )
            config.session_file.write_bytes(b"sesion-falsa")
            blockers = tc.runtime_blockers(
                config,
                python_version=(3, 12),
                find_module=lambda name: object(),
                version_getter=versions,
                find_ffmpeg=lambda name: "/usr/bin/ffmpeg",
            )
        self.assertTrue(any("kurigram==2.2.28" in item for item in blockers))

    def test_kurigram_client_uses_string_session_without_disk_file(self):
        config = tc.TTCallConfig(
            api_id=7,
            api_hash="hash",
            session_base=Path("/tmp/juan/ttplay_session"),
            session_string="cadena-secreta",
        )
        module = importlib.util.resolve_name("pyrogram", bot.__file__)
        client_cls_path = f"{module}.Client"
        with patch(client_cls_path) as client_cls:
            tc._kurigram_client(config)
        client_cls.assert_called_once_with(
            "ttplay_session",
            api_id=7,
            api_hash="hash",
            session_string="cadena-secreta",
            workdir=Path("/tmp/juan"),
        )

    def test_kurigram_client_uses_in_memory_when_no_session_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = tc.TTCallConfig(
                api_id=7,
                api_hash="hash",
                session_base=Path(tmp) / "ttplay_session",
            )
            module = importlib.util.resolve_name("pyrogram", bot.__file__)
            client_cls_path = f"{module}.Client"
            with patch(client_cls_path) as client_cls:
                tc._kurigram_client(config)
            client_cls.assert_called_once_with(
                "ttplay_session",
                api_id=7,
                api_hash="hash",
                in_memory=True,
                workdir=Path(tmp),
            )

    def test_kurigram_client_keeps_legacy_sqlite_session_as_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "ttplay_session"
            Path(tmp, "ttplay_session.session").write_bytes(b"sqlite-viejo")
            config = tc.TTCallConfig(api_id=7, api_hash="hash", session_base=base)
            module = importlib.util.resolve_name("pyrogram", bot.__file__)
            client_cls_path = f"{module}.Client"
            with patch(client_cls_path) as client_cls:
                tc._kurigram_client(config)
            client_cls.assert_called_once_with(
                "ttplay_session",
                api_id=7,
                api_hash="hash",
                workdir=Path(tmp),
            )


class ManagerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.temp_root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    async def make_manager(self, backend, **kwargs):
        async def fetch(url):
            return b"audio-" + url.encode()

        manager = tc.CallPlaybackManager(
            backend,
            fetch,
            temp_dir=self.temp_root,
            **kwargs,
        )
        self.addAsyncCleanup(manager.shutdown)
        return manager

    async def test_stream_end_advances_queue_and_cleans_temp_files(self):
        backend = FakeBackend()
        manager = await self.make_manager(backend)
        track = tc.Track("Uno", audio_url="uno")
        await manager.enqueue(-1001, track)
        await wait_until(lambda: len(backend.play_calls) == 1)
        first_path = backend.played_paths[0]
        self.assertTrue(first_path.exists())
        self.assertEqual(backend.play_calls[0][1], b"audio-uno")

        await manager.handle_stream_ended(-1001)
        await wait_until(lambda: not first_path.exists())
        self.assertEqual(list(self.temp_root.iterdir()), [])

    async def test_queue_and_per_group_lock_concurrency(self):
        backend = FakeBackend()
        manager = await self.make_manager(backend, disconnect_delay=5)
        tracks = [tc.Track(name, audio_url=name.lower()) for name in ("A", "B", "C")]
        results = await asyncio.gather(
            *(manager.enqueue(-1001, track) for track in tracks)
        )
        positions = sorted(result.position for result in results)
        self.assertEqual(positions, [1, 2, 3])
        self.assertEqual(sum(1 for result in results if result.starting_call), 1)
        # Una sola worker y una sola comprobación de permisos para el grupo.
        self.assertEqual(backend.ensure_calls, [-1001])
        await wait_until(lambda: len(backend.play_calls) == 1)
        await asyncio.sleep(0.02)
        self.assertEqual(len(backend.play_calls), 1)

        await manager.handle_stream_ended(-1001)
        await wait_until(lambda: len(backend.play_calls) == 2)
        await manager.handle_stream_ended(-1001)
        await wait_until(lambda: len(backend.play_calls) == 3)
        self.assertEqual(
            [data for _, data in backend.play_calls],
            [b"audio-a", b"audio-b", b"audio-c"],
        )

    async def test_groups_are_independent(self):
        backend = FakeBackend()
        manager = await self.make_manager(backend, disconnect_delay=5)
        await manager.enqueue(-1001, tc.Track("A", audio_url="a"))
        await manager.enqueue(-1002, tc.Track("B", audio_url="b"))
        await wait_until(lambda: len(backend.play_calls) == 2)
        self.assertEqual(set(backend.ensure_calls), {-1001, -1002})
        path_a, path_b = backend.played_paths
        self.assertTrue(path_a.exists() and path_b.exists())
        await manager.handle_stream_ended(-1001)
        await wait_until(lambda: not path_a.exists())
        # El fin de stream de un grupo no corta al otro.
        self.assertTrue(path_b.exists())

    async def test_announce_happens_before_playing_new_call(self):
        backend = FakeBackend()
        manager = await self.make_manager(backend, disconnect_delay=5)
        events = []

        async def announce():
            events.append("announce")

        result = await manager.enqueue(
            -1001, tc.Track("A", audio_url="a"), announce=announce
        )
        await wait_until(lambda: len(backend.play_calls) == 1)
        self.assertTrue(result.starting_call)
        self.assertEqual(events, ["announce"])
        self.assertEqual(backend.events, ["play"])

    async def test_timers_disconnect_at_10s_analog_and_leave_group_at_60s_analog(self):
        backend = FakeBackend()
        manager = await self.make_manager(
            backend, disconnect_delay=0.08, leave_delay=0.35
        )
        await manager.enqueue(-1001, tc.Track("A", audio_url="a"))
        await wait_until(lambda: len(backend.play_calls) == 1)
        await manager.handle_stream_ended(-1001)
        await asyncio.sleep(0.01)
        self.assertEqual(backend.leave_call_calls, [])
        await wait_until(lambda: backend.leave_call_calls == [-1001])
        self.assertEqual(backend.leave_group_calls, [])
        await wait_until(lambda: backend.leave_group_calls == [-1001])
        self.assertNotIn(-1001, manager._sessions)

    async def test_new_request_within_window_cancels_exit_and_reuses_calls(self):
        backend = FakeBackend()
        manager = await self.make_manager(
            backend, disconnect_delay=0.2, leave_delay=0.4
        )
        await manager.enqueue(-1001, tc.Track("A", audio_url="a"))
        await wait_until(lambda: len(backend.play_calls) == 1)
        await manager.handle_stream_ended(-1001)
        await asyncio.sleep(0.02)
        result = await manager.enqueue(-1001, tc.Track("B", audio_url="b"))
        self.assertTrue(result.reusing_call)
        self.assertFalse(result.starting_call)
        await wait_until(lambda: len(backend.play_calls) == 2)
        await asyncio.sleep(0.25)
        self.assertEqual(backend.leave_call_calls, [])
        self.assertEqual(backend.leave_group_calls, [])

    async def test_request_after_disconnect_but_before_group_exit_reuses_account(self):
        backend = FakeBackend()
        manager = await self.make_manager(
            backend, disconnect_delay=0.05, leave_delay=0.35
        )
        announced = []

        async def announce():
            announced.append("call")

        await manager.enqueue(-1001, tc.Track("A", audio_url="a"), announce=announce)
        await wait_until(lambda: len(backend.play_calls) == 1)
        await manager.handle_stream_ended(-1001)
        await wait_until(lambda: backend.leave_call_calls == [-1001])
        result = await manager.enqueue(-1001, tc.Track("B", audio_url="b"), announce=announce)
        self.assertTrue(result.starting_call)
        self.assertEqual(announced, ["call", "call"])
        await wait_until(lambda: len(backend.play_calls) == 2)
        await asyncio.sleep(0.4)
        self.assertEqual(backend.leave_group_calls, [])

    async def test_failed_play_notifies_and_cleans_temp_files(self):
        backend = FakeBackend()
        messages = []

        async def notify(chat_id, text):
            messages.append((chat_id, text))

        manager = await self.make_manager(
            backend, notify=notify, disconnect_delay=5
        )
        manager.fetch_audio = AsyncMock(return_value=None)
        await manager.enqueue(-1001, tc.Track("A", audio_url="a"))
        await wait_until(lambda: bool(messages))
        self.assertIn("No pude reproducir", messages[0][1])
        self.assertEqual(list(self.temp_root.iterdir()), [])

    async def test_failed_first_song_still_plays_next_from_queue_same_call(self):
        backend = FakeBackend()
        messages = []

        async def notify(chat_id, text):
            messages.append((chat_id, text))

        manager = await self.make_manager(
            backend, notify=notify, disconnect_delay=0.05, leave_delay=5
        )

        async def fetch(url):
            if url == "mala":
                return None
            return b"audio-" + url.encode()

        manager.fetch_audio = fetch
        await manager.enqueue(-1001, tc.Track("Mala", audio_url="mala"))
        result = await manager.enqueue(-1001, tc.Track("Buena", audio_url="buena"))
        self.assertEqual(result.position, 2)
        self.assertFalse(result.starting_call)
        await wait_until(lambda: len(backend.play_calls) == 1)
        self.assertEqual(backend.play_calls[0][1], b"audio-buena")
        await wait_until(
            lambda: any("Siguiente en la llamada" in text for _, text in messages)
        )
        # La llamada nunca se cerró entre la canción fallida y la siguiente.
        self.assertEqual(backend.leave_call_calls, [])
        await manager.handle_stream_ended(-1001)
        await wait_until(lambda: backend.leave_call_calls == [-1001])

    async def test_second_audio_candidate_is_used_when_first_download_fails(self):
        backend = FakeBackend()
        messages = []

        async def notify(chat_id, text):
            messages.append((chat_id, text))

        manager = await self.make_manager(
            backend, notify=notify, disconnect_delay=5
        )
        attempts = []

        async def fetch(url):
            attempts.append(url)
            if url.endswith("uno.mp3"):
                return None
            return b"audio-dos"

        manager.fetch_audio = fetch
        track = tc.Track(
            "A",
            audio_url="https://cdn.example/uno.mp3",
            audio_urls=(
                "https://cdn.example/uno.mp3",
                "https://cdn.example/dos.m4a",
            ),
            video_id="abcdefghijk",
        )
        await manager.enqueue(-1001, track)
        await wait_until(lambda: len(backend.play_calls) == 1)
        self.assertEqual(
            attempts,
            ["https://cdn.example/uno.mp3", "https://cdn.example/dos.m4a"],
        )
        self.assertEqual(backend.play_calls[0][1], b"audio-dos")
        self.assertEqual(messages, [])

    async def test_fallback_by_video_id_is_used_when_all_candidates_fail(self):
        backend = FakeBackend()
        messages = []

        async def notify(chat_id, text):
            messages.append((chat_id, text))

        manager = await self.make_manager(
            backend, notify=notify, disconnect_delay=5
        )
        manager.fetch_audio = AsyncMock(return_value=None)
        fallback_calls = []

        async def fallback(video_id):
            fallback_calls.append(video_id)
            return b"audio-respaldo"

        manager.fetch_fallback = fallback
        track = tc.Track(
            "A",
            audio_url="https://cdn.example/uno.mp3",
            audio_urls=("https://cdn.example/uno.mp3",),
            video_id="abcdefghijk",
        )
        await manager.enqueue(-1001, track)
        await wait_until(lambda: len(backend.play_calls) == 1)
        self.assertEqual(fallback_calls, ["abcdefghijk"])
        self.assertEqual(backend.play_calls[0][1], b"audio-respaldo")
        self.assertEqual(messages, [])

    async def test_play_error_after_download_cleans_temp_files(self):
        backend = FakeBackend()
        backend.play_audio = AsyncMock(side_effect=RuntimeError("sin red"))
        messages = []

        async def notify(chat_id, text):
            messages.append((chat_id, text))

        manager = await self.make_manager(
            backend, notify=notify, disconnect_delay=5
        )
        await manager.enqueue(-1001, tc.Track("A", audio_url="a"))
        await wait_until(lambda: bool(messages))
        await wait_until(lambda: not list(self.temp_root.iterdir()))
        self.assertIn("sin red", messages[0][1])

    async def test_failed_permissions_does_not_start_worker_or_cancel_grace(self):
        backend = FakeBackend(ensure_error=tc.TTPlayError("falta manage_call"))
        manager = await self.make_manager(
            backend, disconnect_delay=0.05, leave_delay=0.3
        )
        announce = AsyncMock()
        with self.assertRaises(tc.TTPlayError):
            await manager.enqueue(
                -1001, tc.Track("A", audio_url="a"), announce=announce
            )
        announce.assert_not_awaited()
        self.assertEqual(backend.play_calls, [])

        # Dentro de la ventana de gracia, una solicitud inválida no cancela
        # la salida del grupo.
        backend.ensure_error = None
        await manager.enqueue(-1001, tc.Track("A", audio_url="a"))
        await wait_until(lambda: len(backend.play_calls) == 1)
        await manager.handle_stream_ended(-1001)
        await wait_until(lambda: manager._sessions[-1001].worker is None)
        backend.ensure_error = tc.TTPlayError("falta manage_call")
        with self.assertRaises(tc.TTPlayError):
            await manager.enqueue(-1001, tc.Track("B", audio_url="b"))
        await wait_until(lambda: backend.leave_group_calls == [-1001])

    async def test_shutdown_cancels_work_and_removes_temp_files(self):
        backend = FakeBackend()
        manager = await self.make_manager(backend, disconnect_delay=5)
        await manager.enqueue(-1001, tc.Track("A", audio_url="a"))
        await wait_until(lambda: len(backend.played_paths) == 1)
        path = backend.played_paths[0]
        self.assertTrue(path.exists())
        queued = tc.Track("B", audio_url="b")
        queued.temp_dir = str(self.temp_root / "cola-pendiente")
        Path(queued.temp_dir).mkdir(parents=True, exist_ok=True)
        (Path(queued.temp_dir) / "resto.mp3").write_bytes(b"x")
        manager._sessions[-1001].queue.append(queued)
        await manager.shutdown()
        self.assertFalse(path.exists())
        self.assertFalse(Path(queued.temp_dir if queued.temp_dir else "no-existe").exists())
        self.assertEqual(list(self.temp_root.iterdir()), [])
        # Al apagar se cierra la llamada y la sesión, pero no se sale del grupo.
        self.assertEqual(backend.leave_call_calls, [-1001])
        self.assertEqual(backend.leave_group_calls, [])
        self.assertEqual(backend.closed, 1)
        self.assertEqual(manager._sessions, {})


async def _append(target, value):
    target.append(value)


class StreamEndedWiringTests(unittest.IsolatedAsyncioTestCase):
    async def test_audio_stream_ended_filter_and_callback(self):
        try:
            from pytgcalls.types import StreamEnded
        except ImportError:
            self.skipTest("py-tgcalls no está instalado")
        calls_seen = []

        async def on_ended(chat_id):
            calls_seen.append(chat_id)

        config = tc.TTCallConfig(api_id=1, api_hash="x", session_base=Path("s"))
        backend = tc.MTProtoBackend(config, on_stream_ended=on_ended)

        class FakeCalls:
            def __init__(self):
                self.filter = None
                self.handler = None

            def on_update(self, filter_):
                self.filter = filter_

                def decorator(func):
                    self.handler = func
                    return func

                return decorator

        from pytgcalls import filters

        fake_calls = FakeCalls()
        backend._register_stream_end(fake_calls)
        self.assertIsInstance(fake_calls.filter, filters.stream_end)
        await fake_calls.handler(
            fake_calls,
            SimpleNamespace(stream_type=StreamEnded.Type.AUDIO, chat_id=-100123),
        )
        await fake_calls.handler(
            fake_calls,
            SimpleNamespace(stream_type=StreamEnded.Type.VIDEO, chat_id=-100456),
        )
        self.assertEqual(calls_seen, [-100123])


class StackTests(unittest.IsolatedAsyncioTestCase):
    async def test_pytgcalls_accepts_kurigram_client(self):
        try:
            from pyrogram import Client
            from pytgcalls import PyTgCalls
            from pytgcalls.mtproto.bridged_client import BridgedClient
        except ImportError:
            self.skipTest("Kurigram o py-tgcalls no están instalados")
        client = Client(
            "ttplay_probe", api_id=1, api_hash="x", in_memory=True
        )
        self.assertEqual(BridgedClient.package_name(client), "pyrogram")
        self.assertIsNotNone(PyTgCalls(client))

    async def test_kurigram_loads_string_session_in_memory(self):
        try:
            from pyrogram.storage import SQLiteStorage
        except ImportError:
            self.skipTest("Kurigram no está instalado")
        import base64
        import struct

        packed = struct.pack(
            SQLiteStorage.SESSION_STRING_FORMAT,
            2,
            7,
            False,
            b"k" * 256,
            555,
            False,
        )
        session_string = base64.urlsafe_b64encode(packed).decode().rstrip("=")
        with tempfile.TemporaryDirectory() as tmp:
            config = tc.TTCallConfig(
                api_id=7,
                api_hash="hash",
                session_base=Path(tmp) / "ttplay_session",
                session_string=session_string,
            )
            client = tc._kurigram_client(config)
            self.assertEqual(client.storage.database, ":memory:")
            await client.storage.open()
            try:
                self.assertEqual(await client.storage.dc_id(), 2)
                self.assertEqual(await client.storage.user_id(), 555)
                self.assertEqual(await client.storage.auth_key(), b"k" * 256)
            finally:
                await client.storage.close()
            self.assertEqual(list(Path(tmp).iterdir()), [])


class BackendTests(unittest.IsolatedAsyncioTestCase):
    def make_config(self):
        return tc.TTCallConfig(
            api_id=7,
            api_hash="hash",
            session_base=Path("sin_archivo"),
        )

    async def test_backend_starts_kurigram_and_pytgcalls_and_closes(self):
        if importlib.util.find_spec("pytgcalls") is None:
            self.skipTest("py-tgcalls no está instalado")
        backend = tc.MTProtoBackend(self.make_config())

        class FakeClient:
            def __init__(self):
                self.is_connected = False
                self.is_initialized = False
                self.connected = 0
                self.started = 0
                self.stopped = 0
                self.disconnected = 0

            async def connect(self):
                self.is_connected = True
                self.connected += 1
                return True

            async def get_me(self):
                return SimpleNamespace(id=42, first_name="Ana")

            async def start(self):
                self.is_connected = True
                self.is_initialized = True
                self.started += 1
                return self

            async def stop(self):
                self.is_initialized = False
                self.is_connected = False
                self.stopped += 1
                return self

            async def disconnect(self):
                self.is_connected = False
                self.disconnected += 1

        class FakeCalls:
            def __init__(self, client):
                self.client = client
                self.started = False
                self.handlers = []

            async def start(self):
                self.started = True

            def on_update(self, filter_):
                def decorator(func):
                    self.handlers.append(func)
                    return func

                return decorator

        created_clients = []
        created_calls = []

        def make_client(_config):
            client = FakeClient()
            created_clients.append(client)
            return client

        def make_calls(client):
            calls = FakeCalls(client)
            created_calls.append(calls)
            return calls

        with (
            patch.object(tc, "runtime_blockers", return_value=[]),
            patch.object(tc, "_kurigram_client", side_effect=make_client),
            patch("pytgcalls.PyTgCalls", side_effect=make_calls),
        ):
            await backend.ensure_started()
        self.assertEqual(len(created_clients), 2)
        probe, main = created_clients
        # La sonda comprueba la sesión sin pedir código y se desconecta.
        self.assertEqual(probe.connected, 1)
        self.assertEqual(probe.disconnected, 1)
        self.assertEqual(probe.started, 0)
        # El cliente principal se inicia ya autorizado y se usa en PyTgCalls.
        self.assertEqual(main.started, 1)
        self.assertEqual(backend._account_id, 42)
        self.assertEqual(created_calls[0].client, main)
        self.assertTrue(created_calls[0].started)
        self.assertEqual(len(created_calls[0].handlers), 1)
        await backend.close()
        self.assertEqual(main.stopped, 1)
        self.assertEqual(main.disconnected, 0)

    async def test_backend_migrates_legacy_sqlite_session_to_string_session(self):
        if importlib.util.find_spec("pytgcalls") is None:
            self.skipTest("py-tgcalls no está instalado")
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "ttplay_session"
            legacy = Path(tmp) / "ttplay_session.session"
            legacy.write_bytes(b"sqlite-viejo")
            config = tc.TTCallConfig(api_id=7, api_hash="hash", session_base=base)
            backend = tc.MTProtoBackend(config)

            class FakeClient:
                def __init__(self):
                    self.is_initialized = False
                    self.stopped = 0

                async def connect(self):
                    return True

                async def get_me(self):
                    return SimpleNamespace(id=42, first_name="Ana")

                async def export_session_string(self):
                    return "sesion-exportada-123"

                async def start(self):
                    self.is_initialized = True
                    return self

                async def stop(self):
                    self.is_initialized = False
                    self.stopped += 1
                    return self

                async def disconnect(self):
                    return None

            class FakeCalls:
                def __init__(self, client):
                    self.client = client

                async def start(self):
                    return None

                def on_update(self, filter_):
                    return lambda func: func

            seen_strings = []

            def make_client(cfg):
                seen_strings.append(cfg.stored_session_string)
                return FakeClient()

            with (
                patch.object(tc, "runtime_blockers", return_value=[]),
                patch.object(tc, "_kurigram_client", side_effect=make_client),
                patch(
                    "pytgcalls.PyTgCalls",
                    side_effect=lambda client: FakeCalls(client),
                ),
            ):
                await backend.ensure_started()
            self.assertEqual(seen_strings, ["", "sesion-exportada-123"])
            self.assertIn(
                "sesion-exportada-123",
                config.session_string_file.read_text(encoding="utf-8"),
            )
            self.assertEqual(
                config.session_string_file.stat().st_mode & 0o777, 0o600
            )
            await backend.close()

    async def test_leave_group_uses_kurigram_leave_chat(self):
        backend = tc.MTProtoBackend(self.make_config())
        client = SimpleNamespace(leave_chat=AsyncMock())
        backend._client = client
        await backend.leave_group(-1001)
        client.leave_chat.assert_awaited_once_with(-1001)

    async def test_leave_group_refreshes_dialogs_before_retrying(self):
        class FlakyClient:
            def __init__(self):
                self.leave_calls = 0
                self.dialog_refreshes = 0

            async def leave_chat(self, chat_id):
                self.leave_calls += 1
                if self.leave_calls == 1:
                    raise ValueError("no conozco el chat")

            async def get_dialogs(self):
                self.dialog_refreshes += 1
                yield SimpleNamespace(id=-1001)

        backend = tc.MTProtoBackend(self.make_config())
        client = FlakyClient()
        backend._client = client
        await backend.leave_group(-1001)
        self.assertEqual(client.leave_calls, 2)
        self.assertEqual(client.dialog_refreshes, 1)


def error_type(name: str, **attrs):
    """Crea una excepción falsa con el mismo nombre que usa Kurigram."""
    return type(name, (Exception,), attrs)


class FakeLoginClient:
    """Cliente Kurigram simulado para /vincular; no contacta con Telegram."""

    def __init__(
        self,
        *,
        needs_2fa: bool = False,
        valid_code: str = "123456",
        valid_password: str = "s3cr3tPwd",
        authorized: bool = False,
        send_error: Exception | None = None,
        code_error: Exception | None = None,
        password_error: Exception | None = None,
        export_error: Exception | None = None,
        session_string: str = "cadena-sesion-secreta",
    ):
        self.needs_2fa = needs_2fa
        self.valid_code = valid_code
        self.valid_password = valid_password
        self.authorized = authorized
        self.send_error = send_error
        self.code_error = code_error
        self.password_error = password_error
        self.export_error = export_error
        self.session_string = session_string
        self.connected = False
        self.disconnected = 0
        self.sent_phones: list[str] = []
        self.sign_in_calls: list[dict] = []

    async def connect(self):
        self.connected = True
        return self.authorized

    async def send_code(self, phone_number):
        self.sent_phones.append(phone_number)
        if self.send_error is not None:
            raise self.send_error
        return SimpleNamespace(phone_code_hash="hash-secreto")

    async def sign_in(self, phone_number, phone_code_hash, phone_code):
        self.sign_in_calls.append(
            {
                "phone_number": phone_number,
                "phone_code_hash": phone_code_hash,
                "phone_code": phone_code,
            }
        )
        if self.code_error is not None:
            raise self.code_error
        if phone_code != self.valid_code:
            raise error_type("PhoneCodeInvalid")()
        if self.needs_2fa:
            raise error_type("SessionPasswordNeeded")()
        self.authorized = True
        return SimpleNamespace(id=555)

    async def check_password(self, password):
        self.sign_in_calls.append({"password": password})
        if self.password_error is not None:
            raise self.password_error
        if password != self.valid_password:
            raise error_type("PasswordHashInvalid")()
        self.authorized = True
        return SimpleNamespace(id=555)

    async def get_me(self):
        if not self.authorized:
            return None
        return SimpleNamespace(id=555, first_name="Ana")

    async def export_session_string(self):
        if self.export_error is not None:
            raise self.export_error
        if not self.authorized:
            raise error_type("SessionNotAuthorized")()
        return self.session_string

    async def disconnect(self):
        self.connected = False
        self.disconnected += 1


class LinkTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.session_file = Path(self._tmp.name) / "ttplay_session.session"
        self.string_file = Path(self._tmp.name) / "ttplay_session.string"
        self.config = tc.TTCallConfig(
            api_id=1,
            api_hash="x",
            session_base=Path(self._tmp.name) / "ttplay_session",
        )

    def make_link(self, factory, **kwargs):
        if not hasattr(self, "_consoles"):
            self._consoles = []
        for key in ("console_input", "console_print"):
            bound = kwargs.get(key)
            if bound is not None and getattr(bound, "__self__", None) is not None:
                owner = bound.__self__
                if isinstance(owner, FakeConsole) and owner not in self._consoles:
                    self._consoles.append(owner)
        if "console_input" not in kwargs:
            default_console = FakeConsole()
            self._consoles.append(default_console)
            kwargs["console_input"] = default_console.input
            kwargs.setdefault("console_print", default_console.print)
        notifications = kwargs.pop("_notifications", None)
        if notifications is not None and "on_timeout" not in kwargs:
            async def _notify(chat_id, text):
                notifications.append((chat_id, text))

            kwargs["on_timeout"] = _notify
        manager = tc.LinkManager(
            self.config, client_factory=factory, **kwargs
        )
        self.addAsyncCleanup(manager.close)
        self.addCleanup(self._close_consoles)
        return manager

    def _close_consoles(self):
        for console in getattr(self, "_consoles", []):
            console.close()

    async def test_link_flow_without_2fa_confirms_and_cleans_state(self):
        client = FakeLoginClient()
        console = FakeConsole()
        notifications: list = []
        manager = self.make_link(
            lambda: client,
            console_input=console.input,
            console_print=console.print,
            _notifications=notifications,
        )
        msg = await manager.start(10, 20, "+34 600 111 222")
        self.assertIn("código", msg.lower())
        self.assertIn("consola", msg.lower())
        self.assertNotIn("pégame", msg.lower())
        self.assertNotIn("123456", msg)
        self.assertNotIn("hash-secreto", msg)
        self.assertEqual(client.sent_phones, ["+34600111222"])
        self.assertTrue(manager.has_pending(10, 20))
        await wait_until(lambda: len(console.prompts) >= 1)
        self.assertIn("[vincular]", console.prompts[0])
        self.assertIn("consola", console.prompts[0].lower())
        self.assertIn("[vincular]", console.printed_text)
        # Un secreto por el chat se rechaza sin procesarlo.
        rejected = await manager.handle_message(10, 20, "123 456")
        self.assertIn("consola", rejected.lower())
        self.assertNotIn("123 456", rejected)
        self.assertNotIn("123456", rejected)
        self.assertEqual(client.sign_in_calls, [])
        self.assertTrue(manager.has_pending(10, 20))
        console.push("123 456")
        await wait_until(lambda: manager._attempt is None)
        self.assertEqual(
            client.sign_in_calls,
            [
                {
                    "phone_number": "+34600111222",
                    "phone_code_hash": "hash-secreto",
                    "phone_code": "123456",
                }
            ],
        )
        await wait_until(lambda: bool(notifications))
        note_chat, reply = notifications[-1]
        self.assertEqual(note_chat, 20)
        self.assertIn("Cuenta vinculada", reply)
        self.assertIn("Ana", reply)
        self.assertIn("555", reply)
        self.assertNotIn("123456", reply)
        self.assertNotIn("123 456", reply)
        self.assertNotIn("cadena-sesion-secreta", reply)
        self.assertNotIn("123456", console.printed_text)
        self.assertNotIn("123456", " ".join(console.prompts))
        self.assertIsNone(manager._attempt)
        self.assertFalse(manager.has_pending(10, 20))
        self.assertEqual(client.disconnected, 1)
        self.assertEqual(
            self.string_file.read_text(encoding="utf-8").strip(),
            "cadena-sesion-secreta",
        )
        self.assertEqual(self.string_file.stat().st_mode & 0o777, 0o600)
        self.assertFalse(self.session_file.exists())

    async def test_link_flow_with_2fa_and_wrong_password_clears_and_never_echoes(self):
        first = FakeLoginClient(needs_2fa=True)
        second = FakeLoginClient(needs_2fa=True)
        clients = [first, second]
        console = FakeConsole()
        notifications: list = []
        manager = self.make_link(
            lambda: clients.pop(0),
            console_input=console.input,
            console_print=console.print,
            _notifications=notifications,
        )
        await manager.start(10, 20, "+34600111222")
        await wait_until(lambda: len(console.prompts) >= 1)
        console.push("123456")
        await wait_until(
            lambda: manager._attempt is not None
            and manager._attempt.stage == "password"
        )
        self.assertEqual(first.sign_in_calls[0]["phone_code"], "123456")
        await wait_until(lambda: len(notifications) >= 1)
        ask = notifications[-1][1]
        self.assertIn("contraseña de dos pasos", ask)
        self.assertIn("consola", ask.lower())
        self.assertNotIn("123456", ask)
        # La contraseña por el chat se rechaza sin procesarla.
        rejected = await manager.handle_message(10, 20, "s3cr3tPwd")
        self.assertIn("consola", rejected.lower())
        self.assertNotIn("s3cr3tPwd", rejected)
        self.assertEqual(
            [c for c in first.sign_in_calls if "password" in c], []
        )
        self.assertTrue(manager.has_pending(10, 20))
        await wait_until(lambda: len(console.prompts) >= 2)
        self.assertIn("contrasena", console.prompts[1].lower())
        console.push("mala-clave")
        await wait_until(lambda: manager._attempt is None)
        self.assertEqual(first.sign_in_calls[-1], {"password": "mala-clave"})
        await wait_until(lambda: len(notifications) >= 2)
        bad = notifications[-1][1]
        self.assertIn("incorrecta", bad)
        self.assertNotIn("mala-clave", bad)
        self.assertIsNone(manager._attempt)
        # Un intento nuevo completa el login con la contraseña correcta.
        notifications.clear()
        await manager.start(10, 20, "+34600111222")
        await wait_until(lambda: len(console.prompts) >= 3)
        console.push("123456")
        await wait_until(
            lambda: manager._attempt is not None
            and manager._attempt.stage == "password"
        )
        await wait_until(lambda: len(console.prompts) >= 4)
        console.push("s3cr3tPwd")
        await wait_until(lambda: manager._attempt is None)
        self.assertEqual(second.sign_in_calls[-1], {"password": "s3cr3tPwd"})
        await wait_until(lambda: len(notifications) >= 2)
        ok = notifications[-1][1]
        self.assertIn("Cuenta vinculada", ok)
        self.assertNotIn("s3cr3tPwd", ok)
        self.assertIsNone(manager._attempt)

    async def test_invalid_expired_and_flood_errors_are_clear_and_clear_state(self):
        for error_name, expected in (
            ("PhoneCodeInvalid", "no es válido"),
            ("PhoneCodeExpired", "caducó"),
        ):
            client = FakeLoginClient(code_error=error_type(error_name)())
            console = FakeConsole()
            notifications: list = []
            manager = self.make_link(
                lambda c=client: c,
                console_input=console.input,
                console_print=console.print,
                _notifications=notifications,
            )
            await manager.start(1, 2, "+34600111222")
            await wait_until(lambda: len(console.prompts) >= 1)
            console.push("999999")
            await wait_until(lambda: manager._attempt is None)
            await wait_until(lambda: bool(notifications))
            reply = notifications[-1][1]
            self.assertIn(expected, reply)
            self.assertNotIn("999999", reply)
            self.assertIsNone(manager._attempt)
            self.assertEqual(client.disconnected, 1)

        flood = FakeLoginClient(
            send_error=error_type("FloodWait", seconds=42, value=42)()
        )
        manager = self.make_link(lambda: flood)
        with self.assertRaises(tc.TTPlayError) as ctx:
            await manager.start(1, 2, "+34600111222")
        self.assertIn("42", str(ctx.exception))
        self.assertIsNone(manager._attempt)
        self.assertEqual(flood.disconnected, 1)

    async def test_attempt_expires_after_timeout_and_cleans_client(self):
        client = FakeLoginClient()
        expirations = []

        async def on_timeout(chat_id, text):
            expirations.append((chat_id, text))

        manager = self.make_link(
            lambda: client, timeout=0.05, on_timeout=on_timeout
        )
        await manager.start(1, 2, "+34600111222")
        self.assertTrue(manager.has_pending(1, 2))
        await wait_until(lambda: not manager.has_pending(1, 2))
        self.assertEqual(client.disconnected, 1)
        self.assertIsNone(manager._attempt)
        await wait_until(lambda: bool(expirations))
        self.assertEqual(expirations[0][0], 2)
        self.assertNotIn("123456", expirations[0][1])

    async def test_single_attempt_lock_and_cancel(self):
        first = FakeLoginClient()
        second = FakeLoginClient()
        clients = [first, second]
        manager = self.make_link(lambda: clients.pop(0))
        await manager.start(1, 2, "+34600111222")
        with self.assertRaises(tc.TTPlayError):
            await manager.start(3, 4, "+34600111333")
        self.assertIn("Solo quien inició", await manager.cancel(3, 4))
        self.assertIsNone(await manager.handle_message(3, 4, "123456"))
        self.assertTrue(manager.has_pending(1, 2))
        cancelled = await manager.cancel(1, 2)
        self.assertIn("cancelada", cancelled)
        self.assertIsNone(manager._attempt)
        self.assertEqual(first.disconnected, 1)
        await manager.start(3, 4, "+34600111333")
        self.assertEqual(second.sent_phones, ["+34600111333"])

    async def test_concurrent_starts_only_one_wins(self):
        client = FakeLoginClient()
        manager = self.make_link(lambda: client)
        results = await asyncio.gather(
            manager.start(1, 2, "+34600111222"),
            manager.start(3, 4, "+34600111333"),
            return_exceptions=True,
        )
        self.assertEqual(sum(1 for r in results if isinstance(r, str)), 1)
        self.assertEqual(
            sum(1 for r in results if isinstance(r, tc.TTPlayError)), 1
        )
        self.assertEqual(len(client.sent_phones), 1)

    async def test_invalid_phone_and_usage_do_not_open_attempt(self):
        client = FakeLoginClient()
        manager = self.make_link(lambda: client)
        with self.assertRaises(tc.TTPlayError) as ctx:
            await manager.start(1, 2, "")
        self.assertIn("Uso: /vincular", str(ctx.exception))
        with self.assertRaises(tc.TTPlayError):
            await manager.start(1, 2, "no-es-numero")
        self.assertIsNone(manager._attempt)
        self.assertEqual(client.disconnected, 0)

    async def test_already_linked_account_reports_and_disconnects(self):
        client = FakeLoginClient(authorized=True)
        manager = self.make_link(lambda: client)
        reply = await manager.start(1, 2, "+34600111222")
        self.assertIn("ya está vinculada", reply)
        self.assertNotIn("cadena-sesion-secreta", reply)
        self.assertEqual(client.disconnected, 1)
        self.assertIsNone(manager._attempt)

    async def test_already_linked_with_string_session_does_not_rewrite_file(self):
        client = FakeLoginClient(authorized=True)
        config = tc.TTCallConfig(
            api_id=1,
            api_hash="x",
            session_base=Path(self._tmp.name) / "ttplay_session",
            session_string="cadena-del-entorno",
        )
        manager = tc.LinkManager(config, client_factory=lambda: client)
        self.addAsyncCleanup(manager.close)
        reply = await manager.start(1, 2, "+34600111222")
        self.assertIn("ya está vinculada", reply)
        self.assertEqual(client.disconnected, 1)
        self.assertIsNone(manager._attempt)
        self.assertFalse(config.session_string_file.exists())

    async def test_legacy_sqlite_session_is_migrated_to_string_session(self):
        self.session_file.write_bytes(b"sqlite-viejo")
        client = FakeLoginClient(authorized=True)
        manager = self.make_link(lambda: client)
        reply = await manager.start(1, 2, "+34600111222")
        self.assertIn("ya está vinculada", reply)
        self.assertEqual(
            self.string_file.read_text(encoding="utf-8").strip(),
            "cadena-sesion-secreta",
        )
        self.assertEqual(client.disconnected, 1)

    async def test_link_fails_cleanly_if_string_session_cannot_be_exported(self):
        client = FakeLoginClient(export_error=RuntimeError("fallo al exportar"))
        console = FakeConsole()
        notifications: list = []
        manager = self.make_link(
            lambda: client,
            console_input=console.input,
            console_print=console.print,
            _notifications=notifications,
        )
        await manager.start(1, 2, "+34600111222")
        await wait_until(lambda: len(console.prompts) >= 1)
        console.push("123456")
        await wait_until(lambda: manager._attempt is None)
        await wait_until(lambda: bool(notifications))
        reply = notifications[-1][1]
        self.assertIn("no pude guardar", reply.lower())
        self.assertNotIn("123456", reply)
        self.assertIsNone(manager._attempt)
        self.assertEqual(client.disconnected, 1)
        self.assertFalse(self.string_file.exists())

    async def test_console_eof_clears_attempt_and_notifies_chat(self):
        client = FakeLoginClient()
        notifications: list = []
        manager = self.make_link(
            lambda: client,
            console_input=FakeConsole(eof_when_empty=True).input,
            console_print=lambda *a, **k: None,
            _notifications=notifications,
        )
        await manager.start(1, 2, "+34600111222")
        await wait_until(lambda: manager._attempt is None)
        await wait_until(lambda: bool(notifications))
        self.assertIn("consola", notifications[-1][1].lower())
        self.assertEqual(client.sign_in_calls, [])
        self.assertEqual(client.disconnected, 1)

    async def test_missing_credentials_reports_blocker(self):
        config = tc.TTCallConfig(
            api_id=None,
            api_hash="",
            session_base=Path(self._tmp.name) / "sin_sesion",
        )
        manager = tc.LinkManager(
            config, client_factory=lambda: FakeLoginClient()
        )
        self.addAsyncCleanup(manager.close)
        with self.assertRaises(tc.TTPlayError) as ctx:
            await manager.start(1, 2, "+34600111222")
        self.assertIn("TTPLAY_API_ID", str(ctx.exception))
        self.assertIn("/credenciales", str(ctx.exception))
        self.assertIn("https://my.telegram.org/apps", str(ctx.exception))
        self.assertIn("variables de entorno", str(ctx.exception))


class CredentialsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.token_file = self.tmp / "token.txt"
        self.existing_token = "123456789:AAFakeTokenFakeTokenFakeTokenFake123"
        self.token_file.write_text(self.existing_token + "\n", encoding="utf-8")
        self.token_file.chmod(0o600)
        self.api_id = "1234567"
        self.api_hash = "0123456789abcdef0123456789abcdef"

    def make_manager(self, **kwargs):
        manager = tc.CredentialsManager(self.token_file, **kwargs)
        self.addAsyncCleanup(manager.close)
        return manager

    def test_save_bot_credentials_keeps_token_and_sets_0600(self):
        path = tc.save_bot_credentials(
            self.token_file, api_id=self.api_id, api_hash=self.api_hash
        )
        text = path.read_text(encoding="utf-8")
        self.assertEqual(text.splitlines()[0], self.existing_token)
        self.assertIn(f"TTPLAY_API_ID={self.api_id}", text)
        self.assertIn(f"TTPLAY_API_HASH={self.api_hash}", text)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        tc.save_bot_credentials(
            self.token_file, api_id="7654321", api_hash="f" * 32
        )
        lines = path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[0], self.existing_token)
        self.assertEqual(
            sum(1 for line in lines if line.startswith("TTPLAY_API_ID=")), 1
        )
        self.assertEqual(
            sum(1 for line in lines if line.startswith("TTPLAY_API_HASH=")), 1
        )

    def test_load_config_priority_bot_file_over_env_and_env_fallback(self):
        tc.save_bot_credentials(
            self.token_file, api_id=self.api_id, api_hash=self.api_hash
        )
        env = {"TTPLAY_API_ID": "999999", "TTPLAY_API_HASH": "e" * 32}
        config = tc.load_config(
            environ=env,
            credentials_file=self.token_file,
            base_dir=self.tmp,
        )
        self.assertEqual(config.api_id, int(self.api_id))
        self.assertEqual(config.api_hash, self.api_hash)
        self.assertNotIn(self.api_hash, repr(config))
        other = self.tmp / "no_existe_token.txt"
        config_env = tc.load_config(
            environ=env, credentials_file=other, base_dir=self.tmp
        )
        self.assertEqual(config_env.api_id, 999999)
        self.assertEqual(config_env.api_hash, "e" * 32)
        self.assertNotIn("e" * 32, repr(config_env))

    async def test_missing_credentials_mentions_credenciales_link_and_env(self):
        missing = self.tmp / "no_existe_token.txt"
        config = tc.load_config(
            environ={}, credentials_file=missing, base_dir=self.tmp
        )
        self.assertFalse(config.has_credentials)
        blockers = tc.dependency_blockers(
            python_version=(3, 12),
            tgcalls_version="3.0.1",
            has_kurigram=True,
            has_ffmpeg=True,
            has_credentials=False,
            has_session=True,
        )
        text = "\n".join(blockers)
        self.assertIn("/credenciales", text)
        self.assertIn("https://my.telegram.org/apps", text)
        self.assertIn("variables de entorno", text)
        manager = tc.LinkManager(config, client_factory=lambda: FakeLoginClient())
        self.addAsyncCleanup(manager.close)
        with self.assertRaises(tc.TTPlayError) as ctx:
            await manager.start(1, 2, "+34600111222")
        err = str(ctx.exception)
        self.assertIn("/credenciales", err)
        self.assertIn("https://my.telegram.org/apps", err)
        self.assertIn("variables de entorno", err)

    async def test_login_interactive_missing_credentials_points_to_credenciales(self):
        with patch.object(
            tc, "bot_credentials_file", return_value=self.tmp / "no.txt"
        ):
            with self.assertRaises(tc.TTPlayError) as ctx:
                await tc.login_interactive(environ={})
        text = str(ctx.exception)
        self.assertIn("/credenciales", text)
        self.assertIn("https://my.telegram.org/apps", text)
        self.assertIn("variables de entorno", text)

    async def test_flow_asks_api_id_then_api_hash_and_never_repeats_values(self):
        manager = self.make_manager()
        first = await manager.start(10, 20)
        self.assertIn("https://my.telegram.org/apps", first)
        self.assertIn("api_id", first)
        self.assertIn("api_hash", first)
        self.assertTrue(manager.has_pending(10, 20))
        bad = await manager.handle_message(10, 20, "abc123")
        self.assertIn("solo números", bad.lower())
        self.assertNotIn("abc123", bad)
        self.assertEqual(manager._attempt.stage, "api_id")
        ask_hash = await manager.handle_message(10, 20, self.api_id)
        self.assertIn("api_hash", ask_hash.lower())
        self.assertNotIn(self.api_id, ask_hash)
        self.assertEqual(manager._attempt.stage, "api_hash")
        bad_hash = await manager.handle_message(10, 20, "no-es-hash")
        self.assertIn("32 caracteres", bad_hash)
        self.assertNotIn("no-es-hash", bad_hash)
        self.assertEqual(manager._attempt.stage, "api_hash")
        ok = await manager.handle_message(10, 20, self.api_hash)
        self.assertIn("guardadas", ok.lower())
        self.assertNotIn(self.api_hash, ok)
        self.assertNotIn(self.api_id, ok)
        self.assertIsNone(manager._attempt)
        self.assertFalse(manager.has_pending(10, 20))
        content = self.token_file.read_text(encoding="utf-8")
        self.assertIn(self.existing_token, content)
        self.assertIn(f"TTPLAY_API_ID={self.api_id}", content)
        self.assertIn(f"TTPLAY_API_HASH={self.api_hash}", content)
        self.assertEqual(self.token_file.stat().st_mode & 0o777, 0o600)
        config = tc.load_config(
            environ={}, credentials_file=self.token_file, base_dir=self.tmp
        )
        self.assertEqual(config.api_id, int(self.api_id))
        self.assertEqual(config.api_hash, self.api_hash)

    async def test_single_attempt_lock_and_cancel(self):
        manager = self.make_manager()
        await manager.start(1, 2)
        with self.assertRaises(tc.TTPlayError):
            await manager.start(3, 4)
        self.assertIn("Solo quien inició", await manager.cancel(3, 4))
        self.assertIsNone(await manager.handle_message(3, 4, "123456"))
        self.assertTrue(manager.has_pending(1, 2))
        cancelled = await manager.cancel(1, 2)
        self.assertIn("cancelado", cancelled.lower())
        self.assertIsNone(manager._attempt)
        self.assertIn("No hay", await manager.cancel(1, 2))
        await manager.start(3, 4)
        self.assertTrue(manager.has_pending(3, 4))

    async def test_attempt_expires_after_timeout_and_clears_state(self):
        expirations = []

        async def on_timeout(chat_id, text):
            expirations.append((chat_id, text))

        manager = self.make_manager(timeout=0.05, on_timeout=on_timeout)
        await manager.start(1, 2)
        self.assertTrue(manager.has_pending(1, 2))
        await wait_until(lambda: not manager.has_pending(1, 2))
        self.assertIsNone(manager._attempt)
        await wait_until(lambda: bool(expirations))
        self.assertEqual(expirations[0][0], 2)
        self.assertIn("/credenciales", expirations[0][1])
        self.assertEqual(
            self.token_file.read_text(encoding="utf-8").strip(),
            self.existing_token,
        )

    async def test_expired_attempt_rejects_message_and_allows_new_start(self):
        now = [1000.0]
        manager = self.make_manager(clock=lambda: now[0], timeout=300)
        await manager.start(1, 2)
        now[0] += 301
        reply = await manager.handle_message(1, 2, self.api_id)
        self.assertIn("caducó", reply)
        self.assertIsNone(manager._attempt)
        now[0] += 1
        fresh = await manager.start(1, 2)
        self.assertIn("api_id", fresh)

    async def test_save_failure_clears_state_without_values(self):
        blocker = self.tmp / "bloqueo"
        blocker.write_text("no soy carpeta", encoding="utf-8")
        manager = tc.CredentialsManager(blocker / "token.txt")
        self.addAsyncCleanup(manager.close)
        await manager.start(1, 2)
        await manager.handle_message(1, 2, self.api_id)
        reply = await manager.handle_message(1, 2, self.api_hash)
        self.assertIn("No pude guardar", reply)
        self.assertNotIn(self.api_hash, reply)
        self.assertIsNone(manager._attempt)

    async def test_close_clears_pending_attempt_on_shutdown(self):
        manager = tc.CredentialsManager(self.token_file)
        await manager.start(1, 2)
        await manager.close()
        self.assertIsNone(manager._attempt)
        self.assertFalse(manager.has_pending(1, 2))

    def test_bot_token_file_keeps_token_and_credentials(self):
        with patch.object(bot, "TOKEN_FILE", self.token_file):
            tc.save_bot_credentials(
                self.token_file, api_id=self.api_id, api_hash=self.api_hash
            )
            self.assertEqual(bot.read_saved_token(), self.existing_token)
            bot.save_token("987654321:BBNewTokenBBNewTokenBBNewTokenBBNew1")
            self.assertEqual(
                bot.read_saved_token(),
                "987654321:BBNewTokenBBNewTokenBBNewTokenBBNew1",
            )
            text = self.token_file.read_text(encoding="utf-8")
            self.assertIn(f"TTPLAY_API_ID={self.api_id}", text)
            self.assertIn(f"TTPLAY_API_HASH={self.api_hash}", text)
            bot.forget_token()
            self.assertIsNone(bot.read_saved_token())
            text = self.token_file.read_text(encoding="utf-8")
            self.assertNotIn("987654321:BB", text)
            self.assertIn(f"TTPLAY_API_ID={self.api_id}", text)
            self.assertIn(f"TTPLAY_API_HASH={self.api_hash}", text)
            self.assertEqual(self.token_file.stat().st_mode & 0o777, 0o600)


class BotWiringTests(unittest.IsolatedAsyncioTestCase):
    def test_credenciales_is_wired_in_commands_menu_and_handlers(self):
        names = [item[0] for item in bot.COMMANDS]
        self.assertIn("credenciales", names)
        self.assertIn("credenciales", bot.NATIVE_MENU_SKIP)
        self.assertIn("credenciales", bot.HANDLERS)
        musica = [cat for cat in bot.CATEGORIES if cat[0] == "musica"][0]
        self.assertIn("credenciales", musica[4])
        self.assertIn("ttplay", musica[4])
        self.assertIn("vincular", musica[4])

    async def test_ttplay_resolve_uses_same_audio_route_as_mp3(self):
        link = "https://www.youtube.com/watch?v=abcdefghijk"
        info = {
            "title": "Ana - Tema",
            "results": [
                {
                    "download": "https://cdn.example/a.mp3",
                    "type": "audio",
                    "extension": "mp3",
                }
            ],
        }
        with (
            patch.object(bot, "youtube_link", AsyncMock(return_value=link)) as yl,
            patch.object(bot, "yoyo_json", AsyncMock(return_value=info)) as yj,
            patch.object(
                bot, "youtube_details", AsyncMock(return_value={"title": "Ana - Tema"})
            ),
        ):
            data = await bot._ttplay_resolve("ana tema")
        yl.assert_awaited_once_with("ana tema")
        yj.assert_awaited_once_with(
            "/api/youtube/v2", {"url": link, "format": "mp3"}
        )
        self.assertEqual(data["audio_url"], "https://cdn.example/a.mp3")
        self.assertEqual(data["artist"], "Ana")
        self.assertEqual(data["title"], "Tema")
        self.assertEqual(data["source"], "YouTube")
        self.assertEqual(data["page_url"], link)
        self.assertEqual(data["audio_urls"], ["https://cdn.example/a.mp3"])
        self.assertEqual(data["video_id"], "abcdefghijk")

    async def test_ttplay_resolve_returns_all_audio_candidates(self):
        link = "https://www.youtube.com/watch?v=abcdefghijk"
        info = {
            "title": "Ana - Tema",
            "results": [
                {
                    "download": "https://cdn.example/uno.mp3",
                    "type": "audio",
                    "extension": "mp3",
                },
                {
                    "download": "https://cdn.example/dos.m4a",
                    "type": "audio",
                    "extension": "m4a",
                },
            ],
        }
        with (
            patch.object(bot, "youtube_link", AsyncMock(return_value=link)),
            patch.object(bot, "yoyo_json", AsyncMock(return_value=info)),
            patch.object(
                bot, "youtube_details", AsyncMock(return_value={"title": "Ana - Tema"})
            ),
        ):
            data = await bot._ttplay_resolve("ana tema")
        self.assertEqual(data["audio_url"], "https://cdn.example/uno.mp3")
        self.assertEqual(
            data["audio_urls"],
            ["https://cdn.example/uno.mp3", "https://cdn.example/dos.m4a"],
        )
        self.assertEqual(data["video_id"], "abcdefghijk")

    async def test_cmd_ttplay_works_for_any_member_without_owner(self):
        track = tc.Track("Tema", "Ana", "https://cdn.example/a.mp3", "YouTube")
        manager = SimpleNamespace(
            enqueue=AsyncMock(
                return_value=tc.EnqueueResult(1, True, False, 1)
            )
        )
        update = SimpleNamespace(
            effective_chat=SimpleNamespace(id=-1001, type="supergroup"),
            effective_user=SimpleNamespace(id=777777),
            effective_message=SimpleNamespace(reply_text=AsyncMock()),
        )
        context = SimpleNamespace(
            args=["ana", "tema"],
            bot=SimpleNamespace(send_message=AsyncMock()),
        )
        with (
            patch.object(tc, "runtime_blockers", return_value=[]),
            patch.object(
                tc, "resolve_track", AsyncMock(return_value=track)
            ),
            patch.object(bot, "_ttplay_manager", return_value=manager),
        ):
            await bot.cmd_ttplay(update, context)
        manager.enqueue.assert_awaited_once()
        sent = update.effective_message.reply_text.await_args.args[0]
        self.assertIn("Reproduciendo", sent)

    async def test_cmd_ttplay_rejects_private_chat(self):
        update = SimpleNamespace(
            effective_chat=SimpleNamespace(id=1, type="private"),
            effective_user=SimpleNamespace(id=777777),
            effective_message=SimpleNamespace(reply_text=AsyncMock()),
        )
        context = SimpleNamespace(args=["tema"])
        with self.assertRaises(bot.CommandError):
            await bot.cmd_ttplay(update, context)

    async def test_cmd_vincular_only_private_chat(self):
        manager = SimpleNamespace(
            start=AsyncMock(return_value="ok"),
            cancel=AsyncMock(return_value="cancelado"),
        )
        context = SimpleNamespace(
            args=["+34600111222"],
            bot=SimpleNamespace(send_message=AsyncMock()),
        )
        group_update = SimpleNamespace(
            effective_chat=SimpleNamespace(id=-1, type="supergroup"),
            effective_user=SimpleNamespace(id=1),
            effective_message=SimpleNamespace(reply_text=AsyncMock()),
        )
        private_update = SimpleNamespace(
            effective_chat=SimpleNamespace(id=1, type="private"),
            effective_user=SimpleNamespace(id=1),
            effective_message=SimpleNamespace(reply_text=AsyncMock()),
        )
        with patch.object(bot, "_vincular_manager", return_value=manager):
            with self.assertRaises(bot.CommandError):
                await bot.cmd_vincular(group_update, context)
            manager.start.assert_not_awaited()
            await bot.cmd_vincular(private_update, context)
        manager.start.assert_awaited_once_with(1, 1, "+34600111222")

    async def test_on_vincular_message_deletes_secret_without_processing_it(self):
        events = []

        async def delete_message(chat_id, message_id):
            events.append(("delete", chat_id, message_id))

        async def send_message(chat_id, text):
            events.append(("send", chat_id, text))

        def handle(user_id, chat_id, text):
            events.append(("handle", text))
            return (
                "No pongas el código en este chat. "
                "Escríbelo SOLO en la consola del servidor."
            )

        manager = SimpleNamespace(
            has_pending=lambda user_id, chat_id: True,
            handle_message=AsyncMock(side_effect=handle),
        )
        update = SimpleNamespace(
            effective_message=SimpleNamespace(message_id=9, text="123456"),
            effective_chat=SimpleNamespace(id=5, type="private"),
            effective_user=SimpleNamespace(id=7),
        )
        context = SimpleNamespace(
            bot=SimpleNamespace(
                delete_message=delete_message, send_message=send_message
            )
        )
        previous = bot._VINCULAR_MANAGER
        bot._VINCULAR_MANAGER = manager
        try:
            await bot.on_vincular_message(update, context)
        finally:
            bot._VINCULAR_MANAGER = previous
        self.assertEqual(events[0], ("delete", 5, 9))
        # El secreto del chat NUNCA se entrega al gestor ni a Kurigram.
        self.assertEqual(events[1], ("handle", ""))
        self.assertEqual(events[2][0], "send")
        self.assertIn("consola del servidor", events[2][2].lower())
        self.assertNotIn("123456", events[2][2])

    async def test_private_text_without_pending_is_ignored(self):
        manager = SimpleNamespace(
            has_pending=lambda user_id, chat_id: False,
            handle_message=AsyncMock(),
        )
        delete_message = AsyncMock()
        update = SimpleNamespace(
            effective_message=SimpleNamespace(message_id=9, text="hola"),
            effective_chat=SimpleNamespace(id=5, type="private"),
            effective_user=SimpleNamespace(id=7),
        )
        context = SimpleNamespace(
            bot=SimpleNamespace(
                delete_message=delete_message, send_message=AsyncMock()
            )
        )
        previous = bot._VINCULAR_MANAGER
        bot._VINCULAR_MANAGER = manager
        try:
            await bot.on_vincular_message(update, context)
        finally:
            bot._VINCULAR_MANAGER = previous
        delete_message.assert_not_awaited()
        manager.handle_message.assert_not_awaited()

    async def test_cmd_credenciales_only_private_chat(self):
        manager = SimpleNamespace(
            start=AsyncMock(return_value="ok"),
            cancel=AsyncMock(return_value="cancelado"),
        )
        context = SimpleNamespace(
            args=[], bot=SimpleNamespace(send_message=AsyncMock())
        )
        group_update = SimpleNamespace(
            effective_chat=SimpleNamespace(id=-1, type="supergroup"),
            effective_user=SimpleNamespace(id=1),
            effective_message=SimpleNamespace(reply_text=AsyncMock()),
        )
        private_update = SimpleNamespace(
            effective_chat=SimpleNamespace(id=1, type="private"),
            effective_user=SimpleNamespace(id=1),
            effective_message=SimpleNamespace(reply_text=AsyncMock()),
        )
        previous = (
            bot._CREDENCIALES_MANAGER,
            bot._VINCULAR_MANAGER,
            bot._TTPLAY_MANAGER,
        )
        bot._CREDENCIALES_MANAGER = None
        bot._VINCULAR_MANAGER = None
        bot._TTPLAY_MANAGER = None
        try:
            with patch.object(
                bot, "_credenciales_manager", return_value=manager
            ):
                with self.assertRaises(bot.CommandError):
                    await bot.cmd_credenciales(group_update, context)
                manager.start.assert_not_awaited()
                await bot.cmd_credenciales(private_update, context)
        finally:
            (
                bot._CREDENCIALES_MANAGER,
                bot._VINCULAR_MANAGER,
                bot._TTPLAY_MANAGER,
            ) = previous
        manager.start.assert_awaited_once_with(1, 1)

    async def test_on_credenciales_message_deletes_value_before_handling(self):
        events = []

        async def delete_message(chat_id, message_id):
            events.append(("delete", chat_id, message_id))

        async def send_message(chat_id, text):
            events.append(("send", chat_id, text))

        def handle(user_id, chat_id, text):
            events.append(("handle", text))
            return "ok"

        manager = SimpleNamespace(
            has_pending=lambda user_id, chat_id: True,
            handle_message=AsyncMock(side_effect=handle),
        )
        update = SimpleNamespace(
            effective_message=SimpleNamespace(message_id=9, text="1234567"),
            effective_chat=SimpleNamespace(id=5, type="private"),
            effective_user=SimpleNamespace(id=7),
        )
        context = SimpleNamespace(
            bot=SimpleNamespace(
                delete_message=delete_message, send_message=send_message
            )
        )
        previous = (bot._CREDENCIALES_MANAGER, bot._VINCULAR_MANAGER)
        bot._CREDENCIALES_MANAGER = manager
        bot._VINCULAR_MANAGER = None
        try:
            await bot.on_credenciales_message(update, context)
        finally:
            bot._CREDENCIALES_MANAGER, bot._VINCULAR_MANAGER = previous
        self.assertEqual(events[0], ("delete", 5, 9))
        self.assertEqual(events[1], ("handle", "1234567"))
        self.assertEqual(events[2][0], "send")
        self.assertNotIn("1234567", events[2][2])

    async def test_private_credenciales_message_without_pending_is_ignored(self):
        manager = SimpleNamespace(
            has_pending=lambda user_id, chat_id: False,
            handle_message=AsyncMock(),
        )
        delete_message = AsyncMock()
        update = SimpleNamespace(
            effective_message=SimpleNamespace(message_id=9, text="hola"),
            effective_chat=SimpleNamespace(id=5, type="private"),
            effective_user=SimpleNamespace(id=7),
        )
        context = SimpleNamespace(
            bot=SimpleNamespace(
                delete_message=delete_message, send_message=AsyncMock()
            )
        )
        previous = (bot._CREDENCIALES_MANAGER, bot._VINCULAR_MANAGER)
        bot._CREDENCIALES_MANAGER = manager
        bot._VINCULAR_MANAGER = None
        try:
            await bot.on_credenciales_message(update, context)
        finally:
            bot._CREDENCIALES_MANAGER, bot._VINCULAR_MANAGER = previous
        delete_message.assert_not_awaited()
        manager.handle_message.assert_not_awaited()

    async def test_on_shutdown_closes_link_ttplay_and_credentials_managers(self):
        linker = SimpleNamespace(close=AsyncMock())
        calls = SimpleNamespace(shutdown=AsyncMock())
        credentials = SimpleNamespace(close=AsyncMock())
        previous = (
            bot._TTPLAY_MANAGER,
            bot._VINCULAR_MANAGER,
            bot._CREDENCIALES_MANAGER,
        )
        bot._TTPLAY_MANAGER = calls
        bot._VINCULAR_MANAGER = linker
        bot._CREDENCIALES_MANAGER = credentials
        try:
            await bot.on_shutdown(SimpleNamespace())
        finally:
            (
                bot._TTPLAY_MANAGER,
                bot._VINCULAR_MANAGER,
                bot._CREDENCIALES_MANAGER,
            ) = previous
        calls.shutdown.assert_awaited_once()
        linker.close.assert_awaited_once()
        credentials.close.assert_awaited_once()
        self.assertIsNone(bot._TTPLAY_MANAGER)
        self.assertIsNone(bot._VINCULAR_MANAGER)
        self.assertIsNone(bot._CREDENCIALES_MANAGER)


if __name__ == "__main__":
    unittest.main()
