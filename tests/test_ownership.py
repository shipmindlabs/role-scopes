"""Ownership checks under failure: the row a slice will not vouch for.

The objects are stand-ins carrying only the fields a slice narrows on, and the
slices are the shipped ones except where a disagreement has to be provoked,
which is declared in the test that needs it. Expected denials are written out
by hand rather than read back from the declaration under test.
"""

from __future__ import annotations

from typing import Any

import pytest
from django.core.exceptions import PermissionDenied as DjangoPermissionDenied

from role_scopes import (
    Actor,
    MissingObjectKey,
    MissingScopeKey,
    Permission,
    PermissionDenied,
    Rule,
    Scope,
    check_object,
    owns,
    require_object,
    scope_queryset,
)
from role_scopes import scopes as scopes_module


class Principal:
    def __init__(self, **attributes: Any) -> None:
        for key, value in attributes.items():
            setattr(self, key, value)


class Row:
    def __init__(self, **fields: Any) -> None:
        for key, value in fields.items():
            setattr(self, key, value)


class FakeQuerySet:
    def __init__(
        self, filters: dict[str, Any] | None = None, empty: bool = False
    ) -> None:
        self.filters = filters
        self.empty = empty

    def none(self) -> "FakeQuerySet":
        return FakeQuerySet(empty=True)

    def filter(self, **lookups: Any) -> "FakeQuerySet":
        return FakeQuerySet(filters=lookups)


def test_the_row_a_list_hides_is_the_row_a_detail_route_refuses() -> None:
    principal = Principal(courier_id=7)
    narrowed = scope_queryset(
        FakeQuerySet(), Actor.COURIER, Permission.SHIPMENT_VIEW, principal
    )
    assert narrowed.filters == {"courier_id": 7}
    assert owns(Actor.COURIER, Permission.SHIPMENT_VIEW, Row(courier_id=7), principal)
    assert not owns(
        Actor.COURIER, Permission.SHIPMENT_VIEW, Row(courier_id=12), principal
    )


def test_an_allowed_decision_names_the_actor_and_the_action() -> None:
    decision = check_object(
        Actor.COURIER,
        Permission.SHIPMENT_DELIVER,
        Row(courier_id=7),
        Principal(courier_id=7),
    )
    assert decision.allowed
    assert bool(decision) is True
    assert decision.denial is None
    assert decision.actor == "courier"
    assert decision.action == "shipment.deliver"


def test_a_row_outside_the_slice_carries_the_ownership_rule() -> None:
    decision = check_object(
        "courier", "shipment.deliver", Row(courier_id=12), Principal(courier_id=7)
    )
    denial = decision.denial
    assert denial is not None
    assert denial.rule is Rule.OBJECT_OWNED
    reason = "this shipment is outside shipment.own_assignment"
    assert denial.reason == reason
    assert denial.as_dict() == {
        "actor": "courier",
        "action": "shipment.deliver",
        "rule": "object.owned",
        "reason": reason,
    }
    assert str(denial) == f"courier may not shipment.deliver: {reason} [object.owned]"


def test_the_capability_is_answered_before_the_row_is_read() -> None:
    decision = check_object("courier", "order.refund", Row(), None)
    assert decision.denial is not None
    assert decision.denial.rule is Rule.PERMISSION_GRANTED


def test_an_unknown_actor_is_a_denial_rather_than_an_error() -> None:
    decision = check_object("intern", Permission.ORDER_VIEW, Row(store_id=3))
    assert decision.denial is not None
    assert decision.denial.rule is Rule.ACTOR_KNOWN


def test_an_unknown_action_is_a_denial_rather_than_an_error() -> None:
    decision = check_object(Actor.SUPPORT, "order.teleport", Row())
    assert decision.denial is not None
    assert decision.denial.rule is Rule.ACTION_KNOWN


def test_an_actor_reaching_everything_never_reads_the_row() -> None:
    assert owns(Actor.SUPPORT, Permission.ORDER_VIEW, Row(), None)
    assert owns(Actor.SUPPORT, Permission.ORDER_VIEW, None, None)


def test_a_resource_with_no_slice_reaches_no_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(scopes_module, "ACTOR_SCOPES", {Actor.WAREHOUSE: {}})
    decision = check_object(
        Actor.WAREHOUSE, Permission.ORDER_VIEW, Row(store_id=3), Principal(store_id=3)
    )
    assert decision.denial is not None
    assert decision.denial.rule is Rule.OBJECT_OWNED
    assert decision.denial.reason == "no order slice is declared for warehouse"


def test_an_explicit_nothing_slice_reads_the_same_way(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        scopes_module, "ACTOR_SCOPES", {Actor.WAREHOUSE: {"order": Scope.NOTHING}}
    )
    assert not owns(
        Actor.WAREHOUSE, Permission.ORDER_VIEW, Row(store_id=3), Principal(store_id=3)
    )


def test_a_relation_is_followed_on_the_object() -> None:
    principal = Principal(courier_id=7)
    assert owns(
        Actor.COURIER, Permission.ORDER_VIEW, Row(shipment=Row(courier_id=7)), principal
    )
    assert not owns(
        Actor.COURIER,
        Permission.ORDER_VIEW,
        Row(shipment=Row(courier_id=12)),
        principal,
    )


