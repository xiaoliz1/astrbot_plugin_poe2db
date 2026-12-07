"""Regression tests for v1.22.19 P0/P1 bug fixes and optimizations."""

from __future__ import annotations

import asyncio
import base64
import importlib
import json
import sys
import tempfile
import unittest
import zlib
from datetime import datetime, timedelta, time, timezone
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch
from urllib.request import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from astrbot_plugin_poe2db.analysis_input import classify_analysis_input
from astrbot_plugin_poe2db.analysis_tools import filter_mcp_tool_set
from astrbot_plugin_poe2db.builds import (
    PoeNinjaBuildsResolver,
    character_profile_url_from_results,
    is_public_character_profile_url,
    parse_pob_unique_items,
)
from astrbot_plugin_poe2db.economy import (
    CurrencyRow,
    CurrencySnapshot,
    UniqueItemPrice,
    _parse_unique_item,
    format_unique_item_price_reply,
    parse_scout_currency_page,
    render_currency_html,
)
from astrbot_plugin_poe2db.launch_schedule import _format_duration
from astrbot_plugin_poe2db.pob_share import (
    PobShareError,
    _AllowedPobShareRedirects,
    compact_import_pob_result,
    fetch_pob_code_from_tool,
    import_pob_from_tool,
)
from astrbot_plugin_poe2db.poe_ninja_card import PoeNinjaCardResolver
from astrbot_plugin_poe2db.poecurrency import PoECurrencyClient, sort_national_snapshot
from astrbot_plugin_poe2db.price_image_store import PriceImageStore
from astrbot_plugin_poe2db.price_notifications import select_notification_targets
from astrbot_plugin_poe2db.price_schedule import parse_daily_refresh_times


def _pob_code(xml: str) -> str:
    return (
        base64.urlsafe_b64encode(zlib.compress(xml.encode("utf-8")))
        .decode("ascii")
        .rstrip("=")
    )


