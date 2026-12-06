"""Slice resolution under failure: what a declared scope refuses to answer.

Nothing here touches a database. The queryset is a stand-in recording the
lookups it was narrowed by, so the filter a view would run is observed without
migrations. Resolved filters are written out by hand rather than read back from
the declaration under test, and a slice the package does not ship is declared
in the test that needs it.
"""

from __future__ import annotations

from typing import Any

import pytest

from role_scopes import (
    ACTOR_SCOPES,
    RESOURCES,
    Actor,
    MissingScopeKey,
    Permission,
    Scope,
    ScopeDeclarationError,
    ScopeKind,
    resource_of,
    scope_for,
    scope_queryset,
)
from role_scopes import scopes as scopes_module
from role_scopes.scopes import MEMBERSHIP_LOOKUP, QUERY_LOOKUPS, split_lookup


class Principal:
    def __init__(self, **attributes: Any) -> None:
        for key, value in attributes.items():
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


def test_the_resources_are_the_halves_of_the_declared_permission_names() -> None:
    assert RESOURCES == frozenset(
        {
            "order",
            "shipment",
            "inventory",
            "receiving",
            "return",
            "ticket",
            "report",
            "user",
        }
    )


@pytest.mark.parametrize(
    ("permission", "resource"),
    [
        ("order.view", "order"),
        (Permission.SHIPMENT_DELIVER, "shipment"),
        (Permission.RETURN_APPROVE, "return"),
        ("user.manage", "user"),
        ("report.view", "report"),
    ],
)
def test_the_resource_is_read_off_the_permission_name(
    permission: Permission | str, resource: str
) -> None:
    assert resource_of(permission) == resource


def test_an_action_the_matrix_does_not_declare_has_no_resource() -> None:
    with pytest.raises(ValueError):
        resource_of("order.teleport")


@pytest.mark.parametrize(
    ("lookup", "split"),
    [
        ("store_id", ("store_id", None)),
        ("store_id__in", ("store_id", "in")),
        ("order__store_id__in", ("order__store_id", "in")),
        ("shipment__courier_id", ("shipment__courier_id", None)),
        ("store_id__exact", ("store_id", "exact")),
        ("name__icontains", ("name", "icontains")),
        ("in", ("in", None)),
    ],
)
def test_a_lookup_splits_into_a_field_path_and_a_trailing_lookup(
    lookup: str, split: tuple[str, str | None]
) -> None:
    assert split_lookup(lookup) == split


def test_membership_is_one_of_the_lookups_django_reads() -> None:
    assert MEMBERSHIP_LOOKUP in QUERY_LOOKUPS


@pytest.mark.parametrize("lookup", sorted(QUERY_LOOKUPS - {MEMBERSHIP_LOOKUP}))
def test_membership_is_the_only_lookup_a_slice_may_end_with(lookup: str) -> None:
    with pytest.raises(ScopeDeclarationError) as raised:
        Scope.owned("order.own_stores", **{f"store_id__{lookup}": "store_ids"})
    assert lookup in str(raised.value)


def test_the_two_fixed_slices_narrow_on_nothing() -> None:
    assert Scope.EVERYTHING.kind is ScopeKind.EVERYTHING
    assert Scope.NOTHING.kind is ScopeKind.NOTHING
    assert Scope.EVERYTHING.lookups == ()
    assert Scope.NOTHING.lookups == ()
    assert str(Scope.EVERYTHING) == "everything"
    assert str(Scope.NOTHING) == "nothing"


def test_a_slice_reads_as_its_label() -> None:
    assert str(Scope.owned("order.own_store", store_id="store_id")) == "order.own_store"


def test_a_slice_cannot_be_edited_after_it_is_declared() -> None:
    scope = Scope.owned("order.own_store", store_id="store_id")
    with pytest.raises(AttributeError):
        scope.label = "order.everything"  # type: ignore[misc]


def test_a_slice_declaring_no_lookup_resolves_to_no_filter() -> None:
    scope = Scope.owned("order.unnarrowed")
    assert scope.kind is ScopeKind.OWN
    assert scope.filters(Principal()) == {}


def test_a_principal_may_be_an_object_or_a_mapping() -> None:
    scope = Scope.owned("order.own_store", store_id="store_id")
    assert scope.filters(Principal(store_id=3)) == {"store_id": 3}
    assert scope.filters({"store_id": 3}) == {"store_id": 3}


def test_a_falsy_value_is_still_a_value() -> None:
    scope = Scope.owned("order.own_store", store_id="store_id")
    assert scope.filters(Principal(store_id=0)) == {"store_id": 0}


def test_a_principal_carrying_none_counts_as_carrying_nothing() -> None:
    scope = Scope.owned("order.own_store", store_id="store_id")
    with pytest.raises(MissingScopeKey) as raised:
        scope.filters(Principal(store_id=None))
    assert isinstance(raised.value, LookupError)
    assert "order.own_store" in str(raised.value)
    assert "store_id" in str(raised.value)