def test_a_mapping_is_traversed_the_way_an_object_is() -> None:
    principal = Principal(courier_id=7)
    assert owns(
        Actor.COURIER, Permission.ORDER_VIEW, {"shipment": {"courier_id": 7}}, principal
    )
    assert owns(
        Actor.COURIER,
        Permission.ORDER_VIEW,
        {"shipment": Row(courier_id=7)},
        principal,
    )
    assert owns(
        Actor.COURIER,
        Permission.ORDER_VIEW,
        Row(shipment={"courier_id": 7}),
        principal,
    )


def test_a_mapping_missing_the_key_raises() -> None:
    with pytest.raises(MissingObjectKey):
        check_object(
            Actor.COURIER,
            Permission.SHIPMENT_DELIVER,
            {"shipment_id": 1},
            Principal(courier_id=7),
        )


def test_a_row_missing_the_field_the_slice_narrows_on_raises() -> None:
    with pytest.raises(MissingObjectKey) as raised:
        check_object(
            Actor.COURIER, Permission.SHIPMENT_DELIVER, Row(), Principal(courier_id=7)
        )
    assert isinstance(raised.value, LookupError)
    assert "'shipment.own_assignment'" in str(raised.value)
    assert "'courier_id'" in str(raised.value)
    assert "on the shipment" in str(raised.value)


def test_a_missing_relation_is_named_by_the_whole_path() -> None:
    with pytest.raises(MissingObjectKey) as raised:
        check_object(
            Actor.COURIER, Permission.ORDER_VIEW, Row(), Principal(courier_id=7)
        )
    assert "'shipment__courier_id'" in str(raised.value)
    assert "on the order" in str(raised.value)


def test_a_field_set_to_none_is_outside_the_slice_rather_than_absent() -> None:
    decision = check_object(
        Actor.COURIER,
        Permission.SHIPMENT_DELIVER,
        Row(courier_id=None),
        Principal(courier_id=7),
    )
    assert decision.denial is not None
    assert decision.denial.rule is Rule.OBJECT_OWNED


def test_a_relation_that_is_not_set_is_outside_the_slice() -> None:
    assert not owns(
        Actor.COURIER, Permission.ORDER_VIEW, Row(shipment=None), Principal(courier_id=7)
    )


def test_a_falsy_value_is_compared_rather_than_dismissed() -> None:
    assert owns(
        Actor.COURIER,
        Permission.SHIPMENT_DELIVER,
        Row(courier_id=0),
        Principal(courier_id=0),
    )
    assert not owns(
        Actor.COURIER,
        Permission.SHIPMENT_DELIVER,
        Row(courier_id=0),
        Principal(courier_id=7),
    )


def test_a_principal_may_be_a_mapping_here_too() -> None:
    assert owns(Actor.WAREHOUSE, Permission.ORDER_VIEW, Row(store_id=3), {"store_id": 3})


def test_a_principal_missing_the_scope_key_raises_before_the_row_is_judged() -> None:
    with pytest.raises(MissingScopeKey):
        check_object(
            Actor.WAREHOUSE, Permission.ORDER_VIEW, Row(store_id=3), Principal()
        )
    with pytest.raises(MissingScopeKey):
        check_object(Actor.WAREHOUSE, Permission.ORDER_VIEW, Row(store_id=3))


def test_every_lookup_of_a_slice_has_to_agree(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        scopes_module,
        "ACTOR_SCOPES",
        {
            Actor.WAREHOUSE: {
                "inventory": Scope.owned(
                    "inventory.own_shelf",
                    store_id="store_id",
                    sku_family="sku_family",
                )
            }
        },
    )
    principal = Principal(store_id=3, sku_family="ambient")
    assert owns(
        Actor.WAREHOUSE,
        Permission.INVENTORY_VIEW,
        Row(store_id=3, sku_family="ambient"),
        principal,
    )
    assert not owns(
        Actor.WAREHOUSE,
        Permission.INVENTORY_VIEW,
        Row(store_id=3, sku_family="frozen"),
        principal,
    )
    assert not owns(
        Actor.WAREHOUSE,
        Permission.INVENTORY_VIEW,
        Row(store_id=9, sku_family="ambient"),
        principal,
    )


def test_require_object_raises_the_denial_a_view_can_render() -> None:
    principal = Principal(courier_id=7)
    with pytest.raises(PermissionDenied) as raised:
        require_object(
            Actor.COURIER, Permission.SHIPMENT_DELIVER, Row(courier_id=12), principal
        )
    denial = check_object(
        Actor.COURIER, Permission.SHIPMENT_DELIVER, Row(courier_id=12), principal
    ).denial
    assert isinstance(raised.value, DjangoPermissionDenied)
    assert raised.value.denial == denial
    assert str(raised.value) == str(denial)


def test_require_object_is_silent_on_a_row_inside_the_slice() -> None:
    assert (
        require_object(
            Actor.COURIER,
            Permission.SHIPMENT_DELIVER,
            Row(courier_id=7),
            Principal(courier_id=7),
        )
        is None
    )
