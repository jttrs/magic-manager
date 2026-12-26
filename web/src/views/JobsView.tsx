import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState, type FormEvent } from 'react';
import { useJobAllowed } from '../app/jobAccess';
import { jobsQuery } from '../app/queries';
import { useJob } from '../app/useJob';
import { ViewLayout } from '../components/AppShell';
import { Button } from '../components/Button';
import { Check } from '../components/controls/Check';
import { Pressable } from '../components/controls/Pressable';
import { SideSection, TextField } from '../components/Sidebar';
import { EmptyNote, GuideSheet } from '../components/States';
import { fmtInt } from '../core/format';
import { ADMIN_JOB_NOTE } from '../core/jobs';

/** The job-runner chassis: configure → enqueue → stream progress (SSE) → result. */
export function JobsView() {
  const jobs = useQuery(jobsQuery());
  const [families, setFamilies] = useState('');
  const [cardType, setCardType] = useState('legendary creature');
  const [resume, setResume] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [formError, setFormError] = useState('');
  const [tagError, setTagError] = useState('');
  const [functionError, setFunctionError] = useState('');
  const { live, start, follow } = useJob();
  const warmOk = useJobAllowed('edhrec.sync_bulk');
  const tagsOk = useJobAllowed('scryfall.sync_tags');
  const functionsOk = useJobAllowed('functions.sync');

  async function onSubmit(ev: FormEvent) {
    ev.preventDefault();
    setFormError('');
    const fam = families.split(',').map((s) => s.trim()).filter(Boolean);
    if (!fam.length) {
      setFormError('Enter at least one set-family code, e.g. fin, msh.');
      return;
    }
    setSubmitting(true);
    const err = await start('edhrec.sync_bulk', { families: fam, card_type: cardType || null, resume });
    setSubmitting(false);
    if (err) setFormError(err === 'The server rejected the job.' ? 'The server rejected the job. Check the family codes and try again.' : err);
  }

  async function onSyncTags() {
    setTagError('');
    setSubmitting(true);
    const err = await start('scryfall.sync_tags', { refresh: false });
    setSubmitting(false);
    if (err) setTagError(err);
  }

  // A finished sync changes what every Card functions filter lists.
  const qc = useQueryClient();
  const finished = live?.status === 'succeeded';
  useEffect(() => {
    if (!finished) return;
    for (const queryKey of [['card-functions'], ['collection', 'card-functions'], ['collection', 'similar'], ['collection', 'commander-cards'], ['decks', 'by-function']]) void qc.invalidateQueries({ queryKey });
  }, [finished, qc]);

  async function onSyncFunctions() {
    setFunctionError('');
    setSubmitting(true);
    const err = await start('functions.sync', { refresh: false });
    setSubmitting(false);
    if (err) setFunctionError(err);
  }

  const pct = live?.total ? Math.round((live.done / live.total) * 100) : null;

  const sidebar = (
    <div className="flex flex-col gap-6">
    <form onSubmit={onSubmit} className="flex flex-col gap-6" aria-describedby="job-form-error">
      <SideSection title="Warm the Explore cache">
        <p className="text-sm leading-relaxed text-on-chrome-muted">Fetch EDHREC pages for every card in the given set families so compares load instantly.</p>
        <TextField name="families" label="Set families" value={families} placeholder="fin, msh, tla…" onChange={setFamilies} />
        <TextField name="card_type" label="Type filter" value={cardType} placeholder="legendary creature…" onChange={setCardType} />
        <div className="text-sm text-on-chrome">
          <Check checked={resume} onChange={setResume}>Skip cards already cached</Check>
        </div>
        <Button type="submit" emphasis="primary" disabled={submitting || !warmOk}>{submitting ? 'Starting…' : 'Start warm-up'}</Button>
        {!warmOk && <p className="text-sm text-on-chrome-muted">{ADMIN_JOB_NOTE}</p>}
        <p id="job-form-error" role="alert" className="min-h-4 text-sm text-danger">{formError}</p>
      </SideSection>
    </form>
    <SideSection title="Sync card and art tags">
      <p className="text-sm leading-relaxed text-on-chrome-muted">Download Scryfall’s daily tag files, for the Card tags filter, art tags and a few of the function groups.</p>
      <Button type="button" disabled={submitting || !tagsOk} onClick={onSyncTags}>Sync tags</Button>
      {!tagsOk && <p className="text-sm text-on-chrome-muted">{ADMIN_JOB_NOTE}</p>}
      {tagError && <p role="alert" className="text-sm text-danger">{tagError}</p>}
    </SideSection>
    <SideSection title="Sync card functions">
      <p className="text-sm leading-relaxed text-on-chrome-muted">Work out what every card does from its rules text, for the Card functions filter and for grouping cards by function. Run it after a new set comes out; it takes about a minute.</p>
      <Button type="button" disabled={submitting || !functionsOk} onClick={onSyncFunctions}>Sync functions</Button>
      {!functionsOk && <p className="text-sm text-on-chrome-muted">{ADMIN_JOB_NOTE}</p>}
      {functionError && <p role="alert" className="text-sm text-danger">{functionError}</p>}
    </SideSection>
    </div>
  );

  return (
    <ViewLayout label="Job controls" sidebar={sidebar} startOpen>
      <GuideSheet title="Jobs">
        <div className="grid h-full min-h-0 gap-6 overflow-y-auto px-sheet pb-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,22rem)]">
          <section aria-labelledby="live-h" className="min-w-0">
            <h2 id="live-h" className="border-b-2 border-rule-strong pb-1 text-2xl voice-condensed font-bold uppercase">Current run</h2>
            {!live ? (
              <EmptyNote title="No run yet">Start a job from the sidebar to watch it here.</EmptyNote>
            ) : (
              <div className="mt-3 flex flex-col gap-3">
                <p className="flex items-baseline gap-3 text-md">
                  <span className="voice-condensed text-xl font-bold capitalize">{live.status}</span>
                  <span className="tabular text-ink-muted">{fmtInt(live.done)}{live.total != null ? ` / ${fmtInt(live.total)}` : ''}</span>
                  {pct != null && <span className="ml-auto tabular text-ink">{pct}%</span>}
                </p>
                <div className="relative h-1.5 overflow-hidden rounded-pill bg-rule" role="progressbar" aria-label="Job progress" aria-valuemin={0} aria-valuemax={live.total ?? undefined} aria-valuenow={live.done}>
                  <span className="absolute inset-y-0 left-0 bg-highlight-solid transition-[width] ease-guide" style={{ width: `${pct ?? (live.status === 'succeeded' ? 100 : 0)}%` }} />
                </div>
                {live.summary && <p className="highlighter self-start px-1 text-md">{live.summary}</p>}
                {live.error && <p role="alert" className="text-md text-danger">{live.error}</p>}
                <ol className="max-h-[50dvh] overflow-y-auto text-sm tabular" aria-label="Progress log">
                  {live.log.map((l) => (
                    <li key={l.seq} className={`ruled py-1 ${l.level === 'error' ? 'text-danger' : 'text-ink'}`}>{l.msg}</li>
                  ))}
                </ol>
                <p aria-live="polite" className="sr-only">{live.log.at(-1)?.msg}</p>
              </div>
            )}
          </section>
          <section aria-labelledby="recent-h" className="min-w-0">
            <h2 id="recent-h" className="border-b-2 border-rule-strong pb-1 text-2xl voice-condensed font-bold uppercase">Recent</h2>
            {jobs.data?.length ? (
              <ul className="mt-2">
                {jobs.data.map((j) => (
                  <li key={j.id} className="ruled">
                    <Pressable onClick={() => follow(j.id)} className="flex w-full flex-col gap-0.5 py-2 hover:bg-paper-sunk">
                      <span className="flex items-baseline gap-2 text-md">
                        <span className="voice-semi font-medium">{j.title}</span>
                        <span className="ml-auto text-xs capitalize text-ink-muted">{j.status}</span>
                      </span>
                      <span className="text-xs tabular text-ink-muted">{j.summary ?? j.error ?? new Date(j.created_at).toLocaleString()}</span>
                    </Pressable>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="mt-3 text-sm text-ink-muted">No jobs since the server started.</p>
            )}
          </section>
        </div>
      </GuideSheet>
    </ViewLayout>
  );
}
