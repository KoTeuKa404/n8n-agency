import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from db import resolve_unknown_publication, claim_publication, init_db, create_post, get_post, schedule_post, set_status
from services.publisher import publish_once
from services.ai_client import AIClient, AIClientError
from config import Settings


class RiskTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.settings = SimpleNamespace(db_path=str(Path(self.tmp.name) / "test.db"), target_channel_id="test")
        await init_db(self.settings.db_path)

    async def asyncTearDown(self):
        self.tmp.cleanup()

    async def test_concurrent_publish(self):
        pid = await create_post(self.settings.db_path, "title", "body")
        bot = SimpleNamespace(send_message=AsyncMock())
        results = await asyncio.gather(*(publish_once(bot, self.settings, pid) for _ in range(8)))
        self.assertEqual(results.count("published"), 1)
        self.assertEqual(bot.send_message.await_count, 1)
        self.assertFalse(await set_status(self.settings.db_path, pid, "approved"))
        self.assertFalse(await schedule_post(self.settings.db_path, pid, "2099"))

    async def test_unknown_no_retry(self):
        pid = await create_post(self.settings.db_path, "title", "body")
        bot = SimpleNamespace(send_message=AsyncMock(side_effect=TimeoutError()))
        self.assertEqual(await publish_once(bot, self.settings, pid), "unknown")
        self.assertEqual((await get_post(self.settings.db_path, pid)).status, "publish_unknown")
        self.assertEqual(await publish_once(bot, self.settings, pid), "unavailable")
        self.assertEqual(bot.send_message.await_count, 1)

    async def test_scheduler_stale_claim(self):
        pid = await create_post(self.settings.db_path, "title", "body")
        await schedule_post(self.settings.db_path, pid, "2099")
        bot = SimpleNamespace(send_message=AsyncMock())
        self.assertEqual(await publish_once(bot, self.settings, pid, scheduled_only=True, now="2026"), "unavailable")
        bot.send_message.assert_not_awaited()

    async def test_bad_http_json(self):
        settings = Settings(_env_file=None, BOT_TOKEN="fake", ADMIN_IDS=[1], AI_BASE_URL="https://example.invalid/v1", AI_MODEL="test", AI_FALLBACK_TO_LOCAL=False)
        client = AIClient(settings)
        await client.aclose()
        client._http = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200, text="private response")))
        try:
            with self.assertRaises(AIClientError) as ctx:
                await client.chat_text("system", "user")
            self.assertNotIn("private response", str(ctx.exception))
        finally:
            await client.aclose()

    async def test_manual_resolution(self):
        pid = await create_post(self.settings.db_path, "title", "body")
        bot = SimpleNamespace(send_message=AsyncMock(side_effect=TimeoutError()))
        await publish_once(bot, self.settings, pid)
        self.assertTrue(await resolve_unknown_publication(self.settings.db_path, pid, delivered=False))
        self.assertEqual((await get_post(self.settings.db_path, pid)).status, "approved")
        self.assertFalse(await resolve_unknown_publication(self.settings.db_path, pid, delivered=True))
        self.assertEqual(bot.send_message.await_count, 1)

    async def test_active_claim_cannot_be_resolved(self):
        pid = await create_post(self.settings.db_path, "title", "body")
        await claim_publication(self.settings.db_path, pid)
        self.assertFalse(await resolve_unknown_publication(self.settings.db_path, pid, delivered=False))
        self.assertEqual((await get_post(self.settings.db_path, pid)).status, "publishing")

    async def test_config_validation(self):
        from pydantic import ValidationError
        base = dict(BOT_TOKEN="secret-token", ADMIN_IDS=[1], AI_BASE_URL="https://example.invalid/v1", AI_MODEL="test", AI_API_KEY="secret-key")
        settings = Settings(_env_file=None, **base)
        self.assertNotIn("secret-token", repr(settings))
        self.assertNotIn("secret-key", repr(settings))
        for changes in ({"ADMIN_IDS": [-1]}, {"AI_BASE_URL": "file:///tmp/x"}, {"AI_BASE_URL": "https://user:secret@example.invalid"}, {"AI_TIMEOUT_SECONDS": 0}, {"TIMEZONE": "Invalid/Zone"}):
            with self.assertRaises(ValidationError):
                Settings(_env_file=None, **(base | changes))

    async def test_oversized_post(self):
        pid = await create_post(self.settings.db_path, "title", "😀" * 2100)
        bot = SimpleNamespace(send_message=AsyncMock())
        self.assertEqual(await publish_once(bot, self.settings, pid), "too_long")
        bot.send_message.assert_not_awaited()
        self.assertEqual((await get_post(self.settings.db_path, pid)).status, "approved")

    async def test_csv_and_message_safety(self):
        from utils.safety import safe_csv_cell, split_telegram_text, telegram_length
        for value in ("=1+1", " +1", "-1", "@SUM(A1)", "\tfoo", "＝1"):
            self.assertEqual(safe_csv_cell(value), "'" + value)
        self.assertEqual(safe_csv_cell("normal text"), "normal text")
        text = "a" * 3999 + "😀" * 4000
        chunks = split_telegram_text(text)
        self.assertEqual("".join(chunks), text)
        self.assertTrue(all(telegram_length(chunk) <= 4000 for chunk in chunks))

    async def test_command_parsing(self):
        from utils.command_parsing import _parse_id_arg, _parse_improve_args, _parse_schedule_args
        self.assertEqual(_parse_id_arg("/publish 42"), 42)
        self.assertEqual(_parse_improve_args("/improve 42 shorter"), (42, "shorter"))
        self.assertEqual(_parse_schedule_args("42 18:00"), (42, "18:00"))
        for invalid in ("-1", "0", "9223372036854775808", "abc", "1_2"):
            self.assertIsNone(_parse_id_arg("/publish " + invalid))
            self.assertIsNone(_parse_improve_args("/improve " + invalid)[0])
            self.assertIsNone(_parse_schedule_args(invalid)[0])

    async def test_keyboards(self):
        from handlers.keyboards import post_keyboard, main_menu_keyboard
        callbacks = [button.callback_data for row in post_keyboard(42).inline_keyboard for button in row]
        self.assertIn("publish:42", callbacks)
        self.assertIn("improve:42:shorter", callbacks)
        self.assertTrue(main_menu_keyboard().keyboard)

    async def test_callback_validation(self):
        from utils.command_parsing import parse_callback_id
        from handlers.content import publish_callback, quick_schedule_callback
        self.assertEqual(parse_callback_id("publish:42"), 42)
        for invalid in (None, "publish", "publish:-1", "publish:0", "publish:9223372036854775808", "publish:1:extra"):
            self.assertIsNone(parse_callback_id(invalid))
            callback = SimpleNamespace(data=invalid, from_user=SimpleNamespace(id=1), answer=AsyncMock(), message=None)
            settings = SimpleNamespace(admin_ids=[1])
            await publish_callback(callback, SimpleNamespace(send_message=AsyncMock()), settings)
            callback.answer.assert_awaited_once()
        callback = SimpleNamespace(data="quick_schedule:42:invalid", from_user=SimpleNamespace(id=1), answer=AsyncMock(), message=None)
        await quick_schedule_callback(callback, SimpleNamespace(admin_ids=[1]))
        callback.answer.assert_awaited_once()

    async def test_malformed_llm_fields(self):
        from services.content_generator import generate_content_plan, generate_ideas, improve_post, _normalize_creative_package
        from services.ai_client import AIClientError
        ai = SimpleNamespace(chat_json=AsyncMock(return_value={"items": [{"day": {}, "title": None}, {"day": "bad", "title": "Valid"}, {"day": 999, "title": "Next"}]}))
        plan = await generate_content_plan(ai, "topic")
        self.assertEqual([item["day"] for item in plan], [1, 2])
        ai.chat_json.return_value = {"ideas": [None, {}, "Good", 123]}
        self.assertEqual(await generate_ideas(ai, "topic"), ["Good"])
        ai.chat_json.return_value = {"body": {"invalid": True}}
        with self.assertRaises(AIClientError):
            await improve_post(ai, title="title", body="body")
        package = _normalize_creative_package({"product_summary": None, "creatives": [{"headline": {}, "primary_text": "Valid"}]})
        self.assertEqual(package["product_summary"], "")
        self.assertEqual(package["creatives"][0]["headline"], "")
        self.assertEqual(package["creatives"][0]["primary_text"], "Valid")

    async def test_concurrent_edit_guard(self):
        from db import update_post_content
        pid = await create_post(self.settings.db_path, "title", "body")
        snapshot = await get_post(self.settings.db_path, pid)
        results = await asyncio.gather(*[
            update_post_content(self.settings.db_path, pid, title="title", body=f"new {i}", expected=snapshot)
            for i in range(5)
        ])
        self.assertEqual(sum(results), 1)

    async def test_provider_secret_and_deep_json(self):
        from services.ai_client import AIProvider, AIClientError, _extract_json_object
        provider = AIProvider("primary", "test", "https://example.invalid", "private-key-value", ["model"], 10)
        self.assertNotIn("private-key-value", repr(provider))
        with self.assertRaises(AIClientError):
            _extract_json_object('{"a":' + '[' * 2000 + '0' + ']' * 2000 + '}')

    async def test_startup_failure_closes_resources(self):
        from unittest.mock import patch
        import main
        bot = SimpleNamespace(set_my_commands=AsyncMock(side_effect=RuntimeError("startup")), session=SimpleNamespace(close=AsyncMock()))
        ai = SimpleNamespace(aclose=AsyncMock())
        settings = SimpleNamespace(bot_token="test", db_path="unused")
        with patch.object(main, "get_settings", return_value=settings), patch.object(main, "init_db", new=AsyncMock()), patch.object(main, "Bot", return_value=bot), patch.object(main, "AIClient", return_value=ai):
            with self.assertRaisesRegex(RuntimeError, "startup"):
                await main.main()
        bot.session.close.assert_awaited_once()
        ai.aclose.assert_awaited_once()

    async def test_terminal_state_guard(self):
        from db import set_status, update_post_content
        pid = await create_post(self.settings.db_path, "title", "body")
        with self.assertRaises(ValueError):
            await set_status(self.settings.db_path, pid, "published")
        self.assertTrue(await set_status(self.settings.db_path, pid, "rejected"))
        self.assertFalse(await update_post_content(self.settings.db_path, pid, title="new", body="new"))
        self.assertFalse(await set_status(self.settings.db_path, pid, "approved"))

    async def test_plan_post_atomic(self):
        from db import create_plan, list_plan_items, create_plan_post_once, list_posts
        plan = await create_plan(self.settings.db_path, "topic", "expert", [{"title": "day"}])
        item = (await list_plan_items(self.settings.db_path, plan))[0]
        ids = await asyncio.gather(*(create_plan_post_once(self.settings.db_path, item.id, title="title", body=str(i)) for i in range(8)))
        self.assertEqual(len(set(ids)), 1)
        self.assertEqual(len(await list_posts(self.settings.db_path)), 1)

    async def test_http_response_limit_and_fallback(self):
        settings = Settings(_env_file=None, BOT_TOKEN="fake", ADMIN_IDS=[1], AI_BASE_URL="https://example.invalid/v1", AI_MODEL="test", AI_FALLBACK_TO_LOCAL=False)
        client = AIClient(settings)
        await client.aclose()
        client._http = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200, content=b"x" * (2 * 1024 * 1024 + 1))))
        try:
            with self.assertRaisesRegex(AIClientError, "size limit"):
                await client.chat_text("system", "user")
        finally:
            await client.aclose()
        settings = Settings(_env_file=None, BOT_TOKEN="fake", ADMIN_IDS=[1], AI_BASE_URL="https://example.invalid/v1", AI_MODEL="test", AI_FALLBACK_TO_LOCAL=True, LOCAL_AI_BASE_URL="http://localhost:11434/v1", LOCAL_AI_MODEL="local")
        client = AIClient(settings)
        await client.aclose()
        hosts = []
        def respond(request):
            hosts.append(request.url.host)
            if request.url.host == "example.invalid":
                return httpx.Response(429)
            return httpx.Response(200, json={"choices":[{"message":{"content":"ok"}}]})
        client._http = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        try:
            self.assertEqual(await client.chat_text("system", "user"), "ok")
            self.assertEqual(hosts, ["example.invalid", "localhost"])
        finally:
            await client.aclose()

    async def test_plan_generation_single_flight(self):
        from handlers import content
        from unittest.mock import patch
        started = asyncio.Event()
        release = asyncio.Event()
        async def generate(*args):
            started.set()
            await release.wait()
        message = SimpleNamespace(answer=AsyncMock())
        with patch.object(content, "_generate_plan_item_impl", new=AsyncMock(side_effect=generate)) as impl:
            task = asyncio.create_task(content._generate_post_from_plan_item(message, self.settings, None, 1))
            await started.wait()
            try:
                await content._generate_post_from_plan_item(message, self.settings, None, 1)
                self.assertEqual(impl.await_count, 1)
                message.answer.assert_awaited_once()
            finally:
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
            release.set()
            await content._generate_post_from_plan_item(message, self.settings, None, 1)
            self.assertEqual(impl.await_count, 2)

    async def test_callback_access_and_mode(self):
        from handlers.content import show_queue_callback, improve_callback, publish_callback
        cb = SimpleNamespace(from_user=SimpleNamespace(id=2), answer=AsyncMock(), message=None)
        await show_queue_callback(cb, SimpleNamespace(admin_ids=[1]))
        cb.answer.assert_awaited_once_with("Немає доступу.", show_alert=True)
        cb = SimpleNamespace(from_user=SimpleNamespace(id=1), answer=AsyncMock(), message=None, data="improve:1:invalid")
        await improve_callback(cb, SimpleNamespace(admin_ids=[1]), None)
        cb.answer.assert_awaited_once_with("Невідомий режим.", show_alert=True)
        cb.data = "publish:1"
        cb.answer.reset_mock()
        await publish_callback(cb, None, SimpleNamespace(admin_ids=[1]))
        cb.answer.assert_awaited_once_with("Повідомлення недоступне.", show_alert=True)
