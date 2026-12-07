import uuid
from datetime import datetime, timezone
from typing import Annotated, Literal
from urllib.parse import unquote

from fastapi import APIRouter, Depends, Header, Query
from sqlalchemy import String, cast, func, or_, select, update
from sqlalchemy.orm import Session, joinedload, object_session, selectinload

from app.constants import CLOSED_STATUSES
from app.db import get_session
from app.errors import AppError
from app.models import Contact, LeadActivity, Organization, SourceConfig, SourceRecord
from app.schemas import ActivityIn, EmailIn, ActivityOut, ActivityPage, LeadFilters, LeadOut, LeadPage, LeadPatch, RelatedOut, SameOfficialOut
from app.services.activities import add_activity, change_status
from app.services.maps import enrich_maps, maps_url
from app.services.related import related_leads, same_official_leads
from app.sources import gmaps
from app.services.leads import lead_query, number_owners, official_lead_counts, primary_email, rescore_org, searched_specialties, sorted_contacts
from app.services.suppression import _digits, suppressed_ids

router = APIRouter(prefix="/api/leads")
owners_router = APIRouter(prefix="/api/owners")
OPEN_STATUSES = ("new", "researching")  # claiming moves only these to in_progress


def salesperson(x_salesperson: Annotated[str | None, Header()] = None) -> str | None:
    """The name the browser sends (percent-encoded). No accounts: this says who did it, it does not prove it."""
    name = "".join(c for c in unquote(x_salesperson or "") if c.isprintable()).strip()[:40]  # no NUL or newlines
    return None if name.lower() == "none" else name or None  # "none" means unclaimed in the owner filter


def claim(session: Session, org: Organization, name: str | None) -> None:
    """Atomic: the UPDATE only matches an unclaimed lead or one already ours, so two people cannot both win."""
    if not name:
        raise AppError(400, "name_required", "Enter your name at the top of the page first")
    if suppressed_ids(session, [org.id]):
        raise AppError(409, "lead_suppressed", "This lead is on the suppression list")
    if org.crm_status in CLOSED_STATUSES:
        raise AppError(409, "lead_closed", "This lead is closed. Change its status first if you want to work it again")
    won = session.execute(update(Organization).where(
        Organization.id == org.id, or_(Organization.owner.is_(None), func.lower(Organization.owner) == name.lower()),
    ).values(owner=func.coalesce(Organization.owner, name)).execution_options(synchronize_session=False)).rowcount
    session.refresh(org, ["owner", "crm_status"])
    if not won:
        raise AppError(409, "already_claimed", f"{org.owner} is already working on this lead")
    if org.crm_status in OPEN_STATUSES:
        change_status(session, org, "in_progress", name)

def take_if_unowned(session: Session, org: Organization, name: str) -> None:
    """Sets the owner only while nobody has it (atomic). Unlike claim(), never refuses: someone else's lead or a closed one still changes status."""
    session.execute(update(Organization).where(Organization.id == org.id, Organization.owner.is_(None)).values(owner=name)
                    .execution_options(synchronize_session=False))
    session.refresh(org, ["owner"])


SORTS = {"score": Organization.fit_score, "name": Organization.name, "updated": Organization.updated_at,
         "follow_up": Organization.next_follow_up_at,
         "website": func.lower(Organization.website),
         # Alphabetical by the lead's first email, leads without one last.
         "email": select(func.min(func.lower(Contact.email))).where(
             Contact.organization_id == Organization.id, Contact.email.is_not(None)).scalar_subquery()}
LOADS = (selectinload(Organization.contacts), selectinload(Organization.locations), selectinload(Organization.phones),
         joinedload(Organization.score), selectinload(Organization.source_records).defer(SourceRecord.raw))
# The table needs only contacts and phones; locations, score and source feed the expanded row, which fetches GET /{id}.
LIST_LOADS = (selectinload(Organization.contacts), selectinload(Organization.phones))
PLAIN = [f for f in LeadOut.model_fields if f not in ("contact", "contacts", "primary_email", "phones", "locations", "score", "source", "suppressed", "specialties", "official_lead_count", "group_ids", "number_owners")]


