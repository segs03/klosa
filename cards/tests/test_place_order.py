from types import SimpleNamespace as NS
from unittest import mock

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from cards import services as s

S = "cards.services."


def ident(legal="Ada Obi"):
    return NS(source_application=NS(legal_name=legal))


class PlaceOrderIdentityTests(SimpleTestCase):
    def run_order(self, ident_obj, **kw):
        acc = NS(pk=1, user_id=5, closed_at=None)
        args = dict(card_type="debit", card_format="virtual", cardholder_name="Typed Name")
        args.update(kw)
        with mock.patch(S + "transaction"), mock.patch(S + "Account") as A, \
                mock.patch(S + "VerifiedIdentity") as V, mock.patch(S + "BankCard") as B, \
                mock.patch(S + "CardOrder") as O, mock.patch(S + "CardDelivery"), \
                mock.patch(S + "CreditAccount") as C:
            A.objects.select_for_update.return_value.get.return_value = acc
            V.objects.select_related.return_value.filter.return_value.first.return_value = ident_obj
            B.objects.filter.return_value.exclude.return_value.count.return_value = 0
            O.objects.filter.return_value.count.return_value = 0
            O.objects.filter.return_value.exists.return_value = False
            O.objects.filter.return_value.filter.return_value.exists.return_value = False
            B.objects.filter.return_value.exclude.return_value.filter.return_value.exists.return_value = False
            C.objects.filter.return_value.exists.return_value = True
            order = s.place_order(acc, **args)
            return order, O

    def test_unverified_user_cannot_order_any_card(self):
        for t, f in [("debit", "virtual"), ("debit", "physical"), ("credit", "virtual"), ("credit", "physical")]:
            with self.assertRaisesMessage(ValidationError, "Verify your ID to order a card."):
                self.run_order(None, card_type=t, card_format=f)

    def test_blank_legal_name_is_refused(self):
        for blank in ("", "   ", None):
            with self.assertRaisesMessage(ValidationError, "full name"):
                self.run_order(ident(blank))

    def test_verified_user_gets_a_card_in_their_verified_name_not_the_typed_one(self):
        _, O = self.run_order(ident("Ada Obi"))
        self.assertEqual(O.objects.create.call_args.kwargs["cardholder_name"], "ADA OBI")
