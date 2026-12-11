import { useQuery } from '@tanstack/react-query';
import { AlertDialog } from 'radix-ui';
import { useEffect, useMemo } from 'react';
import { checklistPreviewQuery } from '../../app/queries';
import { Button } from '../../components/Button';
import { CardRef } from '../../components/CardRef';
import { CARD_REF_NAME } from '../../components/cardRefClass';
import { fromRef } from '../../core/guideCard';
import { dialogContentClass, dialogOverlayClass, dialogTitleClass } from '../../components/controls/surfaces';
import type { ChecklistPreviewOut } from '../../core/api';
import { cellKey, familyLabel, movedLines, reviewGroups, reviewProblems, reviewRevertNote, reviewTotals, toChanges, type Finish } from '../../core/checklist';
import { fmtInt, fmtUsd } from '../../core/format';
import type { Checklist } from './useChecklist';

/** Rows drawn per section; the rest are counted ("and N more"). */
const ROW_CAP = 300;

type PlanRow = ChecklistPreviewOut['rows'][number];

const signed = (n: number) => `${n > 0 ? '+' : n < 0 ? '−' : ''}${fmtInt(Math.abs(n))}`;
const signedUsd = (n: number) => `${n >= 0 ? '+' : '−'}${fmtUsd(Math.abs(n))}`;

/** The last look before a save: what Approve would change, asked of the server (nothing is
 *  written by the preview). Problems (stale counts, copies in built decks, unknown printings)
 *  stop Approve and say how to fix them. */
export function ReviewChanges({ open, onOpenChange, checklist: c }: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  checklist: Checklist;
}) {
  const changes = useMemo(() => toChanges(c.draft), [c.draft]);
  const family = familyLabel(c.summary.families);
  const preview = useQuery({ ...checklistPreviewQuery(family, changes), enabled: open && changes.length > 0 });
  const p = preview.data;
  const { rebase } = c;

  // Counts that moved: flag those cells (each shows the current number) once per answer.
  useEffect(() => {
    if (open && p?.stale.length) rebase(p.stale);
  }, [open, p, rebase]);

  const movedKeys = useMemo(
    () => [...new Set([...(p?.stale ?? []).map((r) => cellKey(r.scryfall_id, r.finish as Finish)), ...Object.entries(c.draft).filter(([, e]) => e.moved).map(([k]) => k)])],
    [p, c.draft],
  );
  const moved = movedKeys.length > 0;
  const problems = p ? reviewProblems(p) : [];
  const canApprove = !!p && p.ok && !moved && !c.saving && !preview.isFetching;

  const approve = async () => {
    if (await c.save()) onOpenChange(false);
  };

  return (
    <AlertDialog.Root open={open} onOpenChange={(o) => { if (!c.saving) onOpenChange(o); }}>
      <AlertDialog.Portal>
        <AlertDialog.Overlay className={dialogOverlayClass} />
        <AlertDialog.Content className={dialogContentClass('lg', 'frame')}>
          <div className="flex flex-col gap-2 p-5 pb-3">
            <AlertDialog.Title className={dialogTitleClass}>Review changes</AlertDialog.Title>
            <AlertDialog.Description className="text-sm text-ink-muted">
              Nothing is saved until you approve. Counts you add are added to whatever you own when you approve.
            </AlertDialog.Description>
          </div>
          <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-5 pb-3" aria-busy={preview.isFetching}>
            {preview.isPending && changes.length > 0 && <p role="status" className="text-sm text-ink-muted">Checking your changes…</p>}
            {preview.isError && <p role="alert" className="text-sm text-danger">Couldn’t check the changes: {(preview.error as Error).message}</p>}
            {(problems.length > 0 || moved) && (
              <div role="alert" className="flex flex-col gap-2 border-l-2 border-danger pl-3 text-sm text-danger">
                {problems.map((m) => <p key={m}>{m}</p>)}
                {moved && !problems.length && (
                  <>
                    <p>{fmtInt(movedKeys.length)} {movedKeys.length === 1 ? 'count' : 'counts'} changed in your collection since you started editing counts. Each flagged cell shows the new number.</p>
                    {movedLines(c.draft).map((m) => <p key={m}>{m}</p>)}
                  </>
                )}
                {moved && (
                  <p className="flex flex-wrap items-center gap-2">
                    <Button tone="paper" onClick={() => { c.confirm(); void preview.refetch(); }}>Keep my counts</Button>
                    <Button tone="paper" onClick={() => c.revert(movedKeys)}>Use the current counts</Button>
                  </p>
                )}
              </div>
            )}
            {c.error && <p role="alert" className="text-sm text-danger">Couldn’t save: {c.error}</p>}
            {p && <Sections p={p} />}
          </div>
          <div className="flex flex-col gap-2 border-t border-rule px-5 py-3">
            {p && (
              <p className="text-sm tabular text-ink">
                {reviewTotals(p)}
                <span className="block text-ink-muted">{reviewRevertNote(p)}</span>
              </p>
            )}
            <div className="flex flex-wrap items-center justify-end gap-2">
              <AlertDialog.Cancel asChild>
                <Button tone="paper" disabled={c.saving}>Cancel</Button>
              </AlertDialog.Cancel>
              <Button emphasis="primary" disabled={!canApprove} onClick={() => void approve()}>{c.saving ? 'Saving…' : 'Approve'}</Button>
            </div>
          </div>
        </AlertDialog.Content>
      </AlertDialog.Portal>
    </AlertDialog.Root>
  );
}

