"""Post-OCR application plan and its canonical executor."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from backend.ai.document_analysis.application import ApplyAction, plan_application
from backend.application import post_ocr_apply_service as apply_module
from backend.application.post_ocr_apply_service import ApplyPolicy, PostOcrApplyService
from backend.core.settings.registry import REGISTRY


def _analysis(**overrides):
    base = {
        "document_type": "dkp",
        "analysis_mode": "llm",
        "review_state": "auto",
        "overall_confidence": 0.92,
        "routing": {"review_state": "auto"},
        "number": "2182-НШИ",
        "amounts": [{"kind": "price", "amount": "3500000"}],
        "properties": [{"cadastral_number": "78:07:0003009:0871"}],
    }
    base.update(overrides)
    return base


def test_apply_settings_declared_in_registry() -> None:
    for key in (
        "ai.post_ocr.apply.mode",
        "ai.post_ocr.apply.min_confidence",
        "ai.post_ocr.apply.attach_min_score",
    ):
        assert key in REGISTRY, f"{key} missing from the settings registry"


def test_mode_off_skips() -> None:
    decision = plan_application(_analysis(), None, mode="off")
    assert decision.action is ApplyAction.SKIP
    assert decision.writes is False


def test_dry_run_plans_without_writes() -> None:
    decision = plan_application(_analysis(), None, mode="dry_run")
    assert decision.action is ApplyAction.CREATE_DEAL
    assert decision.writes is False


def test_auto_analysis_creates_a_deal() -> None:
    decision = plan_application(
        _analysis(),
        {"decision": "create_new_deal", "score": 0},
        property_id="p-1",
        transaction_price=3_500_000,
    )
    assert decision.action is ApplyAction.CREATE_DEAL
    assert decision.writes is True
    assert decision.reasons == ("no_match",)


def test_high_score_attaches_to_the_matched_deal() -> None:
    decision = plan_application(
        _analysis(),
        {"decision": "auto_attach", "score": 97.5, "matched_deal_id": "d-1"},
    )
    assert decision.action is ApplyAction.ATTACH_TO_DEAL
    assert decision.deal_id == "d-1"
    assert decision.writes is True


def test_low_attach_score_goes_to_review() -> None:
    decision = plan_application(
        _analysis(),
        {"decision": "auto_attach", "score": 80.0, "matched_deal_id": "d-1"},
    )
    assert decision.action is ApplyAction.REVIEW
    assert decision.writes is False


@pytest.mark.parametrize("missing", ["property", "price"])
def test_create_without_property_or_price_goes_to_review(missing) -> None:
    kwargs = {"property_id": "p-1", "transaction_price": 3_500_000}
    kwargs["property_id" if missing == "property" else "transaction_price"] = None
    decision = plan_application(_analysis(), None, **kwargs)
    assert decision.action is ApplyAction.REVIEW
    assert decision.writes is False
    assert decision.reasons == (f"{missing}_unresolved",)


@pytest.mark.parametrize(
    "analysis",
    [
        _analysis(review_state="manual"),
        _analysis(overall_confidence=0.5),
        _analysis(document_type="other"),
        _analysis(analysis_mode="ocr_only"),
    ],
)
def test_gates_send_the_document_to_review(analysis) -> None:
    decision = plan_application(analysis, None)
    assert decision.action is ApplyAction.REVIEW
    assert decision.writes is False


class _FakeResult:
    def __init__(self, row=None) -> None:
        self._row = row

    def mappings(self):
        return self

    def first(self):
        return self._row

    def all(self):
        return []


class _FakeSession:
    def __init__(self, state_row=None) -> None:
        self._state = state_row
        self.statements: list[str] = []
        self.rollback = AsyncMock()

    async def execute(self, statement, params=None):
        sql = str(statement)
        self.statements.append(sql)
        if "FROM accounting.document_intake i" in sql:
            return _FakeResult(self._state)
        return _FakeResult(None)


class _StubDealService:
    calls: list[dict] = []
    fail = False

    def __init__(self, repo, uow) -> None:
        pass

    async def create_deal(self, ctx, *, deal_number, transaction_price, property_id):
        if type(self).fail:
            raise RuntimeError("boom")
        type(self).calls.append(
            {
                "deal_number": deal_number,
                "transaction_price": str(transaction_price),
                "property_id": str(property_id),
            }
        )
        return SimpleNamespace(id="11111111-1111-4111-8111-111111111111", deal_number=deal_number)


class _StubDocumentService:
    promoted: list[dict] = []

    def __init__(self, session) -> None:
        pass

    async def promote_to_deal(self, *, tenant_id, user_id, document_id, deal_id):
        type(self).promoted.append(
            {"document_id": str(document_id), "deal_id": str(deal_id)}
        )
        return {"deal_id": str(deal_id)}


@pytest.fixture()
def canonical(monkeypatch):
    _StubDealService.calls = []
    _StubDealService.fail = False
    _StubDocumentService.promoted = []
    bridged: list[dict] = []

    async def fake_bridge(session, **kwargs):
        bridged.append(kwargs)
        return "22222222-2222-4222-8222-222222222222"

    monkeypatch.setattr(apply_module, "ensure_canonical_document", fake_bridge)
    monkeypatch.setattr(apply_module, "DealService", _StubDealService)
    monkeypatch.setattr(apply_module, "DocumentService", _StubDocumentService)
    return bridged


TENANT = "33333333-3333-4333-8333-333333333333"
USER = "44444444-4444-4444-8444-444444444444"


@pytest.mark.asyncio
async def test_executor_creates_a_canonical_deal(canonical) -> None:
    session = _FakeSession()
    result = await PostOcrApplyService(session).apply(
        document_id="doc-1",
        tenant_id=TENANT,
        user_id=USER,
        analysis=_analysis(),
        resolution={"decision": "create_new_deal", "score": 0},
        policy=ApplyPolicy(auto_create=True),
        property_id="55555555-5555-4555-8555-555555555555",
        transaction_price=3_500_000,
    )
    assert result["applied"] is True
    assert result["status"] == "created"
    assert result["deal_id"] == "11111111-1111-4111-8111-111111111111"
    assert result["deal_number"] == "2182-НШИ"
    assert _StubDealService.calls[0]["transaction_price"] == "3500000"
    assert _StubDocumentService.promoted[0]["document_id"] == "22222222-2222-4222-8222-222222222222"
    assert canonical[0]["tenant_id"] == TENANT
    assert any("deal_timeline_events" in s for s in session.statements)


@pytest.mark.asyncio
async def test_executor_attaches_to_the_matched_deal(canonical) -> None:
    session = _FakeSession()
    deal = "66666666-6666-4666-8666-666666666666"
    result = await PostOcrApplyService(session).apply(
        document_id="doc-2",
        tenant_id=TENANT,
        user_id=USER,
        analysis=_analysis(),
        resolution={"decision": "auto_attach", "score": 98.0, "matched_deal_id": deal},
        policy=ApplyPolicy(auto_attach=True),
    )
    assert result["applied"] is True
    assert result["status"] == "attached"
    assert _StubDocumentService.promoted == [
        {"document_id": "22222222-2222-4222-8222-222222222222", "deal_id": deal}
    ]
    assert _StubDealService.calls == []


@pytest.mark.asyncio
async def test_property_extract_attaches_document_to_the_chosen_deal(canonical, monkeypatch) -> None:
    class _Session(_FakeSession):
        async def execute(self, statement, params=None):
            if "SELECT deal_number, deal_stage" in str(statement):
                self.statements.append(str(statement))
                return _FakeResult({"deal_number": "D-1", "deal_stage": "INITIATION"})
            return await super().execute(statement, params)

    session = _Session()
    deal = "66666666-6666-4666-8666-666666666666"
    monkeypatch.setattr(
        PostOcrApplyService,
        "_property_from_analysis",
        AsyncMock(return_value="55555555-5555-4555-8555-555555555555"),
    )
    result = await PostOcrApplyService(session).apply(
        document_id="doc-egrn",
        tenant_id=TENANT,
        user_id=USER,
        analysis={
            "document_type": "egrn",
            "properties": [{"cadastral_number": "78:07:0003009:0871"}],
        },
        resolution={"decision": "auto_attach", "score": 100.0, "matched_deal_id": deal},
        policy=ApplyPolicy(mode="apply"),
    )
    assert result["status"] == "property_updated"
    assert result["deal_id"] == deal
    assert result["deal_number"] == "D-1"
    assert result["document_attached"] is True
    assert _StubDocumentService.promoted == [
        {"document_id": "22222222-2222-4222-8222-222222222222", "deal_id": deal}
    ]
    # Применение выписки пишется в журнал (таймлайн) сделки.
    assert any("deal_timeline_events" in s for s in session.statements)


@pytest.mark.asyncio
async def test_executor_skips_a_document_already_attached(canonical) -> None:
    session = _FakeSession(state_row={"deal_id": "77777777-7777-4777-8777-777777777777", "deal_number": "D-7"})
    result = await PostOcrApplyService(session).apply(
        document_id="doc-3",
        tenant_id=TENANT,
        user_id=USER,
        analysis=_analysis(),
        resolution=None,
        policy=ApplyPolicy(auto_create=True),
        property_id="55555555-5555-4555-8555-555555555555",
        transaction_price=100,
    )
    assert result["status"] == "already_applied"
    assert result["deal_id"] == "77777777-7777-4777-8777-777777777777"
    assert canonical == []


@pytest.mark.asyncio
async def test_executor_dry_run_writes_nothing(canonical) -> None:
    session = _FakeSession()
    result = await PostOcrApplyService(session).apply(
        document_id="doc-4",
        tenant_id=TENANT,
        user_id=USER,
        analysis=_analysis(),
        resolution=None,
        policy=ApplyPolicy(mode="dry_run"),
        property_id="55555555-5555-4555-8555-555555555555",
        transaction_price=100,
    )
    assert result["applied"] is False
    assert result["status"] == "dry_run"
    assert canonical == []


@pytest.mark.asyncio
async def test_executor_reports_a_failed_write(canonical) -> None:
    _StubDealService.fail = True
    session = _FakeSession()
    result = await PostOcrApplyService(session).apply(
        document_id="doc-5",
        tenant_id=TENANT,
        user_id=USER,
        analysis=_analysis(),
        resolution=None,
        policy=ApplyPolicy(auto_create=True),
        property_id="55555555-5555-4555-8555-555555555555",
        transaction_price=100,
    )
    assert result["applied"] is False
    assert result["status"] == "failed"
    assert "boom" in result["error"]
    session.rollback.assert_awaited()


@pytest.mark.asyncio
async def test_auto_create_disabled_returns_the_plan_without_writing(canonical) -> None:
    """With the flag off a recognised contract must not create a deal by itself."""
    _StubDealService.calls.clear()
    _StubDocumentService.promoted.clear()
    result = await PostOcrApplyService(_FakeSession()).apply(
        document_id="doc-auto-off",
        tenant_id=TENANT,
        user_id=USER,
        analysis=_analysis(),
        resolution={"decision": "create_new_deal", "score": 0},
        policy=ApplyPolicy(auto_create=False),
        property_id="55555555-5555-4555-8555-555555555555",
        transaction_price=3_500_000,
    )
    assert result["applied"] is False
    assert result["status"] == "review"
    assert result["plan"]["action"] == "review"
    assert result["proposed_action"] == "create_deal"
    assert "auto_create_disabled" in result["plan"]["reasons"]
    assert result["deal_id"] is None
    assert _StubDealService.calls == []
    assert _StubDocumentService.promoted == []


@pytest.mark.asyncio
async def test_auto_attach_disabled_returns_the_plan_without_writing(canonical) -> None:
    _StubDealService.calls.clear()
    _StubDocumentService.promoted.clear()
    deal = "66666666-6666-4666-8666-666666666666"
    result = await PostOcrApplyService(_FakeSession()).apply(
        document_id="doc-auto-attach-off",
        tenant_id=TENANT,
        user_id=USER,
        analysis=_analysis(),
        resolution={"decision": "auto_attach", "score": 99.0, "matched_deal_id": deal},
        policy=ApplyPolicy(auto_attach=False),
    )
    assert result["applied"] is False
    assert result["proposed_action"] == "attach_to_deal"
    assert "auto_attach_disabled" in result["plan"]["reasons"]
    assert _StubDocumentService.promoted == []


class TestPropertyTypeVocabulary:
    """Тип объекта из ДКП → код `app.properties.property_type`.

    «Нежилое помещение» содержит подстроку «жилое помещение»: подстрочное
    сопоставление записывало нежилой объект как квартиру (наш ДКП 2182-НШИ).
    """

    @pytest.mark.parametrize(
        ("prop", "expected"),
        [
            ({"property_type": "нежилое помещение", "purpose": "нежилое"}, "COMMERCIAL"),
            ({"property_type": "жилое помещение", "purpose": "жилое"}, "APARTMENT"),
            ({"property_type": "квартира"}, "APARTMENT"),
            ({"property_type": "апартаменты"}, "APARTMENT"),
            ({"property_type": "комната"}, "ROOM"),
            ({"property_type": "жилой дом"}, "HOUSE"),
            ({"property_type": "жилой дом с участком"}, "HOUSE"),
            ({"property_type": "земельный участок"}, "LAND"),
            ({"property_type": "машиноместо"}, "PARKING"),
            ({"property_type": "машино-место"}, "PARKING"),
            ({"property_type": "коммерческое помещение"}, "COMMERCIAL"),
            ({"property_type": "нежилое здание"}, "COMMERCIAL"),
            ({"property_type": "нежилое строение"}, "COMMERCIAL"),
            ({"property_type": "офис"}, "COMMERCIAL"),
            ({"property_type": "склад"}, "COMMERCIAL"),
            ({}, "UNKNOWN"),
            ({"property_type": "иное"}, "UNKNOWN"),
        ],
    )
    def test_type_is_mapped_by_words(self, prop, expected):
        assert apply_module._property_type(prop) == expected

    def test_yo_is_normalised(self):
        assert apply_module._property_type({"property_type": "НЕЖИЛОЕ ПоМеЩеНиЕ"}) == "COMMERCIAL"


class TestPropertyExtract:
    """Выписка ЕГРН уточняет карточку объекта, а не создаёт сделку."""

    def test_egrn_is_a_property_extract(self):
        assert apply_module._is_property_extract({"document_type": "egrn"}) is True
        assert apply_module._is_property_extract(
            {"document_type": "unknown", "routing": {"intent": "update_property"}}
        ) is True

    def test_contract_and_act_are_not(self):
        assert apply_module._is_property_extract({"document_type": "dkp"}) is False
        assert apply_module._is_property_extract({"document_type": "act"}) is False

    def test_rightsholder_is_taken_from_the_extract_zone(self):
        # В выписке рядом стоят «Получатель выписки» и «представитель
        # правообладателя» — они не собственники.
        text = (
            "Получатель выписки: САНКТ-ПЕТЕРБУРГСКОЕ ГОСУДАРСТВЕННОЕ КАЗЕННОЕ УЧРЕЖДЕНИЕ "
            "\"ИМУЩЕСТВО САНКТ-ПЕТЕРБУРГА\" (представитель правообладателя). "
            "Правообладатель: от имени заявителя Шульгиной Ирины Юрьевны"
        )
        owners = apply_module._rightsholders(
            text,
            [
                "Шульгина Ирина Юрьевна",
                "САНКТ-ПЕТЕРБУРГСКОЕ ГОСУДАРСТВЕННОЕ КАЗЕННОЕ УЧРЕЖДЕНИЕ \"ИМУЩЕСТВО САНКТ-ПЕТЕРБУРГА\"",
            ],
        )
        assert owners == ["Шульгина Ирина Юрьевна"]

    def test_no_rightsholder_section_yields_nothing(self):
        assert apply_module._rightsholders("Договор купли-продажи", ["Шульгина Ирина Юрьевна"]) == []

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [("1/2", (1, 2)), ("", (None, None)), ("0/2", (None, None)), ("мусор", (None, None))],
    )
    def test_share_is_parsed(self, raw, expected):
        assert apply_module._parse_share(raw) == expected

    def test_addresses_compare_without_punctuation(self):
        assert apply_module._address_key("д. 18, корп. 3, литера. В") == apply_module._address_key(
            "Д. 18 корп 3 ЛИТЕРА В"
        )


@pytest.mark.asyncio
async def test_signed_document_promotes_existing_draft_deal():
    class _Res:
        def __init__(self, row):
            self._row = row

        def mappings(self):
            return self

        def first(self):
            return self._row

    class _Session:
        def __init__(self):
            self.statements: list[str] = []

        async def execute(self, stmt, params=None):
            sql = str(stmt)
            self.statements.append(sql)
            if "SELECT deal_id" in sql:
                return _Res({"deal_id": "d1", "deal_number": "2182-НШИ", "deal_stage": "DRAFT"})
            if "UPDATE app.deals" in sql:
                assert params["deal_id"] == "d1"
                return _Res({"deal_stage": "INITIATION"})
            raise AssertionError(sql)

    session = _Session()
    deal_id, number, stage = await apply_module.PostOcrApplyService(session)._create_deal(
        tenant_id="t1",
        user_id="u1",
        property_id="p1",
        price=Decimal("18178000"),
        deal_number="2182-НШИ",
        draft=False,
    )
    assert (deal_id, number, stage) == ("d1", "2182-НШИ", "INITIATION")
    assert any("deal_stage = 'INITIATION'" in s for s in session.statements)


@pytest.mark.asyncio
async def test_unsigned_draft_deal_keeps_draft_stage():
    class _Res:
        def __init__(self, row):
            self._row = row

        def mappings(self):
            return self

        def first(self):
            return self._row

    class _Session:
        async def execute(self, stmt, params=None):
            return _Res({"deal_id": "d1", "deal_number": "2182-НШИ", "deal_stage": "DRAFT"})

    deal_id, number, stage = await apply_module.PostOcrApplyService(_Session())._create_deal(
        tenant_id="t1",
        user_id="u1",
        property_id="p1",
        price=Decimal("18178000"),
        deal_number="2182-НШИ",
        draft=True,
    )
    assert (deal_id, number, stage) == ("d1", "2182-НШИ", "DRAFT")
