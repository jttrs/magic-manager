import { createContext } from 'react';

/** True where the PAGE scrolls rather than the sheet: `ViewLayout` below `lg`, whose sheets grow
 *  with their content. A box with its own fixed height inside one (GuideColumns on phones) sets
 *  it back to false. Read by `useSheetVirtualizer`. */
export const PageScroll = createContext(false);
