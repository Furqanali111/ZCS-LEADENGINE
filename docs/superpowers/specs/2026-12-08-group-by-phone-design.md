# Group leads by phone, list a contact person's organizations

Status: approved by the owner on 2026-12-08.

## Why

One person is often the authorized official of many organizations, and many organizations share one phone number. The team must not call the same number or person twice without knowing it.

## What

1. **Leads table, one row per phone number.** The number is the Phone column, compared on digits only, ignoring a leading 1. The visible row is the first one in the current sort. "+N more at this number" shows the others, each with its own status and owner. Filters apply first. Ticking a grouped row selects every lead in it. Export stays one line per lead. A "Group by phone" switch, on by default, brings back the flat list. Leads with no phone stay on their own.
2. **Lead page, "Same contact person".** Every organization with the same authorized official (matched by name), with city, state, phone, status and owner. Not filtered, not capped.
3. **Table marker.** "Official on N leads" under the primary contact.
4. **Owner warning.** A row says "<name> is working this number" when a teammate owns another open lead on the same phone, even if the filters hide it. Closed leads do not count.

## Approaches

- **Group in the backend (chosen):** each number appears once across all pages and counts are right.
- Group only the rows on screen: smaller, but a number repeats across pages and counts are wrong.
- Merge records in the database: rejected. Each lead is its own NPI record, a later search would recreate removed ones, and history and status would need combining.

## Not doing

No database change, no migration, no change to Pipeline, My Day or the call list.

## Known limit

Two different people with the same name are listed together. Each row shows its phone so this can be spotted.
