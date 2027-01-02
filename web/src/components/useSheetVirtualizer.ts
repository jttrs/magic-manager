import {
  elementScroll, observeElementOffset, observeElementRect, observeWindowOffset, observeWindowRect, useVirtualizer, windowScroll,
  type VirtualizerOptions,
} from '@tanstack/react-virtual';
import { useContext, useLayoutEffect, useState } from 'react';
import { PageScroll } from './pageScroll';

type Options = Pick<VirtualizerOptions<HTMLDivElement, HTMLDivElement>, 'count' | 'estimateSize' | 'getItemKey' | 'overscan' | 'scrollPaddingStart' | 'scrollPaddingEnd'>;

/** What the virtualizer watches when the page scrolls. Its hook types one kind of scroller at a time, hence the cast. */
const PAGE = {
  observeElementRect: observeWindowRect,
  observeElementOffset: observeWindowOffset,
  scrollToFn: windowScroll,
  // On mount it scrolls to where it thinks it starts: say where the page is, or a list coming back jumps it to the top.
  initialOffset: () => window.scrollY,
} as unknown as Pick<VirtualizerOptions<HTMLDivElement, HTMLDivElement>, 'observeElementRect' | 'observeElementOffset' | 'scrollToFn' | 'initialOffset'>;

/** The one virtualizer for a sheet's card list. On desktop the list scrolls in `region`; where the
 *  page scrolls instead (`PageScroll`) it follows the page — otherwise the region is as tall as its
 *  content, every row counts as visible, and the whole list is drawn. Place rows at `top(start)`. */
export function useSheetVirtualizer(region: HTMLDivElement | null, options: Options) {
  const page = useContext(PageScroll);
  // How far down the page the list starts: whatever sits above it can grow (filters opening, a note).
  // Null until measured: nothing is drawn before, or rows placed from the page's top count as already
  // scrolled past, and the virtualizer moves the page to make up for them.
  const [offset, setOffset] = useState<number | null>(null);
  useLayoutEffect(() => {
    if (!page || !region) return;
    const read = () => setOffset(Math.round(region.getBoundingClientRect().top + window.scrollY));
    read();
    const ro = new ResizeObserver(read);
    ro.observe(document.body);
    return () => ro.disconnect();
  }, [page, region]);
  const scrollMargin = (page && offset) || 0;
  const virt = useVirtualizer<HTMLDivElement, HTMLDivElement>({
    ...options,
    ...(page ? { ...PAGE, getScrollElement: () => (offset === null ? null : (window as unknown as HTMLDivElement)) } : { getScrollElement: () => region, observeElementRect, observeElementOffset, scrollToFn: elementScroll }),
    scrollMargin,
  });
  return { virt, page, top: (start: number) => start - scrollMargin };
}