class AuditRegressionTests(unittest.TestCase):
    def test_poecurrency_current_divine_snapshot_has_self_binding(self):
        client = PoECurrencyClient()
        payload = [
            {
                "category_label": "通货",
                "items": [
                    {
                        "item_name": "卡兰德的魔镜",
                        "engname": "Mirror of Kalandra",
                        "currency_unit": "d",
                        "buy_avg": 500.0,
                        "sell_avg": 480.0,
                    }
                ],
            }
        ]
        client._download_payload_sync = Mock(return_value=payload)
        actual = asyncio.run(client.current_divine_snapshot())
        self.assertEqual(len(actual.rows), 1)
        self.assertEqual(actual.rows[0].name, "卡兰德的魔镜")
        self.assertEqual(actual.rows[0].english_key, "mirrorofkalandra")

    def test_sort_national_snapshot_matches_by_english_key(self):
        intl = [
            CurrencyRow("神圣石", 1.0, None, (), unit_label="神圣石", sort_key="divineorb", english_key="divineorb"),
            CurrencyRow("混沌石", 10.0, None, (), unit_label="神圣石", sort_key="chaosorb", english_key="chaosorb"),
        ]
        national = CurrencySnapshot(
            league="S1",
            reference="神圣石",
            rows=(
                CurrencyRow("混沌石", 10.0, None, (), unit_label="神圣石", sort_key="", english_key="chaosorb"),
                CurrencyRow("神圣石", 1.0, None, (), unit_label="神圣石", sort_key="", english_key="divineorb"),
            ),
            total_count=2,
            generated_at="2026-12-07 10:00",
            market="国服",
        )
        sorted_snap = sort_national_snapshot(national, intl)
        self.assertEqual([r.name for r in sorted_snap.rows], ["神圣石", "混沌石"])

    def test_economy_slices_most_recent_history_points_not_oldest(self):
        # 10 timestamped points from day 1..10; most recent 7 should be [4.0 .. 10.0], NOT [1.0 .. 7.0]
        logs = [
            {"Price": float(i), "Time": f"2026-12-{i:02d}T00:00:00Z"}
            for i in range(1, 11)
        ]
        parsed = _parse_unique_item(
            {
                "Name": "Mageblood",
                "Text": "Mageblood",
                "Type": "Heavy Belt",
                "CurrentPrice": 10.0,
                "PriceLogs": logs,
            }
        )
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed.price_history, (4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0))

        # Same check for currency sparkline (most recent 14 valid points)
        cur_logs = [
            {"Price": float(i), "Time": f"2026-12-{i:02d}T00:00:00Z"}
            for i in range(1, 21)
        ]
        rows, pages = parse_scout_currency_page(
            "TestLeague",
            {
                "Pages": 1,
                "CurrentPage": 1,
                "Items": [
                    {
                        "Text": "Exalted Orb",
                        "ApiId": "exalted",
                        "CurrentPrice": 20.0,
                        "PriceLogs": cur_logs,
                    }
                ],
            },
        )
        self.assertEqual(pages, 1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].trend, tuple(float(i) for i in range(7, 21)))

    def test_zero_price_row_html_does_not_repeat_divine_unit(self):
        snap = CurrencySnapshot(
            league="TestLeague",
            reference="神圣石",
            rows=(
                CurrencyRow(
                    "测试通货",
                    0.0,
                    None,
                    (),
                    sell_value=5.0,
                    unit_label="神圣石",
                ),
            ),
            total_count=1,
            generated_at="2026-12-07 10:00",
            market="国服",
        )
        rendered = render_currency_html(snap)
        self.assertNotIn("暂无 神圣石", rendered)
        self.assertIn("暂无", rendered)

        item = UniqueItemPrice(
            name="Test Unique",
            text="Test Unique",
            chinese_name="测试传奇",
            traditional_name="測試傳奇",
            base_type="Belt",
            current_price=None,
            current_quantity=0,
            icon_url=None,
            implicit_mods=(),
            explicit_mods=(),
            price_history=(),
            poe2db_url=None,
        )
        reply = format_unique_item_price_reply(item)
        self.assertNotIn("暂无 神圣石", reply)
        self.assertIn("暂无", reply)

    def test_pob_xml_security_and_compat(self):
        # Reject DOCTYPE / ENTITY
        doctype_xml = '<!DOCTYPE foo [<!ENTITY xxe "bad">]><PathOfBuilding2><Items/></PathOfBuilding2>'
        self.assertIsNone(parse_pob_unique_items(_pob_code(doctype_xml)))

        # Flat <Items><Slot .../></Items> + Rarity: Relic + single ItemSet mismatch fallback
        flat_xml = """<PathOfBuilding2><Items>
          <Slot name="Belt" itemId="1" />
          <Item id="1">Item Class: Belts
Rarity: RELIC
Headhunter
Heavy Belt</Item>
        </Items></PathOfBuilding2>"""
        items = parse_pob_unique_items(_pob_code(flat_xml))
        self.assertEqual([(i.name, i.is_jewel) for i in items or []], [("Headhunter", False)])

        mismatch_set_xml = """<PathOfBuilding2><Items activeItemSet="99">
          <ItemSet id="1"><Slot name="Belt" itemId="1" /></ItemSet>
          <Item id="1">Item Class: Belts
Rarity: UNIQUE
Mageblood
Heavy Belt</Item>
        </Items></PathOfBuilding2>"""
        items2 = parse_pob_unique_items(_pob_code(mismatch_set_xml))
        self.assertEqual([(i.name, i.is_jewel) for i in items2 or []], [("Mageblood", False)])

    def test_poe_ninja_urls_handle_trailing_slash_dedup_and_traversal(self):
        url_with_slash = "https://poe.ninja/poe2/builds/forbiddenrites/character/acct/Hero/"
        self.assertTrue(is_public_character_profile_url(url_with_slash, "Forbidden Rites"))

        parsed = classify_analysis_input(url_with_slash)
        self.assertEqual(parsed.kind, "poe_ninja")
        self.assertFalse(parsed.value.endswith("/"))

        with self.assertRaises(ValueError):
            classify_analysis_input(
                "https://poe.ninja/poe2/builds/forbiddenrites/character/%2e%2e/Hero"
            )

        deduped = character_profile_url_from_results(
            "Hero",
            "Forbidden Rites",
            [
                {
                    "text": "Hero",
                    "href": "https://poe.ninja/poe2/builds/forbiddenrites/character/acct/Hero?i=0",
                },
                {
                    "text": "Hero",
                    "href": "https://poe.ninja/poe2/builds/forbiddenrites/character/acct/Hero?i=1",
                },
            ],
        )
        self.assertEqual(
            deduped,
            "https://poe.ninja/poe2/builds/forbiddenrites/character/acct/Hero?i=0",
        )

    def test_pob_share_raw_decode_redirect_guard_and_timeout(self):
        text = (
            'Imported:\n{"items":[{"name":"Belt","raw_text":"dup","full_text":"dup"}]}\n'
            "Done importing."
        )
        compacted = compact_import_pob_result(text)
        self.assertNotIn("raw_text", compacted)
        self.assertIn("Done importing.", compacted)

        handler = _AllowedPobShareRedirects()
        req = Request("https://poe2db.tw/pob/api/gen", method="POST")
        with self.assertRaises(PobShareError):
            handler.redirect_request(req, None, 302, "Found", {}, "https://evil.example/x")

        class SlowTool:
            async def call(self, _ctx, **_kwargs):
                await asyncio.sleep(5)

        async def fake_wait_for(coro, timeout):
            coro.close()
            raise asyncio.TimeoutError()

        with patch("astrbot_plugin_poe2db.pob_share.asyncio.wait_for", side_effect=fake_wait_for):
            with self.assertRaisesRegex(PobShareError, "超时"):
                asyncio.run(fetch_pob_code_from_tool(SlowTool(), object(), "acct", "hero", 5))
            code = base64.b64encode(b"PathOfBuilding PoE2 data " * 8).decode("ascii")
            with self.assertRaisesRegex(PobShareError, "超时"):
                asyncio.run(import_pob_from_tool(SlowTool(), object(), code, 5))

    def test_poe_ninja_card_case_insensitive_percent_encoding_and_traversal_block(self):
        profile = (
            "https://poe.ninja/poe2/builds/forbiddenrites/character/"
            "acct/%E4%B9%9D%E7%90%83"
        )
        final_lower = (
            "https://poe.ninja/poe2/builds/forbiddenrites/character/"
            "acct/%e4%b9%9d%e7%90%83/card/12345.png"
        )

        class FakeResp:
            def __init__(self, url: str):
                self.url = url
                self.status = 200
                self.headers = {"Content-Type": "image/png"}

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def geturl(self):
                return self.url

        class FakeOpener:
            def __init__(self, url: str):
                self.url = url

            def open(self, _req, timeout):
                return FakeResp(self.url)

        with patch(
            "astrbot_plugin_poe2db.poe_ninja_card.build_opener",
            return_value=FakeOpener(final_lower),
        ):
            self.assertEqual(
                asyncio.run(PoeNinjaCardResolver().resolve(profile)), final_lower
            )

        traversal = (
            "https://poe.ninja/poe2/builds/forbiddenrites/character/"
            "acct/%E4%B9%9D%E7%90%83/card/..%2fsecret.png"
        )
        with patch(
            "astrbot_plugin_poe2db.poe_ninja_card.build_opener",
            return_value=FakeOpener(traversal),
        ):
            self.assertIsNone(asyncio.run(PoeNinjaCardResolver().resolve(profile)))

    def test_price_image_store_pin_protects_inflight_broadcast_then_prunes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "render.png"
            src.write_bytes(b"\x89PNG\r\n\x1a\nv1")
            store = PriceImageStore(root / "data")
            first = Path(store.save_replacement("international", src, "t1"))

            with store.pin(first):
                src.write_bytes(b"\x89PNG\r\n\x1a\nv2")
                second = Path(store.save_replacement("international", src, "t2"))
                self.assertTrue(first.is_file(), "pinned file must survive replacement")
                self.assertTrue(second.is_file())

            # Once unpinned, obsolete image is pruned automatically
            self.assertFalse(first.exists())
            self.assertTrue(second.is_file())

    def test_price_notifications_accepts_non_numeric_platform_group_ids(self):
        known = {
            "telegram:GroupMessage:-1001234567890",
            "lark:GroupMessage:oc_abc123",
            "wecom:GroupMessage:room42@chatroom",
        }
        selected = select_notification_targets(
            "whitelist",
            "-1001234567890\noc_abc123",
            known,
        )
        self.assertEqual(
            selected,
            [
                "lark:GroupMessage:oc_abc123",
                "telegram:GroupMessage:-1001234567890",
            ],
        )
        blacklisted = select_notification_targets("blacklist", "oc_abc123", known)
        self.assertEqual(
            blacklisted,
            [
                "telegram:GroupMessage:-1001234567890",
                "wecom:GroupMessage:room42@chatroom",
            ],
        )

    def test_price_schedule_accepts_single_digit_hour_and_fullwidth_colon(self):
        slots = parse_daily_refresh_times("8：30, 9:05, 18：00")
        self.assertEqual(slots, (time(8, 30), time(9, 5), time(18, 0)))

    def test_launch_duration_never_shows_zero_seconds_for_positive_remaining(self):
        self.assertEqual(_format_duration(timedelta(milliseconds=400)), "1 秒")

    def test_analysis_tools_unwraps_multiple_layers(self):
        inner = SimpleNamespace(name="poe2_analyze", mcp_server_name="poe2-mcp", active=True)
        mid = SimpleNamespace(name="poe2_analyze", _wrapped=inner, active=True)
        outer = SimpleNamespace(name="poe2_analyze", _wrapped=mid, active=True)

        class FakeToolSet:
            def __init__(self, tools=()):
                self.tools = list(tools)

            def add_tool(self, tool):
                self.tools.append(tool)

        mgr = SimpleNamespace(get_full_tool_set=lambda: FakeToolSet([outer]))
        filtered = filter_mcp_tool_set(mgr, "poe2-mcp")
        self.assertEqual(len(filtered.tools), 1)

    def test_config_schema_launch_fields_are_string_type(self):
        schema_path = Path(__file__).resolve().parents[1] / "_conf_schema.json"
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        for key in ("poe2_launch_date", "poe2_launch_time", "poe2_launch_source_url"):
            self.assertEqual(schema[key]["type"], "string")

    def test_commands_cheatsheet_asset_is_valid_png(self):
        asset = Path(__file__).resolve().parents[1] / "assets" / "commands_cheatsheet.png"
        self.assertTrue(asset.is_file())
        header = asset.read_bytes()[:8]
        self.assertEqual(header, b"\x89PNG\r\n\x1a\n")

    def test_official_update_store_empty_baseline_and_cross_category_dedup(self):
        # Allow testing OfficialUpdateStore even when bs4 is absent in local Python
        fake_bs4 = ModuleType("bs4")
        fake_bs4.BeautifulSoup = object
        patched = {} if "bs4" in sys.modules else {"bs4": fake_bs4}
        with patch.dict(sys.modules, patched):
            mod = importlib.import_module("astrbot_plugin_poe2db.official_updates")
            OfficialUpdate = mod.OfficialUpdate
            OfficialUpdateStore = mod.OfficialUpdateStore
            format_notice = mod.format_official_update_notice

            with tempfile.TemporaryDirectory() as tmp:
                store = OfficialUpdateStore(tmp)
                # Empty initial scan must NOT mark initialized=True
                self.assertEqual(store.observe([]), [])
                self.assertFalse(store.initialized)

                base = OfficialUpdate(
                    "announcements:1001",
                    "0.7.0 Announcement",
                    "https://www.pathofexile.com/forum/view-thread/1001",
                    "announcements",
                )
                self.assertEqual(store.observe([base]), [])
                self.assertTrue(store.initialized)

                # Same thread_id 1001 under patch_notes must NOT re-trigger
                cross_dup = OfficialUpdate(
                    "patch_notes:1001",
                    "0.7.0 Announcement",
                    "https://www.pathofexile.com/forum/view-thread/1001",
                    "patch_notes",
                )
                self.assertEqual(store.observe([cross_dup]), [])

            # Notice length cap
            huge = [
                OfficialUpdate(
                    f"announcements:{i}",
                    f"Update Title Number {i} " + "X" * 80,
                    f"https://www.pathofexile.com/forum/view-thread/{i}",
                    "announcements",
                )
                for i in range(60)
            ]
            notice = format_notice(huge)
            self.assertLessEqual(len(notice), 3600)
            self.assertIn("另有", notice)


class AsyncBrowserCancellationTests(unittest.IsolatedAsyncioTestCase):
    async def test_get_browser_stops_playwright_on_cancelled_error(self):
        resolver = PoeNinjaBuildsResolver()
        playwright = Mock()
        playwright.chromium.launch = AsyncMock(side_effect=asyncio.CancelledError())
        playwright.stop = AsyncMock()
        startup = Mock()
        startup.start = AsyncMock(return_value=playwright)

        fake_pw = ModuleType("playwright")
        fake_pw.__path__ = []
        fake_async = ModuleType("playwright.async_api")
        fake_async.async_playwright = Mock(return_value=startup)

        with patch.dict(
            sys.modules,
            {"playwright": fake_pw, "playwright.async_api": fake_async},
        ):
            with self.assertRaises(asyncio.CancelledError):
                await resolver._get_browser()

        playwright.stop.assert_awaited_once()
        self.assertIsNone(resolver._playwright)


if __name__ == "__main__":
    unittest.main()
