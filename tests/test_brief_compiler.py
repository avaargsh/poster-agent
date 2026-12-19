import asyncio
from decimal import Decimal

import httpx
import pytest

from app import brief_compiler
from app.brief_compiler import BriefCompilerError, BriefRequest, compile_brief


def compile_demo(brief: str):
    return asyncio.run(compile_brief(BriefRequest(brief=brief, compiler="demo")))


def test_explicit_prices_and_text_fields():
    draft = compile_demo(
        "主标题：双十一限时优惠，活动价199元，原价399元，"
        "副标题：智能声波清洁，风格：蓝色科技风，CTA：立即预定"
    )
    assert draft.fields.title == "双十一限时优惠"
    assert str(draft.fields.price) == "199"
    assert str(draft.fields.original_price) == "399"
    assert draft.fields.cta == "立即预定"
    assert draft.missing_fields == []
    assert draft.requires_confirmation


def test_missing_price_must_not_be_invented():
    draft = compile_demo("主标题：双十一限时优惠，帮我制作一张科技风海报，优惠很多")
    assert draft.fields.price is None
    assert "price" in draft.missing_fields


def test_promo_numbers_not_misread_as_price():
    draft = compile_demo("主标题：双十一商品海报，买二送一，满300减50，无明确商品售价")
    assert draft.fields.price is None


def test_original_price_lower_than_price_warns():
    draft = compile_demo("主标题：新品开售，活动价199元，原价99元，风格：清爽简洁")
    assert any("原价低于活动价" in warning for warning in draft.warnings)


def test_qwen_without_key_fails_cleanly(monkeypatch):
    monkeypatch.delenv("DASHSCOPE_API_KEY", raising=False)
    monkeypatch.delenv("QWEN_CHAT_ENDPOINT", raising=False)
    with pytest.raises(BriefCompilerError, match="API_KEY"):
        asyncio.run(
            compile_brief(
                BriefRequest(brief="我要做一张双十一商品海报，活动价199元", compiler="qwen")
            )
        )


def test_qwen_json_object_schema_mock(monkeypatch):
    async def fake_qwen(brief):
        return {"title": "双十一限时优惠", "price": 888, "original_price": 666, "style": "科技蓝"}

    monkeypatch.setattr("app.brief_compiler._qwen_extract", fake_qwen)
    result = asyncio.run(
        compile_brief(
            BriefRequest(brief="制作活动海报，活动价199元，原价399元，蓝色科技风", compiler="qwen")
        )
    )
    # 价格以 Brief 原文明确字段为准，不信任模型自报。
    assert result.fields.price == 199
    assert result.fields.original_price == 399
    assert result.fields.style == "科技蓝"
    assert result.requires_confirmation


def test_qwen_429_does_not_retry_a_potentially_billable_request(monkeypatch):
    monkeypatch.setenv("DASHSCOPE_API_KEY", "test-only-placeholder")
    monkeypatch.setenv(
        "QWEN_CHAT_ENDPOINT",
        "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
    )
    calls = []
    original_client = httpx.AsyncClient

    def fake_client(**kwargs):
        def handler(request):
            calls.append(request)
            return httpx.Response(429, request=request, json={"error": "rate limited"})

        return original_client(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(brief_compiler.httpx, "AsyncClient", fake_client)
    with pytest.raises(BriefCompilerError):
        asyncio.run(brief_compiler._qwen_extract("主标题：双十一电动牙刷，活动价199元"))
    assert len(calls) == 1


@pytest.mark.parametrize(
    "brief",
    [
        "活动价1234567元",
        "活动价19.999元",
        "活动价1,999元",
        "活动价199元，售价299元",
        "原价格399元",
        "原售价399元",
    ],
)
def test_explicit_price_does_not_invent_sale_price(brief):
    assert brief_compiler._explicit_prices(brief)["price"] is None


@pytest.mark.parametrize(
    ("brief", "expected"),
    [
        ("活动价199元，原价399元", "199"),
        ("活动价199元，售价199.00元", "199"),
        ("活动价19.99元", "19.99"),
    ],
)
def test_explicit_price_preserves_unambiguous_sale_price(brief, expected):
    assert brief_compiler._explicit_prices(brief)["price"] == Decimal(expected)


def test_subtitle_is_not_title():
    assert "title" not in brief_compiler._demo_extract("副标题：清爽简洁")


def test_original_price_alias():
    assert brief_compiler._explicit_prices("原价格399元")["original_price"] == Decimal("399")


@pytest.mark.parametrize(
    ("brief", "field"),
    [
        ("活动价199元起", "price"),
        ("活动价199-299元", "price"),
        ("活动价199元至299元", "price"),
        ("活动价199～299元", "price"),
        ("活动价199元左右", "price"),
        ("原价399元起", "original_price"),
        ("活动价199元，售价199元起", "price"),
        ("活动价19万元", "price"),
        ("活动价199元 至299元", "price"),
    ],
)
def test_non_exact_price_requires_manual_confirmation(brief, field):
    assert brief_compiler._explicit_prices(brief)[field] is None


@pytest.mark.parametrize(
    "brief",
    ["活动价199元，限时优惠", "活动价199元，买二送一"],
)
def test_exact_price_with_promotion_text(brief):
    assert brief_compiler._explicit_prices(brief)["price"] == Decimal("199")


@pytest.mark.parametrize(
    ("brief", "field"),
    [
        ("活动价199元，售价19.999元", "price"),
        ("活动价199元，售价1234567元", "price"),
        ("活动价199元，售价1,999元", "price"),
        ("原价399元，划线价19.999元", "original_price"),
        ("售价19.999元，活动价199元", "price"),
    ],
)
def test_malformed_numeric_mention_blocks_other_exact_prices(brief, field):
    assert brief_compiler._explicit_prices(brief)[field] is None


@pytest.mark.parametrize(
    "brief",
    ["活动价199元，价格优惠", "活动价199元，原价19.999元"],
)
def test_unrelated_text_or_other_price_field_preserves_exact_price(brief):
    assert brief_compiler._explicit_prices(brief)["price"] == Decimal("199")