def _phones(org: Organization, npi_src: SourceRecord | None = None) -> list[dict]:
    """The NPI phone stays on the organization; it is listed first with its source, then every other source's phone."""
    npi = [{"phone": org.phone, "source_key": "npi_registry", "collected_at": npi_src.collected_at if npi_src else None}] if org.phone else []
    return npi + [{"phone": p.phone, "source_key": p.source_key, "source_url": p.source_url, "collected_at": p.collected_at,
                   "differs_from_npi": p.differs_from_npi, "listing_address": p.listing_address} for p in sorted(org.phones, key=lambda p: p.collected_at)]


def _out(org: Organization, suppressed: bool = False, light: bool = False, specialties: list[str] | None = None,
         official_leads: int | None = None, group_ids: list | None = None,
         owners: list[str] | None = None) -> LeadOut:
    """light: the list row, built without locations, score and source (not loaded, so touching them would query per row).
    specialties, official_leads: the list passes them in one query each for the whole page; a single lead looks its own up."""
    if specialties is None:
        specialties = searched_specialties(object_session(org), [org.id]).get(org.id, [])
    if official_leads is None:
        official_leads = official_lead_counts(object_session(org), [org]).get(org.id, 0)
    if owners is None:
        owners = number_owners(object_session(org), [org]).get(org.id, [])
    by_role = {c.role: c for c in org.contacts}
    src = None if light else max(org.source_records, key=lambda s: s.collected_at, default=None)
    return LeadOut.model_validate({
        **{f: getattr(org, f) for f in PLAIN},
        "contact": by_role.get("authorized_official") or by_role.get("provider"),
        "official_lead_count": official_leads,
        "group_ids": group_ids or [],
        "number_owners": owners,
        "contacts": sorted_contacts(org),
        "primary_email": primary_email(org),
        "phones": _phones(org, src),
        "maps_url": org.maps_url or (maps_url(org, org.locations) if org.organization_type == "hospital" and not light else None),
        "locations": [] if light else org.locations,
        "score": None if light else org.score,
        "suppressed": suppressed,
        "specialties": specialties,
        "source": {"source_key": src.source_key, "collected_at": src.collected_at} if src else None,
    }, from_attributes=True)


@router.get("", response_model=LeadPage)
def list_leads(filters: Annotated[LeadFilters, Query()], session: Session = Depends(get_session),
               page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200),
               sort: Literal["score", "name", "updated", "follow_up", "email", "website"] = "score", order: Literal["asc", "desc"] = "desc",
               group: Literal["phone"] | None = None):
    base = lead_query(filters)
    col = SORTS[sort]

    def ordered(c):
        return c.asc().nulls_last() if order == "asc" else c.desc().nulls_last()

    members: dict = {}
    # No phone (or no digits in it) groups by the lead's own id, so those are never lumped together.
    key = func.coalesce(func.nullif(_digits(Organization.phone), ""), cast(Organization.id, String))
    if group:
        ranked = base.with_only_columns(
            Organization.id.label("id"), col.label("sort_value"),
            func.row_number().over(partition_by=key, order_by=(ordered(col), Organization.id)).label("rn"),
            func.array_agg(Organization.id).over(partition_by=key).label("ids"),
        ).subquery()
        # The window count runs after rn == 1, so total is the number of groups; lead_total adds up their sizes.
        stmt = (select(Organization, func.count().over(), func.sum(func.cardinality(ranked.c.ids)).over(), ranked.c.ids)
                .join(ranked, ranked.c.id == Organization.id).where(ranked.c.rn == 1)
                .options(*LIST_LOADS).order_by(ordered(ranked.c.sort_value), Organization.id))
    else:
        # The total rides along as a window count (one round trip fewer); only an empty page needs a separate count.
        stmt = base.add_columns(func.count().over()).options(*LIST_LOADS).order_by(ordered(col), Organization.id)
    rows = session.execute(stmt.limit(page_size).offset((page - 1) * page_size)).all()
    orgs = [r[0] for r in rows]
    if rows:
        total, lead_total = rows[0][1], int(rows[0][2]) if group else rows[0][1]
        members = {r[0].id: r[3] for r in rows} if group else {}
    else:
        lead_total = total = session.scalar(select(func.count()).select_from(base.subquery()))
        if group:
            total = session.scalar(select(func.count()).select_from(base.with_only_columns(key).distinct().subquery()))
    hit = suppressed_ids(session, [o.id for o in orgs])
    found = searched_specialties(session, [o.id for o in orgs])
    officials = official_lead_counts(session, orgs)
    owners = number_owners(session, orgs)
    return LeadPage(items=[_out(o, o.id in hit, light=True, specialties=found.get(o.id, []), official_leads=officials.get(o.id, 0), group_ids=members.get(o.id), owners=owners.get(o.id, []))
                           for o in orgs],
                    total=total, lead_total=lead_total, page=page, page_size=page_size)


