/** How a MythicHub deck is read: from your own open Chrome tab, so never by a hosted server. */
export function MythicHubNote({ readable }: { readable: boolean }) {
  return (
    <p className="text-xs text-ink-muted">
      {readable
        ? 'MythicHub is read from your open Chrome tab: open the deck there first, and reload it if you’ve just edited it.'
        : 'MythicHub decks can’t be read here. Use Export on MythicHub, then paste the list.'}
    </p>
  );
}
