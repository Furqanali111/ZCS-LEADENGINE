# Group by Phone Implementation Plan

> **For agentic workers:** use superpowers:executing-plans to implement this plan task by task.

**Goal:** one table row per phone number, and a full list of a contact person's organizations on the lead page.

**Architecture:** the list endpoint groups with SQL window functions when asked; the table fetches a group's members from the same endpoint with a `phone_key` filter.

**Tech Stack:** FastAPI, SQLAlchemy, Next.js.

**Spec:** `docs/superpowers/specs/2026-12-08-group-by-phone-design.md`

## Global Constraints

- No migration. No new dependency.
- `GET /api/leads` without `group` behaves as before (Pipeline, My Day and the call list depend on it).
- Phone digits come from `services.suppression._digits`.

## Review Focus

- Leads with no phone, or a phone with no digits, are never grouped together.
- The same number written as `(555) 123-4567` and `1-555-123-4567` is one row.
- A filter that hides some members lowers the group count.
- Paging counts rows (groups), the export button counts leads.
- Changing filter, sort or page closes open groups.

### Task 1: Backend

**Files:** `backend/app/{schemas.py,services/leads.py,api/leads.py}`, `backend/tests/test_group_by_phone.py`

**Interfaces produced:**
- `GET /api/leads?group=phone` returns `lead_total` (all matching leads), `total` (rows), and on each item `group_ids` (matching lead ids sharing its number, itself included).
- `LeadFilters.phone_key: str | None` (digits).
- `GET /api/leads/{id}/same-official` returns `[{id, name, city, state, phone, crm_status, owner}]`, without the lead itself.

- [ ] Write the tests, see them fail, implement, see them pass.

### Task 2: Frontend

**Files:** `frontend/lib/api.ts`, `frontend/app/leads/page.tsx`, `frontend/components/leads-table.tsx`, `frontend/components/same-official.tsx`, `frontend/app/lead/page.tsx`

- [ ] "Group by phone" checkbox (URL `group=off` turns it off), group expand button with `aria-expanded`, group selection, "Same contact person" section.
- [ ] `npx tsc --noEmit`, eslint, `npm test`, screen check on a temporary database.