def test_a_principal_missing_the_attribute_raises_rather_than_widening() -> None:
    scope = Scope.owned("order.own_store", store_id="store_id")
    with pytest.raises(MissingScopeKey):
        scope.filters(Principal())
    with pytest.raises(MissingScopeKey):
        scope.filters({})
    with pytest.raises(MissingScopeKey):
        scope.filters(None)


def test_a_slice_is_keyed_by_the_resource_rather_than_the_action() -> None:
    assert scope_for(Actor.COURIER, Permission.SHIPMENT_VIEW) is scope_for(
        Actor.COURIER, Permission.SHIPMENT_DELIVER
    )
    assert scope_for("courier", "shipment.deliver").label == "shipment.own_assignment"


def test_a_resource_with_no_declared_slice_reaches_nothing() -> None:
    assert scope_for(Actor.COURIER, Permission.INVENTORY_VIEW) is Scope.NOTHING
    assert scope_for(Actor.RECEIVING, Permission.ORDER_VIEW) is Scope.NOTHING


def test_an_actor_the_slice_table_does_not_know_is_an_error() -> None:
    with pytest.raises(ValueError):
        scope_for("intern", Permission.ORDER_VIEW)


def test_back_office_reaches_every_resource() -> None:
    kinds = {
        scope_for(Actor.BACK_OFFICE, permission).kind for permission in Permission
    }
    assert kinds == {ScopeKind.EVERYTHING}


def test_the_slice_table_cannot_be_edited_at_runtime() -> None:
    with pytest.raises(TypeError):
        ACTOR_SCOPES[Actor.COURIER] = {}  # type: ignore[index]
    with pytest.raises(TypeError):
        ACTOR_SCOPES[Actor.COURIER]["order"] = Scope.EVERYTHING  # type: ignore[index]


def test_the_queryset_carries_the_resolved_filter() -> None:
    narrowed = scope_queryset(
        FakeQuerySet(), Actor.WAREHOUSE, Permission.ORDER_VIEW, Principal(store_id=3)
    )
    assert narrowed.filters == {"store_id": 3}


def test_a_relation_narrows_the_way_the_queryset_joins_it() -> None:
    narrowed = scope_queryset(
        FakeQuerySet(), "customer", Permission.SHIPMENT_VIEW, Principal(customer_id=5)
    )
    assert narrowed.filters == {"order__customer_id": 5}


def test_an_actor_reaching_everything_reads_the_queryset_untouched() -> None:
    queryset = FakeQuerySet()
    assert (
        scope_queryset(queryset, Actor.SUPPORT, Permission.ORDER_VIEW, Principal())
        is queryset
    )


def test_an_actor_without_the_capability_gets_no_rows() -> None:
    narrowed = scope_queryset(
        FakeQuerySet(), Actor.COURIER, Permission.ORDER_CANCEL, Principal(courier_id=7)
    )
    assert narrowed.empty


def test_the_capability_is_answered_before_the_slice_is_resolved() -> None:
    narrowed = scope_queryset(
        FakeQuerySet(), Actor.WAREHOUSE, Permission.ORDER_REFUND, Principal()
    )
    assert narrowed.empty


def test_a_stale_actor_neither_widens_nor_raises() -> None:
    narrowed = scope_queryset(
        FakeQuerySet(), "intern", Permission.ORDER_VIEW, Principal(store_id=3)
    )
    assert narrowed.empty


def test_an_action_the_matrix_does_not_declare_empties_the_queryset() -> None:
    narrowed = scope_queryset(FakeQuerySet(), Actor.SUPPORT, "order.teleport", None)
    assert narrowed.empty


def test_a_resource_with_no_slice_for_this_actor_empties_the_queryset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(scopes_module, "ACTOR_SCOPES", {Actor.WAREHOUSE: {}})
    narrowed = scope_queryset(
        FakeQuerySet(), Actor.WAREHOUSE, Permission.ORDER_VIEW, Principal(store_id=3)
    )
    assert narrowed.empty


def test_an_explicit_nothing_slice_empties_the_queryset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        scopes_module, "ACTOR_SCOPES", {Actor.WAREHOUSE: {"order": Scope.NOTHING}}
    )
    narrowed = scope_queryset(
        FakeQuerySet(), Actor.WAREHOUSE, Permission.ORDER_VIEW, Principal(store_id=3)
    )
    assert narrowed.empty


def test_a_principal_missing_the_scope_key_is_not_quietly_emptied() -> None:
    with pytest.raises(MissingScopeKey):
        scope_queryset(
            FakeQuerySet(), Actor.WAREHOUSE, Permission.ORDER_VIEW, Principal()
        )
    with pytest.raises(MissingScopeKey):
        scope_queryset(FakeQuerySet(), Actor.WAREHOUSE, Permission.ORDER_VIEW)
