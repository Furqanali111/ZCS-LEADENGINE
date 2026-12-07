"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { statusTone, ToneBadge } from "@/components/tone-badge";
import { ApiError, getSameOfficial, type SameOfficialLead } from "@/lib/api";
import { CRM_STATUSES } from "@/lib/constants";
import { formatPhone } from "@/lib/format";
import { PANEL_CLASS } from "@/lib/ui";

// Every other organization listing this lead's authorized official. Hidden when there is none.
export function SameOfficial({ leadId }: { leadId: string }) {
  const [items, setItems] = useState<SameOfficialLead[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    getSameOfficial(leadId)
      .then((r) => live && setItems(r))
      .catch((e) => live && setError(e instanceof ApiError ? e.message : "Unknown error."));
    return () => {
      live = false;
    };
  }, [leadId]);

  if (!error && items.length === 0) return null;

  return (
    <section aria-labelledby="official-h" className={PANEL_CLASS}>
      <h2 id="official-h" className="mb-2">Same contact person{items.length > 0 && ` (${items.length})`}</h2>
      {error ? (
        <p role="alert" className="text-destructive">Could not load this list. {error}</p>
      ) : (
        <>
          <p className="mb-3 text-muted-foreground">Other organizations with the same authorized official, matched by name.</p>
          <ul className="max-h-96 space-y-3 overflow-y-auto">
            {items.map((r) => (
              <li key={r.id}>
                <Link href={`/lead?id=${r.id}`} className="font-medium text-primary underline underline-offset-4">
                  {r.name}
                </Link>
                <div className="text-muted-foreground">
                  {[[r.city, r.state].filter(Boolean).join(", "), r.phone && formatPhone(r.phone)].filter(Boolean).join(" · ")}
                </div>
                <div className="mt-1 flex flex-wrap gap-1.5">
                  <ToneBadge tone={statusTone(r.crm_status)}>{CRM_STATUSES.find((s) => s.value === r.crm_status)?.label ?? r.crm_status}</ToneBadge>
                  {r.owner && <ToneBadge tone="warning">Owner: {r.owner}</ToneBadge>}
                </div>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}
