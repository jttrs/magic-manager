// Guard: every card the app shows opens the ONE card inspector (app/inspector.tsx).
// A failure names the file and what to use instead.
import { describe, expect, it } from 'vitest';

const sources = import.meta.glob(['/src/**/*.tsx', '!/src/**/*.test.tsx'], { query: '?raw', import: 'default', eager: true }) as Record<string, string>;
const rel = (k: string) => k.replace(/^\/src\//, '');

/** The file handles card data (a printing id or a card type). */
const CARD_DATA = /\b(?:scryfall_id|PrintingOut|GuideCard|DeckLineOut|CardPriceOut|PieceOut|PrintingRef|ReviewLine|SurfCardOut)\b/;
/** The file prints something's name as JSX text. */
const NAME_TEXT = /\{[\w.]+\.name\}/;
/** The file opens the inspector: the shared card link, the tile/row/guide that inspect, or the hook. */
const OPENS = /\b(?:CardRef|CardTile|CardRow|VirtualGuide|useInspect|onInspect)\b/;

/** Files that show card data and names but rightly don't open the inspector. Every entry
 *  needs its reason, and must still need the exemption (a test below fails otherwise). */
const EXEMPT: Record<string, string> = {
  'components/inspector/CardInspector.tsx': 'the inspector itself',
  'components/inspector/InspectorActions.tsx': 'the inspector itself: links name the card',
  'components/inspector/InspectorHeader.tsx': 'the inspector itself: its title',
  'components/inspector/StepButton.tsx': 'steps the inspector; the name is only in its label',
  'components/CardFace.tsx': 'drawn inside a tile or row, whose press inspects',
  'components/TallyControls.tsx': 'add buttons inside a tile; the name is only in their labels',
  'components/inspector/EarmarkButton.tsx': 'names decks, inside the inspector',
  'components/addcards/PrintingPicker.tsx': 'pressing a printing picks it',
  'components/addcards/SearchPane.tsx': 'pressing a printing adds it',
  'components/addcards/CollectionPane.tsx': 'names import files',
  'views/market/DealInspector.tsx': 'names products; its card lines are CardLines',
  'views/explore/surf/SurfCardEntry.tsx': 'a full card page itself (faces, text, art tags, links)',
};

const suspects = Object.entries(sources)
  .map(([k, src]) => [rel(k), src] as const)
  .filter(([, src]) => CARD_DATA.test(src) && NAME_TEXT.test(src) && !OPENS.test(src))
  .map(([f]) => f);

describe('card inspector guard', () => {
  it('mounts <CardInspector> only in the app-wide provider', () => {
    const mounts = Object.entries(sources).filter(([k, src]) => /<CardInspector\b/.test(src) && rel(k) !== 'app/inspector.tsx').map(([k]) => rel(k));
    expect(mounts, 'open cards with useInspect() or <CardRef> (app/inspector.tsx) instead of mounting another inspector').toEqual([]);
  });

  it('every file that names cards lets you open them', () => {
    const bad = suspects.filter((f) => !(f in EXEMPT));
    expect(bad, 'show card names with <CardRef card={...} list={...}> (components/CardRef.tsx), or exempt the file here with a reason').toEqual([]);
  });

  it('has no stale exemptions', () => {
    expect(Object.keys(EXEMPT).filter((f) => !suspects.includes(f))).toEqual([]);
  });
});