def _load(session: Session, lead_id: str, options=()) -> Organization:
    try:
        org = session.get(Organization, uuid.UUID(lead_id), options=options)
    except ValueError:
        org = None
    if org is None:
        raise AppError(404, "not_found", f"Lead {lead_id} not found")
    return org


@router.get("/{lead_id}", response_model=LeadOut)
def get_lead(lead_id: str, session: Session = Depends(get_session)):
    org = _load(session, lead_id, LOADS)
    return _out(org, bool(suppressed_ids(session, [org.id])))


def maps_lookup():
    """Overridden in tests; the real one opens a headless browser for one lookup."""
    return gmaps.lookup_once


@router.post("/{lead_id}/emails", response_model=LeadOut)
def add_email(lead_id: str, body: EmailIn, session: Session = Depends(get_session), name: str | None = Depends(salesperson)):
    """An address someone gave us on a call. Source "manual" is untouched by website re-enrichment."""
    org = _load(session, lead_id, LOADS)
    if any((c.email or "").lower() == body.email for c in org.contacts):
        raise AppError(409, "email_exists", "This lead already has that email")
    session.add(Contact(organization_id=org.id, role="general", first_name="", last_name=body.email, email=body.email,
                        source_key="manual", collected_at=datetime.now(timezone.utc)))
    add_activity(session, org, type="note", summary=f"Email added: {body.email}", actor=name)
    session.commit()
    session.refresh(org)
    return _out(org, bool(suppressed_ids(session, [org.id])))


@router.post("/{lead_id}/maps", response_model=LeadOut)
def lookup_maps(lead_id: str, session: Session = Depends(get_session), lookup=Depends(maps_lookup)):
    org = _load(session, lead_id, LOADS)
    if org.organization_type != "hospital":
        raise AppError(422, "not_a_hospital", "The Google Maps lookup runs on hospitals only")
    if session.scalar(select(SourceConfig.status).where(SourceConfig.key == "google_maps")) != "available":
        raise AppError(422, "source_not_available", "Source not available: google_maps")
    try:
        enrich_maps(session, org, lookup=lookup)
    except gmaps.MapsBlocked as e:
        session.rollback()
        raise AppError(503, "maps_blocked", str(e))
    except Exception as e:  # noqa: BLE001 - the browser can fail many ways; keep the lead as it was
        session.rollback()
        raise AppError(502, "maps_failed", f"Google Maps lookup failed ({type(e).__name__}). Try again later.")
    session.commit()
    session.refresh(org)
    return _out(org, bool(suppressed_ids(session, [org.id])))


@router.get("/{lead_id}/related", response_model=list[RelatedOut])
def get_related(lead_id: str, session: Session = Depends(get_session)):
    return related_leads(session, _load(session, lead_id))


@router.get("/{lead_id}/same-official", response_model=list[SameOfficialOut])
def get_same_official(lead_id: str, session: Session = Depends(get_session)):
    return same_official_leads(session, _load(session, lead_id))


