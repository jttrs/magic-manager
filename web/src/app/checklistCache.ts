// The Edit counts draft cache in this browser (core/checklistSync.ts keys it per account).
import { CHECKLIST_CACHE_KEY } from '../core/checklistSync';

/** Forget every cached draft on this browser (signed out, or the account deleted): the
 *  next person on it starts clean. The drafts themselves stay on the server. */
export function forgetChecklistDrafts(): void {
  try {
    for (const k of Object.keys(localStorage)) {
      if (k === CHECKLIST_CACHE_KEY || k.startsWith(`${CHECKLIST_CACHE_KEY}:`)) localStorage.removeItem(k);
    }
  } catch {
    // storage unreadable: nothing stored to remove
  }
}
