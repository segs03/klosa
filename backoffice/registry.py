import importlib
import logging
from dataclasses import dataclass
from typing import Callable, Optional

from django.urls import NoReverseMatch, reverse

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Tile:
    title: str
    url: str                                   # a url name like "funding:periods"
    icon: str                                  # a Font Awesome name
    perms: tuple                               # the user needs ANY of these
    group: str = "Operations"
    count: Optional[Callable[[], int]] = None  # items waiting, or None


def waiting(model_path, **filters):
    def count():
        module, name = model_path.rsplit(".", 1)
        return getattr(importlib.import_module(module), name).objects.filter(**filters).count()
    return count


# One line per staff screen. When you add an app, add its screens here.
TILES = [
    # People and identity
    Tile("ID reviews", "accounts:kyc_staff", "fa-id-card", ("accounts.review_kycapplication",), "People and identity",
         waiting("accounts.models.KYCApplication", status__in=("pending", "under_review"))),
    Tile("Face checks", "face_auth:queue", "fa-face-smile", ("face_auth.review_facesession",), "People and identity",
         waiting("face_auth.models.FaceSession", status="review")),
    Tile("Address proofs", "accounts:address_staff", "fa-location-dot", ("accounts.review_addressproof",), "People and identity",
         waiting("accounts.models.AddressProof", status="pending")),
    Tile("Customers", "backoffice:customers", "fa-users", ("backoffice.view_customers",), "People and identity"),
    # Money and cash
    Tile("Cash deposits", "backoffice:cash", "fa-money-bill-wave", ("treasury.approve_cash",), "Money and cash",
         waiting("treasury.models.CashRequest", status="pending")),
    Tile("Record cash in", "treasury:cash_in", "fa-plus", ("treasury.record_cash",), "Money and cash"),
    Tile("Pay out cash", "treasury:pay", "fa-arrow-up-from-bracket", ("treasury.pay_cashout",), "Money and cash"),
    Tile("Needs attention", "backoffice:ops", "fa-triangle-exclamation", ("backoffice.view_operations",), "Money and cash"),
    # Credit and cards
    Tile("Credit applications", "backoffice:credit", "fa-hand-holding-dollar",
         ("accounts.assess_creditapplication", "accounts.approve_creditapplication"), "Credit and cards",
         waiting("accounts.models.CreditApplication", status__in=("pending", "assessed"))),
    Tile("Credit settlements", "backoffice:settlements", "fa-scale-balanced",
         ("accounts.propose_creditsettlement", "accounts.approve_creditsettlement"), "Credit and cards",
         waiting("accounts.models.CreditSettlement", status="pending")),
    Tile("Card requests", "backoffice:cards", "fa-credit-card", ("cards.approve_cardorder",), "Credit and cards",
         waiting("cards.models.CardOrder", status__in=("pending", "approved", "failed"))),
    # Funding
    Tile("Funding periods", "funding:periods", "fa-calendar-days", ("funding.view_fundingperiod",), "Funding",
         waiting("funding.models.FundingPeriod", status="review")),
    Tile("Deposit notices", "funding:intents", "fa-coins", ("funding.confirm_contributionintent",), "Funding",
         waiting("funding.models.ContributionIntent", status="pending")),
    Tile("Verify contributions", "funding:contributions", "fa-file-circle-check", ("funding.verify_capitalcontribution",),
         "Funding", waiting("funding.models.CapitalContribution", source_type="investor", verified=False)),
    # Security
    Tile("Audit log", "backoffice:audit", "fa-clipboard-list", ("backoffice.view_audit",), "Security"),
    Tile("Security events", "backoffice:security", "fa-shield-halved", ("backoffice.view_audit",), "Security"),
]


def visible_tiles(user):
    out = []
    for t in TILES:
        if not any(user.has_perm(p) for p in t.perms):
            continue
        try:
            href = reverse(t.url)
        except NoReverseMatch:
            continue                                   # a screen that does not exist yet is skipped, not a crash
        n = None
        if t.count:
            try:
                n = t.count()
            except Exception:
                log.exception("tile count failed for %s", t.title)
        out.append({"title": t.title, "href": href, "icon": t.icon, "count": n, "group": t.group})
    return out