@router.patch("/{lead_id}", response_model=LeadOut)
def patch_lead(lead_id: str, body: LeadPatch, session: Session = Depends(get_session), name: str | None = Depends(salesperson)):
    org = _load(session, lead_id, LOADS)
    if body.crm_status is not None:
        if body.crm_status != "do_not_contact" and suppressed_ids(session, [org.id]):
            raise AppError(409, "lead_suppressed", "Remove the suppression entry before changing this lead's status")
        if body.crm_status == "in_progress":
            claim(session, org, name)  # picking In progress means "I am working this"
        elif body.crm_status == "new":
            org.owner = None  # back to New means nobody works it: the next person to move it on becomes the owner
        elif name and org.crm_status != body.crm_status:
            take_if_unowned(session, org, name)  # moving a lead on means "I am working this" too
        change_status(session, org, body.crm_status, name)
    if "next_follow_up_at" in body.model_fields_set:
        org.next_follow_up_at = body.next_follow_up_at
    if body.email_sent is not None and body.email_sent != org.email_sent:
        org.email_sent, org.email_sent_by = body.email_sent, name if body.email_sent else None
        add_activity(session, org, type="note", summary="Email marked as sent" if body.email_sent else "Email marked as not sent", actor=name)
    if body.reject_website and not (org.enrichment_status == "rejected_by_user" and org.website is None):
        for c in [c for c in org.contacts if c.source_key == "practice_website"]:
            session.delete(c)
        org.website = org.website_evidence = None
        org.enrichment_status = "rejected_by_user"
        rescore_org(session, org)  # website staff points no longer apply
        add_activity(session, org, type="note", summary="Website rejected", actor=name)
    session.commit()
    session.refresh(org)  # reload server-side updated_at
    return _out(org, bool(suppressed_ids(session, [org.id])))


@router.post("/{lead_id}/claim", response_model=LeadOut)
def claim_lead(lead_id: str, session: Session = Depends(get_session), name: str | None = Depends(salesperson)):
    org = _load(session, lead_id, LOADS)
    claim(session, org, name)
    session.commit()
    session.refresh(org)
    return _out(org, bool(suppressed_ids(session, [org.id])))


@router.post("/{lead_id}/release", response_model=LeadOut)
def release_lead(lead_id: str, session: Session = Depends(get_session), name: str | None = Depends(salesperson)):
    org = _load(session, lead_id, LOADS)
    if not name:
        raise AppError(400, "name_required", "Enter your name at the top of the page first")
    if org.owner and org.owner.lower() != name.lower():
        raise AppError(409, "not_your_lead", f"{org.owner} is working on this lead, only they can release it")
    if org.owner:
        previous, org.owner = org.owner, None
        if org.crm_status == "in_progress":
            change_status(session, org, "new", name)
        add_activity(session, org, type="note", summary=f"Released by {previous}", actor=name)
    session.commit()
    session.refresh(org)
    return _out(org, bool(suppressed_ids(session, [org.id])))


@owners_router.get("", response_model=list[str])
def list_owners(session: Session = Depends(get_session)):
    return list(session.scalars(select(Organization.owner).where(Organization.owner.is_not(None)).distinct().order_by(Organization.owner)))


@router.get("/{lead_id}/activities", response_model=ActivityPage)
def list_activities(lead_id: str, session: Session = Depends(get_session),
                    page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200)):
    org = _load(session, lead_id)
    where = LeadActivity.organization_id == org.id
    total = session.scalar(select(func.count()).select_from(LeadActivity).where(where))
    stmt = (select(LeadActivity).where(where).order_by(LeadActivity.occurred_at.desc(), LeadActivity.created_at.desc(), LeadActivity.id)
            .limit(page_size).offset((page - 1) * page_size))
    return ActivityPage(items=session.scalars(stmt).all(), total=total, page=page, page_size=page_size)


@router.post("/{lead_id}/activities", response_model=ActivityOut, status_code=201)
def create_activity(lead_id: str, body: ActivityIn, session: Session = Depends(get_session), name: str | None = Depends(salesperson)):
    org = _load(session, lead_id)
    act = add_activity(session, org, type=body.type, occurred_at=body.occurred_at, summary=body.summary, outcome=body.outcome, actor=name)
    if "next_follow_up_at" in body.model_fields_set:
        org.next_follow_up_at = body.next_follow_up_at
    session.commit()
    return act