function Sections({ p }: { p: ChecklistPreviewOut }) {
  const g = reviewGroups(p);
  if (!g.adding.length && !g.lowering.length && !g.removing.length) return <p className="text-sm text-ink-muted">Nothing would change.</p>;
  return (
    <>
      <Section title="Adding" rows={g.adding} />
      <Section title="Lowering" rows={g.lowering} />
      <Section title="Removing" rows={g.removing} />
    </>
  );
}

function Section({ title, rows }: { title: string; rows: PlanRow[] }) {
  if (!rows.length) return null;
  const shown = rows.slice(0, ROW_CAP);
  const cards = shown.map((r) => fromRef(r));
  return (
    <section aria-label={title} className="flex flex-col">
      <h3 className="border-b border-rule pb-1 text-sm voice-condensed font-medium uppercase tracking-caps text-ink-muted">
        {title} · {fmtInt(rows.length)}
      </h3>
      <ul>
        {shown.map((r, i) => (
          <li key={`${r.scryfall_id}|${r.finish}`} className="ruled grid min-h-8 grid-cols-[minmax(0,1fr)_auto_auto_auto] items-center gap-x-3 py-1 text-sm">
            <span className="min-w-0">
              <CardRef card={cards[i]} list={cards} className={`${CARD_REF_NAME} block max-w-full voice-semi`} />
              <span className="block truncate text-2xs tabular text-ink-muted" translate="no">
                {r.set_code.toUpperCase()} · {r.collector_number} · {r.finish === 'foil' ? 'foil ✦' : 'nonfoil'}
              </span>
            </span>
            <span className="text-right tabular text-ink-muted">{fmtInt(r.old)} → {fmtInt(r.new)}</span>
            <span className={`min-w-8 text-right tabular voice-semi ${r.delta > 0 ? 'text-accent-ink' : 'text-danger'}`}>{signed(r.delta)}</span>
            <span className="min-w-16 text-right tabular text-ink-muted">{r.unit_usd == null ? '' : signedUsd(r.delta * r.unit_usd)}</span>
          </li>
        ))}
      </ul>
      {rows.length > shown.length && <p className="pt-1 text-sm text-ink-muted">and {fmtInt(rows.length - shown.length)} more</p>}
    </section>
  );
}
